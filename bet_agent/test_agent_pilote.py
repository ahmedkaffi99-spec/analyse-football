"""Tests hors-ligne de l'agent pilote DeepSeek (executer() branché sur collecte/analyse
réelles, moteur piloter() simulé) : python -m unittest test_agent_pilote"""
import pytest
import json
import os
import unittest
from unittest import mock

import agent_pilote as pilote
import agents_familles
import collecte_donnees as cd
import analyser_et_envoyer as ae
import agent_strategie as st


@pytest.fixture(autouse=True)
def _edge_plafond_historique(monkeypatch):
    """Ces scénarios utilisent des edges de 5 à 15 % : plafond d'edge historique (20 %) pour qu'ils restent
    représentatifs ; le plafond par défaut de 3 % est testé dans test_plafond_edge_defaut_3_pct."""
    import agents_familles
    monkeypatch.setattr(agents_familles, "EDGE_MAX_AGENT", 20.0)



# Pools factices à cotes volontairement petites (1.6-2.0), sans rapport avec le plancher
# ABSOLU de cote totale ajouté le 01/10/2026 (demande explicite "interdit les cote total moins
# de 5" — voir agent_strategie.COTE_TOTALE_MIN) : désactivé pour tout ce fichier.
def setUpModule():
    global _PATCHEUR_COTE_MIN
    _PATCHEUR_COTE_MIN = mock.patch.object(st, "COTE_TOTALE_MIN", 0.0)
    _PATCHEUR_COTE_MIN.start()


def tearDownModule():
    _PATCHEUR_COTE_MIN.stop()


DONNEES_FACTICES = {"nb_matchs_demandes": 2, "nb_matchs_avec_marches": 2, "nb_marches_total": 6}

POOL_FACTICE = {
    "A vs B": [{"match": "A vs B", "pick": {"categorie": "Total", "marche": "Total (2.5)", "selection": "Over",
                                            "cote": 1.8, "proba_modele_pct": 72.0, "edge_pct": 8.0,
                                            "proba_poisson_pct": 62.0, "proba_marche_pct": 55.0}}],
    "C vs D": [{"match": "C vs D", "pick": {"categorie": "Total", "marche": "Total (2.5)", "selection": "Under",
                                            "cote": 1.9, "proba_modele_pct": 71.0, "edge_pct": 7.0,
                                            "proba_poisson_pct": 60.0, "proba_marche_pct": 53.0}}],
}

PROFIL = {"cle": "coupon", "nom": "🎯 COUPON", "cote_min": 0.0, "cote_max": 1000.0,
          "nb_jambes_min": 2, "nb_jambes": 2}


def _msg_outil(nom, args, appel_id="1"):
    return {"choices": [{"message": {"role": "assistant", "content": "", "tool_calls": [
        {"id": appel_id, "function": {"name": nom, "arguments": json.dumps(args)}}
    ]}}], "usage": {"total_tokens": 100}}


class TestExecuterAgentPilote(unittest.TestCase):
    def setUp(self):
        patcher = mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "cle-test"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_scenario_complet_collecte_catalogue_propose_envoie(self):
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),
            _msg_outil("proposer_coupon", {"strategie": "s", "jambes": [
                {"id": "P1", "raison": "r1"}, {"id": "P2", "raison": "r2"}]}),
            _msg_outil("envoyer_telegram", {}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_FACTICE), \
                mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True) as envoi, \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
            resultat = pilote.executer(mission="test", telegram=True)

        self.assertTrue(resultat["termine"])
        self.assertTrue(resultat["envoye"])
        envoi.assert_called_once()
        self.assertEqual(len(resultat["resultats_profils"]), 1)
        self.assertEqual(len(resultat["resultats_profils"][0]["selections"]), 2)

    def test_sans_cle_renvoie_non_termine(self):
        with mock.patch.object(pilote.os, "getenv", return_value=None):
            resultat = pilote.executer()
        self.assertFalse(resultat["termine"])
        self.assertIn("clé", resultat["arret"])

    def test_envoi_desactive_enregistre_sans_envoyer(self):
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),
            _msg_outil("proposer_coupon", {"strategie": "s", "jambes": [
                {"id": "P1", "raison": "r1"}, {"id": "P2", "raison": "r2"}]}),
            _msg_outil("envoyer_telegram", {}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_FACTICE), \
                mock.patch.object(ae, "agent5_envoyer_coupons") as envoi, \
                mock.patch.object(pilote, "_appel_api", side_effect=[
                    (r, 65536) for r in reponses]):
            resultat = pilote.executer(mission="test", telegram=False)

        self.assertTrue(resultat["termine"])
        self.assertFalse(resultat["envoye"])
        envoi.assert_not_called()

    def test_abandon_termine_sans_coupon(self):
        reponses = [_msg_outil("abandonner", {"raison": "rien de défendable"})]
        with mock.patch.object(cd, "collecter_donnees", return_value=DONNEES_FACTICES), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL]), \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
            resultat = pilote.executer(mission="test", telegram=False)
        self.assertTrue(resultat["termine"])
        self.assertFalse(resultat["envoye"])
        self.assertEqual(resultat["raison_abandon"], "rien de défendable")

    def test_catalogue_vide_signale_une_erreur_a_l_ia(self):
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),
            _msg_outil("abandonner", {"raison": "catalogue vide"}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value={}), \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]) as appel:
            pilote.executer(mission="test", telegram=False)
        dernier_appel_messages = appel.call_args_list[-1].args[1]
        contenus_outils = [m["content"] for m in dernier_appel_messages if m.get("role") == "tool"]
        self.assertTrue(any("erreur" in c for c in contenus_outils))

    def test_catalogue_et_contexte_sont_dans_le_premier_message_une_seule_fois(self):
        # 08/11/2026 : Python joint le catalogue et le contexte par match à la mission ; voir_catalogue ne les renvoie plus à chaque profil.
        # Correctif réel (01/10/2026) : voir_catalogue ne renvoyait QUE les lignes de paris,
        # jamais le contexte par match (buts attendus, forme...) alors que le prompt système
        # demande explicitement à l'IA de s'en servir — st._contexte(pool) existait déjà pour
        # le moteur déterministe mais n'était jamais appelé ici.
        pool_avec_contexte = {"A vs B": [{
            "match": "A vs B", "pick": {"categorie": "Total", "marche": "Total (2.5)", "selection": "Over",
                                        "cote": 1.8, "proba_modele_pct": 72.0, "edge_pct": 8.0},
            "contexte": {"buts_attendus": {"domicile": 1.8, "exterieur": 1.1},
                         "forme": {"domicile": {"points_par_match": 2.1, "clean_sheets_sur_10": 4}}},
        }]}
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),
            _msg_outil("abandonner", {"raison": "test"}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=pool_avec_contexte), \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]) as appel:
            pilote.executer(mission="test", telegram=False)
        messages = appel.call_args_list[-1].args[1]
        mission = next(m["content"] for m in messages if m.get("role") == "user")
        self.assertIn("=== CATALOGUE DES PARIS", mission)
        self.assertIn("Buts attendus (modèle) : 1.8", mission)
        self.assertIn("Forme récente (équipe domicile", mission)
        self.assertIn("2.1 point(s)/match", mission)
        self.assertIn("4 clean sheet(s) sur 10", mission)
        contenus_outils = [m["content"] for m in messages if m.get("role") == "tool"]
        texte_outil = next(c for c in contenus_outils if "contexte_par_match" in c)
        self.assertIn("déjà fourni dans ta mission", texte_outil)
        self.assertNotIn("Buts attendus", texte_outil)
        self.assertEqual("".join(m["content"] for m in messages if m.get("role") == "tool").count("Buts attendus"), 0)

    def test_voir_catalogue_transmet_le_contexte_par_match_sans_catalogue_dans_la_mission(self):
        # CATALOGUE_DANS_MISSION=0 : ancien comportement, le catalogue et le contexte sont renvoyés par l'outil.
        # Correctif réel (01/10/2026) : voir_catalogue ne renvoyait QUE les lignes de paris,
        # jamais le contexte par match (buts attendus, forme...) alors que le prompt système
        # demande explicitement à l'IA de s'en servir — st._contexte(pool) existait déjà pour
        # le moteur déterministe mais n'était jamais appelé ici.
        pool_avec_contexte = {"A vs B": [{
            "match": "A vs B", "pick": {"categorie": "Total", "marche": "Total (2.5)", "selection": "Over",
                                        "cote": 1.8, "proba_modele_pct": 72.0, "edge_pct": 8.0},
            "contexte": {"buts_attendus": {"domicile": 1.8, "exterieur": 1.1},
                         "forme": {"domicile": {"points_par_match": 2.1, "clean_sheets_sur_10": 4}}},
        }]}
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),
            _msg_outil("abandonner", {"raison": "test"}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(pilote, "CATALOGUE_DANS_MISSION", False), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=pool_avec_contexte), \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]) as appel:
            pilote.executer(mission="test", telegram=False)
        dernier_appel_messages = appel.call_args_list[-1].args[1]
        contenus_outils = [m["content"] for m in dernier_appel_messages if m.get("role") == "tool"]
        texte_catalogue = next(c for c in contenus_outils if "contexte_par_match" in c)
        self.assertIn("Buts attendus (modèle) : 1.8", texte_catalogue)
        self.assertIn("Forme récente (équipe domicile", texte_catalogue)
        self.assertIn("2.1 point(s)/match", texte_catalogue)
        self.assertIn("4 clean sheet(s) sur 10", texte_catalogue)

    def test_voir_catalogue_transmet_prefere_cote_elevee(self):
        # Correctif explicite (02/10/2026) : "les 5e coupon que je t'ai dit de prendre risque,
        # sache dire les cotes élevées car cote élevée = gain élevé" — un premier run (75)
        # avait rempli ce profil avec des favoris à cote basse (1.33-1.44, mêmes choix que les
        # profils sûrs), ce qui ne matérialisait aucun risque/gain réel. voir_catalogue doit
        # transmettre explicitement la préférence du profil à l'IA.
        profil_risque = {"cle": "risque", "nom": "🎲 RISQUÉ", "cote_min": 1.01, "cote_max": 1000000.0,
                          "nb_jambes_min": 4, "nb_jambes": 5, "prefere_cote_elevee": True}
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),
            _msg_outil("abandonner", {"raison": "test"}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [profil_risque]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_FACTICE), \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]) as appel:
            pilote.executer(mission="test", telegram=False)
        dernier_appel_messages = appel.call_args_list[-1].args[1]
        contenus_outils = [m["content"] for m in dernier_appel_messages if m.get("role") == "tool"]
        texte_catalogue = next(c for c in contenus_outils if "catalogue" in c)
        self.assertIn('"prefere_cote_elevee": true', texte_catalogue)

    def test_voir_catalogue_n_impose_aucune_cote_par_defaut(self):
        # 07/11/2026 : plus de plancher de cote totale par défaut ni de champ prefere_cote_elevee ; la règle « match non repris » est annoncée.
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),
            _msg_outil("abandonner", {"raison": "test"}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_FACTICE), \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]) as appel:
            pilote.executer(mission="test", telegram=False)
        dernier_appel_messages = appel.call_args_list[-1].args[1]
        contenus_outils = [m["content"] for m in dernier_appel_messages if m.get("role") == "tool"]
        texte_catalogue = next(c for c in contenus_outils if "catalogue" in c)
        self.assertNotIn("prefere_cote_elevee", texte_catalogue)
        self.assertNotIn("cote_totale_min", texte_catalogue)
        self.assertNotIn("cote_totale_max", texte_catalogue)
        self.assertIn('"match_deja_pris_interdit": true', texte_catalogue)


