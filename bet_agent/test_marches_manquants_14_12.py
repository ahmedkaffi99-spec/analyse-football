"""14/12/2026 : audit des 40 types servis par 1xBet -> marchés du match entier branchés (pair/impair par équipe et des corners, corners 1X2 et double chance) ; complément BET365 pour les tirs,
tirs cadrés, hors-jeux et fautes que le flux de 1xBet ne transmet plus. Tests locaux sur JSON synthétique, sans réseau."""
from datetime import datetime, timezone

import pytest

import adaptateur_api_football as a
import analyser_et_envoyer as ae
import collecte_donnees as cd
import verifier_resultats as vr


def _data(bookmaker_id, bets):
    return {"response": [{"update": datetime.now(timezone.utc).isoformat(), "bookmakers": [{"id": bookmaker_id, "bets": bets}]}]}


def _bet(nom, valeurs):
    return {"id": 1, "name": nom, "values": [{"value": v, "odd": str(o)} for v, o in valeurs]}


BETS_1XBET_NOUVEAUX = [
    _bet("Home Odd/Even", [("Odd", 1.89), ("Even", 1.81)]), _bet("Away Odd/Even", [("Odd", 1.94), ("Even", 1.77)]),
    _bet("Corners. Odd/Even", [("Odd", 1.9), ("Even", 1.9)]), _bet("Corners 1x2", [("Home", 1.7), ("Draw", 8.4), ("Away", 2.55)]),
    _bet("Corners. Double Chance", [("Home/Draw", 1.48), ("Home/Away", 1.05), ("Draw/Away", 2.08)])]


def _candidats(bets, **mu):
    cotations, _, erreur = a.extraire_cotations_brutes(_data(11, bets))
    assert erreur is None
    marches, _ = a.traduire_en_marches_oddspapi(cotations)
    return ae._evaluer_marches_brut(marches, 1.6, 1.1, **mu)


def test_marches_du_match_entier_branches_et_modelises():
    cands = _candidats(BETS_1XBET_NOUVEAUX, mu_corners=10.0, mu_corners_equipes=(5.5, 4.5))
    categories = {c["categorie"] for c in cands}
    assert categories == {"Pair/Impair Équipe 1", "Pair/Impair Équipe 2", "Pair/Impair Corners", "Corners 1X2", "Corners Double Chance"}, categories
    assert all(c["proba_modele_pct"] is not None for c in cands)
    p = {(c["categorie"], c["selection"]): c["proba_modele_pct"] for c in cands}
    assert abs(p[("Corners 1X2", "1")] + p[("Corners 1X2", "X")] + p[("Corners 1X2", "2")] - 100) < 1.0     # les 3 issues somment à 100 %
    assert abs(p[("Pair/Impair Corners", "Odd")] + p[("Pair/Impair Corners", "Even")] - 100) < 0.2
    assert p[("Corners Double Chance", "12")] == pytest.approx(p[("Corners 1X2", "1")] + p[("Corners 1X2", "2")], abs=0.3)
    # sans moyenne de corners par équipe : aucun pari de corners inventé
    assert not [c for c in _candidats(BETS_1XBET_NOUVEAUX) if "Corners" in c["categorie"]]


def test_familles_des_nouvelles_categories_ne_creent_pas_de_famille_derivee():
    import agents_familles as af
    for cat, fam in (("Pair/Impair Équipe 1", "buts_equipe"), ("Pair/Impair Équipe 2", "buts_equipe"), ("Corners 1X2", "corners"),
                     ("Corners Double Chance", "corners"), ("Pair/Impair Corners", "corners")):
        assert af.famille_de(cat)[0] == fam, cat


def test_reglement_des_nouveaux_marches():
    assert vr.grader_pick_stat("Corners 1X2", None, "1", 7.0, 4.0) == "gagne" and vr.grader_pick_stat("Corners 1X2", None, "X", 5.0, 5.0) == "gagne"
    assert vr.grader_pick_stat("Corners 1X2", None, "2", 7.0, 4.0) == "perdu"
    assert vr.grader_pick_stat("Corners Double Chance", None, "1X", 4.0, 4.0) == "gagne" and vr.grader_pick_stat("Corners Double Chance", None, "12", 4.0, 4.0) == "perdu"
    assert vr.grader_pick_stat("Pair/Impair Corners", None, "Odd", 7.0, 4.0) == "gagne" and vr.grader_pick_stat("Pair/Impair Corners", None, "Even", 7.0, 4.0) == "perdu"
    assert vr.grader_pick_stat("Corners 1X2", None, "1", None, 4.0) is None                                  # statistique absente : pas de verdict inventé
    pick = lambda cat, sel: {"categorie": cat, "selection": sel, "handicap": None}
    assert vr.grader_pick(pick("Pair/Impair Équipe 1", "Odd"), 3, 0) == "gagne" and vr.grader_pick(pick("Pair/Impair Équipe 2", "Even"), 3, 0) == "gagne"
    assert vr.grader_pick(pick("Pair/Impair Équipe 1", "Even"), 3, 0) == "perdu"
    assert all(vr.STAT_API_FOOTBALL_PAR_CATEGORIE[c] == "Corner Kicks" for c in ("Corners 1X2", "Corners Double Chance", "Pair/Impair Corners"))


