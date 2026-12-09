"""Tests de bet_agent/adaptateur_api_football.py — 100% synthétique, AUCUN appel réseau
(capturer_api_football_adapte n'est jamais appelée ici)."""

from datetime import datetime, timedelta, timezone

from adaptateur_api_football import (CATEGORIES_ODDSPAPI,
                                     MAPPING_API_FOOTBALL, _normaliser_selection_api_football,
                                     calculer_age_secondes, categories_indisponibles,
                                     construire_resultat, extraire_cotations_brutes,
                                     traduire_en_marches_oddspapi)

T0 = datetime(2026, 10, 10, 18, 0, 0, tzinfo=timezone.utc)


def _reponse_api_football(bets, update_iso="2026-10-10T17:59:00+00:00", bookmaker_id=11):
    return {"response": [{"update": update_iso, "bookmakers": [{"id": bookmaker_id, "bets": bets}]}]}


BETS_COMPLETS = [
    {"id": 1, "name": "Match Winner", "values": [{"value": "Home", "odd": "2.10"},
                                                  {"value": "Draw", "odd": "3.40"},
                                                  {"value": "Away", "odd": "3.20"}]},
    {"id": 2, "name": "Double Chance", "values": [{"value": "Home/Draw", "odd": "1.30"},
                                                   {"value": "Home/Away", "odd": "1.20"},
                                                   {"value": "Draw/Away", "odd": "1.60"}]},
    {"id": 3, "name": "Both Teams Score", "values": [{"value": "Yes", "odd": "1.80"},
                                                      {"value": "No", "odd": "1.95"}]},
    {"id": 4, "name": "Asian Handicap", "values": [{"value": "Home -1.25", "odd": "1.90"},
                                                    {"value": "Away -1.25", "odd": "1.95"}]},
    {"id": 5, "name": "Goals Over/Under", "values": [{"value": "Over 2.5", "odd": "1.85"},
                                                      {"value": "Under 2.5", "odd": "1.95"}]},
    {"id": 6, "name": "Corners Over Under", "values": [{"value": "Over 9.5", "odd": "1.90"},
                                                        {"value": "Under 9.5", "odd": "1.90"}]},
    {"id": 7, "name": "Yellow Over/Under", "values": [{"value": "Over 3.5", "odd": "1.88"},
                                                       {"value": "Under 3.5", "odd": "1.92"}]},
    {"id": 8, "name": "Total Shots", "values": [{"value": "Over 23.5", "odd": "1.90"},
                                                 {"value": "Under 23.5", "odd": "1.90"}]},
    {"id": 9, "name": "Total - Home", "values": [{"value": "Over 1.5", "odd": "1.85"},
                                                  {"value": "Under 1.5", "odd": "1.95"}]},
    {"id": 10, "name": "Total - Away", "values": [{"value": "Over 1.5", "odd": "1.85"},
                                                   {"value": "Under 1.5", "odd": "1.95"}]},
    # Marchés ajoutés le 22/10/2026 — libellés et valeurs RÉELS vus sur 1xBet (diagnostic du 22/10)
    {"id": 173, "name": "Fouls. Total", "values": [{"value": "Over 23.5", "odd": "1.72"},
                                                    {"value": "Under 23.5", "odd": "2.00"}]},
    {"id": 171, "name": "Fouls. Home Total", "values": [{"value": "Over 10.5", "odd": "1.59"},
                                                         {"value": "Under 10.5", "odd": "2.16"}]},
    {"id": 170, "name": "Fouls. Away Total", "values": [{"value": "Over 11.5", "odd": "1.54"},
                                                         {"value": "Under 11.5", "odd": "2.26"}]},
    {"id": 174, "name": "Fouls. Handicap", "values": [{"value": "Home -1.5", "odd": "2.55"},
                                                       {"value": "Away -1.5", "odd": "1.90"}]},
    {"id": 164, "name": "Offsides Total", "values": [{"value": "Over 3.5", "odd": "1.59"},
                                                     {"value": "Under 3.5", "odd": "2.15"}]},
    {"id": 167, "name": "Offsides Home Total", "values": [{"value": "Over 1.5", "odd": "1.61"},
                                                          {"value": "Under 1.5", "odd": "2.10"}]},
    {"id": 168, "name": "Offsides Away Total", "values": [{"value": "Over 2.5", "odd": "2.30"},
                                                          {"value": "Under 2.5", "odd": "1.51"}]},
    {"id": 166, "name": "Offsides Handicap", "values": [{"value": "Home +0", "odd": "2.10"},
                                                         {"value": "Away +0", "odd": "1.65"}]},
    {"id": 11, "name": "Home Corners Over/Under", "values": [{"value": "Over 4.5", "odd": "1.80"},
                                                              {"value": "Under 4.5", "odd": "1.95"}]},
    {"id": 12, "name": "Away Corners Over/Under", "values": [{"value": "Over 3.5", "odd": "1.80"},
                                                              {"value": "Under 3.5", "odd": "1.95"}]},
    {"id": 13, "name": "Total ShotOnGoal", "values": [{"value": "Over 8.5", "odd": "1.85"},
                                                       {"value": "Under 8.5", "odd": "1.90"}]},
    # Marchés ajoutés le 14/12/2026 (libellés vus sur 1xBet en Ligue des champions) : pair/impair, handicap de corners. « Cards Over/Under » aboutit à CARTONS_TOTAL, déjà couvert par « Yellow Over/Under ».
    {"id": 21, "name": "Odd/Even", "values": [{"value": "Odd", "odd": "1.90"}, {"value": "Even", "odd": "1.85"}]},
    {"id": 50, "name": "Corners Asian Handicap", "values": [{"value": "Home -1.5", "odd": "2.00"}, {"value": "Away -1.5", "odd": "1.75"}]},
    # « Cards » = TOUS les cartons, onglet distinct de « Yellow Cards » sur 1xBet (capture du 09/12/2026)
    {"id": 80, "name": "Cards Over/Under", "values": [{"value": "Over 4.5", "odd": "2.20"}, {"value": "Under 4.5", "odd": "1.62"}]},
    # Audit du 14/12/2026 : marchés du match entier servis par 1xBet, désormais branchés
    {"id": 23, "name": "Home Odd/Even", "values": [{"value": "Odd", "odd": "1.89"}, {"value": "Even", "odd": "1.81"}]},
    {"id": 60, "name": "Away Odd/Even", "values": [{"value": "Odd", "odd": "1.94"}, {"value": "Even", "odd": "1.77"}]},
    {"id": 338, "name": "Corners. Odd/Even", "values": [{"value": "Odd", "odd": "1.90"}, {"value": "Even", "odd": "1.90"}]},
    {"id": 55, "name": "Corners 1x2", "values": [{"value": "Home", "odd": "1.70"}, {"value": "Draw", "odd": "8.40"}, {"value": "Away", "odd": "2.55"}]},
    {"id": 339, "name": "Corners. Double Chance", "values": [{"value": "Home/Draw", "odd": "1.48"}, {"value": "Home/Away", "odd": "1.05"}, {"value": "Draw/Away", "odd": "2.08"}]},
]
# NB (corrigé le 22/10/2026) : API-Football étiquette les DEUX côtés d'une ligne avec la MÊME valeur,
# référencée au domicile ("Home -1.25" / "Away -1.25" = issues complémentaires du handicap -1.25).
# L'ancienne hypothèse « ligne miroitée » ("Away +1.25") rangeait le côté extérieur sur la mauvaise ligne.
N_MARCHES_ATTENDUS = 29  # 29 catégories (10 d'origine + 11 ajoutées le 22/10 + 8 le 14/12), handicaps fusionnés (1 marché, 2 sélections)


