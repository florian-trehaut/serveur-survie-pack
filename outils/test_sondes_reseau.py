"""Essais de la cadence des sondes : python3 -I -m unittest outils/test_sondes_reseau.py (sans réseau)."""
import io
import json
import os
import sys
import tempfile
import unittest
import urllib.error

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import sondes_reseau


class Cadence(unittest.TestCase):
    def dérouler(self, durée_passage, pendant, intervalle, échec_au=None):
        temps = [1000.0]
        journal = []

        def passage():
            journal.append(("passage", temps[0]))
            temps[0] += durée_passage
            if échec_au is not None and len([j for j in journal if j[0] == "passage"]) == échec_au:
                raise RuntimeError("panne")

        def enregistrer():
            journal.append(("enregistrement", temps[0]))

        def dormir(secondes):
            self.assertGreater(secondes, 0)
            temps[0] += secondes

        sondes_reseau.cadence(passage, enregistrer, pendant, intervalle, horloge=lambda: temps[0], dormir=dormir)
        return journal

    def test_un_passage_par_intervalle_jusqu_a_l_échéance(self):
        journal = self.dérouler(durée_passage=20, pendant=1800, intervalle=600)
        self.assertEqual([t for nom, t in journal if nom == "passage"], [1000.0, 1600.0, 2200.0])
        self.assertEqual([nom for nom, _ in journal], ["passage", "enregistrement"] * 3)

    def test_sans_durée_un_seul_passage_sans_attente(self):
        journal = self.dérouler(durée_passage=20, pendant=0, intervalle=600)
        self.assertEqual([nom for nom, _ in journal], ["passage", "enregistrement"])

    def test_un_passage_plus_long_que_l_intervalle_n_attend_pas(self):
        journal = self.dérouler(durée_passage=700, pendant=1500, intervalle=600)
        self.assertEqual([t for nom, t in journal if nom == "passage"], [1000.0, 1700.0, 2400.0])

    def test_un_passage_en_panne_n_arrête_pas_la_suite(self):
        journal = self.dérouler(durée_passage=20, pendant=1800, intervalle=600, échec_au=2)
        self.assertEqual(len([1 for nom, _ in journal if nom == "passage"]), 3)
        self.assertEqual(len([1 for nom, _ in journal if nom == "enregistrement"]), 3)


class Abandon(unittest.TestCase):
    """Un exécuteur dont le service refuse tout rend la main : l'exécution suivante part d'une autre adresse."""

    def dérouler(self, refusés, refus_de_suite):
        temps, passages = [1000.0], []

        def passage():
            passages.append(temps[0])
            temps[0] += 20
            return refusés[len(passages) - 1]

        def dormir(secondes):
            temps[0] += secondes

        sondes_reseau.cadence(passage, lambda: None, 6000, 600, horloge=lambda: temps[0], dormir=dormir,
                              refus_de_suite=refus_de_suite)
        return len(passages)

    def test_trois_passages_entièrement_refusés_de_suite_arrêtent_la_cadence(self):
        self.assertEqual(self.dérouler([False, True, True, True, False, False, False, False, False, False], 3), 4)

    def test_un_passage_mesuré_remet_le_compte_à_zéro(self):
        self.assertEqual(self.dérouler([True, True, False, True, True, False, True, True, False, False], 3), 10)

    def test_sans_seuil_la_cadence_va_à_l_échéance(self):
        self.assertEqual(self.dérouler([True] * 10, 0), 10)

    def test_un_passage_est_dit_refusé_quand_aucune_cible_n_a_pu_être_créée(self):
        with tempfile.TemporaryDirectory() as dossier:
            refus = lambda hote, port: ([], "création refusée : HTTP 403")
            mixte = lambda hote, port: ([], "création refusée : HTTP 403") if port == 80 else ([{"pays": "FR"}], None)
            panne = lambda hote, port: ([], "service injoignable : TimeoutError")
            cibles = [("a", "hote.example", 80)]
            self.assertTrue(sondes_reseau.passage(dossier, "jeu.example", 9000, cibles, mesurer=refus))
            self.assertFalse(sondes_reseau.passage(dossier, "jeu.example", 9000, cibles, mesurer=mixte))
            self.assertFalse(sondes_reseau.passage(dossier, "jeu.example", 9000, cibles, mesurer=panne))


class Controles(unittest.TestCase):
    def test_lecture_des_cibles_de_contrôle(self):
        self.assertEqual(sondes_reseau.lire_controles(""), [])
        self.assertEqual(sondes_reseau.lire_controles("a=hote.example:80, b=autre.example:443"),
                         [("a", "hote.example", 80), ("b", "autre.example", 443)])
        with self.assertRaises(ValueError):
            sondes_reseau.lire_controles("sans-nom.example:80")

    def passer(self, mesurer):
        with tempfile.TemporaryDirectory() as dossier:
            sondes_reseau.passage(dossier, "jeu.example", 9000, [("a", "hote.example", 80), ("b", "autre.example", 443)], mesurer=mesurer)
            (fichier,) = os.listdir(dossier)
            with open(os.path.join(dossier, fichier), encoding="utf-8") as f:
                return [json.loads(ligne) for ligne in f]

    def test_les_contrôles_sont_écrits_avec_leur_nom_et_l_heure_du_passage(self):
        appels = []

        def mesurer(hote, port):
            appels.append((hote, port))
            return [{"pays": "FR", "max": 10.0}, {"pays": "TH", "max": 5.0}], None

        lignes = self.passer(mesurer)
        self.assertEqual(appels, [("jeu.example", 9000), ("hote.example", 80), ("autre.example", 443)])
        self.assertEqual([l.get("cible") for l in lignes], [None, None, "a", "a", "b", "b"])
        self.assertEqual(len({l["t"] for l in lignes}), 1)
        self.assertNotIn("example", json.dumps(lignes))

    def test_un_contrôle_en_échec_n_empêche_ni_la_mesure_du_jeu_ni_l_autre_contrôle(self):
        def mesurer(hote, port):
            if hote == "hote.example":
                return [], "création refusée : HTTP 429"
            return [{"pays": "FR", "max": 10.0}], None

        lignes = self.passer(mesurer)
        self.assertEqual([(l.get("cible"), "erreur" in l) for l in lignes], [(None, False), ("a", True), ("b", False)])


class Refus(unittest.TestCase):
    def test_un_refus_garde_le_motif_donné_par_le_service_sans_l_adresse_du_serveur(self):
        corps = json.dumps({"error": {"type": "access_forbidden", "message": "Refusé pour jeu.example depuis ce réseau."}}).encode()

        def appel(methode, adresse, corps_envoyé=None):
            raise urllib.error.HTTPError(adresse, 403, "Forbidden", {}, io.BytesIO(corps))

        lignes, erreur = sondes_reseau.mesurer("jeu.example", 9000, appel=appel)
        self.assertEqual(lignes, [])
        self.assertTrue(erreur.startswith("création refusée : HTTP 403"), erreur)
        self.assertIn("access_forbidden", erreur)
        self.assertIn("depuis ce réseau", erreur)
        self.assertNotIn("jeu.example", erreur)

    def test_un_refus_sans_corps_lisible_garde_le_code(self):
        def appel(methode, adresse, corps_envoyé=None):
            raise urllib.error.HTTPError(adresse, 403, "Forbidden", {}, io.BytesIO(b"<html>"))

        self.assertEqual(sondes_reseau.mesurer("jeu.example", 9000, appel=appel), ([], "création refusée : HTTP 403 : <html>"))


if __name__ == "__main__":
    unittest.main()
