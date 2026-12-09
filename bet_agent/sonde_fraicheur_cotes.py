"""Sonde (14/12/2026) : âge RÉEL des cotes que renvoie API-Football pour 1xBet. MATCH_RECHERCHE = identifiants de fixtures séparés par des virgules.
Pour chaque match : heure de mise à jour du fournisseur (champ `update` de la réponse), âge par rapport à MAINTENANT, nombre de types de paris, et quelques cotes de référence (total de buts 2,5 ; corners).
Le ticket Telegram affiche « Cotes relevées à HH:MM UTC » = heure de NOTRE relevé, pas celle du fournisseur : cette sonde mesure l'écart. Lecture seule."""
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


def main():
    ids = [int(x) for x in (os.getenv("MATCH_RECHERCHE") or "").split(",") if x.strip().isdigit()]
    maintenant = datetime.now(timezone.utc)
    print(f"Maintenant : {maintenant:%Y-%m-%d %H:%M} UTC")
    for fid in ids:
        fx = (get("fixtures", id=fid).get("response") or [{}])[0]
        nom = f"{((fx.get('teams') or {}).get('home') or {}).get('name')} vs {((fx.get('teams') or {}).get('away') or {}).get('name')}"
        debut = (fx.get("fixture") or {}).get("date")
        d = get("odds", fixture=fid, bookmaker=11)
        for e in d.get("response") or []:
            maj = e.get("update")
            try:
                age = (maintenant - datetime.fromisoformat(str(maj).replace("Z", "+00:00"))).total_seconds() / 3600
            except (TypeError, ValueError):
                age = None
            bets = [b for bk in e.get("bookmakers", []) for b in bk.get("bets", [])]
            buts = next((v for b in bets if b.get("name") == "Goals Over/Under" for v in b.get("values", []) if v.get("value") == "Over 2.5"), {})
            print(f"{fid} {nom} (coup d'envoi {debut}) : cotes mises à jour par le fournisseur le {maj} -> âge {'?' if age is None else f'{age:.1f} h'} ; {len(bets)} types ; Over 2.5 buts @{buts.get('odd')}")


if __name__ == "__main__":
    main()