class TestExtractionEtTraduction:
    def test_tous_les_marches_connus_sont_traduits(self):
        cotations, maj, erreur = extraire_cotations_brutes(_reponse_api_football(BETS_COMPLETS))
        assert erreur is None
        assert maj == "2026-10-10T17:59:00+00:00"
        marches, ambigus = traduire_en_marches_oddspapi(cotations)
        assert ambigus == []
        assert len(marches) == N_MARCHES_ATTENDUS
        noms = {m["marche"] for m in marches}
        assert noms == {"Full Time Result", "Double Chance Full Time", "Both Teams To Score",
                        "Asian Handicap", "Over Under Full Time", "Corners - Over Under Full Time",
                        "Yellow Cards - Over Under Full Time", "Shots - Over Under Full Time",
                        "Over Under Team 1", "Over Under Team 2",
                        "Fouls - Over Under Full Time", "Fouls - Over Under Team 1", "Fouls - Over Under Team 2",
                        "Fouls - Handicap", "Offsides - Over Under Full Time", "Offsides - Over Under Team 1",
                        "Offsides - Over Under Team 2", "Offsides - Handicap", "Corners - Over Under Team 1",
                        "Corners - Over Under Team 2", "Shots On Target - Over Under Full Time",
                        "Odd Even Full Time", "Corners - Handicap", "Cards - Over Under Full Time",
                        "Odd Even Team 1", "Odd Even Team 2", "Corners - Odd Even", "Corners - 1X2", "Corners - Double Chance"}

    def test_asian_handicap_fusionne_les_deux_cotes_dune_ligne_en_un_marche(self):
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(BETS_COMPLETS))
        marches, _ = traduire_en_marches_oddspapi(cotations)
        hcp = [m for m in marches if m["marche"] == "Asian Handicap"]
        assert len(hcp) == 1
        assert {s["selection"] for s in hcp[0]["selections"]} == {"1", "2"}
        cotes = {s["selection"]: s["cote"] for s in hcp[0]["selections"]}
        assert cotes == {"1": 1.90, "2": 1.95}  # Home -1.25 @ 1.90 et Away -1.25 @ 1.95 (côtés complémentaires)

    def test_1x2_double_chance_btts_sans_ligne_significative(self):
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(BETS_COMPLETS))
        marches, _ = traduire_en_marches_oddspapi(cotations)
        for m in marches:
            if m["marche"] in ("Full Time Result", "Double Chance Full Time", "Both Teams To Score"):
                assert m["handicap"] is None

    def test_asian_handicap_preserve_sa_ligne_et_jamais_devine_european(self):
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(BETS_COMPLETS))
        marches, _ = traduire_en_marches_oddspapi(cotations)
        hcp = next(m for m in marches if m["marche"] == "Asian Handicap")
        assert hcp["handicap"] == -1.25  # ligne référencée au domicile (Home -1.25)
        assert all(m["marche"] != "European Handicap" for m in marches)

    def test_european_handicap_jamais_substitue_par_asian(self):
        # Même si l'Asian Handicap est présent, aucune entrée "European Handicap" ne doit
        # jamais être produite — API-Football n'a pas cet équivalent (confirmé par 2 tests
        # réels antérieurs), ce fichier ne doit JAMAIS le simuler.
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(BETS_COMPLETS))
        marches, _ = traduire_en_marches_oddspapi(cotations)
        assert "European Handicap" not in {m["marche"] for m in marches}

    def test_selections_au_format_attendu_par_analyser_et_envoyer(self):
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(BETS_COMPLETS))
        marches, _ = traduire_en_marches_oddspapi(cotations)
        totaux = next(m for m in marches if m["marche"] == "Over Under Full Time")
        textes = {s["selection"] for s in totaux["selections"]}
        assert textes == {"Over", "Under"}
        resultat = next(m for m in marches if m["marche"] == "Full Time Result")
        textes_1x2 = {s["selection"] for s in resultat["selections"]}
        assert textes_1x2 == {"1", "X", "2"}

    def test_marche_non_mappe_jamais_invente(self):
        bets = [{"id": 99, "name": "Marché Inconnu XYZ", "values": [{"value": "A", "odd": "1.5"}]}]
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(bets))
        assert cotations == []

    def test_cote_invalide_jamais_coercee(self):
        bets = [{"id": 1, "name": "Match Winner", "values": [
            {"value": "Home", "odd": "pas_un_nombre"},
            {"value": "Draw", "odd": "0.9"},     # <= 1.0, impossible en décimal réel
            {"value": "Away", "odd": "3.20"},
        ]}]
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(bets))
        assert len(cotations) == 1
        assert cotations[0]["selection"] == "2"

    def test_bookmaker_different_de_1xbet_ignore(self):
        bets = [{"id": 1, "name": "Match Winner", "values": [{"value": "Home", "odd": "2.0"}]}]
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(bets, bookmaker_id=999))
        assert cotations == []

    def test_reponse_vide_signalee_jamais_une_absence_silencieuse(self):
        cotations, maj, erreur = extraire_cotations_brutes({"response": []})
        assert erreur == "réponse vide"

    def test_reponse_avec_erreurs_jamais_traitee_comme_des_cotes(self):
        cotations, maj, erreur = extraire_cotations_brutes({"errors": {"requests": "Too many requests"}})
        assert erreur is not None and cotations == []


