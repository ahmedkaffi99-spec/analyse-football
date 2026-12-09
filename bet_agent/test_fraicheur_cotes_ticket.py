"""14/12/2026 : le ticket Telegram affiche l'heure de MISE À JOUR des cotes par le fournisseur (API-Football : toutes les ~4 h), pas seulement l'heure de notre relevé. Tests locaux."""
from datetime import datetime, timezone

import matchs_a_venir as mav


def _donnees(maj_a, maj_b=None):
    return {"date_collecte": "2026-12-08T23:47:00+00:00",
            "matchs": [{"oddspapi": {"start_time": "2026-12-09T17:45:00+00:00", "cotes_maj_fournisseur": maj_a}},
                       {"oddspapi": {"start_time": "2026-12-09T20:00:00+00:00", "cotes_maj_fournisseur": maj_b}}]}


def test_ligne_fraicheur_affiche_la_mise_a_jour_du_fournisseur_et_avertit_au_dela_de_2_h():
    maintenant = datetime(2026, 12, 8, 23, 52, tzinfo=timezone.utc)
    texte = mav.ligne_fraicheur(_donnees("2026-12-08T20:11:18+00:00", "2026-12-09T00:10:17+00:00"), maintenant)
    assert "Cotes relevées à 23:47 UTC" in texte and "mises à jour par le fournisseur à 20:11 UTC, il y a 3 h 40" in texte      # la plus ancienne des mises à jour
    assert "⚠️ Ces cotes ont pu bouger depuis." in texte and "prochain match à 17:45 UTC" in texte


def test_ligne_fraicheur_sans_avertissement_si_les_cotes_sont_recentes_et_ancien_format_sans_maj():
    maintenant = datetime(2026, 12, 9, 1, 0, tzinfo=timezone.utc)
    texte = mav.ligne_fraicheur(_donnees("2026-12-09T00:10:17+00:00", "2026-12-09T00:14:20+00:00"), maintenant)
    assert "il y a 0 h 49" in texte and "⚠️" not in texte
    ancien = mav.ligne_fraicheur({"date_collecte": "2026-12-08T23:47:00+00:00", "matchs": [{"oddspapi": {"start_time": "2026-12-09T17:45:00+00:00"}}]}, maintenant)
    assert "fournisseur" not in ancien and ancien.startswith("🕒 Cotes relevées à 23:47 UTC")