PROFIL_1 = {"cle": "sur", "nom": "🛡️ SÛR", "cote_min": 0.0, "cote_max": 1000.0, "nb_jambes_min": 1, "nb_jambes": 2}
PROFIL_2 = {"cle": "equilibre", "nom": "⚖️ ÉQUILIBRÉ", "cote_min": 0.0, "cote_max": 1000.0, "nb_jambes_min": 1, "nb_jambes": 2}
PROFIL_3 = {"cle": "audacieux", "nom": "🔥 AUDACIEUX", "cote_min": 0.0, "cote_max": 1000.0, "nb_jambes_min": 1, "nb_jambes": 2}


def _pick(categorie, marche, selection, cote, proba_modele_pct=75.0):
    # proba_modele_pct >= SEUIL_PROBA_CATALOGUE (60%) par défaut : depuis le 01/10/2026,
    # construire_catalogue EXCLUT les paris sans probabilité calculée ou en dessous du seuil
    # (demande explicite "réduire les tâches de l'IA, augmenter Python") — ces fixtures
    # simulent des paris déjà modélisés par Python, pas des marchés bruts.
    return {"categorie": categorie, "marche": marche, "handicap": 2.5, "selection": selection, "cote": cote,
            "proba_modele_pct": proba_modele_pct, "edge_pct": 8.0,
            "proba_poisson_pct": proba_modele_pct, "proba_marche_pct": proba_modele_pct}


# 6 matchs, un pick chacun (P1..P6) : assez pour que 3 profils de 2 jambes composent chacun
# des paris DIFFÉRENTS, sans jamais avoir besoin de réutiliser le même pari qu'un profil
# précédent (voir TestTroisProfilsMemeRun ci-dessous).
POOL_SIX_MATCHS = {
    f"M{i} vs A{i}": [{"match": f"M{i} vs A{i}", "pick": _pick("Total", "Total (2.5)", sel, 1.8)}]
    for i, sel in enumerate(["Over", "Under", "Over", "Under", "Over", "Under"], start=1)
}


