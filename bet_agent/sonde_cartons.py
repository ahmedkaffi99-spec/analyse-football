"""Sonde (15/12/2026) : cartons RÉELS d'un match terminé selon API-Football, pour contrôler le règlement des marchés « Yellow Cards » (jaunes seuls) et « Cards » (tous les cartons).
MATCH_RECHERCHE = fragments de noms séparés par des virgules (un match est retenu s'il contient l'un d'eux) ; DATE_DEBUT = AAAA-MM-JJ (défaut : aujourd'hui, UTC).
Affiche, par équipe, jaunes / rouges / total et les valeurs que le règlement utilise (jaunes ; jaunes + rouges), ainsi que les cartons « points » (jaune 1, rouge 2). Lecture seule : 1 requête
pour la liste des matchs du jour + 1 par match."""
import os
from datetime import datetime, timezone

import requests

BASE = "https://v3.football.api-sports.io"
H = {"x-apisports-key": os.getenv("API_FOOTBALL_KEY") or ""}


def get(chemin, **params):
    r = requests.get(f"{BASE}/{chemin}", headers=H, params=params, timeout=40)
    try:
        return r.json()
    except ValueError:
        return {}


def valeur(stats, nom):
    for s in stats or []:
        if s.get("type") == nom:
            v = s.get("value")
            if v is None:
                return 0
            try:
                return int(str(v).strip("%") or 0)
            except ValueError:
                return None
    return None


def main():
    fragments = [x.strip().lower() for x in (os.getenv("MATCH_RECHERCHE") or "").split(",") if x.strip()]
    jour = (os.getenv("DATE_DEBUT") or "").strip() or datetime.now(timezone.utc).strftime("%Y-%m-%d")
    d = get("fixtures", date=jour)
    if d.get("errors"):
        print(f"Erreur API : {d['errors']}")
        return
    matchs = d.get("response") or []
    print(f"{len(matchs)} match(s) le {jour}")
    for fx in matchs:
        t = fx.get("teams") or {}
        nom = f"{(t.get('home') or {}).get('name')} vs {(t.get('away') or {}).get('name')}"
        if fragments and not any(f in nom.lower() for f in fragments):
            continue
        etat = (fx.get("fixture") or {}).get("status", {}).get("short")
        if etat not in ("FT", "AET", "PEN"):
            print(f"- {nom} : statut {etat}, pas terminé")
            continue
        blocs = (get("fixtures/statistics", fixture=(fx.get("fixture") or {}).get("id")).get("response")) or []
        ligne, jaunes, rouges = [], 0, 0
        for b in blocs:
            st = b.get("statistics")
            j, r = valeur(st, "Yellow Cards"), valeur(st, "Red Cards")
            ligne.append(f"{(b.get('team') or {}).get('name')} : jaunes {j}, rouges {r}, corners {valeur(st, 'Corner Kicks')}")
            jaunes += j or 0
            rouges += r or 0
        score = fx.get("goals") or {}
        print(f"- {nom} ({score.get('home')}-{score.get('away')}) : " + " | ".join(ligne)
              + f" => Yellow Cards = {jaunes} ; Cards (jaunes+rouges) = {jaunes + rouges} ; points (jaune 1, rouge 2) = {jaunes + 2 * rouges}")


if __name__ == "__main__":
    main()
