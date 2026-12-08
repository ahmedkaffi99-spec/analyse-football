"""14/12/2026 : le diagnostic bets-bruts-api-football montre que 1xBet sert « Cards Over/Under », « Odd/Even » et « Corners Asian Handicap » sur les matchs de Ligue des champions ;
ils étaient ignorés par le mapping (donc absents du catalogue). Tests locaux sur JSON synthétique, sans réseau."""
import adaptateur_api_football as a
import analyser_et_envoyer as ae

DATA = {"response": [{"update": "2026-12-08T10:00:00+00:00", "bookmakers": [{"id": 11, "bets": [
    {"id": 80, "name": "Cards Over/Under", "values": [{"value": "Over 3.5", "odd": "1.80"}, {"value": "Under 3.5", "odd": "1.95"}]},
    {"id": 21, "name": "Odd/Even", "values": [{"value": "Odd", "odd": "1.9"}, {"value": "Even", "odd": "1.85"}]},
    {"id": 50, "name": "Corners Asian Handicap", "values": [{"value": "Home -1.5", "odd": "2.0"}, {"value": "Away -1.5", "odd": "1.75"}]},
    {"id": 99, "name": "Odd/Even - First Half", "values": [{"value": "Odd", "odd": "1.9"}, {"value": "Even", "odd": "1.85"}]}]}]}]}


def test_cartons_pair_impair_et_handicap_corners_sont_mappes_et_modelises():
    cotations, _, erreur = a.extraire_cotations_brutes(DATA)
    assert erreur is None and {c["categorie"] for c in cotations} == {"CARTONS_TOTAL", "PAIR_IMPAIR", "CORNERS_HANDICAP"}   # la mi-temps reste ignorée
    marches, ambigus = a.traduire_en_marches_oddspapi(cotations)
    assert not ambigus
    candidats = ae._evaluer_marches_brut(marches, 1.6, 1.1, mu_corners=10.0, mu_cartons=4.0, mu_corners_equipes=(5.5, 4.5), mu_cartons_equipes=(2.2, 1.8))
    categories = {c["categorie"] for c in candidats}
    assert {"Total Cartons", "Pair/Impair", "Handicap Corners"} <= categories, categories
    assert all(c["proba_modele_pct"] is not None for c in candidats)