class TestTroisProfilsMemeRun(unittest.TestCase):
    """Demande explicite du 30/09/2026 : "3 trois type de coupon sur un seule run et envoie
    telegrame" — un seul pool/catalogue calculé une fois, 3 compositions séquentielles
    (jamais en parallèle), 3 messages Telegram séparés dans le MÊME run."""

    def setUp(self):
        patcher = mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "cle-test"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_3_profils_composes_sequentiellement_et_envoyes_en_3_messages(self):
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),  # profil 1/3
            _msg_outil("proposer_coupon", {"strategie": "s1", "jambes": [
                {"id": "P1", "raison": "r1"}, {"id": "P2", "raison": "r2"}]}),
            _msg_outil("voir_catalogue", {}),  # profil 2/3
            _msg_outil("proposer_coupon", {"strategie": "s2", "jambes": [
                {"id": "P3", "raison": "r1"}, {"id": "P4", "raison": "r2"}]}),
            _msg_outil("voir_catalogue", {}),  # profil 3/3
            _msg_outil("proposer_coupon", {"strategie": "s3", "jambes": [
                {"id": "P5", "raison": "r1"}, {"id": "P6", "raison": "r2"}]}),
            _msg_outil("envoyer_telegram", {}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL_1, PROFIL_2, PROFIL_3]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_SIX_MATCHS), \
                mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True) as envoi, \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
            resultat = pilote.executer(mission="test", telegram=True)

        self.assertTrue(resultat["termine"])
        self.assertTrue(resultat["envoye"])
        # Les 3 profils ont chacun leur coupon, dans l'ordre.
        self.assertEqual([r["profil"]["cle"] for r in resultat["resultats_profils"]],
                         ["sur", "equilibre", "audacieux"])
        # agent5_envoyer_coupons reçoit bien 3 textes séparés (1 message Telegram par profil).
        textes_envoyes = envoi.call_args.args[0]
        self.assertEqual(len(textes_envoyes), 3)
        self.assertIn("SÛR", textes_envoyes[0])
        self.assertIn("ÉQUILIBRÉ", textes_envoyes[1])
        self.assertIn("AUDACIEUX", textes_envoyes[2])

    def test_meme_pari_refuse_dans_un_profil_suivant(self):
        # Demande explicite du 30/09/2026 : "ne choisis pas au profil suivant ce que le profil
        # précédent a déjà choisi" — Python doit refuser P1/P2 dans le 2e profil puisqu'ils ont
        # déjà été verrouillés dans le 1er, forçant l'IA à proposer autre chose (P3/P4 ici).
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),  # profil 1/3
            _msg_outil("proposer_coupon", {"strategie": "s1", "jambes": [
                {"id": "P1", "raison": "r1"}, {"id": "P2", "raison": "r2"}]}),
            _msg_outil("voir_catalogue", {}),  # profil 2/3, tentative 1 (refusée)
            _msg_outil("proposer_coupon", {"strategie": "s2", "jambes": [
                {"id": "P1", "raison": "r1"}, {"id": "P2", "raison": "r2"}]}),
            _msg_outil("proposer_coupon", {"strategie": "s2 corrigé", "jambes": [
                {"id": "P3", "raison": "r1"}, {"id": "P4", "raison": "r2"}]}),
            _msg_outil("voir_catalogue", {}),  # profil 3/3
            _msg_outil("proposer_coupon", {"strategie": "s3", "jambes": [
                {"id": "P5", "raison": "r1"}, {"id": "P6", "raison": "r2"}]}),
            _msg_outil("envoyer_telegram", {}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL_1, PROFIL_2, PROFIL_3]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_SIX_MATCHS), \
                mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True), \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]) as appel:
            resultat = pilote.executer(mission="test", telegram=True)

        self.assertTrue(resultat["termine"])
        self.assertTrue(resultat["envoye"])
        # Le message renvoyé à l'IA après la tentative refusée mentionne bien la vraie cause.
        messages_4e_appel = appel.call_args_list[4].args[1]
        contenus_outils = [m["content"] for m in messages_4e_appel if m.get("role") == "tool"]
        self.assertTrue(any("déjà utilisé dans un autre profil" in c for c in contenus_outils))

    def test_abstention_sur_un_profil_continue_les_autres(self):
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),  # profil 1/3
            _msg_outil("proposer_coupon", {"strategie": "rien de sûr aujourd'hui", "jambes": []}),   # 15/12/2026 : 1re abstention refusée (règles assouplies)
            _msg_outil("proposer_coupon", {"strategie": "rien de sûr aujourd'hui", "jambes": []}),   # 2e abstention acceptée
            _msg_outil("voir_catalogue", {}),  # profil 2/3
            _msg_outil("proposer_coupon", {"strategie": "s2", "jambes": [
                {"id": "P1", "raison": "r1"}, {"id": "P2", "raison": "r2"}]}),
            _msg_outil("voir_catalogue", {}),  # profil 3/3
            _msg_outil("proposer_coupon", {"strategie": "s3", "jambes": [
                {"id": "P3", "raison": "r1"}, {"id": "P4", "raison": "r2"}]}),
            _msg_outil("envoyer_telegram", {}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL_1, PROFIL_2, PROFIL_3]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_SIX_MATCHS), \
                mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True) as envoi, \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
            resultat = pilote.executer(mission="test", telegram=True)

        self.assertTrue(resultat["termine"])
        self.assertTrue(resultat["envoye"])
        # 3 profils traités quand même (le premier juste sans sélection = abstention).
        self.assertEqual(len(resultat["resultats_profils"]), 3)
        self.assertEqual(resultat["resultats_profils"][0]["selections"], [])
        self.assertEqual(len(resultat["resultats_profils"][1]["selections"]), 2)
        textes_envoyes = envoi.call_args.args[0]
        self.assertEqual(len(textes_envoyes), 3)
        self.assertIn("rien de sûr aujourd'hui", textes_envoyes[0])

    def test_ticket_affiche_la_cote_totale_et_la_strategie(self):
        # Demande explicite du 30/09/2026 : "il ecrit affiche pas les envoie telegrame les
        # cote total et raisonnement total" — chaque ticket doit reprendre la stratégie donnée
        # par l'IA (paramètre "strategie" de proposer_coupon) et la cote totale combinée.
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),  # profil 1/3
            _msg_outil("proposer_coupon", {"strategie": "double sécurité sur des favoris nets", "jambes": [
                {"id": "P1", "raison": "r1"}, {"id": "P2", "raison": "r2"}]}),
            _msg_outil("voir_catalogue", {}),  # profil 2/3
            _msg_outil("proposer_coupon", {"strategie": "s2", "jambes": [
                {"id": "P3", "raison": "r1"}, {"id": "P4", "raison": "r2"}]}),
            _msg_outil("voir_catalogue", {}),  # profil 3/3
            _msg_outil("proposer_coupon", {"strategie": "s3", "jambes": [
                {"id": "P5", "raison": "r1"}, {"id": "P6", "raison": "r2"}]}),
            _msg_outil("envoyer_telegram", {}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL_1, PROFIL_2, PROFIL_3]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_SIX_MATCHS), \
                mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True) as envoi, \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
            resultat = pilote.executer(mission="test", telegram=True)

        self.assertTrue(resultat["termine"])
        textes_envoyes = envoi.call_args.args[0]
        # Format court (demande du 22/10/2026) : la stratégie n'est plus envoyée sur Telegram,
        # seule la cote totale combinée (1.8 * 1.8 = 3.24) figure dans l'en-tête.
        self.assertNotIn("double sécurité sur des favoris nets", textes_envoyes[0])
        self.assertIn("cote 3.24", textes_envoyes[0])
        self.assertIn("(2 jambes)", textes_envoyes[0])
        self.assertLess(len(textes_envoyes[0]), 500)

    def test_envoyer_telegram_refuse_si_profils_restants(self):
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),  # profil 1/3
            _msg_outil("proposer_coupon", {"strategie": "s1", "jambes": [
                {"id": "P1", "raison": "r1"}, {"id": "P2", "raison": "r2"}]}),
            _msg_outil("envoyer_telegram", {}),  # trop tôt : 2 profils restants
            _msg_outil("abandonner", {"raison": "test arrêté volontairement"}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL_1, PROFIL_2, PROFIL_3]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_FACTICE), \
                mock.patch.object(ae, "agent5_envoyer_coupons") as envoi, \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]) as appel:
            pilote.executer(mission="test", telegram=True)
        envoi.assert_not_called()
        dernier_appel_messages = appel.call_args_list[-1].args[1]
        contenus_outils = [m["content"] for m in dernier_appel_messages if m.get("role") == "tool"]
        self.assertTrue(any("sans coupon" in c for c in contenus_outils))


