"""Sonde (14/12/2026) : pourquoi les marchés fautes / hors-jeux / tirs cadrés de 1xBet n'arrivent plus par API-Football (plus aucune cote stockée depuis le 24/10/2026).
Teste, sur de vrais matchs (MATCH_RECHERCHE = identifiants de fixtures API-Football séparés par des virgules) : (1) la pagination de GET /odds?fixture=&bookmaker=11 (page 1, 2...) ;
(2) la même requête avec un paramètre `bet=` pour chaque pari fautes / hors-jeux / tirs ; (3) la même requête sans filtre bookmaker (quels bookmakers servent ces paris).
Lecture seule, quelques appels. Aucune clé n'est affichée."""
import os

import requests

BASE = "https://v3.football.api-sports.io"
H = {"x-apisports-key": os.getenv("API_FOOTBALL_KEY") or ""}
MOTS = ("foul", "offside", "shot", "shots")


def get(chemin, **params):
    r = requests.get(f"{BASE}/{chemin}", headers=H, params=params, timeout=30)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {}


def noms_bets(rep):
    return sorted({b.get("name") for e in rep for bk in e.get("bookmakers", []) for b in bk.get("bets", [])})


def main():
    ids = [int(x) for x in (os.getenv("MATCH_RECHERCHE") or "").split(",") if x.strip().isdigit()]
    code, data = get("odds/bets")
    types = [(b["id"], b["name"]) for b in data.get("response", []) if any(m in (b.get("name") or "").lower() for m in MOTS)]
    print(f"=== Types de paris fautes / hors-jeux / tirs connus de l'API ({len(types)}) ===")
    for i, n in types:
        print(f"   id={i} {n}")
    for fid in ids:
        print(f"\n########## fixture {fid} ##########")
        code, d = get("odds", fixture=fid, bookmaker=11)
        rep = d.get("response") or []
        print(f"(1) odds?fixture&bookmaker=11 : HTTP {code}, paging={d.get('paging')}, results={d.get('results')}, erreurs={d.get('errors')}, {len(rep)} entrée(s), {len(noms_bets(rep))} types de paris")
        total = int((d.get("paging") or {}).get("total") or 1)
        for page in range(2, min(total, 5) + 1):
            c2, d2 = get("odds", fixture=fid, bookmaker=11, page=page)
            r2 = d2.get("response") or []
            print(f"    page {page} : HTTP {c2}, {len(noms_bets(r2))} types : {[n for n in noms_bets(r2) if any(m in (n or '').lower() for m in MOTS)] or 'aucun fautes/hors-jeux/tirs'}")
        print(f"(2) un paramètre bet= par pari fautes / hors-jeux / tirs :")
        for i, n in types:
            c3, d3 = get("odds", fixture=fid, bookmaker=11, bet=i)
            r3 = d3.get("response") or []
            bets = [b for e in r3 for bk in e.get("bookmakers", []) for b in bk.get("bets", [])]
            if bets:
                vals = ", ".join(f"{v.get('value')}@{v.get('odd')}" for v in (bets[0].get("values") or [])[:4])
                print(f"    ✅ bet={i} {n} : SERVI pour 1xBet ({len(bets[0].get('values') or [])} valeurs) {vals}")
        print("    (les bet= absents de la liste ci-dessus ne sont PAS servis pour 1xBet sur ce match)")
        code, d4 = get("odds", fixture=fid)
        rep4 = d4.get("response") or []
        print(f"(3) sans filtre bookmaker : HTTP {code}, paging={d4.get('paging')}")
        for e in rep4:
            for bk in e.get("bookmakers", []):
                fautes = [b.get("name") for b in bk.get("bets", []) if any(m in (b.get("name") or "").lower() for m in MOTS)]
                print(f"    bookmaker {bk.get('id')} {bk.get('name')} : {len(bk.get('bets', []))} types ; fautes/hors-jeux/tirs : {fautes or 'aucun'}")


if __name__ == "__main__":
    main()