class TestDoublonsEtAmbiguites:
    def test_doublon_identique_jamais_rejete(self):
        bets = [{"id": 1, "name": "Match Winner", "values": [
            {"value": "Home", "odd": "2.10"}, {"value": "Home", "odd": "2.10"},  # doublon exact
            {"value": "Draw", "odd": "3.40"}, {"value": "Away", "odd": "3.20"},
        ]}]
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(bets))
        marches, ambigus = traduire_en_marches_oddspapi(cotations)
        assert ambigus == []
        resultat = marches[0]
        assert sum(1 for s in resultat["selections"] if s["selection"] == "1") == 1

    def test_doublon_incoherent_rejete_jamais_moyenne(self):
        bets = [{"id": 1, "name": "Match Winner", "values": [
            {"value": "Home", "odd": "2.10"}, {"value": "Home", "odd": "2.50"},  # incohérent
            {"value": "Draw", "odd": "3.40"}, {"value": "Away", "odd": "3.20"},
        ]}]
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(bets))
        marches, ambigus = traduire_en_marches_oddspapi(cotations)
        assert len(ambigus) == 1 and ambigus[0]["selection"] == "1"
        resultat = marches[0]
        textes = {s["selection"] for s in resultat["selections"]}
        assert "1" not in textes  # la sélection ambiguë est exclue, jamais choisie au hasard
        assert textes == {"X", "2"}