class TestProfilsPersonnalisesEtDiversiteIgnoree(unittest.TestCase):
    """Demande explicite du 01/10/2026 (run ponctuel) : "je veux 6 coupon [...] je veux que tu
    oublies les profils et leur diversité, travaille comme si c'était le premier profil" —
    executer() accepte un paramètre profils (remplace ae.PROFILS_COUPON pour CE run seulement)
    et ignorer_diversite_croisee (désactive la diversité de catégorie entre profils, jamais
    l'anti-doublon exact)."""

    def setUp(self):
        patcher = mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "cle-test"})
        patcher.start()
        self.addCleanup(patcher.stop)

    PROFILS_6 = [
        {"cle": f"p{i}", "nom": f"Profil {i}", "cote_min": 0.0, "cote_max": 1000.0,
         "nb_jambes_min": 1, "nb_jambes": 1}
        for i in range(1, 7)
    ]

    def test_executer_avec_profils_personnalises_ignore_ae_profils_coupon(self):
        # POOL_SIX_MATCHS n'a qu'un seul candidat par match (P1..P6) : chaque profil (1 jambe
        # max) consomme exactement un match différent, sans jamais réutiliser le même pari.
        reponses = [_msg_outil("collecter_donnees", {})]
        for i in range(6):
            reponses.append(_msg_outil("voir_catalogue", {}))
            reponses.append(_msg_outil("proposer_coupon", {"strategie": f"s{i}", "jambes": [
                {"id": f"P{i + 1}", "raison": "r1"}]}))
        reponses.append(_msg_outil("envoyer_telegram", {}))

        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL_1]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_SIX_MATCHS), \
                mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True) as envoi, \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
            resultat = pilote.executer(mission="test", telegram=True,
                                       profils=self.PROFILS_6, ignorer_diversite_croisee=True)

        self.assertTrue(resultat["termine"])
        self.assertTrue(resultat["envoye"])
        # 6 profils composés, PAS 1 (ae.PROFILS_COUPON, mocké à un seul profil, est bien ignoré).
        self.assertEqual(len(resultat["resultats_profils"]), 6)
        self.assertEqual([r["profil"]["cle"] for r in resultat["resultats_profils"]],
                         [f"p{i}" for i in range(1, 7)])
        textes_envoyes = envoi.call_args.args[0]
        self.assertEqual(len(textes_envoyes), 6)

    def test_mode_compositeur_unique_remplace_le_pilote(self):
        """COMPOSITEUR_MODELE : le modèle choisi compose les profils sur le catalogue, sans aucun appel au pilote DeepSeek."""
        import ombre

        def faux_composer(pool, profils, catalogue, texte, modeles, **k):
            lignes = [v[0] for v in POOL_SIX_MATCHS.values()]
            sel = lambda i: {"match": lignes[i]["match"], "pick": lignes[i]["pick"]}
            return [{"modele": modeles[0], "erreur": None, "tokens_entree": 100, "tokens_sortie": 10, "cout_usd": 0.01, "appels": 1,
                     "coupons": [{"profil": "p1", "dans_la_bande": True, "selections": [sel(0)]},
                                 {"profil": "p2", "dans_la_bande": True, "selections": [sel(1)]}]}]

        with mock.patch.dict(os.environ, {"COMPOSITEUR_MODELE": "openai/gpt-6.1-sol"}), \
                mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_SIX_MATCHS), \
                mock.patch.object(ombre, "composer_ombre", side_effect=faux_composer), \
                mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True) as envoi, \
                mock.patch.object(pilote, "_appel_api", side_effect=AssertionError("DeepSeek ne doit pas être appelé")):
            resultat = pilote.executer(telegram=True, profils=self.PROFILS_6[:3], ignorer_diversite_croisee=True)

        self.assertTrue(resultat["termine"] and resultat["envoye"])
        self.assertEqual([bool(r["selections"]) for r in resultat["resultats_profils"]], [True, True, False])
        self.assertEqual(len(envoi.call_args.args[0]), 3)   # le profil sans coupon est une abstention, pas un trou
        self.assertEqual(resultat["journal"]["composition"]["cout_usd"], 0.01)

    def test_prompt_et_schemas_mentionnent_le_bon_nombre_de_profils(self):
        prompt = pilote.construire_prompt_systeme(self.PROFILS_6)
        self.assertIn("6 coupons", prompt)
        self.assertIn("Profil 1", prompt)
        schemas = pilote.construire_outils_schemas(self.PROFILS_6)
        voir_catalogue = next(s for s in schemas if s["function"]["name"] == "voir_catalogue")
        self.assertIn("parmi les 6", voir_catalogue["function"]["description"])
        envoyer = next(s for s in schemas if s["function"]["name"] == "envoyer_telegram")
        self.assertIn("6 coupons", envoyer["function"]["description"])

    def test_sans_parametre_profils_executer_garde_le_comportement_par_defaut(self):
        # Compatibilité : profils=None (défaut) continue d'utiliser ae.PROFILS_COUPON tel quel,
        # exactement comme avant l'ajout de ce paramètre.
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),
            _msg_outil("proposer_coupon", {"strategie": "s", "jambes": [
                {"id": "P1", "raison": "r1"}, {"id": "P2", "raison": "r2"}]}),
            _msg_outil("envoyer_telegram", {}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_FACTICE), \
                mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True), \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
            resultat = pilote.executer(mission="test", telegram=True)

        self.assertTrue(resultat["termine"])
        self.assertEqual(len(resultat["resultats_profils"]), 1)
        self.assertEqual(resultat["resultats_profils"][0]["profil"]["cle"], "coupon")


class TestContexteSupplementaireEtRegleDeProbabiliteReelle(unittest.TestCase):
    """Demande explicite du 01/10/2026 ("augmente les chances de gagner [...] l'IA doit se
    souvenir du contexte") : le prompt système insiste sur la probabilité réelle plutôt que la
    cote cible à tout prix, et executer() peut prépendre un bilan réel (contexte_supplementaire,
    typiquement backend.app.services.statistiques.resume_pour_ia) à la mission par défaut."""

    def setUp(self):
        patcher = mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "cle-test"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_prompt_systeme_insiste_sur_la_probabilite_reelle(self):
        prompt = pilote.construire_prompt_systeme([PROFIL])
        # Depuis le 01/10/2026 ("il faut que Python calcule tout, ne donne pas à l'IA à
        # calculer") : la base de décision est la probabilité CALCULÉE PAR PYTHON, pas une
        # estimation de l'IA.
        self.assertIn("PROBABILITÉ ET L'EDGE DU CATALOGUE", prompt)
        self.assertIn("FRAGILE", prompt)
        self.assertIn("BILAN RÉEL DES COUPONS PRÉCÉDENTS", prompt)
        # 07/11/2026 : trois profils de risque, aucune cote cible ; le texte ne doit plus parler de bande, de plancher ni de seuil de 60 %.
        self.assertIn("TROIS PROFILS DE RISQUE", prompt)
        self.assertIn("AUCUNE cote", prompt)
        for ancien in ("BANDE DE COTE TOTALE du profil", "prefere_cote_elevee", "60 % par défaut", "1.1-1.5"):
            self.assertNotIn(ancien, prompt)

    def test_contexte_supplementaire_prepende_a_la_mission_par_defaut(self):
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL]), \
                mock.patch.object(pilote, "piloter", return_value={
                    "termine": True, "etapes": 0, "arret": "test", "tokens": 0}) as faux_piloter:
            pilote.executer(telegram=False, profils=[PROFIL],
                           contexte_supplementaire="BILAN RÉEL DES COUPONS PRÉCÉDENTS : 1/2 gagnés.")

        mission_envoyee = faux_piloter.call_args.args[3]
        self.assertTrue(mission_envoyee.startswith("BILAN RÉEL DES COUPONS PRÉCÉDENTS : 1/2 gagnés."))
        self.assertIn("Compose les 1 coupons combinés du jour.", mission_envoyee)

    def test_sans_contexte_supplementaire_mission_par_defaut_inchangee(self):
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL]), \
                mock.patch.object(pilote, "piloter", return_value={
                    "termine": True, "etapes": 0, "arret": "test", "tokens": 0}) as faux_piloter:
            pilote.executer(telegram=False, profils=[PROFIL])

        mission_envoyee = faux_piloter.call_args.args[3]
        self.assertEqual(mission_envoyee, "Compose les 1 coupons combinés du jour.")

    def test_mission_explicite_ignore_le_contexte_supplementaire(self):
        # Si l'appelant fournit mission explicitement, c'est lui qui compose le texte complet —
        # contexte_supplementaire n'est utilisé que pour construire la mission PAR DÉFAUT.
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL]), \
                mock.patch.object(pilote, "piloter", return_value={
                    "termine": True, "etapes": 0, "arret": "test", "tokens": 0}) as faux_piloter:
            pilote.executer(mission="mission explicite", telegram=False, profils=[PROFIL],
                           contexte_supplementaire="ignoré")

        mission_envoyee = faux_piloter.call_args.args[3]
        self.assertEqual(mission_envoyee, "mission explicite")


if __name__ == "__main__":
    unittest.main()


