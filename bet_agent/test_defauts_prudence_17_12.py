"""Demande du 17/12/2026 : cotes totales plus basses et coupons plus courts pour améliorer la chance de gagner. Tests locaux ; aucune preuve de rentabilité."""
import profils_smart


def test_nouveaux_defauts_bandes_et_jambes():
    p = profils_smart.profils()
    assert [(x["nb_jambes_min"], x["nb_jambes"]) for x in p] == [(2, 6), (3, 6), (4, 6)]
    bandes = [(x["cote_totale_min"], x["cote_totale_max"]) for x in p]
    assert bandes == [(2.0, 4.0), (4.5, 7.0), (7.5, 12.0)]
    assert all(bandes[i][1] < bandes[i + 1][0] for i in range(2))   # bandes espacées
    assert min(b[0] for b in bandes) >= 1.6                        # au-dessus du plancher de rémunération


def test_les_bandes_restent_modifiables_par_variable(monkeypatch):
    monkeypatch.setenv("BANDE_COTE_RISQUE", "10-20")
    assert profils_smart.bande_cote("risque") == (10.0, 20.0)
