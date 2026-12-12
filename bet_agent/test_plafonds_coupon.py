"""Étude du 13/11/2026 (12 coupons perdus) : plafond de paris « moins de buts d'une équipe » par coupon et plafond « un même pari dans un seul coupon par jour, tous runs
confondus ». Tests locaux, sans réseau ni clé ; ils ne prouvent aucune rentabilité."""
import agent_strategie as st
import plafonds_coupon as pc
from moteur import profils_risque as pr


def _sel(match, categorie, selection, cote, handicap=2.5):
    return {"match": match, "home_nom": match.split(" vs ")[0], "away_nom": match.split(" vs ")[1],
            "fixture_id_oddspapi": match,
            "pick": {"categorie": categorie, "marche": f"{categorie} ({handicap})", "handicap": handicap, "selection": selection,
                     "cote": cote, "proba_modele_pct": 75.0, "edge_pct": 6.0, "guide": "g", "onglet": "o",
                     "proba_poisson_pct": 64.0, "proba_marche_pct": 58.0},
            "contexte": {"contexte_web": [], "elo": {}, "buts_attendus": {"domicile": 1.5, "exterieur": 1.0}}}


def _pool_under(n=6):
    return {f"A{i} vs B{i}": [_sel(f"A{i} vs B{i}", "Total Équipe 1", "Under", 1.3)] for i in range(n)}


PROFIL = {"cle": "p1", "nom": "x", "nb_jambes_min": 1, "nb_jambes": 8, "match_repete_autorise": False}


def test_est_under_equipe():
    assert pr.est_under_equipe("Total Équipe 1", "Under")
    assert pr.est_under_equipe("Total Équipe 2", "moins de 2.5")
    assert not pr.est_under_equipe("Total Équipe 1", "Over")
    assert not pr.est_under_equipe("Total", "Under")                       # total du match, pas d'une équipe
    assert not pr.est_under_equipe("Total Corners Équipe 1", "Under")      # corners : hors plafond
    assert not pr.est_under_equipe("Handicap Asiatique", "1")


def test_regles_communes_refusent_cinq_under_equipe_et_acceptent_quatre():
    def leg(i, cat, sel):
        return {"match": f"M{i}", "competition": f"L{i}", "categorie": cat, "selection": sel, "p": 0.8, "cote": 1.3}
    cinq = [leg(i, "Total Équipe 1", "Under") for i in range(5)]
    assert any("moins de buts d'une équipe" in x for x in pr.regles_coupon(cinq))
    quatre_et_autres = [leg(i, "Total Équipe 1", "Under") for i in range(4)] + [leg(4, "Handicap Asiatique", "1"), leg(5, "Double Chance", "1X"),
                                                                                leg(6, "BTTS", "Yes"), leg(7, "Total", "Over")]
    assert not any("moins de buts d'une équipe" in x for x in pr.regles_coupon(quatre_et_autres))
    assert not any("moins de buts d'une équipe" in x for x in pr.regles_coupon(cinq, profil={"max_under_equipe": 5}))   # un profil peut fixer son plafond


def test_valider_agent_refuse_plus_de_quatre_under_equipe(monkeypatch):
    catalogue, _ = st.construire_catalogue(_pool_under())
    cinq = {"coupons": [{"profil": "p1", "strategie": "s", "jambes": [{"id": f"P{i}"} for i in range(1, 6)]}]}
    acceptes, problemes, _ = st.valider(cinq, catalogue, [PROFIL])
    assert "p1" not in acceptes and any("moins de buts d'une équipe" in p for p in problemes), problemes
    quatre = {"coupons": [{"profil": "p1", "strategie": "s", "jambes": [{"id": f"P{i}"} for i in range(1, 5)]}]}
    _, problemes, _ = st.valider(quatre, catalogue, [PROFIL])
    assert not any("moins de buts d'une équipe" in p for p in problemes), problemes


def test_plafond_desactivable_par_variable(monkeypatch):
    monkeypatch.setattr(pr, "MAX_JAMBES_UNDER_EQUIPE", 0)
    catalogue, _ = st.construire_catalogue(_pool_under())
    six = {"coupons": [{"profil": "p1", "strategie": "s", "jambes": [{"id": f"P{i}"} for i in range(1, 7)]}]}
    _, problemes, _ = st.valider(six, catalogue, [PROFIL])
    assert not any("moins de buts d'une équipe" in p for p in problemes), problemes


