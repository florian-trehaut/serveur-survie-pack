"""Mesure le réseau entre des abonnés français et le serveur du jeu, par les sondes publiques de Globalping.

Usage : CIBLE_HOTE=... CIBLE_PORT=... python3 outils/sondes_reseau.py <dossier des mesures>
            [--pendant <secondes>] [--intervalle <secondes>] [--git <dépôt des mesures>] [--refus-de-suite <n>]

Sans option : une mesure. Avec --pendant : une mesure par intervalle (600 s par défaut) jusqu'à l'échéance.
Avec --refus-de-suite : la cadence s'arrête après n passages de suite dont toutes les mesures ont été refusées.
Avec --git : après chaque mesure, le dossier est enregistré et poussé sur la branche du dépôt donné.
Essais de la cadence, sans réseau : python3 -I outils/test_sondes_reseau.py

Une mesure : 16 connexions TCP vers le port du jeu depuis deux sondes par opérateur (Free, Orange, SFR, Bouygues)
et deux sondes en Thaïlande. Une ligne JSON par sonde est ajoutée à <dossier>/AAAA-MM-JJ.jsonl (date UTC) :
heure UTC, pays, ville, opérateur, minimum, moyenne, maximum en millisecondes, pertes en pour cent.
L'adresse du serveur n'est ni écrite dans le fichier ni affichée.
Cibles de contrôle (facultatif) : CIBLES_CONTROLE="nom=hôte:port,nom=hôte:port". Les mêmes sondes les mesurent
juste après le jeu, à chaque passage ; leurs lignes portent le nom dans « cible ». Elles servent à savoir si une
perte vient du trajet vers la région ou de l'entrée dans le réseau de l'hébergeur.
Diagnostic temporaire du lag (décembre 2026) : à retirer avec la tâche planifiée une fois le diagnostic rendu.
"""
import datetime
import json
import os
import subprocess
import sys
import time
import urllib.error
import urllib.request

API = "https://api.globalping.io/v1/measurements"
LIEUX = [
    {"country": "FR", "asn": 12322, "tags": ["eyeball-network"], "limit": 2},  # Free
    {"country": "FR", "asn": 3215, "tags": ["eyeball-network"], "limit": 2},   # Orange
    {"country": "FR", "asn": 15557, "tags": ["eyeball-network"], "limit": 2},  # SFR
    {"country": "FR", "asn": 5410, "tags": ["eyeball-network"], "limit": 2},   # Bouygues Telecom
    {"country": "TH", "tags": ["eyeball-network"], "limit": 2},
]


def appel(methode, adresse, corps=None):
    requete = urllib.request.Request(
        adresse, method=methode, data=json.dumps(corps).encode() if corps is not None else None,
        headers={"Content-Type": "application/json", "Accept": "application/json", "User-Agent": "sondes-reseau/1"})
    with urllib.request.urlopen(requete, timeout=30) as reponse:
        return json.loads(reponse.read())


def motif_du_refus(erreur, hote):
    """Motif donné par le service dans le corps d'un refus (type et message), sans l'adresse du serveur."""
    try:
        texte = erreur.read().decode("utf-8", "replace")
    except Exception:
        return ""
    try:
        detail = json.loads(texte)["error"]
        texte = "%s : %s" % (detail.get("type"), detail.get("message"))
    except (ValueError, KeyError, TypeError, AttributeError):
        pass
    return " ".join(texte.replace(hote, "<cible>").split())[:300]


def mesurer(hote, port, appel=appel):
    """Rend (lignes, erreur) : une ligne par sonde, ou une erreur en clair sans l'adresse du serveur."""
    try:
        mesure = appel("POST", API, {
            "type": "ping", "target": hote, "locations": LIEUX,
            "measurementOptions": {"protocol": "TCP", "port": port, "packets": 16}})
    except urllib.error.HTTPError as erreur:
        motif = motif_du_refus(erreur, hote)
        return [], f"création refusée : HTTP {erreur.code}" + (" : " + motif if motif else "")
    except (urllib.error.URLError, TimeoutError) as erreur:
        return [], f"service injoignable : {type(erreur).__name__}"
    resultat = {}
    for _ in range(20):
        time.sleep(3)
        try:
            resultat = appel("GET", f"{API}/{mesure['id']}")
        except (urllib.error.URLError, TimeoutError) as erreur:
            return [], f"lecture impossible : {type(erreur).__name__}"
        if resultat.get("status") != "in-progress":
            break
    lignes = []
    for sonde in resultat.get("results", []):
        lieu, mesures = sonde["probe"], sonde["result"]
        stats = mesures.get("stats") or {}
        lignes.append({
            "pays": lieu.get("country"), "ville": lieu.get("city"), "reseau": lieu.get("network"), "asn": lieu.get("asn"),
            "min": stats.get("min"), "moy": stats.get("avg"), "max": stats.get("max"), "perte": stats.get("loss"),
            "etat": mesures.get("status")})
    return lignes, None if lignes else f"aucune sonde (état {resultat.get('status')})"


