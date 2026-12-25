"""17/12/2026 : calibration par catégorie — la probabilité est baissée du biais mesuré de sa catégorie, jamais relevée. Tests locaux."""
import analyser_et_envoyer as ae


def test_baisse_du_biais_de_la_categorie(monkeypatch):
    monkeypatch.setenv("CALIBRATION_CATEGORIES", "1")
    assert round(ae.calibrer_proba_categorie(0.80, "Handicap"), 3) == 0.72        # -8 points
    assert round(ae.calibrer_proba_categorie(0.80, "Total Tirs"), 3) == 0.65      # -15 points


def test_categorie_sans_biais_ou_sous_estimee_inchangee(monkeypatch):
    monkeypatch.setenv("CALIBRATION_CATEGORIES", "1")
    assert ae.calibrer_proba_categorie(0.80, "Total Corners") == 0.80             # sous-estimée par le modèle : jamais relevée
    assert ae.calibrer_proba_categorie(0.80, "Total") == 0.80


def test_desactivable(monkeypatch):
    monkeypatch.setenv("CALIBRATION_CATEGORIES", "0")
    assert ae.calibrer_proba_categorie(0.80, "Handicap") == 0.80


def test_jamais_negative(monkeypatch):
    monkeypatch.setenv("CALIBRATION_CATEGORIES", "1")
    assert ae.calibrer_proba_categorie(0.05, "Total Tirs") == 0.0


def test_desactivee_par_defaut(monkeypatch):
    """25/12/2026 : biais mesurés sur les seules jambes choisies, démentis par la mesure sur tous les candidats."""
    monkeypatch.delenv("CALIBRATION_CATEGORIES", raising=False)
    assert ae.calibrer_proba_categorie(0.80, "Handicap") == 0.80
    assert ae.calibrer_proba_categorie(0.80, "Total Équipe 1") == ae.calibrer_proba_categorie(0.80, "Total Équipe 2")


def test_le_prompt_ne_favorise_aucune_famille():
    import agent_pilote
    source = open(agent_pilote.__file__, encoding="utf-8").read()
    assert "aucune famille de marchés n'est favorisée ni pénalisée d'avance" in source
    assert "les plus fiables sont les totaux de buts" not in source
