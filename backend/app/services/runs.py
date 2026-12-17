"""Exécution du pipeline depuis l'API. Même enchaînement que orchestrateur.py (collecte →
coupon(s) → rédaction IA → Telegram), mais déterministe (pas de LLM pilote) et avec chaque
étape enregistrée en base. L'envoi Telegram est optionnel et désactivé par défaut."""

import json
import os
from datetime import datetime, timezone


from app import config
from app.config import DOSSIER_DONNEES
from app.database import SessionLocal
from app.models import Run
from app.garde import cloturer_runs_interrompus  # noqa: F401 — déplacée dans app/garde.py (module léger), ré-exportée ici
from app.services import pipeline
from app.services.archives import archiver_run, telecharger_collecte
from app.services.persistance import enregistrer_collecte, enregistrer_coupons
from app.services.qualite_marches import qualite_marches
from app.services.budget import texte_couts_pour_detail
from app.services.statistiques import resume_pour_ia


def charger_collecte_du_jour(db, run_source_id, telecharger=telecharger_collecte):
    """Collecte d'un run précédent du JOUR (les cotes d'un autre jour sont périmées)."""
    source = db.get(Run, run_source_id)
    if source is None:
        raise ValueError(f"Run {run_source_id} introuvable")
    if source.lance_le.date() != datetime.now(timezone.utc).date():
        raise ValueError(f"Run {run_source_id} du {source.lance_le.date()} : cotes périmées, reprise refusée")
    print(f"♻️ Reprise de la collecte du run {run_source_id} (aucun appel aux API sportives)")
    return telecharger(db, source)


