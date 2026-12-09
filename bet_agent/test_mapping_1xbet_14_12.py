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
    assert erreur is None and {c["categorie"] for c in cotations} == {"CARDS_TOTAL", "PAIR_IMPAIR", "CORNERS_HANDICAP"}   # la mi-temps reste ignorée
    marches, ambigus = a.traduire_en_marches_oddspapi(cotations)
    assert not ambigus
    candidats = ae._evaluer_marches_brut(marches, 1.6, 1.1, mu_corners=10.0, mu_cartons=4.0, mu_corners_equipes=(5.5, 4.5), mu_cartons_equipes=(2.2, 1.8))
    categories = {c["categorie"] for c in candidats}
    assert {"Total Cartons (tous)", "Pair/Impair", "Handicap Corners"} <= categories, categories
    assert all(c["proba_modele_pct"] is not None for c in candidats)


def test_cards_et_yellow_cards_sont_deux_marches_separes():
    """09/12/2026 (capture 1xBet) : « Yellow Cards » (jaunes) et « Cards » (tous les cartons) sont deux onglets distincts : deux catégories, deux règlements."""
    import formatage_tickets as ft
    import verifier_resultats as vr
    import collecte_donnees as cd
    data = {"response": [{"update": "2026-12-08T10:00:00+00:00", "bookmakers": [{"id": 11, "bets": [
        {"id": 80, "name": "Cards Over/Under", "values": [{"value": "Over 4.5", "odd": "2.2"}, {"value": "Under 4.5", "odd": "1.62"}]},
        {"id": 7, "name": "Yellow Over/Under", "values": [{"value": "Over 3.5", "odd": "1.9"}, {"value": "Under 3.5", "odd": "1.9"}]}]}]}]}
    cotations, _, _ = a.extraire_cotations_brutes(data)
    assert {c["categorie"] for c in cotations} == {"CARDS_TOTAL", "CARTONS_TOTAL"}
    marches, _ = a.traduire_en_marches_oddspapi(cotations)
    candidats = ae._evaluer_marches_brut(marches, 1.6, 1.1, mu_cartons=4.0, mu_cartons_equipes=(2.2, 1.8))
    assert {c["categorie"] for c in candidats} == {"Total Cartons", "Total Cartons (tous)"}
    p_jaunes = next(c["proba_modele_pct"] for c in candidats if c["categorie"] == "Total Cartons" and c["selection"] == "Over")
    p_tous = next(c["proba_modele_pct"] for c in candidats if c["categorie"] == "Total Cartons (tous)" and c["selection"] == "Over")
    assert p_tous > 0 and p_jaunes > 0
    # étiquette du ticket : onglet Cards pour « tous », Yellow Cards pour les jaunes
    guide_tous, onglet_tous = ft.expliquer_marche("Total Cartons (tous)", "over", 4.5)
    guide_jaunes, onglet_jaunes = ft.expliquer_marche("Total Cartons", "over", 3.5)
    assert "jaunes + rouges" in guide_tous and "Cards" in onglet_tous and "Yellow Cards" not in onglet_tous.replace("PAS l'onglet Yellow Cards", "")
    assert "JAUNES" in guide_jaunes and "Yellow Cards" in onglet_jaunes
    # règlement : jaunes + rouges pour « tous », jaunes seuls pour « Total Cartons »
    dom = [{"type": "Yellow Cards", "value": 2}, {"type": "Red Cards", "value": 1}]
    ext = [{"type": "Yellow Cards", "value": 2}, {"type": "Red Cards", "value": None}]
    assert vr.STAT_API_FOOTBALL_PAR_CATEGORIE["Total Cartons (tous)"] == "Cards" and vr.STAT_API_FOOTBALL_PAR_CATEGORIE["Total Cartons"] == "Yellow Cards"
    assert (cd._valeur_stat(dom, "Cards"), cd._valeur_stat(ext, "Cards")) == (3.0, 2.0)          # un rouge « None » compte 0
    assert cd._valeur_stat([{"type": "Red Cards", "value": 1}], "Cards") is None                  # jaunes inconnus : pas de verdict inventé
    assert vr.grader_pick_stat("Total Cartons (tous)", 4.5, "Over", 3.0, 2.0) == "gagne"          # 5 cartons > 4.5
    assert vr.grader_pick_stat("Total Cartons", 4.5, "Over", 2.0, 2.0) == "perdu"                 # 4 jaunes < 4.5


def test_ticket_handicap_corners_nomme_l_unite():
    from bet_agent.formatage_tickets import _libelle_pari_court
    s = {"match": "Barcelona vs Manchester City", "pick": {
        "categorie": "Handicap Corners", "selection": "2", "handicap": -3.5,
        "marche": "Corners - Handicap (-3.5)", "cote": 1.23}}
    txt = _libelle_pari_court(s)
    assert "corners" in txt and "+3.5" in txt


def test_lignes_extremes_hors_fenetre_site_ecartees():
    from bet_agent.adaptateur_api_football import traduire_en_marches_oddspapi
    brut = [
        {"categorie": "CORNERS_EQUIPE_EXT", "selection": "Over", "ligne": 7.5, "cote": 3.9, "marche_id": "1"},
        {"categorie": "CORNERS_EQUIPE_EXT", "selection": "Under", "ligne": 7.5, "cote": 1.24, "marche_id": "1"},
        {"categorie": "CORNERS_EQUIPE_EXT", "selection": "Over", "ligne": 4.5, "cote": 1.85, "marche_id": "1"},
        {"categorie": "CORNERS_EQUIPE_EXT", "selection": "Under", "ligne": 4.5, "cote": 1.9, "marche_id": "1"},
        {"categorie": "BUTS_TOTAL", "selection": "Over", "ligne": 0.5, "cote": 1.05, "marche_id": "2"},
        {"categorie": "BUTS_TOTAL", "selection": "Under", "ligne": 0.5, "cote": 9.0, "marche_id": "2"},
    ]
    marches, _ = traduire_en_marches_oddspapi(brut)
    lignes = {(m["marche"], m["handicap"]) for m in marches}
    assert not any(h == 7.5 for _, h in lignes)
    assert any(h == 4.5 for _, h in lignes)
    assert any(h == 0.5 for _, h in lignes)  # les buts ne sont pas touchés
