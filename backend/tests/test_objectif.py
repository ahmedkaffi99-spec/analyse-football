"""Objectif suivi : retour par unité misée, taux de gain par profil, honnêteté des probabilités ; injecté dans la mémoire de l'agent."""
from datetime import date, timedelta

from app.database import SessionLocal
from app.models import Coupon, Jambe, Run
from app.services import apprentissage, objectif


def _coupon(db, run, profil, cote, resultats, jour=None):
    c = Coupon(run_id=run.id, jour=jour or date.today() - timedelta(days=1), profil=profil, nom="Test", cote_totale=cote, statut="gagne")
    db.add(c)
    db.flush()
    for i, res in enumerate(resultats):
        db.add(Jambe(coupon_id=c.id, libelle_match=f"{profil}{cote}M{i} vs N{i}", categorie="Total", marche="Over Under Full Time (2.5)", selection="Over",
                     cote=1.4, proba_modele_pct=75.0, edge_pct=1.0, resultat=res))


def test_retour_et_taux_de_gain_par_profil():
    with SessionLocal() as db:
        run = Run(source="api", statut="termine", envoye_telegram=True)
        db.add(run)
        db.flush()
        _coupon(db, run, "coupon1", 3.0, ["gagne", "gagne"])      # gagné : retour 3,0
        _coupon(db, run, "coupon1", 2.0, ["gagne", "perdu"])      # perdu
        _coupon(db, run, "coupon1", 2.5, ["gagne", "en_attente"])  # pas encore jugé : ignoré
        db.commit()
        m = objectif.mesures(db)
        p = m["profils"]["coupon1"]
        assert (p["n"], p["gagnes"], p["retour"]) == (2, 1, 3.0)
        texte = "\n".join(objectif.rapport(m))
        assert "Prudent : 1/2 coupons gagnés (50 %" in texte and "retour 1.50" in texte and "en cours de mesure" in texte   # moins de 15 coupons : pas encore jugé
        assert "Équilibré : aucun coupon jugé" in texte


def test_objectif_injecte_dans_la_memoire_de_l_agent():
    jour = date.today() - timedelta(days=1)
    with SessionLocal() as db:
        run = Run(source="api", statut="termine", envoye_telegram=True)
        db.add(run)
        db.flush()
        _coupon(db, run, "coupon1", 3.0, ["gagne", "perdu", "perdu", "gagne", "perdu", "perdu"], jour)
        db.commit()
        apprentissage.etudier_jour(db, jour, avec_ia=False)
        assert "OBJECTIF SUIVI sur les 30 derniers jours" in apprentissage.memoire_pour_prompt(db)