def _faux_adaptateur(monkeypatch, par_bookmaker):
    appels = []

    def faux(fixture_id, ttl_secondes=90, bookmaker_id=11):
        appels.append(bookmaker_id)
        return a.construire_resultat(_data(bookmaker_id, par_bookmaker[bookmaker_id]), fixture_id, 200, None, datetime.now(timezone.utc), ttl_secondes=10 ** 9, bookmaker_id=bookmaker_id)
    monkeypatch.setattr(a, "capturer_api_football_adapte", faux)
    monkeypatch.setattr(cd, "_respecter_rate_limit_api_football", lambda: None)
    return appels


BETS_BET365 = [_bet("Total Shots", [("Over 27.5", 1.8), ("Under 27.5", 1.91)]), _bet("Total ShotOnGoal", [("Over 9.5", 1.73), ("Under 9.5", 2.0)]),
               _bet("Offsides Total", [("Over 2.5", 1.57), ("Under 2.5", 2.25)]), _bet("Offsides Home Total", [("Over 1.5", 1.73), ("Under 1.5", 2.0)]),
               _bet("Goals Over/Under", [("Over 2.5", 9.99), ("Under 2.5", 9.99)])]       # déjà servi par 1xBet : jamais repris chez Bet365


def test_complement_bet365_pour_les_categories_absentes_chez_1xbet(monkeypatch):
    monkeypatch.setattr(cd, "SUPPLEMENT_BET365_ACTIF", True)
    appels = _faux_adaptateur(monkeypatch, {11: [_bet("Goals Over/Under", [("Over 2.5", 1.57), ("Under 2.5", 2.39)])], 8: BETS_BET365})
    marches = cd.recuperer_marches_pour_fixture_api_football(1635610)
    assert appels == [11, 8]                                               # 1xBet d'abord, puis Bet365 (1 appel de plus)
    noms = sorted(m["marche"] for m in marches)
    assert noms == ["Offsides - Over Under Full Time [Bet365]", "Offsides - Over Under Team 1 [Bet365]", "Over Under Full Time",
                    "Shots - Over Under Full Time [Bet365]", "Shots On Target - Over Under Full Time [Bet365]"], noms
    assert all(m["marche_id"].startswith("b3:") and len(m["marche_id"]) <= 32 for m in marches if "[Bet365]" in m["marche"])
    buts = next(m for m in marches if m["marche"] == "Over Under Full Time")
    assert {s["cote"] for s in buts["selections"]} == {1.57, 2.39}         # la cote 1xBet des buts n'est pas écrasée par Bet365


def test_complement_bet365_candidats_etiquetes_et_desactivable(monkeypatch):
    monkeypatch.setattr(cd, "SUPPLEMENT_BET365_ACTIF", True)
    _faux_adaptateur(monkeypatch, {11: [_bet("Goals Over/Under", [("Over 2.5", 1.57), ("Under 2.5", 2.39)])], 8: BETS_BET365})
    marches = cd.recuperer_marches_pour_fixture_api_football(1635610)
    cands = ae._evaluer_marches_brut(marches, 1.6, 1.1, mu_tirs_equipes=(13.0, 12.0), mu_tirs_cadres_equipes=(5.0, 4.5), mu_hors_jeux_equipes=(2.0, 1.8))
    cats = {c["categorie"] for c in cands}
    assert {"Total Tirs", "Total Tirs Cadrés", "Total Hors-jeux", "Total Hors-jeux Équipe 1"} <= cats, cats
    tirs = next(c for c in cands if c["categorie"] == "Total Tirs Cadrés")
    assert "[Bet365]" in tirs["marche"] and "[Bet365]" in tirs["marche_affichage"]          # le ticket dit clairement que la cote est celle de Bet365
    monkeypatch.setattr(cd, "SUPPLEMENT_BET365_ACTIF", False)
    appels = _faux_adaptateur(monkeypatch, {11: [_bet("Goals Over/Under", [("Over 2.5", 1.57), ("Under 2.5", 2.39)])], 8: BETS_BET365})
    assert [m["marche"] for m in cd.recuperer_marches_pour_fixture_api_football(1)] == ["Over Under Full Time"] and appels == [11]


def test_seules_les_cotes_1xbet_sont_utilisees_par_defaut(monkeypatch):
    """14/12/2026 (« exclus tout ce qui n'est pas cote 1xBet ») : complément Bet365 désactivé par défaut ; le seul bookmaker lu par la collecte des marchés est 1xBet (id 11)."""
    import importlib
    monkeypatch.delenv("SUPPLEMENT_BET365", raising=False)
    importlib.reload(cd)
    try:
        assert cd.SUPPLEMENT_BET365_ACTIF is False
        appels = _faux_adaptateur(monkeypatch, {11: [_bet("Goals Over/Under", [("Over 2.5", 1.57), ("Under 2.5", 2.39)])], 8: BETS_BET365})
        monkeypatch.setattr(cd, "_respecter_rate_limit_api_football", lambda: None)
        marches = cd.recuperer_marches_pour_fixture_api_football(1)
        assert appels == [11] and [m["marche"] for m in marches] == ["Over Under Full Time"]       # aucun appel Bet365, aucun marché Bet365
        assert cd.COLLECTER_AUTRES_BOOKMAKERS is False and cd.FOURNISSEUR_COTES == "api_football"
        # une réponse qui ne contient QUE d'autres bookmakers ne produit aucune cote
        autre = _data(8, BETS_BET365)
        cotations, _, _ = a.extraire_cotations_brutes(autre)
        assert cotations == []
    finally:
        monkeypatch.undo()
        importlib.reload(cd)