def test_cle_pari_jour_ignore_le_libelle_du_marche_la_casse_et_le_format_de_la_ligne():
    a = pc.cle_pari_jour("Mali vs Rwanda", "Total Équipe 1", "Under", 2.0)
    assert a == pc.cle_pari_jour("Mali vs Rwanda", "Total Équipe 1", "under", 2)
    assert a != pc.cle_pari_jour("Mali vs Rwanda", "Total Équipe 1", "Under", 2.5)   # une autre ligne est un autre pari
    assert a != pc.cle_pari_jour("Mali vs Rwanda", "Total Équipe 1", "Over", 2.0)
    assert pc.cle_pari_jour("A vs B", "Handicap Asiatique", "1", None)[3] is None


def test_catalogue_retire_les_paris_deja_pris_par_un_autre_run_et_garde_les_identifiants():
    pool = {"A vs B": [_sel("A vs B", "Total", "Over", 1.6), _sel("A vs B", "BTTS", "Yes", 1.8)],
            "C vs D": [_sel("C vs D", "Total", "Under", 1.5)]}
    exclus = {pc.cle_pari_jour("A vs B", "BTTS", "Yes", 2.5)}
    catalogue, texte = st.construire_catalogue(pool, paris_exclus=exclus)
    assert list(catalogue) == ["P1", "P3"]          # P2 retiré, P3 garde son numéro
    assert "P2 :" not in texte


def test_valider_refuse_un_pari_deja_pris_par_un_autre_run():
    pool = {f"A{i} vs B{i}": [_sel(f"A{i} vs B{i}", "Total", "Over", 1.5)] for i in range(3)}
    catalogue, _ = st.construire_catalogue(pool)
    profil = dict(PROFIL, nb_jambes=3)
    proposition = {"coupons": [{"profil": "p1", "strategie": "s", "jambes": [{"id": "P1"}, {"id": "P2"}]}]}
    exclus = {pc.cle_pari_jour("A0 vs B0", "Total", "Over", 2.5)}
    acceptes, problemes, _ = st.valider(proposition, catalogue, [profil], paris_exclus=exclus)
    assert "p1" not in acceptes and any("autre run" in p for p in problemes), problemes
    acceptes, problemes, _ = st.valider(proposition, catalogue, [profil])        # sans exclusion : accepté
    assert "p1" in acceptes, problemes


def test_plafond_actif_par_defaut_et_desactivable(monkeypatch):
    monkeypatch.delenv("PLAFOND_PARI_JOUR", raising=False)
    assert pc.plafond_actif()
    monkeypatch.setenv("PLAFOND_PARI_JOUR", "")        # variable de dépôt vide : actif
    assert pc.plafond_actif()
    monkeypatch.setenv("PLAFOND_PARI_JOUR", "0")
    assert not pc.plafond_actif()


def test_combo_admissible_pour_les_moteurs_respecte_le_plafond_under_equipe():
    def leg(i, cat, sel):
        return {"match": f"M{i}", "competition": f"L{i}", "categorie": cat, "selection": sel, "p": 0.8, "cote": 1.3}
    autres = [leg(10, "Handicap Asiatique", "1"), leg(11, "Double Chance", "1X"), leg(12, "BTTS", "Yes"), leg(13, "Total Corners", "Over")]
    quatre = [leg(i, "Total Équipe 1", "Under") for i in range(4)]
    assert pr.combo_admissible(quatre + autres)                                        # 4 Under d'équipe sur 8 : admis
    assert not pr.combo_admissible(quatre + [leg(5, "Total Équipe 2", "Under")] + autres)   # le 5e est refusé
    assert pr.plafond_under_equipe({"max_under_equipe": 6}) == 6 and pr.plafond_under_equipe() == pr.MAX_JAMBES_UNDER_EQUIPE   # un profil peut fixer son plafond


def test_plafond_par_famille_handicap_et_buts():
    """14/12/2026 : Handicap ≤ 1/3 des jambes et Total buts (match + équipe) ≤ 1/2, le reste doit venir d'autres familles."""
    def leg(i, cat, sel="1"):
        return {"match": f"M{i}", "competition": f"L{i}", "categorie": cat, "selection": sel, "p": 0.8, "cote": 1.3}
    autres = [leg(20, "Double Chance", "1X"), leg(21, "BTTS", "Yes"), leg(22, "Total Corners", "Over")]
    # 8 jambes : handicap max floor(0.34×8)=2, buts max 4
    ok = [leg(0, "Handicap"), leg(1, "Handicap Asiatique")] + [leg(i, "Total", "Over") for i in range(2, 5)] + autres
    assert pr.familles_en_exces(ok) == [] and pr.combo_admissible(ok)
    trop_handicap = [leg(0, "Handicap"), leg(1, "Handicap Asiatique"), leg(2, "Handicap")] + [leg(i, "Total", "Over") for i in range(3, 5)] + autres
    assert [f for f, _, _ in pr.familles_en_exces(trop_handicap)] == ["handicap"]
    assert not pr.combo_admissible(trop_handicap)
    assert any("famille « handicap »" in x for x in pr.regles_coupon(trop_handicap))
    trop_buts = [leg(0, "Handicap")] + [leg(i, c, "Over") for i, c in enumerate(["Total", "Total Équipe 1", "Total Équipe 2", "Total", "Total Équipe 1"], 1)] + autres[:2]
    assert [f for f, _, _ in pr.familles_en_exces(trop_buts)] == ["buts"]
    assert pr.familles_en_exces(trop_handicap, {"part_max_famille": {"handicap": 0.5}}) == []     # un profil peut fixer ses parts


