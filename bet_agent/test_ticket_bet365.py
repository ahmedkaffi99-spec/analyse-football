"""14/12/2026 : le ticket Telegram court signale les cotes complétées par Bet365 (elles diffèrent de celles de 1xBet). Tests locaux."""
import formatage_tickets as ft


def _sel(marche, categorie="Total Hors-jeux", cote=1.57):
    return {"match": "Arsenal vs Real Madrid", "pick": {"categorie": categorie, "marche": marche, "marche_affichage": marche, "selection": "Over", "handicap": 2.5, "cote": cote}}


def test_ticket_court_signale_la_cote_bet365():
    texte = ft.rediger_ticket_court([_sel("Offsides - Over Under Full Time [Bet365] (2.5)"), _sel("Over Under Full Time (2.5)", "Total", 1.57)])
    lignes = texte.splitlines()
    assert "hors-jeux : plus de 2.5 @1.57 ⚠️ cote Bet365, pas 1xBet : à vérifier" in lignes[1]
    assert "Bet365" not in lignes[3] and lignes[3].strip().endswith("@1.57")           # une cote 1xBet n'est jamais marquée
