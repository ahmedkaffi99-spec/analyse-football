"""Sonde API-Football SEULE (14/12/2026) : toutes les cotes d'UN match, sans aucun filtre ni exclusion du pipeline (aucun mapping, aucune liste blanche, aucun filtre bookmaker).
MATCH_RECHERCHE = identifiant de fixture API-Football. (1) liste complète des bookmakers que l'API connaît (GET /odds/bookmakers) ; (2) GET /odds?fixture= SANS filtre : tous les bookmakers
renvoyés et tous leurs paris ; (3) pour chaque bookmaker connu NON renvoyé en (2), un appel avec bookmaker=<id> (certains ne sortent que sur demande) ; (4) détail COMPLET de 1xBet.
Lecture seule. Aucune clé n'est affichée."""
import json
import os

import requests

BASE = "https://v3.football.api-sports.io"
H = {"x-apisports-key": os.getenv("API_FOOTBALL_KEY") or ""}
MOTS = ("foul", "offside", "shot", "card", "yellow", "booking")


def get(chemin, **params):
    r = requests.get(f"{BASE}/{chemin}", headers=H, params=params, timeout=40)
    try:
        return r.status_code, r.json()
    except ValueError:
        return r.status_code, {}


def resume(bk):
    bets = bk.get("bets", [])
    cles = [b.get("name") for b in bets if any(m in (b.get("name") or "").lower() for m in MOTS)]
    return len(bets), cles


def main():
    fid = int((os.getenv("MATCH_RECHERCHE") or "0").split(",")[0])
    code, d = get("odds/bookmakers")
    connus = {b["id"]: (b.get("name") or "(sans nom)") for b in d.get("response", [])}
    print(f"=== (1) {len(connus)} bookmakers connus de l'API (HTTP {code}) ===")
    print("   " + " | ".join(f"{i}:{n}" for i, n in sorted(connus.items())))
    uns = [f"{i}:{n}" for i, n in connus.items() if "1x" in n.lower() or "xbet" in n.lower()]
    print(f"   entrées « 1xBet » : {uns}")

    code, d = get("odds", fixture=fid)
    print(f"\n=== (2) GET /odds?fixture={fid} SANS filtre : HTTP {code}, paging={d.get('paging')}, results={d.get('results')}, erreurs={d.get('errors')} ===")
    servis = {}
    for e in d.get("response") or []:
        for bk in e.get("bookmakers", []):
            n, cles = resume(bk)
            servis[bk["id"]] = bk
            print(f"   bookmaker {bk['id']} {bk.get('name')} : {n} types de paris ; cartons/fautes/tirs/hors-jeux : {cles or 'aucun'}")
    pages = int((d.get("paging") or {}).get("total") or 1)
    for p in range(2, min(pages, 6) + 1):
        c2, d2 = get("odds", fixture=fid, page=p)
        for e in d2.get("response") or []:
            for bk in e.get("bookmakers", []):
                n, cles = resume(bk)
                servis.setdefault(bk["id"], bk)
                print(f"   [page {p}] bookmaker {bk['id']} {bk.get('name')} : {n} types ; {cles or 'aucun'}")

    absents = [i for i in sorted(connus) if i not in servis]
    print(f"\n=== (3) bookmakers connus mais NON renvoyés sans filtre ({len(absents)}) : un appel chacun avec bookmaker=<id> ===")
    for i in absents:
        c3, d3 = get("odds", fixture=fid, bookmaker=i)
        bks = [bk for e in (d3.get("response") or []) for bk in e.get("bookmakers", [])]
        if bks:
            n, cles = resume(bks[0])
            servis[i] = bks[0]
            print(f"   ✅ {i} {connus[i]} : {n} types ; {cles or 'aucun'}")
        else:
            print(f"   · {i} {connus[i]} : rien pour ce match (HTTP {c3})")

    print("\n=== (4) DÉTAIL COMPLET de 1xBet (bookmaker 11), tous les paris et toutes les valeurs ===")
    bk = servis.get(11)
    if not bk:
        c4, d4 = get("odds", fixture=fid, bookmaker=11)
        bks = [b for e in (d4.get("response") or []) for b in e.get("bookmakers", [])]
        bk = bks[0] if bks else {}
    for b in bk.get("bets", []):
        vals = ", ".join(f"{v.get('value')}@{v.get('odd')}" for v in (b.get("values") or [])[:10])
        suite = " …" if len(b.get("values") or []) > 10 else ""
        print(f"   id={b.get('id')} {b.get('name')} ({len(b.get('values') or [])}) : {vals}{suite}")

    print("\n=== (5) paris cartons / fautes / tirs / hors-jeux de TOUS les bookmakers servis ===")
    for i, bk2 in sorted(servis.items()):
        for b in bk2.get("bets", []):
            if any(m in (b.get("name") or "").lower() for m in MOTS):
                vals = ", ".join(f"{v.get('value')}@{v.get('odd')}" for v in (b.get("values") or [])[:6])
                print(f"   [{i} {bk2.get('name')}] id={b.get('id')} {b.get('name')} ({len(b.get('values') or [])}) : {vals}")
    with open("odds_complets.json", "w", encoding="utf-8") as f:
        json.dump({str(i): b for i, b in servis.items()}, f, ensure_ascii=False)
    print("\n(JSON complet écrit dans odds_complets.json du job)")


if __name__ == "__main__":
    main()