def test_valider_agent_refuse_trop_de_handicaps():
    pool = {f"A{i} vs B{i}": [_sel(f"A{i} vs B{i}", "Handicap", "1", 1.3)] for i in range(6)}
    pool.update({f"C{i} vs D{i}": [_sel(f"C{i} vs D{i}", "Double Chance", "1X", 1.3)] for i in range(6)})   # des alternatives existent : la règle s'applique
    catalogue, _ = st.construire_catalogue(pool)
    six = {"coupons": [{"profil": "p1", "strategie": "s", "jambes": [{"id": f"P{i}"} for i in range(1, 7)]}]}
    _, problemes, _ = st.valider(six, catalogue, [PROFIL])
    assert any("famille « handicap »" in p for p in problemes), problemes


def test_plafond_par_match_du_catalogue_garde_toutes_les_familles(monkeypatch):
    """14/12/2026 : au-delà du plafond de paris par match, chaque famille garde ses meilleurs paris au lieu d'être évincée par les plus probables."""
    monkeypatch.setattr(st, "CATALOGUE_MAX_PAR_MATCH", 6)
    cands = [_sel("A vs B", "Handicap", "1", 1.3, handicap=-i - 0.5) for i in range(10)]
    for c in cands:
        c["pick"]["proba_modele_pct"] = 90.0
    autres = [_sel("A vs B", cat, sel, 1.5) for cat, sel in (("BTTS", "Yes"), ("Total Corners", "Over"), ("Total Cartons", "Over"), ("Double Chance", "1X"))]
    for c in autres:
        c["pick"]["proba_modele_pct"] = 55.0
    catalogue, _ = st.construire_catalogue({"A vs B": cands + autres}, seuil_proba=0)
    cats = {c["pick"]["categorie"] for c in catalogue.values()}
    assert len(catalogue) == 6 and {"BTTS", "Total Corners", "Total Cartons", "Double Chance"} <= cats, cats


def test_psg_est_apparie_a_paris_saint_germain():
    """14/12/2026 : « Aston Villa - PSG » (liste manuelle) n'était apparié qu'à 43 % avec « Paris Saint Germain » : le match était absent de tous les coupons."""
    import collecte_donnees as cd
    assert cd.score_paire_equipes("Aston Villa", "PSG", "Aston Villa", "Paris Saint Germain") >= 90
    assert cd.score_paire_equipes("Man City", "Barcelona", "Manchester City", "Barcelona") >= 90


def test_athletic_bilbao_est_apparie_a_athletic_club():
    """14/12/2026 : « Rayo Vallecano - Athletic Bilbao » (liste manuelle) n'était apparié qu'à 79 % avec « Athletic Club » : le match était absent de tous les coupons du run 376."""
    import collecte_donnees as cd
    assert cd.score_paire_equipes("Rayo Vallecano", "Athletic Bilbao", "Rayo Vallecano", "Athletic Club") >= 90


def _pick(cat, sel, edge, p=70, cote=1.4):
    return {"match": "M", "pick": {"categorie": cat, "selection": sel, "cote": cote, "proba_modele_pct": p, "edge_pct": edge, "marche": cat}}


def test_catalogue_exclut_les_paris_a_edge_negatif(monkeypatch):
    import agent_strategie as st
    pool = {"M": [_pick("Double Chance", "12", -8.4, cote=1.2), _pick("Total", "Under", 1.1), _pick("BTTS", "Yes", 0.0)]}
    monkeypatch.delenv("EDGE_MIN_JAMBE", raising=False)
    catalogue, _ = st.construire_catalogue(pool, seuil_proba=0)
    assert len(catalogue) == 3                                  # désactivé par défaut (15/12/2026)
    monkeypatch.setenv("EDGE_MIN_JAMBE", "0")
    catalogue, _ = st.construire_catalogue(pool, seuil_proba=0)
    assert {c["pick"]["categorie"] for c in catalogue.values()} == {"Total", "BTTS"}