def lire_controles(texte):
    """« nom=hôte:port, nom=hôte:port » rend [(nom, hôte, port)] ; un texte vide rend une liste vide."""
    controles = []
    for morceau in filter(None, (m.strip() for m in texte.split(","))):
        nom, egal, adresse = morceau.partition("=")
        hote, deux_points, port = adresse.rpartition(":")
        if not (egal and deux_points and nom and hote and port.isdigit()):
            raise ValueError("cible de contrôle mal écrite (attendu nom=hôte:port) : " + morceau)
        controles.append((nom, hote, int(port)))
    return controles


def passage(dossier, hote, port, controles=(), mesurer=mesurer):
    """Mesure le serveur du jeu puis chaque cible de contrôle ; toutes les lignes portent l'heure du passage.

    Les lignes d'une cible de contrôle portent son nom dans « cible » ; celles du jeu n'ont pas ce champ.
    Rend True quand le service a refusé de créer la mesure de chaque cible (passage entièrement refusé).
    """
    refus = 0
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    os.makedirs(dossier, exist_ok=True)
    chemin = os.path.join(dossier, maintenant.strftime("%Y-%m-%d") + ".jsonl")
    heure = maintenant.strftime("%Y-%m-%dT%H:%M:%SZ")
    for cible, hote_mesure, port_mesure in [(None, hote, port), *controles]:
        lignes, erreur = mesurer(hote_mesure, port_mesure)
        refus += bool(erreur and erreur.startswith("création refusée"))
        marque = {"cible": cible} if cible else {}
        with open(chemin, "a", encoding="utf-8") as fichier:
            if erreur:
                fichier.write(json.dumps({"t": heure, **marque, "erreur": erreur}, ensure_ascii=False) + "\n")
            for ligne in lignes:
                fichier.write(json.dumps({"t": heure, **marque, **ligne}, ensure_ascii=False) + "\n")
        print(heure, cible or "jeu", ":", len(lignes), "sondes", "; erreur : " + erreur if erreur else "", flush=True)
        for ligne in lignes:
            print("  %s %-14s %-28s min %s moy %s max %s ms, pertes %s %%" % (
                ligne.get("pays"), (ligne.get("ville") or "")[:14], (ligne.get("reseau") or "")[:28],
                ligne.get("min"), ligne.get("moy"), ligne.get("max"), ligne.get("perte")), flush=True)
    return refus == 1 + len(controles)


def enregistrer_git(depot, dossier):
    """Enregistre et pousse le dossier des mesures ; un échec est affiché et repris au passage suivant."""
    heure = datetime.datetime.now(datetime.timezone.utc).strftime("%Y-%m-%dT%H:%MZ")
    for commande in (["add", os.path.relpath(dossier, depot)], ["commit", "--quiet", "-m", "Mesure du " + heure],
                     ["push", "--quiet", "origin", "HEAD"]):
        fait = subprocess.run(["git", "-C", depot, *commande], capture_output=True, text=True)
        if fait.returncode != 0:
            print("git", commande[0], "en échec :", (fait.stderr or fait.stdout).strip()[:300], flush=True)
            return


def cadence(un_passage, enregistrer, pendant, intervalle, horloge=time.time, dormir=time.sleep, refus_de_suite=0):
    """Un passage puis un enregistrement, répétés à chaque intervalle jusqu'à l'échéance (une seule fois si pendant = 0).

    Un passage en panne est affiché et n'arrête pas la suite ; un passage plus long que l'intervalle n'attend pas.
    Avec refus_de_suite : autant de passages entièrement refusés de suite arrêtent la cadence avant l'échéance,
    pour que l'exécution suivante reparte d'un autre exécuteur (le service refuse par adresse d'appelant).
    """
    fin = horloge() + pendant
    refus = 0
    while True:
        debut = horloge()
        try:
            refus = refus + 1 if un_passage() else 0
        except Exception as erreur:  # la mesure suivante doit avoir lieu quoi qu'il arrive à celle-ci
            print("passage en panne :", repr(erreur)[:300], flush=True)
        enregistrer()
        if refus_de_suite and refus >= refus_de_suite:
            print("arrêt avant l'échéance :", refus, "passages entièrement refusés de suite", flush=True)
            return
        suivant = debut + intervalle
        if suivant >= fin:
            return
        reste = suivant - horloge()
        if reste > 0:
            dormir(reste)


def main():
    arguments = sys.argv[1:]
    dossier = arguments.pop(0)
    options = {"--pendant": "0", "--intervalle": "600", "--git": "", "--refus-de-suite": "0"}
    while arguments:
        nom = arguments.pop(0)
        if nom not in options or not arguments:
            sys.exit("option inconnue ou sans valeur : " + nom)
        options[nom] = arguments.pop(0)
    hote, port = os.environ["CIBLE_HOTE"], int(os.environ["CIBLE_PORT"])
    depot = options["--git"]
    controles = lire_controles(os.environ.get("CIBLES_CONTROLE", ""))
    cadence(lambda: passage(dossier, hote, port, controles),
            (lambda: enregistrer_git(depot, dossier)) if depot else (lambda: None),
            int(options["--pendant"]), int(options["--intervalle"]), refus_de_suite=int(options["--refus-de-suite"]))


if __name__ == "__main__":
    main()
