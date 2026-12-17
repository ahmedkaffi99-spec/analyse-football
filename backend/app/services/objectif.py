"""OBJECTIF SUIVI (17/12/2026) : trois mesures sur les 30 derniers jours, calculées sur les coupons RÉELLEMENT envoyés et entièrement jugés.

1. Rentabilité (objectif principal) : retour par unité misée >= 1,00 pour chaque profil (retour = somme des cotes totales des coupons gagnés / nombre de coupons ; 1,00 = mise rendue).
2. Taux de gain des coupons : Prudent >= 35 %, Équilibré >= 20 %, Gainer >= 12 %.
3. Honnêteté des probabilités : écart entre probabilité annoncée et réussite réelle des jambes <= 3 points.
Une mesure n'est jugée qu'à partir de MIN_COUPONS coupons (jambes : MIN_JAMBES) ; avant, elle est « en cours de mesure »."""
from datetime import datetime, timedelta, timezone

from sqlalchemy import select

from app.models import Coupon
from app.services import apprentissage
from app.services.envoyes import condition_coupon_envoye

JOURS_OBJECTIF = 30
MIN_COUPONS = 15
MIN_JAMBES = 100
RETOUR_MIN = 1.0
ECART_MAX_PTS = 3.0
TAUX_GAIN_CIBLE = {"coupon1": 35.0, "coupon2": 20.0, "coupon3": 12.0}
NOMS = {"coupon1": "Prudent", "coupon2": "Équilibré", "coupon3": "Gainer"}


def mesures(db, jours=JOURS_OBJECTIF):
    depuis = datetime.now(timezone.utc).date() - timedelta(days=jours)
    profils = {cle: {"n": 0, "gagnes": 0, "retour": 0.0} for cle in TAUX_GAIN_CIBLE}
    for c in db.scalars(select(Coupon).where(Coupon.jour >= depuis, condition_coupon_envoye())):
        jambes = list(c.jambes)
        if c.profil not in profils or not jambes or any(j.resultat not in ("gagne", "perdu", "push", "demi_gagne") for j in jambes):
            continue
        profils[c.profil]["n"] += 1
        if not any(j.resultat == "perdu" for j in jambes):
            profils[c.profil]["gagnes"] += 1
            profils[c.profil]["retour"] += float(c.cote_totale or 0)
    stats = apprentissage.statistiques(apprentissage.jambes_jugees(db, depuis=depuis))
    reel = [j for v in stats["par_proba"].values() for j in [v]]
    n_jambes = sum(v["n"] for v in reel)
    annoncee = sum(v["annoncee_pct"] * v["n"] for v in reel if v.get("annoncee_pct") is not None) / n_jambes if n_jambes else None
    reussite = sum(v["reussite_pct"] * v["n"] for v in reel) / n_jambes if n_jambes else None
    return {"jours": jours, "profils": profils, "jambes": n_jambes, "annoncee_pct": annoncee, "reussite_pct": reussite}


def rapport(m):
    """Lignes de texte : mesure, cible, état (atteint / pas encore / en cours de mesure)."""
    lignes = []
    for cle, nom in NOMS.items():
        v = m["profils"][cle]
        if not v["n"]:
            lignes.append(f"- {nom} : aucun coupon jugé sur {m['jours']} jours (en cours de mesure).")
            continue
        taux, retour = 100 * v["gagnes"] / v["n"], v["retour"] / v["n"]
        etat = "en cours de mesure" if v["n"] < MIN_COUPONS else ("ATTEINT" if retour >= RETOUR_MIN and taux >= TAUX_GAIN_CIBLE[cle] else "PAS ENCORE")
        lignes.append(f"- {nom} : {v['gagnes']}/{v['n']} coupons gagnés ({taux:.0f} % pour une cible de {TAUX_GAIN_CIBLE[cle]:.0f} %), retour {retour:.2f} par unité misée "
                      f"(cible >= {RETOUR_MIN:.2f}) — {etat}.")
    if m["jambes"] and m["annoncee_pct"] is not None:
        ecart = m["annoncee_pct"] - m["reussite_pct"]
        etat = "en cours de mesure" if m["jambes"] < MIN_JAMBES else ("ATTEINT" if abs(ecart) <= ECART_MAX_PTS else "PAS ENCORE")
        lignes.append(f"- Jambes : {m['reussite_pct']:.1f} % de réussite réelle pour {m['annoncee_pct']:.1f} % annoncés (écart {ecart:+.1f} point(s), cible <= {ECART_MAX_PTS:g}) — {etat}.")
    return lignes


def texte_objectif(db, jours=JOURS_OBJECTIF):
    return (f"OBJECTIF SUIVI sur les {jours} derniers jours (coupons envoyés et jugés) : viser un retour >= 1,00 par unité misée pour chaque profil, des taux de gain "
            "Prudent 35 % / Équilibré 20 % / Gainer 12 %, et des probabilités honnêtes (écart <= 3 points). Ne cherche jamais à « faire monter la cote » : une jambe de plus "
            "baisse la chance de gagner.\n" + "\n".join(rapport(mesures(db, jours))))