class TestAgentsFamillesBranchesDansLePilote(unittest.TestCase):
    """20/10/2026, constat réel (run 170) : les agents de famille n'étaient branchés que dans
    composer_coupons, jamais dans le moteur agent — voir_catalogue doit les appliquer."""

    def setUp(self):
        for cle, valeur in (("DEEPSEEK_API_KEY", "cle-test"), ("AGENTS_FAMILLES_ACTIFS", "1")):
            patcher = mock.patch.dict("os.environ", {cle: valeur})
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_voir_catalogue_applique_les_vetos_des_agents_de_famille(self):
        self.enterContext(mock.patch.dict(os.environ, {"EDGE_MAX_JAMBE": "aucun"}))   # 15/12/2026 : ce test vise les vetos, pas le filtre d'edge maximal
        pool = {
            "M1 vs A1": [{"match": "M1 vs A1", "pick": _pick("Total", "Total (2.5)", "Over", 1.8)}],
            "M2 vs A2": [{"match": "M2 vs A2", "pick": dict(_pick("Total", "Total (2.5)", "Under", 1.8),
                                                            edge_pct=45.0)}],  # edge suspect -> veto
        }
        reponses = [
            _msg_outil("collecter_donnees", {}),
            _msg_outil("voir_catalogue", {}),
            _msg_outil("proposer_coupon", {"strategie": "s", "jambes": [{"id": "P1", "raison": "r"}]}),
            _msg_outil("envoyer_telegram", {}),
        ]
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "PROFILS_COUPON", [PROFIL_1]), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=pool), \
                mock.patch.object(ae, "budget_ia_epuise", return_value=True), \
                mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True), \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]), \
                mock.patch("agents_familles.revoir_catalogue", wraps=agents_familles.revoir_catalogue) as revue:
            pilote.executer(mission="test", telegram=True)

        # 06/11/2026 : plus de veto (même pour un edge de 45 %) : les deux paris restent visibles de l'IA pilote.
        self.assertEqual(revue.call_count, 1)
        catalogue_revu = revue.call_args.args[0]
        self.assertEqual(sorted(catalogue_revu), ["P1", "P2"])
        self.assertIsNone(agents_familles.veto_python(catalogue_revu["P2"]["pick"]))
        self.assertIsNone(agents_familles.veto_python(catalogue_revu["P1"]["pick"]))


class TestMinimumDeJambesAdaptatifEtAbstentionSansTelegram(unittest.TestCase):
    """21/10/2026 : (1) un jour à peu de matchs ne doit pas condamner le profil 12-15 jambes à
    l'abstention ; (2) une abstention n'envoie plus de message Telegram."""

    def setUp(self):
        patcher = mock.patch.dict("os.environ", {"DEEPSEEK_API_KEY": "cle-test", "AGENTS_FAMILLES_ACTIFS": "0"})
        patcher.start()
        self.addCleanup(patcher.stop)

    def _pool(self, n):
        return {f"M{i} vs A{i}": [{"match": f"M{i} vs A{i}", "pick": _pick("Total", "Total (2.5)", "Over", 1.5)}]
                for i in range(n)}

    def _executer(self, pool, reponses, profil):
        with mock.patch.object(cd, "collecter_donnees", return_value=None), \
                mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
                mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=pool), \
                mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True) as envoi, \
                mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
            resultat = pilote.executer(mission="test", telegram=True, profils=[profil])
        return resultat, envoi

    def test_minimum_ramene_au_nombre_de_matchs_du_jour(self):
        profil = {"cle": "jour", "nom": "J", "cote_min": 0.0, "cote_max": 1000.0, "nb_jambes_min": 12, "nb_jambes": 15}
        jambes = [{"id": f"P{i}", "raison": "r"} for i in range(1, 9)]
        reponses = [_msg_outil("collecter_donnees", {}), _msg_outil("voir_catalogue", {}),
                    _msg_outil("proposer_coupon", {"strategie": "s", "jambes": jambes}),
                    _msg_outil("envoyer_telegram", {})]
        resultat, envoi = self._executer(self._pool(8), reponses, profil)
        self.assertEqual(len(resultat["resultats_profils"][0]["selections"]), 8)  # 8 matchs -> 8 jambes
        envoi.assert_called_once()

    def test_le_nombre_minimal_de_jambes_est_impose(self):
        profil = {"cle": "jour", "nom": "J", "cote_min": 0.0, "cote_max": 1000.0, "nb_jambes_min": 12, "nb_jambes": 15}
        jambes = [{"id": f"P{i}", "raison": "r"} for i in range(1, 4)]
        reponses = [_msg_outil("collecter_donnees", {}), _msg_outil("voir_catalogue", {}),
                    _msg_outil("proposer_coupon", {"strategie": "s", "jambes": jambes}),
                    _msg_outil("abandonner", {"raison": "trop peu de matchs"})]
        resultat, envoi = self._executer(self._pool(3), reponses, profil)
        # Phase 4 (07/11/2026) : le minimum du profil (12) est vérifié par Python : le coupon de 3 jambes est REFUSÉ (aucun coupon retenu)
        self.assertEqual(resultat["resultats_profils"], [])

    def test_premiere_abstention_refusee_puis_coupon_assoupli_avec_mention(self):
        """15/12/2026 : 1re abstention refusée, règles assouplies (jusqu'à 2 jambes de cote >= 1.6), coupon accepté et signalé sur Telegram."""
        profil = {"cle": "jour", "nom": "J", "cote_min": 0.0, "cote_max": 1000.0, "nb_jambes_min": 3, "nb_jambes": 5, "max_jambes_cote_haute": 1, "cote_haute_seuil": 1.6}
        pool = {f"M{i} vs A{i}": [{"match": f"M{i} vs A{i}", "pick": _pick("Total", "Total (2.5)", "Over", 1.7)}] for i in range(3)}
        trois = [{"id": f"P{i}", "raison": "r"} for i in range(1, 4)]
        reponses = [_msg_outil("collecter_donnees", {}), _msg_outil("voir_catalogue", {}),
                    _msg_outil("proposer_coupon", {"strategie": "abstention", "jambes": []}),
                    _msg_outil("proposer_coupon", {"strategie": "assoupli", "jambes": trois}),   # 3 jambes de cote 1.7 : refusé (même assoupli : maximum 2)
                    _msg_outil("proposer_coupon", {"strategie": "assoupli", "jambes": trois[:2]}),   # 2 jambes de cote 1.7 : accepté seulement grâce à l'assouplissement
                    _msg_outil("envoyer_telegram", {})]
        profil["nb_jambes_min"] = 2
        resultat, envoi = self._executer(pool, reponses, profil)
        sel = resultat["resultats_profils"][0]["selections"]
        self.assertEqual(len(sel), 2)
        textes = envoi.call_args.args[0]
        self.assertIn("règles assouplies", textes[0])

    def test_abstention_n_envoie_aucun_message_telegram(self):
        profil = {"cle": "jour", "nom": "J", "cote_min": 0.0, "cote_max": 1000.0, "nb_jambes_min": 2, "nb_jambes": 5}
        reponses = [_msg_outil("collecter_donnees", {}), _msg_outil("voir_catalogue", {}),
                    _msg_outil("proposer_coupon", {"strategie": "rien de défendable", "jambes": []}),
                    _msg_outil("proposer_coupon", {"strategie": "rien de défendable", "jambes": []}),   # 1re abstention refusée (assouplissement), 2e acceptée
                    _msg_outil("envoyer_telegram", {})]
        resultat, envoi = self._executer(self._pool(3), reponses, profil)
        envoi.assert_not_called()
        self.assertFalse(resultat["envoye"])