class TestMarchesIndisponibles:
    def test_marche_absent_signale_jamais_invente(self):
        bets = [b for b in BETS_COMPLETS if b["name"] != "Both Teams Score"]
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(bets))
        absents = categories_indisponibles(cotations)
        assert absents == ["BTTS"]

    def test_tout_present_rien_indisponible(self):
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(BETS_COMPLETS))
        assert categories_indisponibles(cotations) == []

    def test_absence_partielle_signalee_sans_toucher_au_reste(self):
        bets = [b for b in BETS_COMPLETS if b["name"] not in ("Total - Home", "Total - Away")]
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(bets))
        assert categories_indisponibles(cotations) == ["BUTS_EQUIPE_DOM", "BUTS_EQUIPE_EXT"]


class TestFraicheur:
    def test_age_base_sur_maj_fournisseur_si_disponible(self):
        age = calculer_age_secondes(T0, recu_le_utc=T0, maj_fournisseur_utc="2026-10-10T17:59:00+00:00")
        assert age == 60.0

    def test_age_repli_sur_recu_le_si_maj_absente(self):
        age = calculer_age_secondes(T0, recu_le_utc=T0 - timedelta(seconds=5), maj_fournisseur_utc=None)
        assert age == 5.0

    def test_age_none_si_aucun_horodatage(self):
        assert calculer_age_secondes(T0, recu_le_utc=None, maj_fournisseur_utc=None) is None


class TestConstruireResultat:
    def test_resultat_frais_rempli_dans_marches(self):
        data = _reponse_api_football(BETS_COMPLETS, update_iso="2026-10-10T17:59:30+00:00")
        r = construire_resultat(data, fixture_id=12345, statut_http=200, erreur_http=None,
                                recu_le_utc=T0, ttl_secondes=90, maintenant=T0)
        assert r.erreur is None and not r.perime
        assert len(r.marches) == N_MARCHES_ATTENDUS
        assert r.marches_perimes == []

    def test_resultat_perime_jamais_presente_comme_actuel(self):
        # maj_fournisseur vieille de 5 minutes, TTL=90s -> tout le lot part en marches_perimes,
        # jamais mélangé avec `marches`.
        data = _reponse_api_football(BETS_COMPLETS, update_iso="2026-10-10T17:55:00+00:00")
        r = construire_resultat(data, fixture_id=12345, statut_http=200, erreur_http=None,
                                recu_le_utc=T0, ttl_secondes=90, maintenant=T0)
        assert r.perime is True
        assert r.marches == []
        assert len(r.marches_perimes) == N_MARCHES_ATTENDUS

    def test_429_jamais_de_donnees_inventees(self):
        r = construire_resultat(None, fixture_id=12345, statut_http=429, erreur_http=None,
                                recu_le_utc=T0, ttl_secondes=90, maintenant=T0)
        assert r.quota_epuise is True
        assert r.erreur is not None
        assert r.marches == [] and r.marches_perimes == []

    def test_erreur_reseau_jamais_de_donnees_inventees(self):
        r = construire_resultat(None, fixture_id=12345, statut_http=None, erreur_http="timeout",
                                recu_le_utc=T0, ttl_secondes=90, maintenant=T0)
        assert r.erreur == "timeout"
        assert r.marches == []

    def test_nb_appels_consommes_compte_meme_un_echec(self):
        r = construire_resultat(None, fixture_id=1, statut_http=429, erreur_http=None,
                                recu_le_utc=T0, ttl_secondes=90, maintenant=T0, nb_appels_consommes=1)
        assert r.nb_appels_consommes == 1