def _normaliser(texte):
    import re
    import unicodedata
    brut = unicodedata.normalize("NFKD", str(texte or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9 ]+", " ", brut)


def collecte_compatible(donnees, matchs_manuels):
    """La collecte d'un autre run peut-elle servir une sélection manuelle ? Sans sélection manuelle : oui. Sinon chaque match demandé (« A - B ») doit se retrouver dans
    la collecte : un mot significatif (4 lettres ou plus) de chaque équipe doit figurer dans les noms d'un même match collecté. Jamais de match substitué en silence."""
    demandes = [m.strip() for m in str(matchs_manuels or "").replace("\n", ",").split(",") if m.strip()]
    if not demandes:
        return True
    collectes = []
    for m in (donnees or {}).get("matchs", []):
        af, demande = m.get("api_football") or {}, m.get("match_demande") or {}
        collectes.append(_normaliser(f"{af.get('home_name') or demande.get('home') or ''} {af.get('away_name') or demande.get('away') or ''} "
                                     f"{demande.get('home') or ''} {demande.get('away') or ''}"))
    for demande in demandes:
        equipes = [e for e in demande.replace(" – ", " - ").split(" - ") if e.strip()]
        mots = [max((w for w in _normaliser(e).split() if len(w) >= 4), key=len, default="") for e in equipes]
        if not mots or not all(mots) or not any(all(mot in nom for mot in mots) for nom in collectes):
            return False
    return True


def derniere_collecte_reutilisable(db, run_exclu, matchs_manuels=None, telecharger=telecharger_collecte):
    """Collecte du JOUR la plus récente, avec au moins un match muni de marchés, compatible avec la sélection manuelle. (run_id, donnees) ou None."""
    aujourd_hui = datetime.now(timezone.utc).date()
    candidats = db.query(Run).filter(Run.id != run_exclu, Run.nb_matchs_avec_marches > 0).order_by(Run.id.desc()).limit(20).all()
    for source in candidats:
        if source.lance_le is None or source.lance_le.date() != aujourd_hui:
            continue
        try:
            donnees = telecharger(db, source)
        except Exception:
            continue
        if (donnees or {}).get("nb_matchs_avec_marches") and collecte_compatible(donnees, matchs_manuels):
            return source.id, donnees
    return None


def version_et_regles(profils, moteur="agent"):
    """Version du code et règles appliquées à ce run (07/11/2026) : sans cela, comparer des runs avant/après un changement de règle obligeait à deviner la règle d'après
    l'heure de lancement. Écrit dans le journal de l'agent (runs.detail). Ne lève jamais."""
    try:
        import agent_strategie as st
        return {"commit": (os.getenv("GITHUB_SHA") or "")[:7] or None, "moteur": moteur, "modele": (os.getenv("PILOTE_MODELE") or "deepseek (API officielle)"),
                "profils": {p.get("cle"): {"jambes": [p.get("nb_jambes_min"), p.get("nb_jambes")],
                                           "bande_cote": [p.get("cote_totale_min"), p.get("cote_totale_max")],
                                           "plafond_coupons_par_match": p.get("max_coupons_par_match"),
                                           "match_repete": bool(p.get("match_repete_autorise"))} for p in (profils or [])},
                "remplissage": {"cote_max": st.COTE_JAMBE_REMPLISSAGE, "max_par_coupon": st.MAX_JAMBES_REMPLISSAGE},
                "plancher_jambe": st.COTE_MIN_JAMBE_AGENT, "plancher_cote_totale": st.COTE_TOTALE_MIN_COUPON,
                "collecte_reutilisee_du_run": os.getenv("DEPUIS_RUN") or None}
    except Exception as e:
        return {"erreur": str(e)[:100]}


def _quota_api_football_epuise(cd):
    return bool(getattr(cd, "QUOTA_API_FOOTBALL_EPUISE", False))


def _couts_du_fichier():
    """Texte « | COUTS_AGENT {...} » des coûts écrits par l'agent pour ce job, ou vide. Ne lève jamais."""
    try:
        from app.services.budget import couts_depuis_fichier
        pipeline.modules()
        import budget_ia
        return texte_couts_pour_detail(couts_depuis_fichier(budget_ia.lire_couts()))
    except Exception:
        return ""


def executer_run(run_id, envoyer_telegram=False, rediger=True, depuis_run=None, moteur="central",
                 profils_personnalises=None, ignorer_diversite_croisee=False):
    """moteur="central" (OFFICIEL depuis le 11/10/2026, demande explicite : remplacer
    "deterministe" par le moteur le plus récemment construit — moteur_central/, confirmé par
    audit de code, pas deviné du nom) : collecte -> pool bet_agent + comparaison moteur/ ->
    arbitrage par marché (moteur_central.choix_moteur, sur l'historique hist_cotes JUGÉ) ->
    sélection moteur_central.selection (probabilité maximale, 2 à 5 jambes) -> rédaction LLM du
    texte final uniquement (voir backend/app/services/moteur_central_run.py). AUCUN repli
    silencieux : un échec ou une impossibilité de composer lève une exception, remonte jusqu'à
    ce bloc try/except ci-dessous qui clôture le run en "erreur" avec le détail exact — jamais
    une bascule automatique vers "deterministe" ou "agent" (demande explicite). Validation de
    production INCOMPLÈTE à ce jour (voir docs/bascule_moteur_central.md : arbitrage
    choix_moteur non exercé en pratique car hist_cotes n'a aucune ligne jugée, moteur/ validé
    sur 1/20 combinaisons championnat×saison seulement, aucun backtest de la sortie propre de
    moteur_central) — bascule préparée ET choisie explicitement malgré ces limites connues,
    jamais affirmée comme sans risque.

    moteur="deterministe" (officiel du 03/10/2026 au 11/10/2026) : collecte -> calcul Python ->
    composition automatique Monte Carlo (Python choisit SEUL les paris, voir ae.
    UTILISER_STRATEGE_IA=false par défaut) -> rédaction LLM du texte final uniquement. Seul
    moteur supportant --depuis-run (reprise d'une collecte archivée). Reste disponible,
    sélectionnable explicitement.
    moteur="agent" : agent pilote DeepSeek autonome, décide lui-même quand collecter, chercher
    du web, proposer/rédiger/envoyer (bet_agent/agent_pilote.py) — choisit aussi les paris
    lui-même, pas seulement la rédaction. Officiel du 30/09 au 03/10/2026, reste disponible.

    profils_personnalises/ignorer_diversite_croisee (01/10/2026, run PONCTUEL demandé
    explicitement — n'affecte jamais le pipeline quotidien par défaut, qui garde ae.
    PROFILS_COUPON et la diversité croisée) : voir bet_agent.agent_pilote.executer. Sans effet
    pour moteur="central" (pas de profils configurables, voir moteur_central_run.py)."""
    db = SessionLocal()
    run = db.get(Run, run_id)
    donnees = None
    try:
        cd, ae, _ = pipeline.modules()
        pipeline.reinitialiser_caches(cd, ae)

        if moteur == "agent":
            # Reprise de collecte avec le moteur agent (06/11/2026) : la collecte archivée d'un run du JOUR est relue, l'agent ne
            # rappelle aucune API sportive ; le reste (catalogue, vetos, pilote) est identique.
            donnees_reprises = charger_collecte_du_jour(db, depuis_run) if depuis_run else None
            # Second modèle d'une comparaison (REUTILISER_COLLECTE, voir le workflow) : il relit la collecte du jour du premier — mêmes données, aucun appel API sportif.
            if donnees_reprises is None and os.getenv("REUTILISER_COLLECTE", "").strip() in ("1", "true", "oui"):
                precedente = derniere_collecte_reutilisable(db, run_id, os.getenv("MATCHS_MANUELS"))
                if precedente is not None:
                    print(f"♻️ Comparaison de modèles : réutilisation de la collecte du run {precedente[0]} (mêmes données que le premier modèle).")
                    donnees_reprises = precedente[1]
                else:
                    print("ℹ️ Aucune collecte du jour réutilisable : nouvelle collecte.")
            agent_pilote = pipeline.charger_agent_pilote()
            DOSSIER_DONNEES.mkdir(parents=True, exist_ok=True)
            cd.SORTIE_JSON = str(DOSSIER_DONNEES / f"collecte_run_{run_id}.json")
            # Bilan réel des coupons/catégories déjà jugés (demande explicite du 01/10/2026 :
            # "l'IA doit se souvenir du contexte") — prépendu à la mission par défaut de l'agent
            # pilote pour qu'il pèse ses choix du jour à la lumière des résultats réels passés,
            # pas seulement du catalogue du jour. None tant qu'aucun coupon n'est encore clos.
            bilan = resume_pour_ia(db)
            # Mémoire d'apprentissage (06/11/2026) : études des erreurs des jours précédents + fiabilité réelle glissante.
            try:
                from app.services.apprentissage import memoire_pour_prompt
                memoire = memoire_pour_prompt(db)
                bilan = "\n\n".join(x for x in (bilan, memoire) if x) or None
            except Exception as e:  # la mémoire ne doit jamais empêcher un run
                print(f"ℹ️ Mémoire d'apprentissage indisponible : {str(e)[:120]}")
            # Sans profils personnalisés : profils quotidiens de l'agent (trois profils de risque : prudent,
            # équilibré, risque, sans cote imposée, 07/11/2026) — jamais ae.PROFILS_COUPON (2-5 jambes), réservé au mode manuel.
            if profils_personnalises is None:
                profils_personnalises = ae.profils_agent_quotidien()
            options_reprise = {"donnees_reprises": donnees_reprises} if donnees_reprises is not None else {}
            # Plafond « un même pari dans un seul coupon par jour, tous runs confondus » (14/11/2026) : paris déjà pris par un autre run du jour.
            try:
                from app.services.paris_du_jour import paris_deja_pris
                paris_exclus = paris_deja_pris(db, run_id)
            except Exception as e:   # le plafond ne doit jamais empêcher un run
                paris_exclus = frozenset()
                print(f"ℹ️ Plafond des paris du jour indisponible : {str(e)[:120]}")
            if paris_exclus:
                print(f"🔒 {len(paris_exclus)} pari(s) déjà présents dans un coupon du jour d'un autre run : retirés du catalogue.")
                options_reprise["paris_exclus"] = paris_exclus
            resultat_agent = agent_pilote.executer(telegram=envoyer_telegram, profils=profils_personnalises,
                                                   ignorer_diversite_croisee=ignorer_diversite_croisee,
                                                   contexte_supplementaire=bilan, **options_reprise)
            # Quota API-Football épuisé (07/11/2026, runs 293/294/297/298 : 0 match, « succès » trompeur) : la collecte du jour déjà faite est réutilisée (aucun
            # appel sportif) ; sans collecte compatible le run échoue avec la VRAIE cause (job rouge + alerte Telegram), jamais « abandonné » en silence.
            collecte_vide = not (resultat_agent.get("donnees") or {}).get("nb_matchs_avec_marches")
            if (collecte_vide and not depuis_run and _quota_api_football_epuise(cd)
                    and not any(item["selections"] for item in (resultat_agent.get("resultats_profils") or []))):
                reutilisable = derniere_collecte_reutilisable(db, run_id, os.getenv("MATCHS_MANUELS"))
                if reutilisable is None:
                    raise RuntimeError("Quota journalier API-Football épuisé et aucune collecte du jour réutilisable pour cette sélection "
                                       "(relancer après la remise à zéro du quota ou avec depuis_run)")
                source_id, donnees_reprises = reutilisable
                print(f"♻️ Quota API-Football épuisé : réutilisation automatique de la collecte du run {source_id} (aucun appel sportif).")
                resultat_agent = agent_pilote.executer(telegram=envoyer_telegram, profils=profils_personnalises,
                                                       ignorer_diversite_croisee=ignorer_diversite_croisee,
                                                       contexte_supplementaire=bilan, donnees_reprises=donnees_reprises,
                                                       **({"paris_exclus": paris_exclus} if paris_exclus else {}))
            donnees = resultat_agent.get("donnees")
            resultats = resultat_agent.get("resultats_profils") or []
            envoye = bool(resultat_agent.get("envoye"))
            partiel = bool(resultat_agent.get("envoi_partiel"))   # des coupons sont partis, pas tous : le run compte comme envoyé (anti-doublon)
            # Le coupon est DÉJÀ parti sur Telegram quand on arrive ici : on le note tout de suite.
            # Constat réel du 21/10/2026 (runs 176 et 177) : un plantage de la persistance de la
            # collecte (marche_id trop long) faisait perdre le coupon déjà envoyé (run en
            # "erreur", envoye_telegram faux, aucune jambe en base) et le garde-fou "un ticket par
            # jour" renvoyait un 2e coupon trois heures plus tard.
            if envoye or partiel:
                run.envoye_telegram = True
                db.commit()
            index = {}
            if donnees is not None:
                try:
                    index = enregistrer_collecte(db, run, donnees)
                    db.commit()
                except Exception as e:
                    db.rollback()
                    run = db.get(Run, run_id)
                    index = {}
                    print(f"   ⚠️ Collecte non enregistrée ({type(e).__name__}) — le coupon est quand même "
                          f"sauvegardé : {pipeline.masquer_secrets(str(e))[:150]}")
            if any(item["selections"] for item in resultats):
                enregistrer_coupons(db, run, resultats, index, textes=resultat_agent.get("textes"))
                run.envoye_telegram = envoye or partiel
                run.statut = "termine"
                # Journal de l'agent (recherches web, pages lues, stratégie et raison de chaque jambe) : enregistré dans
                # runs.detail, colonne texte déjà existante (aucune modification du schéma).
                journal = resultat_agent.get("journal")
                if journal is not None:
                    journal = dict(journal, version=version_et_regles(profils_personnalises, moteur))
                if journal and (journal.get("recherches") or journal.get("pages") or journal.get("raisons") or journal.get("couts")):
                    texte_journal = json.dumps(journal, ensure_ascii=False, separators=(",", ":"))
                    if len(texte_journal) > 30000:  # jamais un JSON tronqué : on retire les raisons détaillées
                        texte_journal = json.dumps(dict(journal, raisons={}), ensure_ascii=False, separators=(",", ":"))
                    run.detail = "JOURNAL_AGENT " + texte_journal
                db.commit()
            else:
                run.statut = "abandonne"
                run.detail = (resultat_agent.get("raison_abandon") or resultat_agent.get("arret")
                              or "Agent pilote : aucune sélection retenue.")
                run.detail = (run.detail[:1500] + texte_couts_pour_detail(resultat_agent.get("couts")))   # une dépense n'est jamais perdue
            # Capture de TOUS les paris candidats (17/12/2026) : le statut du run est commité d'abord, la capture ne peut plus rien emporter avec elle.
            db.commit()
            try:
                from app.services.capture_historique import capturer_run_agent
                n_captures = capturer_run_agent(db, run, donnees, ae)
                print(f"   📸 [Capture historique] {n_captures} pari(s) candidat(s) enregistré(s) pour jugement après les matchs.")
            except Exception as e:   # jamais faire échouer le vrai run pour une capture
                db.rollback()
                print(f"   ⚠️ Capture historique indisponible ({pipeline.masquer_secrets(str(e))[:150]}).")
            return

        if moteur == "central" and depuis_run:
            raise ValueError("--depuis-run n'est pas encore supporté avec moteur=\"central\" "
                             "(non exercé par cette mission, jamais deviné) — utiliser "
                             "moteur=\"deterministe\" pour reprendre une collecte archivée.")

        if depuis_run:
            donnees = charger_collecte_du_jour(db, depuis_run)
        else:
            DOSSIER_DONNEES.mkdir(parents=True, exist_ok=True)
            sortie = DOSSIER_DONNEES / f"collecte_run_{run_id}.json"
            cd.SORTIE_JSON = str(sortie)
            cd.collecter_donnees()
            with open(sortie, encoding="utf-8") as f:
                donnees = json.load(f)
        index = enregistrer_collecte(db, run, donnees)
        db.commit()

        if not donnees.get("nb_matchs_avec_marches"):
            run.statut, run.detail = "abandonne", "Aucun match avec marchés 1xBet exploitables."
            return

        if moteur == "central":
            # AUCUN repli vers "deterministe"/"agent" : une exception ici remonte telle quelle
            # jusqu'au bloc except ci-dessous (demande explicite du 11/10/2026, instruction 4 —
            # "ne jamais basculer silencieusement").
            from app.services.moteur_central_run import executer_moteur_central

            resultats = executer_moteur_central(db, donnees, ae, profils=profils_personnalises)   # trois profils de risque si fournis (07/11/2026)
            textes = ae.agent4_rediger_coupons(resultats) if rediger else None
            enregistrer_coupons(db, run, resultats, index, textes=textes)
            if envoyer_telegram and textes:
                run.envoye_telegram = bool(ae.agent5_envoyer_coupons(textes))
            run.statut = "termine"
            db.commit()
            return

        # Agent 3.5 (raisonnement IA, pas un calcul de plus) : vrais taux de réussite mesurés
        # par marché sur les paris déjà jugés — voir ae.agent35_validation_ia.
        resultats = ae.generer_coupons(donnees, qualite_marches=qualite_marches(db), profils=profils_personnalises)   # idem : moteur déterministe à trois profils
        if not any(item["selections"] for item in resultats):
            run.statut, run.detail = "abandonne", "Aucun profil n'a trouvé de sélection valable."
            return

        textes = ae.agent4_rediger_coupons(resultats) if rediger else None
        enregistrer_coupons(db, run, resultats, index, textes=textes)
        if envoyer_telegram and textes:
            run.envoye_telegram = bool(ae.agent5_envoyer_coupons(textes))
        run.statut = "termine"
        # Incident réel du 10/10/2026 (run 129) : un coupon RÉELLEMENT envoyé sur Telegram a
        # disparu sans trace de la base parce qu'une erreur SQL dans un bloc purement
        # informatif plus bas (capture historique) a empoisonné la transaction encore ouverte,
        # faisant échouer le commit final qui aurait dû enregistrer ce coupon déjà envoyé. Le
        # coupon et le statut du run — déjà corrects et définitifs à ce point — sont donc
        # commités IMMÉDIATEMENT, avant tout bloc optionnel/informatif ci-dessous : leur échec
        # éventuel (et le rollback qu'il impose, voir plus bas) ne peut alors plus jamais
        # remonter jusqu'ici et effacer un coupon déjà envoyé.
        db.commit()

        # Comparaison PARALLÈLE bet_agent/moteur (10/10/2026, demande explicite : "faire
        # fonctionner le nouveau moteur en parallèle... sans modifier le coupon Telegram") —
        # désactivée par défaut (MOTEUR_COMPARAISON_ACTIVE), UNIQUEMENT journalisée, jamais
        # utilisée pour la sélection (déjà figée ci-dessus) ni pour envoyer_telegram (déjà
        # fait). Un recalcul séparé du pool (au lieu de réutiliser celui de generer_coupons)
        # pour ne RIEN changer au chemin existant — un échec ici ne doit jamais faire échouer
        # le run réel.
        pool_comparaison, comparaison = None, None
        if os.getenv("MOTEUR_COMPARAISON_ACTIVE", "").lower() in ("1", "true", "oui", "yes"):
            try:
                from app.services.comparaison_moteurs import comparer_candidats

                pool_comparaison = ae.agent3_calcul_pool_candidats(donnees)
                comparaison = comparer_candidats(db, pool_comparaison)
                disponibles = [c for c in comparaison if c["proba_moteur_pct"] is not None]
                print(f"\n   🔬 [Comparaison parallèle moteur] {len(comparaison)} candidat(s) comparé(s), "
                      f"{len(disponibles)} avec une prédiction moteur disponible.")
                for c in disponibles[:10]:
                    print(f"      {c['match']} — {c['marche_bet_agent']} {c['selection']} : "
                          f"bet_agent={c['proba_bet_agent_pct']}% vs moteur={c['proba_moteur_pct']}% "
                          f"({c['modele_moteur']}, {c['calibration']}) — {c['decision_moteur']}")
            except Exception as e:  # jamais faire échouer le vrai run pour une comparaison
                print(f"   ⚠️ Comparaison parallèle moteur indisponible ({pipeline.masquer_secrets(str(e))[:150]}).")
                # Incident réel du 10/10/2026 (run 129) : sans ce rollback, une erreur SQL ici
                # laisse la session dans l'état "transaction avortée" (Postgres l'exige après
                # toute erreur) — TOUT ce qui suit dans la même transaction échoue en cascade, y
                # compris le commit final qui enregistre le coupon déjà envoyé sur Telegram.
                # Un échec purement informatif ne doit jamais emporter la persistance réelle.
                db.rollback()

        # Capture PROSPECTIVE des cotes dans hist_cotes (10/10/2026, demande explicite :
        # "rendre possible une vraie mesure future du ROI... Implémente uniquement la capture
        # prospective des cotes") — à CHAQUE run réel, jamais derrière un indicateur (contrairement
        # à la comparaison ci-dessus, qui reste simplement journalisée) : ne modifie jamais la
        # sélection/les probabilités/la calibration déjà figées plus haut, écrit seulement des
        # lignes supplémentaires. Un échec ici ne doit jamais faire échouer le run réel.
        pool_central = pool_comparaison
        try:
            from app.services.capture_historique import capturer_predictions

            pool_central = pool_central if pool_central is not None else ae.agent3_calcul_pool_candidats(donnees)
            n_captures = capturer_predictions(db, run, pool_central, comparaison=comparaison)
            print(f"   📸 [Capture historique] {n_captures} cote(s) réelle(s) capturée(s) dans hist_cotes.")
        except Exception as e:  # jamais faire échouer le vrai run pour une capture
            print(f"   ⚠️ Capture historique indisponible ({pipeline.masquer_secrets(str(e))[:150]}).")
            # Même raison que ci-dessus (incident réel du 10/10/2026, run 129) : une erreur SQL
            # non suivie d'un rollback ici a fait échouer le commit final qui enregistre le
            # coupon déjà envoyé sur Telegram — aucune trace du coupon en base malgré l'envoi
            # réel. Ce rollback isole cet échec purement informatif de la persistance réelle.
            db.rollback()

        # Moteur CENTRAL, mode SHADOW (10/10/2026, demande explicite : "le moteur central
        # calcule ses décisions mais n'envoie rien et ne modifie pas le coupon Telegram") —
        # désactivé par défaut (MOTEUR_CENTRAL_SHADOW), uniquement journalisé dans
        # hist_decisions_centrales. MOTEUR_CENTRAL_ACTIVE (moteur_central/config.py) reste
        # false : aucun chemin de ce bloc ne peut encore piloter la sélection/Telegram
        # ci-dessus (déjà figées et envoyées avant ce point). Un échec ici ne doit jamais
        # faire échouer le run réel.
        if os.getenv("MOTEUR_CENTRAL_SHADOW", "").lower() in ("1", "true", "oui", "yes"):
            try:
                from app.services.comparaison_moteurs import comparer_candidats
                from app.services.decision_centrale import calculer_et_journaliser_shadow

                pool_central = pool_central if pool_central is not None else ae.agent3_calcul_pool_candidats(donnees)
                comparaison_central = comparaison if comparaison is not None else comparer_candidats(db, pool_central)
                ligne = calculer_et_journaliser_shadow(db, run, pool_central, comparaison_central)
                print(f"   🧭 [Moteur central — shadow] bet_agent={ligne.coupon_bet_agent['nb_jambes'] if ligne.coupon_bet_agent['genere'] else 'non généré'} "
                      f"jambe(s), moteur={ligne.coupon_moteur['nb_jambes'] if ligne.coupon_moteur['genere'] else 'non généré'} "
                      f"jambe(s), central={ligne.coupon_central['nb_jambes'] if ligne.coupon_central['genere'] else 'non généré'} "
                      f"jambe(s) (purement informatif, jamais envoyé).")
            except Exception as e:  # jamais faire échouer le vrai run pour le shadow
                print(f"   ⚠️ Moteur central (shadow) indisponible ({pipeline.masquer_secrets(str(e))[:150]}).")
                # Même raison que les deux blocs précédents (incident réel du 10/10/2026, run
                # 129) : isole cet échec purement informatif de la persistance réelle du coupon.
                db.rollback()
    except Exception as e:
        db.rollback()
        run = db.get(Run, run_id)
        # Phase 4 : le run reste en « erreur » (l'erreur n'est jamais masquée) ET la dépense déjà faite est conservée : les coûts écrits au fil de
        # l'eau par l'agent (COUTS_FICHIER) sont ajoutés au détail, sinon le plafond journalier ignorerait un run planté après avoir payé.
        texte_erreur = pipeline.masquer_secrets(f"{type(e).__name__}: {e}")
        run.statut = "erreur"
        if run.envoye_telegram:   # coupons DÉJÀ partis : on le dit dans le détail (alerte, audit) ; le run reste compté comme envoyé
            texte_erreur = "[APRES_ENVOI] " + texte_erreur
        run.detail = texte_erreur[:1500] + _couts_du_fichier()
    finally:
        run.termine_le = datetime.now(timezone.utc)
        db.commit()
        if donnees is not None:
            try:
                archiver_run(db, run, donnees)
            except Exception as e:  # l'archivage ne doit jamais faire échouer un run
                print(f"   ⚠️ Archivage impossible : {pipeline.masquer_secrets(str(e))[:150]}")
        db.close()