class TestAucunRepli(unittest.TestCase):
    """07/11/2026 (demande du propriétaire : « aucun repli, laisse les modèles travailler indépendamment ») : un modèle qui échoue fait échouer le run avec sa vraie cause ;
    jamais de bascule vers Groq, Gemini, des modèles gratuits ou un autre modèle. Seules les relances du MÊME fournisseur sont permises (429, 5xx, délai, max_tokens sur 402)."""

    def setUp(self):
        pilote._secours.update(actif=False, choix=None, cause_principale=None)
        self.env = mock.patch.dict(os.environ, {"GROQ_API_KEY": "g", "GEMINI_API_KEY": "gm", "OPENROUTER_API_KEY": "o", "UTILISER_OPENROUTER": "1",
                                                "OPENROUTER_MODELES": "gratuit/modele:free"})
        self.env.start()
        self.addCleanup(self.env.stop)
        self.addCleanup(lambda: pilote._secours.update(actif=False, choix=None, cause_principale=None))

    @staticmethod
    def _reponse(code, corps=None):
        r = mock.Mock(status_code=code, content=b"x", text=json.dumps(corps or {}))
        r.json.return_value = corps or {}
        return r

    OK = {"choices": [{"message": {"role": "assistant", "content": "ok"}}], "usage": {"total_tokens": 5}}

    def test_deepseek_solde_epuise_aucun_repli_l_erreur_remonte(self):
        appels = []

        def poster(url, **kw):
            appels.append(url)
            return self._reponse(402, {"error": {"message": "Insufficient Balance"}})
        with self.assertRaises(RuntimeError) as ctx:
            pilote._appel_api("cle", [{"role": "user", "content": "x"}], 4096, poster=poster, pause=lambda s: None)
        self.assertIn("402", str(ctx.exception))
        self.assertTrue(all("api.deepseek.com" in u for u in appels))               # AUCUN appel vers OpenRouter, Groq ou Gemini
        self.assertFalse(pilote._secours["actif"])
        self.assertIn("402", pilote._secours["cause_principale"])                    # la vraie cause est conservée

    def test_un_seul_fournisseur_jamais_de_chaine(self):
        self.assertEqual(pilote._fournisseurs_secours(), [])                          # pilote DeepSeek : l'API officielle seule, même avec toutes les clés présentes
        with mock.patch.dict(os.environ, {"PILOTE_MODELE": "openai/gpt-6.1-sol"}):
            courses = pilote._fournisseurs_secours()
            self.assertEqual([(c[0], c[3]) for c in courses], [("OpenRouter", "openai/gpt-6.1-sol")])
            self.assertTrue(pilote._secours_d_emblee())
        with mock.patch.object(pilote, "FOURNISSEUR_PRINCIPAL", "openrouter"):
            self.assertEqual([c[3] for c in pilote._fournisseurs_secours()], [pilote.MODELE_OPENROUTER_DEEPSEEK])
        with mock.patch.dict(os.environ, {"PILOTE_MODELE": "openai/gpt-6.1-sol", "OPENROUTER_API_KEY": ""}):
            self.assertEqual(pilote._fournisseurs_secours(), [])                      # sans clé : rien (jamais un autre modèle)

    def test_modele_impose_en_echec_aucune_bascule_message_explicite(self):
        appels = []

        def poster(url, **kw):
            appels.append((url, kw["json"]["model"], kw["json"]["max_tokens"]))
            return self._reponse(400, {"error": {"message": "requête refusée"}})
        with mock.patch.dict(os.environ, {"PILOTE_MODELE": "openai/gpt-6.1-sol"}):
            pilote._secours.update(actif=True)
            with self.assertRaises(RuntimeError) as ctx:
                pilote._appel_api(None, [{"role": "user", "content": "x"}], 65536, poster=poster, pause=lambda s: None)
        self.assertEqual({(u, m) for u, m, _ in appels}, {("https://openrouter.ai/api/v1/chat/completions", "openai/gpt-6.1-sol")})
        message = str(ctx.exception)
        self.assertIn("openai/gpt-6.1-sol", message)
        self.assertIn("aucun repli", message)

    def test_402_credits_reduit_max_tokens_sur_le_meme_modele(self):
        tailles = []

        def poster(url, **kw):
            tailles.append(kw["json"]["max_tokens"])
            if kw["json"]["max_tokens"] > 20000:
                return self._reponse(402, {"error": {"message": "would exceed your available credits"}})
            return self._reponse(200, self.OK)
        with mock.patch.dict(os.environ, {"PILOTE_MODELE": "openai/gpt-6.1-sol"}):
            pilote._secours.update(actif=True)
            data, jetons = pilote._appel_api(None, [{"role": "user", "content": "x"}], 65536, poster=poster, pause=lambda s: None)
        self.assertEqual(data, self.OK)
        attendu = [pilote.MAX_TOKENS_SECOURS]
        while attendu[-1] > 20000:
            attendu.append(max(pilote.MAX_TOKENS_PLANCHER, attendu[-1] // 2))
        self.assertEqual(tailles, attendu)
        self.assertLessEqual(jetons, 20000)

    def test_402_s_arrete_au_plancher_de_max_tokens_sans_insister(self):
        tailles = []

        def poster(url, **kw):
            tailles.append(kw["json"]["max_tokens"])
            return self._reponse(402, {"error": {"message": "would exceed your available credits"}})
        with mock.patch.dict(os.environ, {"PILOTE_MODELE": "openai/gpt-6.1-sol"}):
            pilote._secours.update(actif=True)
            with self.assertRaisesRegex(RuntimeError, "402"):
                pilote._appel_api(None, [{"role": "user", "content": "x"}], 65536, poster=poster, pause=lambda s: None)
        self.assertEqual(min(tailles), pilote.MAX_TOKENS_PLANCHER)          # jamais en dessous du plancher
        self.assertEqual(tailles[-1], pilote.MAX_TOKENS_PLANCHER)
        self.assertEqual(tailles.count(pilote.MAX_TOKENS_PLANCHER), 1)      # un seul essai au plancher : échec immédiat

    def test_429_et_5xx_sont_relances_sur_le_meme_modele(self):
        reponses = [self._reponse(429, {}), self._reponse(503, {}), self._reponse(200, self.OK)]
        modeles = []

        def poster(url, **kw):
            modeles.append(kw["json"]["model"])
            return reponses.pop(0)
        with mock.patch.dict(os.environ, {"PILOTE_MODELE": "google/gemini-4-argon"}):
            pilote._secours.update(actif=True)
            data, _ = pilote._appel_api(None, [{"role": "user", "content": "x"}], 4096, poster=poster, pause=lambda s: None)
        self.assertEqual(data, self.OK)
        self.assertEqual(set(modeles), {"google/gemini-4-argon"})
        self.assertEqual(len(modeles), 3)

    def test_trop_d_echecs_sur_le_meme_fournisseur_l_erreur_remonte(self):
        with mock.patch.dict(os.environ, {"PILOTE_MODELE": "anthropic/claude-sonnet-5.5"}):
            pilote._secours.update(actif=True)
            with self.assertRaises(RuntimeError) as ctx:
                pilote._appel_api(None, [], 4096, poster=lambda url, **kw: self._reponse(500, {}), pause=lambda s: None)
        self.assertIn("anthropic/claude-sonnet-5.5", str(ctx.exception))

    def test_sans_aucun_fournisseur_erreur_claire(self):
        with mock.patch.dict(os.environ, {"PILOTE_MODELE": "", "OPENROUTER_API_KEY": ""}):
            pilote._secours.update(actif=True)
            with self.assertRaises(RuntimeError) as ctx:
                pilote._appel_api(None, [], 4096, poster=lambda url, **kw: self._reponse(200, self.OK))
        self.assertIn("aucun repli", str(ctx.exception))

    def test_openrouter_deepseek_par_defaut_des_le_debut_du_run(self):
        with mock.patch.object(pilote, "FOURNISSEUR_PRINCIPAL", "openrouter"):
            self.assertTrue(pilote._secours_d_emblee())
        with mock.patch.object(pilote, "FOURNISSEUR_PRINCIPAL", "deepseek"):
            self.assertFalse(pilote._secours_d_emblee())
        with mock.patch.object(pilote, "FOURNISSEUR_PRINCIPAL", "openrouter"), mock.patch.dict(os.environ, {"OPENROUTER_API_KEY": ""}):
            self.assertFalse(pilote._secours_d_emblee())


class TestRechercheWebDeepSeek(unittest.TestCase):
    """Recherche web et lecture de page DeepSeek (Search/Fetch du 17/10/2026) : lecture défensive des réponses."""

    class _Rep:
        def __init__(self, data):
            self._data = data

        def raise_for_status(self):
            pass

        def json(self):
            return self._data

    def test_recherche_lit_plusieurs_formes_de_reponse(self):
        appels = []

        def poster(url, headers=None, json=None, timeout=None):
            appels.append((url, headers, json))
            return self._Rep({"results": [{"title": "T1", "summary": "S1", "url": "http://a"},
                                          {"name": "T2", "snippet": "S2", "link": "http://b"}]})

        res = pilote.deepseek_recherche("Chelsea composition", "CLE", nombre=5, poster=poster)
        self.assertEqual(res[0], {"titre": "T1", "date": None, "extrait": "S1", "lien": "http://a"})
        self.assertEqual(res[1], {"titre": "T2", "date": None, "extrait": "S2", "lien": "http://b"})
        self.assertEqual(appels[0][0], pilote.URL_RECHERCHE_DEEPSEEK)
        self.assertEqual(appels[0][1]["Authorization"], "Bearer CLE")
        self.assertEqual(appels[0][2], {"query": "Chelsea composition", "count": 5})

    def test_requete_tronquee_a_128_caracteres(self):
        vu = {}

        def poster(url, headers=None, json=None, timeout=None):
            vu.update(json)
            return self._Rep({"results": []})

        pilote.deepseek_recherche("x" * 300, "CLE", poster=poster)
        self.assertEqual(len(vu["query"]), 128)

    def test_lecture_tronque_le_contenu(self):
        def poster(url, headers=None, json=None, timeout=None):
            return self._Rep({"data": {"title": "Page", "content": "a" * 10000}})

        res = pilote.deepseek_lecture("http://a", "CLE", poster=poster, max_caracteres=100)
        self.assertEqual(res["titre"], "Page")
        self.assertEqual(len(res["contenu"]), 100)

    def test_extrait_tronque_et_markdown_nettoye(self):
        def poster(url, headers=None, json=None, timeout=None):
            if url == pilote.URL_RECHERCHE_DEEPSEEK:
                return self._Rep({"results": [{"title": "T", "summary": "z" * 5000, "url": "http://a", "date": "2026-10-22"}]})
            return self._Rep({"title": "P", "content": "\\# Titre\\. Nom \\| Valeur \\(x\\)"})

        res = pilote.deepseek_recherche("q", "CLE", poster=poster)
        self.assertEqual(len(res[0]["extrait"]), pilote.MAX_CARACTERES_EXTRAIT)
        self.assertEqual(res[0]["date"], "2026-10-22")
        page = pilote.deepseek_lecture("http://a", "CLE", poster=poster)
        self.assertEqual(page["contenu"], "# Titre. Nom | Valeur (x)")


class TestJournalAgent(unittest.TestCase):
    def test_construire_journal_reprend_recherches_strategies_et_raisons(self):
        sel = {"match": "A vs B", "pick": {"marche": "Total", "selection": "Over", "cote": 1.5}, "raison_ia": "r" * 500}
        etat = {"journal_recherches": [{"requete": "q", "source": "deepseek", "resultats": []}],
                "journal_pages": [{"url": "http://a", "titre": "P", "caracteres": 10}],
                "strategies": {"c1": "prudent"},
                "resultats_profils": [{"profil": {"cle": "c1"}, "selections": [sel]}]}
        j = pilote.construire_journal(etat)
        self.assertEqual(j["recherches"][0]["requete"], "q")
        self.assertEqual(j["pages"][0]["url"], "http://a")
        self.assertEqual(j["strategies"], {"c1": "prudent"})
        self.assertEqual(j["raisons"]["c1"][0]["pari"], "Total → Over")
        self.assertEqual(len(j["raisons"]["c1"][0]["raison"]), 200)


def test_pilote_modele_impose_travaille_seul_sans_aucun_repli(monkeypatch):
    monkeypatch.setenv("OPENROUTER_API_KEY", "cle-or")
    monkeypatch.setenv("DEEPSEEK_API_KEY", "cle-ds")
    monkeypatch.setenv("GROQ_API_KEY", "g")
    monkeypatch.setenv("GEMINI_API_KEY", "gm")
    monkeypatch.setenv("PILOTE_MODELE", "openai/gpt-6.1-sol")
    courses = pilote._fournisseurs_secours()
    assert [c[3] for c in courses] == ["openai/gpt-6.1-sol"]   # le modèle demandé, et RIEN d'autre : ni gratuit, ni Groq, ni Gemini, ni DeepSeek
    assert pilote._secours_d_emblee() is True
    monkeypatch.delenv("PILOTE_MODELE")
    assert pilote._fournisseurs_secours() == []                # pilote DeepSeek : l'API officielle seule


def test_donnees_reprises_evitent_toute_collecte(monkeypatch):
    """--depuis-run avec le moteur agent : la collecte d'un run du jour est réutilisée, collecter_donnees n'est jamais appelé."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "cle-test")
    reponses = [_msg_outil("collecter_donnees", {}), _msg_outil("voir_catalogue", {}),
                _msg_outil("proposer_coupon", {"strategie": "s", "jambes": [{"id": "P1", "raison": "r"}]}),
                _msg_outil("envoyer_telegram", {})]
    with mock.patch.object(cd, "collecter_donnees", side_effect=AssertionError("pas de nouvelle collecte")), \
            mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_SIX_MATCHS), \
            mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True), \
            mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
        resultat = pilote.executer(telegram=False, profils=[PROFIL_1], donnees_reprises=DONNEES_FACTICES)
    assert resultat["donnees"] is DONNEES_FACTICES and resultat["resultats_profils"][0]["selections"]


def test_vote_final_remplace_un_coupon_du_pilote_par_celui_d_un_autre_modele(monkeypatch):
    """Intégration du vote : le pilote compose, un autre modèle propose un coupon plus probable pour la même bande ; Telegram reçoit le meilleur."""
    import ombre
    monkeypatch.setenv("DEEPSEEK_API_KEY", "cle-test")
    monkeypatch.setenv("MODELES_VOTE", "openai/gpt-6.1-sol")
    lignes = [v[0] for v in POOL_SIX_MATCHS.values()]
    fort = {"match": lignes[5]["match"], "pick": dict(lignes[5]["pick"], proba_modele_pct=90.0)}

    def faux_composer(pool, profils, catalogue, texte, modeles, **k):
        return [{"modele": modeles[0], "erreur": None, "tokens_entree": 10, "tokens_sortie": 1, "cout_usd": 0.01, "appels": 1,
                 "coupons": [{"profil": profils[0]["cle"], "dans_la_bande": True, "selections": [fort]}]}]

    reponses = [_msg_outil("collecter_donnees", {}), _msg_outil("voir_catalogue", {}),
                _msg_outil("proposer_coupon", {"strategie": "s", "jambes": [{"id": "P1", "raison": "r"}]}),
                _msg_outil("envoyer_telegram", {})]
    with mock.patch.object(cd, "collecter_donnees", return_value=None), \
            mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
            mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_SIX_MATCHS), \
            mock.patch.object(ombre, "composer_ombre", side_effect=faux_composer), \
            mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True) as envoi, \
            mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
        resultat = pilote.executer(telegram=True, profils=[PROFIL_1])

    assert resultat["resultats_profils"][0]["selections"][0]["match"] == fort["match"]
    assert fort["match"] in envoi.call_args.args[0][0]
    assert resultat["journal"]["vote"][0].startswith(f"{PROFIL_1['cle']} : openai/gpt-6.1-sol retenu")


def test_vote_final_en_echec_conserve_les_coupons_du_pilote(monkeypatch):
    import ombre
    monkeypatch.setenv("DEEPSEEK_API_KEY", "cle-test")
    monkeypatch.setenv("MODELES_VOTE", "openai/gpt-6.1-sol")
    reponses = [_msg_outil("collecter_donnees", {}), _msg_outil("voir_catalogue", {}),
                _msg_outil("proposer_coupon", {"strategie": "s", "jambes": [{"id": "P1", "raison": "r"}]}),
                _msg_outil("envoyer_telegram", {})]
    with mock.patch.object(cd, "collecter_donnees", return_value=None), \
            mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
            mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_SIX_MATCHS), \
            mock.patch.object(ombre, "composer_ombre", side_effect=RuntimeError("OpenRouter en panne")), \
            mock.patch.object(ae, "agent5_envoyer_coupons", return_value=True) as envoi, \
            mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
        resultat = pilote.executer(telegram=True, profils=[PROFIL_1])
    assert resultat["envoye"] and len(envoi.call_args.args[0]) == 1


def test_envoi_partiel_est_rapporte_par_le_pilote_et_non_relance(monkeypatch):
    """2 messages sur 3 partis : le résultat porte envoi_partiel pour que le run compte comme envoyé (anti-doublon du cron)."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "cle-test")
    reponses = [_msg_outil("collecter_donnees", {}), _msg_outil("voir_catalogue", {}),
                _msg_outil("proposer_coupon", {"strategie": "s", "jambes": [{"id": "P1", "raison": "r"}]}),
                _msg_outil("envoyer_telegram", {})]

    def envoi_partiel(textes):
        ae.DERNIER_ENVOI = (2, 3)
        return False

    with mock.patch.object(cd, "collecter_donnees", return_value=None), \
            mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
            mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_SIX_MATCHS), \
            mock.patch.object(ae, "agent5_envoyer_coupons", side_effect=envoi_partiel), \
            mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
        resultat = pilote.executer(telegram=True, profils=[PROFIL_1])
    assert resultat["envoye"] is False
    assert resultat["envoi_partiel"] == "2/3"
    assert resultat["journal"]["envoi_partiel"] == "2/3"


def test_echec_total_d_envoi_n_est_pas_un_envoi_partiel(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "cle-test")
    reponses = [_msg_outil("collecter_donnees", {}), _msg_outil("voir_catalogue", {}),
                _msg_outil("proposer_coupon", {"strategie": "s", "jambes": [{"id": "P1", "raison": "r"}]}),
                _msg_outil("envoyer_telegram", {})]

    def envoi_rate(textes):
        ae.DERNIER_ENVOI = (0, 3)
        return False

    with mock.patch.object(cd, "collecter_donnees", return_value=None), \
            mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(DONNEES_FACTICES))), \
            mock.patch.object(ae, "agent3_calcul_pool_candidats", return_value=POOL_SIX_MATCHS), \
            mock.patch.object(ae, "agent5_envoyer_coupons", side_effect=envoi_rate), \
            mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]):
        resultat = pilote.executer(telegram=True, profils=[PROFIL_1])
    assert resultat["envoye"] is False and not resultat["envoi_partiel"]