class TestCompatibiliteTicketsSimules:
    """Vérifie que la sortie de l'adaptateur est directement consommable par les fonctions
    réelles d'analyser_et_envoyer.py, SANS modifier ce fichier — but explicite de la Phase B."""

    def test_estimer_ligne_equilibree_fonctionne_sur_la_sortie_adaptee(self):
        # Même appel que la prod pour les cartons (analyser_et_envoyer.py, ligne 2318) :
        # mots_cles=["card", "booking"].
        import analyser_et_envoyer as ae
        data = _reponse_api_football(BETS_COMPLETS)
        r = construire_resultat(data, fixture_id=1, statut_http=200, erreur_http=None,
                                recu_le_utc=T0, ttl_secondes=90, maintenant=T0)
        ligne = ae.estimer_ligne_equilibree(r.marches, ["card", "booking"])
        assert ligne == 3.5

    def test_estimer_expected_goals_utilise_le_handicap_reel(self):
        # Depuis le 20/10/2026 l'Asian Handicap est fusionné (les deux sélections "1"/"2" dans le
        # MÊME marché, ligne référencée au domicile) : estimer_expected_goals_depuis_marches peut
        # de nouveau apparier les deux côtés et utiliser le handicap réel (plus de repli 50/50).
        import analyser_et_envoyer as ae
        data = _reponse_api_football(BETS_COMPLETS)
        r = construire_resultat(data, fixture_id=1, statut_http=200, erreur_http=None,
                                recu_le_utc=T0, ttl_secondes=90, maintenant=T0)
        mu_home, mu_away, mu_total, a_total, a_handicap = ae.estimer_expected_goals_depuis_marches(r.marches)
        assert 0.15 <= mu_home <= 6.0 and 0.15 <= mu_away <= 6.0
        assert a_total is True
        assert a_handicap is True

    def test_periode_absente_traitee_comme_fulltime(self):
        import collecte_donnees as cd
        data = _reponse_api_football(BETS_COMPLETS)
        r = construire_resultat(data, fixture_id=1, statut_http=200, erreur_http=None,
                                recu_le_utc=T0, ttl_secondes=90, maintenant=T0)
        marche = r.marches[0]
        assert marche["periode"] is None
        # Reproduit exactement la logique de filtrage par période d'analyser_et_envoyer.py
        # (ligne 925) : periode=None doit tomber sur le défaut "fulltime".
        periode = (marche.get("periode") or "fulltime").lower()
        assert periode == "fulltime"


class TestGenerationCouponsHorsLigne:
    """Priorité 4 (migration minimale, 10/10/2026) : vérifie que la génération du POOL de
    candidats (agent3_calcul_pool_candidats, 100% Python/déterministe, sans LLM ni Telegram)
    fonctionne de bout en bout sur des marchés sourcés API-Football — jamais d'appel réseau
    réel, jamais de publication Telegram (cette fonction s'arrête avant l'IA stratège/
    rédaction/envoi)."""

    def _donnees_synthetiques(self, marches):
        import datetime as _dt
        maintenant = _dt.datetime.now(_dt.timezone.utc).isoformat()
        depart_futur = (_dt.datetime.now(_dt.timezone.utc) + _dt.timedelta(days=2)).isoformat()
        return {
            "date_collecte": maintenant,
            "matchs": [{
                "match_demande": {"home": "Lens", "away": "Auxerre"},
                "api_football": {"home_name": "Lens", "away_name": "Auxerre"},
                "oddspapi": {"fixture_id": None, "start_time": depart_futur, "tous_marches": marches},
                "stats_historiques": {"home": None, "away": None},
                "stats_detaillees_10_matchs": {"home": None, "away": None},
            }],
        }

    def test_handicap_asiatique_api_football_donne_des_candidats_modelises(self):
        # 20/10/2026 : Asian Handicap activé et fusionné (Home -0.5 / Away -0.5 -> UN marché à
        # deux sélections, ligne référencée au domicile) -> le moteur calcule probabilité et edge
        # pour les DEUX côtés (ligne demi-entière ; les lignes de quart restent non modélisées).
        import analyser_et_envoyer as ae
        bets = [dict(b) for b in BETS_COMPLETS if b["name"] != "Asian Handicap"] + [
            {"id": 4, "name": "Asian Handicap", "values": [{"value": "Home -0.5", "odd": "1.80"},
                                                            {"value": "Away -0.5", "odd": "2.05"}]}]
        r = construire_resultat(_reponse_api_football(bets), fixture_id=1, statut_http=200, erreur_http=None,
                                recu_le_utc=T0, ttl_secondes=90, maintenant=T0)
        pool = ae.agent3_calcul_pool_candidats(self._donnees_synthetiques(list(r.marches)))
        handicaps = [c["pick"] for cs in pool.values() for c in cs if c["pick"]["categorie"].startswith("Handicap")
                     and c["pick"]["proba_modele_pct"] is not None]
        assert {p["selection"] for p in handicaps} == {"1", "2"}
        assert all(p["handicap"] == -0.5 for p in handicaps)

    def test_pool_de_candidats_genere_sans_erreur_sur_marches_api_football(self):
        import analyser_et_envoyer as ae
        data = _reponse_api_football(BETS_COMPLETS)
        r = construire_resultat(data, fixture_id=1, statut_http=200, erreur_http=None,
                                recu_le_utc=T0, ttl_secondes=90, maintenant=T0)
        marches_valides = list(r.marches)
        donnees = self._donnees_synthetiques(marches_valides)

        pool = ae.agent3_calcul_pool_candidats(donnees)

        assert isinstance(pool, dict)
        # Au moins un candidat généré (1X2/Double Chance/BTTS/Totaux sont modélisés par Poisson) —
        # confirme que la sortie de l'adaptateur est utilisable de bout en bout par le moteur
        # de coupons existant, sans aucune modification de analyser_et_envoyer.py.
        assert sum(len(v) for v in pool.values()) > 0

    def test_aucune_fonction_telegram_ou_llm_nest_appelee(self):
        """Garde-fou : ce test n'importe/n'appelle jamais agent4_rediger_coupons,
        agent5_envoyer_coupons ni agent_strategie — seul agent3_calcul_pool_candidats (pur
        Python) est exercé, ce qui garantit déjà l'absence de toute publication réelle."""
        import analyser_et_envoyer as ae
        assert hasattr(ae, "agent3_calcul_pool_candidats")
        assert hasattr(ae, "agent5_envoyer_coupons")  # existe, mais jamais appelé ici


