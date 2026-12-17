"""Essais de la cadence des sondes : python3 -I -m unittest outils/test_sondes_reseau.py (sans réseau)."""
import os
import sys
import unittest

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


if __name__ == "__main__":
    unittest.main()
