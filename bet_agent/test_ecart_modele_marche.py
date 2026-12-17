"""17/12/2026 : un pari dont la probabilité du modèle seul dépasse celle du marché de 20 points ou plus n'est plus montré à l'IA (gros scores des grands clubs). Tests locaux."""
import agent_strategie as st


def _pool(poisson, marche):
    pick = {"categorie": "Handicap", "marche": "Asian Handicap (5.0)", "handicap": 5.0, "selection": "1", "cote": 1.25,
            "proba_modele_pct": 82.2, "edge_pct": 2.7, "guide": "g", "onglet": "o", "proba_poisson_pct": poisson, "proba_marche_pct": marche}
    return {"Real Ávila vs Real Madrid": [{"match": "Real Ávila vs Real Madrid", "home_nom": "Real Ávila", "away_nom": "Real Madrid",
                                           "fixture_id_oddspapi": "1", "pick": pick, "contexte": {}}]}


def test_ecart_de_20_points_ou_plus_est_exclu():
    assert st.construire_catalogue(_pool(98.8, 73.2))[0] == {}          # 25,6 points : exclu
    assert st.construire_catalogue(_pool(93.2, 73.2))[0] == {}          # exactement 20 : exclu


def test_ecart_inferieur_a_20_points_est_garde():
    assert list(st.construire_catalogue(_pool(90.0, 73.2))[0]) == ["P1"]  # 16,8 points : gardé


def test_ecart_inconnu_ne_exclut_pas(monkeypatch):
    assert list(st.construire_catalogue(_pool(None, None))[0]) == ["P1"]


def test_desactivable(monkeypatch):
    monkeypatch.setattr(st, "ECART_MODELE_MARCHE_MAX", 0.0)
    assert list(st.construire_catalogue(_pool(98.8, 73.2))[0]) == ["P1"]