def test_double_chance_plafonnee_a_un_tiers_du_coupon():
    from moteur import profils_risque as pr
    dc = lambda i: {"match": f"M{i}", "categorie": "Double Chance", "selection": "12"}
    autres = [{"match": f"A{i}", "categorie": c, "selection": s} for i, (c, s) in enumerate([("Corners", "Under"), ("BTTS", "Yes"), ("Handicap", "1"), ("Cartons", "Over")])]
    assert pr.familles_en_exces([dc(0), dc(1), dc(2), dc(3)] + autres)           # 4 sur 8 > plafond de 2
    assert not pr.familles_en_exces([dc(0), dc(1)] + autres)                     # 2 sur 6 : accepté


def test_plafond_de_coupons_par_match_sur_la_journee():
    import agent_strategie as st
    import plafonds_coupon as pc
    pool = {"Lens vs Bodo": [_pick("Double Chance", "2X", 2.0)], "PSV vs Atletico": [_pick("Total", "Under", 2.0)]}
    for liste in pool.values():
        for c in liste:
            c["match"] = "x"
    pool = {"Lens vs Bodo": [dict(_pick("Double Chance", "2X", 2.0), match="Lens vs Bodo")], "PSV vs Atletico": [dict(_pick("Total", "Under", 2.0), match="PSV vs Atletico")]}
    exclus = frozenset({pc.cle_match_sature("Lens vs Bodo")})
    catalogue, _ = st.construire_catalogue(pool, seuil_proba=0, paris_exclus=exclus)
    assert {c["match"] for c in catalogue.values()} == {"PSV vs Atletico"}
    assert pc.match_sature("Lens vs Bodo", exclus) and not pc.match_sature("PSV vs Atletico", exclus)


def test_edge_eleve_ecarte_du_catalogue_et_decote_des_familles_surestimees(monkeypatch):
    import agent_strategie as st
    import analyser_et_envoyer as ae
    monkeypatch.delenv("EDGE_MAX_JAMBE", raising=False)
    pool = {"M": [dict(_pick("Total", "Under", 12.0), match="M"), dict(_pick("BTTS", "Yes", 3.0), match="M")]}
    catalogue, _ = st.construire_catalogue(pool, seuil_proba=0)
    assert {c["pick"]["categorie"] for c in catalogue.values()} == {"BTTS"}            # edge 12 % > 8 % : écarté
    assert ae.POIDS_MARCHE == 0.80
    assert ae.DECOTE_PAR_CATEGORIE["Total Tirs"] < 1 and ae.DECOTE_PAR_CATEGORIE["Total Cartons (tous)"] < 1


def test_profils_prudent_equilibre_limites_en_jambes_et_en_cotes_hautes():
    import profils_smart
    from moteur import profils_risque as pr
    prudent, equilibre, gainer = profils_smart.profils()
    assert (prudent["nb_jambes"], equilibre["nb_jambes"], gainer["nb_jambes"]) == (8, 8, 10)
    assert prudent["max_jambes_cote_haute"] == equilibre["max_jambes_cote_haute"] == 1 and "max_jambes_cote_haute" not in gainer
    deux_hautes = [{"match": "A", "cote": 1.7}, {"match": "B", "cote": 1.65}, {"match": "C", "cote": 1.3}]
    assert pr.cote_haute_en_exces(deux_hautes, prudent) and not pr.cote_haute_en_exces(deux_hautes, gainer)


def test_plafond_du_jour_compte_les_coupons_deja_pris_par_les_autres_runs():
    """Audit du 10/12/2026 : Benfica–OFI figurait dans 3 coupons (1 du run 400 + 2 du run 401) malgré un plafond de 2 par jour."""
    import plafonds_coupon as pc
    exclus = frozenset({pc.cle_usage_match("Benfica vs OFI", 1)})
    assert pc.usage_match("Benfica vs OFI", exclus) == 1 and pc.usage_match("Autre", exclus) == 0
    assert not pc.match_au_plafond_du_jour("Benfica vs OFI", exclus, 0)      # 1 + 0 < 2 : encore un coupon possible
    assert pc.match_au_plafond_du_jour("Benfica vs OFI", exclus, 1)          # 1 + 1 = 2 : plafond atteint (le run n'en ajoute pas un deuxième)
    assert not pc.match_au_plafond_du_jour("Benfica vs OFI", frozenset(), 1)
