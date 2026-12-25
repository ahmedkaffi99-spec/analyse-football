"""25/12/2026 : poids du marché par famille — 90 % sur les buts, 65 % sur les statistiques (corners, cartons, tirs...)."""
import pytest

import analyser_et_envoyer as ae


@pytest.fixture(autouse=True)
def _production(monkeypatch):
    for nom in ("POIDS_MARCHE_BUTS", "POIDS_MARCHE_OVERRIDE"):
        monkeypatch.delenv(nom, raising=False)


def test_poids_par_defaut():
    for cat in ("Total", "Total Équipe 1", "Total Équipe 2", "Handicap", "Handicap Asiatique", "Double Chance", "Full Time Result", "BTTS"):
        assert ae.poids_marche_de(cat) == 0.90, cat
    for cat in ("Total Corners", "Handicap Corners", "Total Corners Équipe 1", "Total Cartons", "Total Tirs", "Total Fautes", "Total Hors-jeux"):
        assert ae.poids_marche_de(cat) == 0.65, cat


def test_reglable_et_valeur_illisible(monkeypatch):
    monkeypatch.setenv("POIDS_MARCHE_BUTS", "0.65")
    assert ae.poids_marche_de("Total") == 0.65
    monkeypatch.setenv("POIDS_MARCHE_BUTS", "abc")
    assert ae.poids_marche_de("Total") == 0.90


def test_melange_reel_d_un_total_de_buts():
    marches = [{"marche": "Over Under Full Time", "handicap": 2.5, "periode": "fulltime", "selections": [{"selection": "Over", "cote": 1.8}, {"selection": "Under", "cote": 2.1}]}]
    lignes = [c for c in ae.evaluer_marches_toutes(marches, 1.6, 1.3) if c["categorie"] == "Total"]
    assert lignes
    for c in lignes:
        assert abs(c["proba_modele_pct"] - (0.10 * c["proba_poisson_pct"] + 0.90 * c["proba_marche_pct"])) < 0.15