# Rapatriés de bet_agent/test_shadow_capture.py le 15/10/2026 (simplification : OddsPapi est
# retiré de la production, shadow_capture.py supprimé — ces mappings canoniques vivent
# maintenant dans adaptateur_api_football.py, voir sa docstring).

class TestNormalisationApiFootballStricte:
    def test_1x2_reconnu(self):
        assert _normaliser_selection_api_football("1X2", "Home") == ("1", None)
        assert _normaliser_selection_api_football("1X2", "Draw") == ("X", None)
        assert _normaliser_selection_api_football("1X2", "Away") == ("2", None)

    def test_1x2_valeur_inconnue_jamais_devinee(self):
        assert _normaliser_selection_api_football("1X2", "Quelquechose") == (None, None)

    def test_double_chance(self):
        assert _normaliser_selection_api_football("DOUBLE_CHANCE", "Home/Draw") == ("1X", None)
        assert _normaliser_selection_api_football("DOUBLE_CHANCE", "Home/Away") == ("12", None)
        assert _normaliser_selection_api_football("DOUBLE_CHANCE", "Draw/Away") == ("2X", None)

    def test_handicap_asiatique_extrait_la_ligne(self):
        assert _normaliser_selection_api_football("HANDICAP_ASIATIQUE", "Home -1.25") == ("1", -1.25)
        # « Away y » est DÉJÀ référencé au domicile (complément de « Home y ») : la ligne ne change pas
        assert _normaliser_selection_api_football("HANDICAP_ASIATIQUE", "Away +0.25") == ("2", 0.25)
        assert _normaliser_selection_api_football("HANDICAP_ASIATIQUE", "Away -1.5") == ("2", -1.5)
        assert _normaliser_selection_api_football("HANDICAP_ASIATIQUE", "Away 0") == ("2", 0.0)

    def test_handicap_asiatique_format_invalide_jamais_devine(self):
        assert _normaliser_selection_api_football("HANDICAP_ASIATIQUE", "Home") == (None, None)

    def test_buts_total_extrait_over_under_et_ligne(self):
        assert _normaliser_selection_api_football("BUTS_TOTAL", "Over 2.5") == ("Over", 2.5)
        assert _normaliser_selection_api_football("BUTS_TOTAL", "Under 2.5") == ("Under", 2.5)

    def test_buts_equipe_meme_logique_que_buts_total(self):
        assert _normaliser_selection_api_football("BUTS_EQUIPE_DOM", "Over 1.5") == ("Over", 1.5)
        assert _normaliser_selection_api_football("CORNERS_TOTAL", "Under 9.5") == ("Under", 9.5)

    def test_cartons_et_tirs_meme_logique_que_buts_total(self):
        assert _normaliser_selection_api_football("CARTONS_TOTAL", "Over 4.5") == ("Over", 4.5)
        assert _normaliser_selection_api_football("TIRS_TOTAL", "Under 22.5") == ("Under", 22.5)

    def test_btts(self):
        assert _normaliser_selection_api_football("BTTS", "Yes") == ("Yes", None)
        assert _normaliser_selection_api_football("BTTS", "No") == ("No", None)

    def test_categorie_non_mappee_jamais_devinee(self):
        assert _normaliser_selection_api_football("HT/FT Double", "Home/Home") == (None, None)