def test_collecte_vide_n_appelle_aucun_modele(monkeypatch):
    """06/11/2026 : zéro match avec marchés -> abandon immédiat, aucun appel IA, rien envoyé."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "cle-test")
    vide = dict(DONNEES_FACTICES, nb_matchs_demandes=0, nb_matchs_avec_marches=0, nb_marches_total=0)
    with mock.patch.object(cd, "collecter_donnees", return_value=None), \
            mock.patch("builtins.open", mock.mock_open(read_data=json.dumps(vide))), \
            mock.patch.object(ae, "agent5_envoyer_coupons") as envoi, \
            mock.patch.object(pilote, "_appel_api") as appel:
        resultat = pilote.executer(telegram=True, profils=[PROFIL_1])
    appel.assert_not_called()
    envoi.assert_not_called()
    assert resultat["envoye"] is False and "aucun match" in resultat["raison_abandon"]


def test_collecte_vide_reprise_n_appelle_aucun_modele(monkeypatch):
    monkeypatch.setenv("DEEPSEEK_API_KEY", "cle-test")
    vide = dict(DONNEES_FACTICES, nb_matchs_avec_marches=0)
    with mock.patch.object(pilote, "_appel_api") as appel:
        resultat = pilote.executer(telegram=True, profils=[PROFIL_1], donnees_reprises=vide)
    appel.assert_not_called()
    assert "aucun match" in resultat["raison_abandon"]


def test_collecte_qui_plante_laisse_l_agent_gerer(monkeypatch):
    """Si la collecte préalable lève une erreur, le déroulement habituel (l'IA voit l'erreur de l'outil) est conservé."""
    monkeypatch.setenv("DEEPSEEK_API_KEY", "cle-test")
    reponses = [_msg_outil("abandonner", {"raison": "collecte HS"})]
    with mock.patch.object(cd, "collecter_donnees", side_effect=RuntimeError("API HS")), \
            mock.patch.object(pilote, "_appel_api", side_effect=[(r, 65536) for r in reponses]) as appel:
        resultat = pilote.executer(telegram=True, profils=[PROFIL_1])
    assert appel.call_count == 1 and resultat["raison_abandon"] == "collecte HS"


def test_seuil_proba_min_lecture_robuste_et_zero_valide():
    """Phase 2 (06/11/2026) : SEUIL_PROBA_MIN illisible ne plante plus l'import ; 0 est une valeur valide."""
    lire = ae.lire_seuil_proba
    assert lire("0") == 0.0 and lire("65") == 65.0 and lire("65%") == 65.0 and lire(" 62,5 ") == 62.5
    assert lire(None) == 70.0 and lire("") == 70.0
    assert lire("abc") == 70.0 and lire("-5") == 70.0 and lire("150") == 70.0 and lire("nan") == 70.0
    assert lire("abc", defaut=55) == 55.0


def test_aucune_division_par_zero_avec_seuil_zero_ou_combo_vide(monkeypatch):
    monkeypatch.setattr(ae, "PROBA_MIN_FORTE", 0.0)
    assert ae._score_qualite_combo([]) == (0.0, 0.0, 0.0, 0)
    assert ae.selectionner_combo_cote_cible({}, 0, 2.0, 5.0) is None   # 0 jambe : ni division par zéro ni coupon


class TestAllegementDesAppels0811(unittest.TestCase):
    def test_aucune_limite_par_defaut(self):
        self.assertEqual(pilote.MAX_ETAPES, 0)
        self.assertEqual(pilote.MAX_RECHERCHES_WEB, 0)
        self.assertEqual(pilote.MAX_LECTURES_PAGE, 0)

    def test_prompt_annonce_l_absence_de_limite_de_recherche(self):
        prompt = pilote.construire_prompt_systeme([PROFIL])
        self.assertIn("aucune limite de recherches ni de pages lues", prompt)
        self.assertIn("rechercher_web", prompt)

    def test_effort_openrouter_high_par_defaut(self):
        self.assertEqual(pilote._effort_openrouter(), "high")

    def test_effort_openrouter_max_devient_high(self):
        with mock.patch.object(pilote, "EFFORT", "max"):
            self.assertEqual(pilote._effort_openrouter(), "high")
        with mock.patch.object(pilote, "EFFORT", "medium"):
            self.assertEqual(pilote._effort_openrouter(), "medium")


class TestAssouplissementExclutGainer(TestMinimumDeJambesAdaptatifEtAbstentionSansTelegram):
    def test_gainer_n_est_pas_assoupli_une_abstention_est_acceptee_d_emblee(self):
        """15/12/2026 : le niveau « risque » (Gainer) est exclu de l'assouplissement : sa première abstention est acceptée."""
        profil = {"cle": "jour", "nom": "G", "niveau_risque": "risque", "cote_min": 0.0, "cote_max": 1000.0, "nb_jambes_min": 2, "nb_jambes": 5}
        reponses = [_msg_outil("collecter_donnees", {}), _msg_outil("voir_catalogue", {}),
                    _msg_outil("proposer_coupon", {"strategie": "rien", "jambes": []}),
                    _msg_outil("envoyer_telegram", {})]
        resultat, _ = self._executer(self._pool(3), reponses, profil)
        self.assertEqual(len(resultat["resultats_profils"]), 1)
        self.assertEqual(resultat["resultats_profils"][0]["selections"], [])
