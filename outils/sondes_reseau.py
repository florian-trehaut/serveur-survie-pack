"""Mesure le réseau entre des abonnés français et le serveur du jeu, par les sondes publiques de Globalping.

Usage : CIBLE_HOTE=... CIBLE_PORT=... python3 outils/sondes_reseau.py <dossier des mesures>

Une mesure : 16 connexions TCP vers le port du jeu depuis deux sondes par opérateur (Free, Orange, SFR, Bouygues)
et deux sondes en Thaïlande. Une ligne JSON par sonde est ajoutée à <dossier>/AAAA-MM-JJ.jsonl (date UTC) :
heure UTC, pays, ville, opérateur, minimum, moyenne, maximum en millisecondes, pertes en pour cent.
L'adresse du serveur n'est ni écrite dans le fichier ni affichée.
Diagnostic temporaire du lag (décembre 2026) : à retirer avec la tâche planifiée une fois le diagnostic rendu.
"""
import datetime
import json
import os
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


def mesurer(hote, port):
    """Rend (lignes, erreur) : une ligne par sonde, ou une erreur en clair sans l'adresse du serveur."""
    try:
        mesure = appel("POST", API, {
            "type": "ping", "target": hote, "locations": LIEUX,
            "measurementOptions": {"protocol": "TCP", "port": port, "packets": 16}})
    except urllib.error.HTTPError as erreur:
        return [], f"création refusée : HTTP {erreur.code}"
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


def main():
    dossier = sys.argv[1]
    hote, port = os.environ["CIBLE_HOTE"], int(os.environ["CIBLE_PORT"])
    maintenant = datetime.datetime.now(datetime.timezone.utc)
    lignes, erreur = mesurer(hote, port)
    os.makedirs(dossier, exist_ok=True)
    chemin = os.path.join(dossier, maintenant.strftime("%Y-%m-%d") + ".jsonl")
    heure = maintenant.strftime("%Y-%m-%dT%H:%M:%SZ")
    with open(chemin, "a", encoding="utf-8") as fichier:
        if erreur:
            fichier.write(json.dumps({"t": heure, "erreur": erreur}, ensure_ascii=False) + "\n")
        for ligne in lignes:
            fichier.write(json.dumps({"t": heure, **ligne}, ensure_ascii=False) + "\n")
    print(heure, ":", len(lignes), "sondes", "; erreur : " + erreur if erreur else "")
    for ligne in lignes:
        print("  %s %-14s %-28s min %s moy %s max %s ms, pertes %s %%" % (
            ligne["pays"], (ligne["ville"] or "")[:14], (ligne["reseau"] or "")[:28],
            ligne["min"], ligne["moy"], ligne["max"], ligne["perte"]))


if __name__ == "__main__":
    main()