class TestMappingExplicite:
    def test_european_handicap_absent_du_mapping_jamais_invente(self):
        # Confirmé par le test réel du 09/10/2026 : API-Football n'expose pas de handicap à
        # 3 voies pour 1xBet — volontairement absent de MAPPING_API_FOOTBALL (pas un oubli).
        # L'Asian Handicap n'est jamais considéré comme équivalent (demande explicite).
        assert "European Handicap" not in MAPPING_API_FOOTBALL
        assert MAPPING_API_FOOTBALL["Asian Handicap"] != "HANDICAP_EUROPEEN"

    def test_tous_les_marches_mappes_couvrent_les_10_categories_testees(self):
        attendues = {"1X2", "DOUBLE_CHANCE", "HANDICAP_ASIATIQUE", "BUTS_TOTAL",
                    "BUTS_EQUIPE_DOM", "BUTS_EQUIPE_EXT", "BTTS", "CORNERS_TOTAL",
                    "CARTONS_TOTAL", "TIRS_TOTAL", "FAUTES_TOTAL", "FAUTES_EQUIPE_DOM", "FAUTES_EQUIPE_EXT",
                    "FAUTES_HANDICAP", "HORS_JEUX_TOTAL", "HORS_JEUX_EQUIPE_DOM", "HORS_JEUX_EQUIPE_EXT",
                    "HORS_JEUX_HANDICAP", "CORNERS_EQUIPE_DOM", "CORNERS_EQUIPE_EXT", "TIRS_CADRES_TOTAL", "PAIR_IMPAIR", "CORNERS_HANDICAP", "CARDS_TOTAL",
                    "PAIR_IMPAIR_EQUIPE_DOM", "PAIR_IMPAIR_EQUIPE_EXT", "PAIR_IMPAIR_CORNERS", "CORNERS_1X2", "CORNERS_DC"}
        assert set(MAPPING_API_FOOTBALL.values()) == attendues

    def test_handicap_europeen_present_cote_oddspapi_seulement(self):
        assert CATEGORIES_ODDSPAPI["European Handicap"] == "HANDICAP_EUROPEEN"
        assert "HANDICAP_EUROPEEN" not in MAPPING_API_FOOTBALL.values()


class TestMarcheIdTientDansLaColonne:
    """Régression du 21/10/2026 : l'activation de l'Asian Handicap a produit des marche_id de 37
    caractères ("api_football:HANDICAP_ASIATIQUE:-1.25") alors que cotes.marche_id est un
    VARCHAR(32) — DataError, donc AUCUN coupon produit ce jour-là (runs 175 à 177)."""

    def test_tous_les_marche_id_font_au_plus_32_caracteres(self):
        from adaptateur_api_football import MAPPING_API_FOOTBALL
        cotations = [{"categorie": cat, "selection": "1", "ligne": ligne, "cote": 1.5, "marche_id": "1"}
                     for cat in set(MAPPING_API_FOOTBALL.values()) if cat != "HANDICAP_EUROPEEN"
                     for ligne in (None, -10.25, 10.5, 35.5, -6.0)]
        marches, _ = traduire_en_marches_oddspapi(cotations)
        assert marches
        assert max(len(m["marche_id"]) for m in marches) <= 32


