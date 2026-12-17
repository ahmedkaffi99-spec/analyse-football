"""15/12/2026 : retour au code du 14/11 + marchés 1xBet ajoutés (sans « Cards ») : pair/impair (match, par équipe, corners), handicap de corners, corners 1X2 et double chance."""
from datetime import datetime, timezone

import adaptateur_api_football as a
import analyser_et_envoyer as ae
import formatage_tickets as ft
import verifier_resultats as vr


def _bet(nom, valeurs):
    return {"id": 1, "name": nom, "values": [{"value": v, "odd": str(o)} for v, o in valeurs]}


BETS = [_bet("Home Odd/Even", [("Odd", 1.89), ("Even", 1.81)]), _bet("Away Odd/Even", [("Odd", 1.94), ("Even", 1.77)]),
        _bet("Corners. Odd/Even", [("Odd", 1.9), ("Even", 1.9)]), _bet("Corners 1x2", [("Home", 1.7), ("Draw", 8.4), ("Away", 2.55)]),
        _bet("Corners. Double Chance", [("Home/Draw", 1.48), ("Home/Away", 1.05), ("Draw/Away", 2.08)]),
        _bet("Corners Asian Handicap", [("Home -1.5", 2.0), ("Away -1.5", 1.75)]), _bet("Odd/Even", [("Odd", 1.9), ("Even", 1.85)]),
        _bet("Cards Over/Under", [("Over 4.5", 2.2), ("Under 4.5", 1.62)])]


def _candidats():
    data = {"response": [{"update": datetime.now(timezone.utc).isoformat(), "bookmakers": [{"id": 11, "bets": BETS}]}]}
    cot, _, err = a.extraire_cotations_brutes(data)
    assert err is None
    marches, _ = a.traduire_en_marches_oddspapi(cot)
    return ae._evaluer_marches_brut(marches, 1.6, 1.1, mu_corners=10.0, mu_corners_equipes=(5.5, 4.5))


def test_marches_ajoutes_modelises_et_cards_ignore():
    cands = _candidats()
    cats = {c["categorie"] for c in cands}
    assert {"Pair/Impair Équipe 1", "Pair/Impair Équipe 2", "Pair/Impair Corners", "Corners 1X2", "Corners Double Chance", "Handicap Corners", "Pair/Impair"} <= cats
    assert not any("Cartons" in c for c in cats)                    # « Cards » (tous les cartons) n'est pas branché
    assert all(c["proba_modele_pct"] is not None for c in cands)


def test_reglement_et_libelles_des_nouveaux_marches():
    assert vr.grader_pick_stat("Corners 1X2", None, "1", 7, 3) == "gagne"
    assert vr.grader_pick_stat("Corners Double Chance", None, "2X", 7, 3) == "perdu"
    assert vr.grader_pick_stat("Pair/Impair Corners", None, "Odd", 7, 4) == "gagne"          # 11 corners : impair
    assert vr.grader_pick({"categorie": "Pair/Impair Équipe 1", "selection": "Even", "handicap": None}, 2, 1) == "gagne"
    s = {"match": "Lens vs Bodo/Glimt", "pick": {"categorie": "Handicap Corners", "selection": "2", "handicap": -1.5, "marche": "Corners - Handicap (-1.5)", "cote": 1.3}}
    assert "Bodo/Glimt +1.5 (handicap de corners)" in ft._libelle_pari_court(s)


def test_matchs_commences_gardes_quand_le_filtre_est_desactive(monkeypatch):
    """12/12/2026 : GARDER_MATCHS_COMMENCES=1 (run urgent) garde aussi les matchs dont le coup d'envoi est passé, dans le second filtre du pipeline."""
    passe = "2020-01-01T10:00:00+00:00"
    m = {"oddspapi": {"start_time": passe}, "api_football": {}, "match_demande": {"home": "A", "away": "B"}}
    monkeypatch.delenv("GARDER_MATCHS_COMMENCES", raising=False)
    assert ae._filtrer_coup_envoi_local([m]) == []
    monkeypatch.setenv("GARDER_MATCHS_COMMENCES", "1")
    assert ae._filtrer_coup_envoi_local([m]) == [m]
    assert ae.verifier_fraicheur_matchs([m]) == [m]
