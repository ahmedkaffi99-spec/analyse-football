"""Sonde (15/12/2026) : quels bookmakers servent des marchés de CARTONS (jaunes ou « Cards »), et à quelles cotes, pour trouver un substitut proche de l'onglet « Yellow Cards » de 1xBet.
MATCH_RECHERCHE = identifiants de fixtures API-Football séparés par des virgules. Pour chaque match : GET /odds?fixture= SANS filtre bookmaker (toutes les pages), puis, par bookmaker, chaque
marché dont le nom contient card/yellow/booking avec ses valeurs, regroupées par ligne (Over / Under). Lecture seule, aucune clé affichée."""
import os

import requests

BASE = "https://v3.football.api-sports.io"
H = {"x-apisports-key": os.getenv("API_FOOTBALL_KEY") or ""}
MOTS = ("card", "yellow", "booking")


def get(chemin, **params):
    r = requests.get(f"{BASE}/{chemin}", headers=H, params=params, timeout=40)
    try:
        return r.json()
    except ValueError:
        return {}


def lignes(values):
    tab = {}
    for v in values:
        txt = str(v.get("value"))
        sens, _, ligne = txt.partition(" ")
        tab.setdefault(ligne if ligne else txt, {})[sens if ligne else "-"] = v.get("odd")
    return tab


def main():
    ids = [int(x) for x in (os.getenv("MATCH_RECHERCHE") or "").split(",") if x.strip().isdigit()]
    for fid in ids:
        page, total, reponses = 1, 1, []
        while page <= total and page <= 5:
            d = get("odds", fixture=fid, page=page)
            if d.get("errors"):
                print(f"=== fixture {fid} : erreur {d['errors']}")
                break
            reponses += d.get("response") or []
            total = (d.get("paging") or {}).get("total") or 1
            page += 1
        bookmakers = {}
        for e in reponses:
            for bk in e.get("bookmakers", []):
                bookmakers[bk.get("id")] = bk
        print(f"=== fixture {fid} : {len(bookmakers)} bookmaker(s) renvoyé(s) : " + ", ".join(f"{b.get('name')}({i})" for i, b in sorted(bookmakers.items(), key=lambda x: str(x[0]))))
        for i, bk in sorted(bookmakers.items(), key=lambda x: str(x[0])):
            marches = [b for b in bk.get("bets", []) if any(m in (b.get("name") or "").lower() for m in MOTS)]
            if not marches:
                continue
            print(f"--- {bk.get('name')} (id {i})")
            for b in marches:
                print(f"  [{b.get('id')}] {b.get('name')}")
                for ligne, sels in sorted(lignes(b.get("values", [])).items(), key=lambda x: float(x[0]) if x[0].replace('.', '', 1).lstrip('-+').isdigit() else 0):
                    print(f"      {ligne:>6} : " + "  ".join(f"{s} @{c}" for s, c in sels.items()))


if __name__ == "__main__":
    main()