class TestFautesHorsJeuxEtEquipes:
    """Marchés ajoutés le 22/10/2026 (audit : 72 types de paris 1xBet sur 82 ignorés par la liste blanche)."""

    def _marches(self):
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(BETS_COMPLETS))
        marches, _ = traduire_en_marches_oddspapi(cotations)
        return {m["marche"]: m for m in marches}

    def test_handicap_de_fautes_miroite_ramene_au_domicile(self):
        m = self._marches()["Fouls - Handicap"]
        cotes = {s["selection"]: s["cote"] for s in m["selections"]}
        # Home -1.5 @2.55 et Away -1.5 @1.90 = DEUX côtés complémentaires de la MÊME ligne (-1.5)
        assert m["handicap"] == -1.5 and cotes == {"1": 2.55, "2": 1.90}

    def test_handicap_hors_jeux_ligne_zero(self):
        m = self._marches()["Offsides - Handicap"]
        assert m["handicap"] == 0.0 and {s["selection"] for s in m["selections"]} == {"1", "2"}

    def test_totaux_par_equipe_gardent_leur_ligne(self):
        marches = self._marches()
        assert marches["Fouls - Over Under Team 1"]["handicap"] == 10.5
        assert marches["Fouls - Over Under Team 2"]["handicap"] == 11.5
        assert marches["Offsides - Over Under Full Time"]["handicap"] == 3.5

    def test_noms_internes_ne_contiennent_pas_asian_ni_corner_pour_les_fautes(self):
        # « Fouls - Asian Handicap » serait capté par la branche du handicap de BUTS
        for nom in ("Fouls - Handicap", "Offsides - Handicap"):
            assert "asian" not in nom.lower()

    def test_marche_id_tient_dans_32_caracteres(self):
        for m in self._marches().values():
            assert len(m["marche_id"]) <= 32, m["marche_id"]

    def test_noms_internes_acceptes_par_la_liste_blanche_de_collecte(self):
        import collecte_donnees as cd
        # handicap = buts seulement (22/10/2026) : les handicaps de fautes/hors-jeux sont mappés par l'adaptateur
        # mais volontairement NON collectés
        # 14/12/2026 : « tous les marchés » : les handicaps de fautes/hors-jeux sont désormais collectés aussi
        assert set(self._marches()) <= cd.MARCHES_API_FOOTBALL_VALIDES


class TestHandicapDeuxCotesComplementaires:
    """Régression du 22/10/2026 : les deux côtés d'une même ligne doivent être complémentaires
    (1/c1 + 1/c2 proche de 1 + marge), sinon le côté extérieur est rangé sur la mauvaise ligne."""

    DONNEES_REELLES = [  # Dinamo Zagreb - NEC, 22/10/2026 (valeurs API-Football, 1xBet)
        {"id": 4, "name": "Asian Handicap", "values": [
            {"value": "Home -1.5", "odd": "2.28"}, {"value": "Away -1.5", "odd": "1.69"},
            {"value": "Home +1.5", "odd": "1.07"}, {"value": "Away +1.5", "odd": "11.60"}]},
    ]

    def test_chaque_ligne_est_complementaire(self):
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(self.DONNEES_REELLES))
        marches, _ = traduire_en_marches_oddspapi(cotations)
        assert len(marches) == 2
        for m in marches:
            c = {s["selection"]: s["cote"] for s in m["selections"]}
            assert set(c) == {"1", "2"}
            assert 1.0 < 1 / c["1"] + 1 / c["2"] < 1.15, (m["handicap"], c)

    def test_cotes_par_ligne(self):
        cotations, _, _ = extraire_cotations_brutes(_reponse_api_football(self.DONNEES_REELLES))
        marches, _ = traduire_en_marches_oddspapi(cotations)
        par_ligne = {m["handicap"]: {s["selection"]: s["cote"] for s in m["selections"]} for m in marches}
        assert par_ligne[-1.5] == {"1": 2.28, "2": 1.69}
        assert par_ligne[1.5] == {"1": 1.07, "2": 11.60}


def test_handicap_de_bout_en_bout_edges_non_aberrants_sur_les_deux_cotes():
    """Cas réel du 22/10 (Zagreb xG 1.94 / NEC 1.18, handicap -1.5 : 2.28 / 1.69). Avant le correctif, le côté
    extérieur recevait la cote 11.6 (celle d'une AUTRE ligne) : edge de +60 % ou plus, vetoé à tort."""
    import analyser_et_envoyer as ae
    bets = [{"id": 4, "name": "Asian Handicap", "values": [
        {"value": "Home -1.5", "odd": "2.28"}, {"value": "Away -1.5", "odd": "1.69"}]}]
    r = construire_resultat(_reponse_api_football(bets), fixture_id=1, statut_http=200, erreur_http=None,
                            recu_le_utc=T0, ttl_secondes=90, maintenant=T0)
    cands = ae.evaluer_marches_toutes(list(r.marches), 1.94, 1.18)
    edges = {c["selection"]: c["edge_pct"] for c in cands if c["categorie"] == "Handicap"}
    assert set(edges) == {"1", "2"}
    assert all(abs(e) < 20 for e in edges.values()), edges
