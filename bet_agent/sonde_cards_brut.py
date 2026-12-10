"""Sonde (15/12/2026) : cotes BRUTES de l'onglet « Cards » (tous les cartons) de 1xBet, telles que les renvoie API-Football, sans mapping ni filtre du pipeline.
MATCH_RECHERCHE = fragments de noms séparés par des virgules ; DATE_DEBUT = jour des matchs (AAAA-MM-JJ, défaut aujourd'hui UTC). Pour chaque match retenu : heure de mise à jour du fournisseur,
toutes les lignes « Cards Over/Under » (Over / Under), et tout autre marché dont le nom contient card/yellow/booking. Lecture seule : 1 requête pour la liste du jour + 1 par match."""
import os
from datetime import datetime, timezone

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


def main():
    fragments = [x.strip().lower() for x in (os.getenv("MATCH_RECHERCHE") or "").split(",") if x.strip()]
    jour = (os.getenv("DATE_DEBUT") or "").strip() or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    d = get("fixtures", date=jour)
    if d.get("errors"):
        print(f"Erreur API : {d['errors']}")
        return
    for fx in d.get("response") or []:
        t = fx.get("teams") or {}
        nom = f"{(t.get('home') or {}).get('name')} vs {(t.get('away') or {}).get('name')}"
        if not fragments or not any(f in nom.lower() for f in fragments):
            continue
        fid = (fx.get("fixture") or {}).get("id")
        debut = (fx.get("fixture") or {}).get("date")
        o = get("odds", fixture=fid, bookmaker=11)
        if o.get("errors"):
            print(f"=== {nom} ({debut}) : erreur {o['errors']}")
            continue
        for e in o.get("response") or []:
            print(f"=== {nom} (coup d'envoi {debut}, fixture {fid}) — cotes 1xBet mises à jour par le fournisseur le {e.get('update')}")
            trouve = False
            for bk in e.get("bookmakers", []):
                for b in bk.get("bets", []):
                    if any(m in (b.get("name") or "").lower() for m in MOTS):
                        trouve = True
                        vals = {}
                        for v in b.get("values", []):
                            sens, _, ligne = str(v.get("value")).partition(" ")
                            vals.setdefault(ligne, {})[sens] = v.get("odd")
                        print(f"  [{b.get('id')}] {b.get('name')}")
                        for ligne in sorted(vals, key=lambda x: float(x) if x.replace('.', '', 1).isdigit() else 0):
                            print(f"      {ligne:>5} : " + "  ".join(f"{s} @{c}" for s, c in vals[ligne].items()))
            if not trouve:
                print("  (aucun marché cartons servi pour ce match)")
        if not (o.get("response") or []):
            print(f"=== {nom} ({debut}) : aucune cote renvoyée")


if __name__ == "__main__":
    main()
