"""
Agent 6 — VÉRIFICATION DES RÉSULTATS. Bibliothèque de fonctions pures (récupération des
scores/statistiques réels, jugement de chaque jambe gagnée/perdue/remboursée) appelée par
backend/app/services/verification.py (verifier_jambes), qui lit les jambes "en_attente" en
base Postgres/SQLite et persiste le verdict — ce module ne fait plus lui-même aucune
lecture/écriture de fichier ni d'envoi Telegram (ancien point d'entrée CLI, basé sur
ticket_du_jour.json, retiré le 03/10/2026 : remplacé par `python -m app.taches verifier`,
seul appelé par .github/workflows/verification-resultats.yml).

Ne rejuge JAMAIS un chiffre du ticket original (cote, marché, sélection) — les recopie
tels quels, ne fait que comparer au score/à la statistique réelle.
"""

import os
import re
import requests
import urllib3
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from unidecode import unidecode
from rapidfuzz import fuzz

import sys as _sys
_racine_depot = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
if _racine_depot not in _sys.path:
    _sys.path.insert(0, _racine_depot)
from moteur.modeles import marches as _marches  # noqa: E402  (règle de règlement partagée avec le calcul des probabilités)

# Voir collecte_donnees.py pour le détail : OddsPapi est intercepté par un boîtier réseau
# (Fortinet) qui re-signe son certificat avec une CA non reconnue — désactivé uniquement
# pour ce domaine précis (déjà intercepté de toute façon), jamais pour Telegram.

load_dotenv("envi.local")

# Vérification du certificat OddsPapi : ACTIVE par défaut (GitHub Actions, serveur, PC).
# ODDSPAPI_SSL_NON_VERIFIE=true seulement sur un réseau qui intercepte le certificat (boîtier
# Fortinet constaté sur l'ancien environnement Termux) — jamais pour les autres APIs.
VERIFIER_SSL_ODDSPAPI = os.getenv("ODDSPAPI_SSL_NON_VERIFIE", "").lower() not in ("1", "true", "oui")
if not VERIFIER_SSL_ODDSPAPI:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

ODDSPAPI_KEY = os.getenv("ODDSPAPI_KEY")
from fournisseurs import oddspapi_actif  # noqa: E402

# Corners/cartons/fautes/tirs/hors-jeux : OddsPapi /v4/scores ne renvoie QUE les buts —
# longtemps non vérifiables du tout (constaté le 03/10/2026 : 442 jambes sur 809, 55% de la
# base, "non_verifiable" pour cette seule raison). API-Football expose ces statistiques
# finales via /fixtures/statistics (même endpoint déjà utilisé par collecte_donnees.py pour
# les stats PRÉ-match, recuperer_stats_10_derniers_matchs) — réutilisé ici POST-match pour
# juger ces marchés au lieu de les abandonner. Catégorie -> nom du type de statistique
# API-Football (voir collecte_donnees._valeur_stat).
STAT_API_FOOTBALL_PAR_CATEGORIE = {
    "Total Corners": "Corner Kicks", "Handicap Corners": "Corner Kicks",
    "Total Cartons": "Yellow Cards", "Handicap Cartons": "Yellow Cards",
    "Total Cartons (tous)": "Cards",
    "Corners 1X2": "Corner Kicks", "Corners Double Chance": "Corner Kicks", "Pair/Impair Corners": "Corner Kicks",        # onglet « Cards » de 1xBet : jaunes + rouges (voir collecte_donnees._valeur_stat)
    "Total Cartons Équipe 1": "Yellow Cards", "Total Cartons Équipe 2": "Yellow Cards",
    "Total Fautes": "Fouls", "Handicap Fautes": "Fouls",
    "Total Tirs": "Total Shots", "Handicap Tirs": "Total Shots",
    "Total Tirs Cadrés": "Shots on Goal", "Handicap Tirs Cadrés": "Shots on Goal",
    "Total Hors-jeux": "Offsides", "Handicap Hors-jeux": "Offsides",
    # Totaux par équipe (ajoutés le 22/10/2026)
    "Total Corners Équipe 1": "Corner Kicks", "Total Corners Équipe 2": "Corner Kicks",
    "Total Fautes Équipe 1": "Fouls", "Total Fautes Équipe 2": "Fouls",
    "Total Tirs Équipe 1": "Total Shots", "Total Tirs Équipe 2": "Total Shots",
    "Total Tirs Cadrés Équipe 1": "Shots on Goal", "Total Tirs Cadrés Équipe 2": "Shots on Goal",
    "Total Hors-jeux Équipe 1": "Offsides", "Total Hors-jeux Équipe 2": "Offsides",
}

# Suivi EN DIRECT (demande explicite du 01/10/2026, pendant un match réel suivi manuellement
# par l'utilisateur : "on trouve pas un endpoint sur api football en match live") — statuts
# API-Football (fixture.status.short) considérés comme un match EN COURS, ni pas commencé
# ("NS") ni terminé ("FT"/"AET"/"PEN"/"PST"/"CANC"/"ABD"/"AWD"/"WO"/"TBD").
STATUTS_EN_DIRECT = ("1H", "HT", "2H", "ET", "BT", "P", "INT", "LIVE")

# Statuts "terminaux mais non réglables normalement" (fixture.status.short, API-Football) —
# demande explicite du 10/10/2026 (audit global) : avant ce correctif, seul "FT" strict était
# traité, tout le reste (y compris AET/PEN pourtant bien terminés, et PST/CANC/ABD/SUSP/INT)
# restait "pas_termine" indéfiniment, biaisant silencieusement tout calcul futur de ROI vers
# les seuls matchs sans incident.
# PST (reporté avant coup d'envoi), CANC (annulé), ABD (abandonné en cours) : le match n'a
# jamais été mené à son terme réglementaire -> remboursement (convention standard du secteur,
# pas une invention), jamais un score deviné.
STATUTS_ANNULES = ("PST", "CANC", "ABD")
# SUSP (suspendu), INT (interrompu) : PEUT encore reprendre -> ni gagné/perdu/remboursé tant
# que le statut n'évolue pas. Sort de cet état uniquement via jambe_perimee() après un délai
# configurable, jamais par une hypothèse sur l'issue du match.
STATUTS_INDETERMINES_PROLONGES = ("SUSP", "INT")

# Délai (jours depuis le coup d'envoi prévu) au-delà duquel une jambe/cote encore sans verdict
# est explicitement marquée "perime" plutôt que de rester en_attente pour toujours (aucun
# mécanisme de ce type n'existait avant ce correctif). Configurable (DELAI_PEREMPTION_JOURS),
# jamais appliqué sans connaître le coup d'envoi réel.
DELAI_PEREMPTION_JOURS = int(os.getenv("DELAI_PEREMPTION_JOURS", "10"))
# Statistiques finales (corners, fautes, tirs, hors-jeux, cartons) : API-Football peut les publier
# après le coup de sifflet final ou ne pas les renvoyer au premier appel (constaté le 22/10/2026 :
# Lech Poznan–Sunderland, jambe « corners de Lech » classée non_verifiable définitivement dès le
# premier passage). Une jambe dont la statistique manque est donc REJUGÉE à chaque passage pendant
# ce délai (jours après le coup d'envoi) avant d'être classée non_verifiable.
DELAI_STATS_JOURS = int(os.getenv("DELAI_STATS_JOURS", "2"))


def jambe_perimee(coup_envoi, maintenant=None, delai_jours=None):
    """True si plus de `delai_jours` jours se sont écoulés depuis le coup d'envoi SANS verdict
    (match introuvable, suspendu/interrompu sans reprise...). Sans coup_envoi connu, renvoie
    TOUJOURS False — jamais une péremption devinée faute de date."""
    if coup_envoi is None:
        return False
    maintenant = maintenant or datetime.now(timezone.utc)
    if coup_envoi.tzinfo is None:
        coup_envoi = coup_envoi.replace(tzinfo=timezone.utc)
    delai = timedelta(days=delai_jours if delai_jours is not None else DELAI_PEREMPTION_JOURS)
    return maintenant - coup_envoi > delai


def recuperer_fixtures_du_jour():
    """Fenêtre large (-1 à +2 jours) pour ne jamais rater un match à cheval sur minuit UTC,
    même logique de sécurité que collecte_donnees.py."""
    if not oddspapi_actif():
        return {}  # aucun appel OddsPapi (défaut) : un match introuvable côté API-Football reste en attente
    date_from = (datetime.now(timezone.utc) - timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z")
    date_to = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%dT00:00:00Z")
    try:
        r = requests.get("https://api.oddspapi.io/v4/fixtures",
                          params={"apiKey": ODDSPAPI_KEY, "sportId": 10, "from": date_from, "to": date_to},
                          timeout=20, verify=VERIFIER_SSL_ODDSPAPI)
        if r.status_code != 200:
            # Un statut non-200 ici (ex: 429 quota OddsPapi épuisé) fait échouer le lookup pour
            # TOUTES les jambes en attente, qui apparaissent alors "pas_termine" même si les
            # matchs sont réellement finis — un print discret ici évite de confondre "quota
            # épuisé" avec "le match n'est pas fini" (constaté le 2026-09-26).
            print(f"⚠️ OddsPapi /v4/fixtures a répondu {r.status_code} ({r.text[:150]}) — "
                  f"impossible de vérifier les résultats à ce passage.")
            return {}
        return {fx["fixtureId"]: fx for fx in r.json()}
    except Exception as e:
        print(f"⚠️ Impossible de récupérer les fixtures OddsPapi : {e}")
        return {}


def recuperer_score(fixture_id):
    if not oddspapi_actif():
        return None
    try:
        r = requests.get("https://api.oddspapi.io/v4/scores",
                          params={"apiKey": ODDSPAPI_KEY, "fixtureId": fixture_id}, timeout=15, verify=VERIFIER_SSL_ODDSPAPI)
        if r.status_code != 200:
            return None
        periodes = r.json().get("scores", {}).get("periods", {})
        finale = periodes.get("fulltime") or periodes.get("result")
        if not finale:
            return None
        return finale.get("participant1Score"), finale.get("participant2Score")
    except Exception as e:
        print(f"⚠️ Erreur récupération score {fixture_id} : {e}")
        return None


def home_est_participant1(home_nom, p1_nom, p2_nom):
    h = unidecode(home_nom or "").lower()
    score_p1 = fuzz.token_set_ratio(h, unidecode(p1_nom or "").lower())
    score_p2 = fuzz.token_set_ratio(h, unidecode(p2_nom or "").lower())
    return score_p1 >= score_p2


# ============================================================
# REPLI API-FOOTBALL — quand OddsPapi est indisponible (quota journalier épuisé, 429, panne),
# retrouve le match PAR NOM D'ÉQUIPE (comme la collecte) au lieu du fixture_id OddsPapi, sur
# un quota totalement séparé. Constaté le 2026-09-26 : le quota OddsPapi (250 requêtes/jour)
# épuisé bloquait toute vérification de résultat, alors que les matchs étaient bel et bien
# terminés (confirmé via l'historique 1xBet de l'utilisateur).
# ============================================================

def dates_hors_fenetre(coups_envoi, maintenant=None, jours_coupons=()):
    """Dates (AAAA-MM-JJ, UTC) des coups d'envoi qui sortent de la fenêtre hier/aujourd'hui/demain de
    recuperer_fixtures_api_football : sans elles, un coupon du 31/10 jugé le 03/11 ne retrouvait jamais
    ses matchs (« pas_termine » à vie jusqu'à péremption)."""
    maintenant = maintenant or datetime.now(timezone.utc)
    fenetre = {(maintenant + timedelta(days=d)).strftime("%Y-%m-%d") for d in (-1, 0, 1)}
    dates = set()
    for ce in coups_envoi:
        if ce is None:
            continue
        if ce.tzinfo is None:
            ce = ce.replace(tzinfo=timezone.utc)
        jour = ce.astimezone(timezone.utc).strftime("%Y-%m-%d")
        if jour not in fenetre:
            dates.add(jour)
    # Matchs sans coup d'envoi en base (coupons enregistrés pendant une panne d'API-Football) : on retombe
    # sur le jour du coupon et les deux suivants, jamais « pas_termine » à vie faute de date.
    for jc in jours_coupons:
        if jc is None:
            continue
        debut = datetime.strptime(str(jc)[:10], "%Y-%m-%d")
        for delta in (0, 1, 2):
            jour = (debut + timedelta(days=delta)).strftime("%Y-%m-%d")
            if jour not in fenetre:
                dates.add(jour)
    return sorted(dates)


def recuperer_fixtures_api_football_du_jour(dates_supplementaires=()):
    import collecte_donnees as cd
    try:
        fixtures = cd.recuperer_fixtures_api_football()
    except Exception as e:
        print(f"⚠️ Repli API-Football impossible : {e}")
        fixtures = []
    for jour in dates_supplementaires:
        try:
            cd._respecter_rate_limit_api_football()
            r = cd.SESSION.get("https://v3.football.api-sports.io/fixtures",
                               headers={"x-apisports-key": cd.API_FOOTBALL_KEY},
                               params={"date": jour}, timeout=15)
            data = r.json()
            if data.get("errors"):
                raise RuntimeError(data["errors"])
            fixtures += data.get("response", [])
            print(f"   → +{len(data.get('response', []))} matchs API-Football du {jour} (hors fenêtre habituelle)")
        except Exception as e:
            print(f"⚠️ Fixtures API-Football du {jour} indisponibles : {e}")
    return fixtures


def _date_fixture(fx):
    brut = ((fx.get("fixture") or {}).get("date") or "").replace("Z", "+00:00")
    try:
        d = datetime.fromisoformat(brut)
    except ValueError:
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def trouver_fixture_api_football(home_nom, away_nom, fixtures_af, cd, coup_envoi=None):
    """Fuzzy-match par nom d'équipe (cd.score_paire_equipes, même seuil que la collecte) —
    le fixture API-Football le plus proche, ou None si aucun n'est fiable.
    coup_envoi (06/11/2026) : quand les MÊMES équipes jouent deux fois le même jour (match de jeunes à 13 h et match senior à 20 h,
    deux fixtures aux noms identiques), le fixture dont l'heure est la plus proche du coup d'envoi attendu l'emporte ; les heures
    d'OddsPapi n'étant pas toujours fiables, elle ne sert qu'à départager des noms à égalité (2 points près), jamais à écarter."""
    candidats = []
    for fx in fixtures_af:
        equipes = fx.get("teams") or {}
        score = cd.score_paire_equipes(home_nom, away_nom,
                                        (equipes.get("home") or {}).get("name"),
                                        (equipes.get("away") or {}).get("name"))
        if score > 0:
            candidats.append((score, fx))
    if not candidats:
        return None
    meilleur_score = max(s for s, _ in candidats)
    if meilleur_score < cd.SEUIL_MATCH_ACCEPTABLE:
        return None
    egaux = [fx for s, fx in candidats if s >= meilleur_score - 2]
    if coup_envoi is not None and len(egaux) > 1:
        cible = coup_envoi if coup_envoi.tzinfo else coup_envoi.replace(tzinfo=timezone.utc)
        datees = [(abs((_date_fixture(fx) - cible).total_seconds()), i, fx) for i, fx in enumerate(egaux) if _date_fixture(fx)]
        if datees:
            return min(datees, key=lambda t: (t[0], t[1]))[2]
    return egaux[0] if egaux else None


def score_reglementaire_api_football(fixture):
    """Score du temps RÉGLEMENTAIRE (90 minutes) — à utiliser pour TOUS les marchés gérés par
    ce module : aucune catégorie actuelle (grader_pick/grader_pick_stat) n'est un marché "y
    compris prolongation". Pour un match FT, `goals` EST déjà le score réglementaire. Pour un
    match AET/PEN, `goals` inclut la prolongation/les tirs au but — on lit alors explicitement
    `score.fulltime` (le score à l'issue des 90 minutes, tel que documenté par l'API-Football),
    JAMAIS `goals`, pour ne jamais régler un marché "90 minutes" sur un score qui inclut la
    prolongation. None si l'information n'est pas fournie (jamais inventé)."""
    statut = ((fixture.get("fixture") or {}).get("status") or {}).get("short")
    if statut == "FT":
        buts = fixture.get("goals") or {}
    elif statut in ("AET", "PEN"):
        buts = (fixture.get("score") or {}).get("fulltime") or {}
    else:
        return None
    if buts.get("home") is None or buts.get("away") is None:
        return None
    return buts["home"], buts["away"]


def trouver_score_api_football(home_nom, away_nom, fixtures_af, cd, coup_envoi=None):
    """Renvoie (etat, score) :
    - ("termine", (but_dom, but_ext)) : score du temps réglementaire, prêt à juger (FT, ou
      AET/PEN ramené aux 90 minutes via score_reglementaire_api_football).
    - ("annule", None) : match officiellement non mené à terme (voir STATUTS_ANNULES) ->
      remboursement, jamais un score deviné.
    - ("indetermine", None) : suspendu/interrompu (voir STATUTS_INDETERMINES_PROLONGES), peut
      encore reprendre -> ni gagné/perdu/remboursé (voir jambe_perimee pour la sortie de cet
      état après un délai).
    - ("pas_termine", None) : tout le reste (introuvable, pas commencé, en cours normalement,
      ou score réglementaire pas encore publié pour un FT/AET/PEN tout juste constaté)."""
    meilleur = trouver_fixture_api_football(home_nom, away_nom, fixtures_af, cd, coup_envoi)
    if not meilleur:
        return "pas_termine", None
    statut = ((meilleur.get("fixture") or {}).get("status") or {}).get("short")
    if statut in STATUTS_ANNULES:
        return "annule", None
    if statut in STATUTS_INDETERMINES_PROLONGES:
        return "indetermine", None
    score = score_reglementaire_api_football(meilleur)
    if score is None:
        return "pas_termine", None
    return "termine", score


def recuperer_statistiques_finales_api_football(fixture_id_af, domicile):
    """Stats finales (corners, cartons jaunes, fautes, tirs, hors-jeux) d'un match TERMINÉ —
    seule source disponible pour ces marchés, OddsPapi /v4/scores ne renvoie que les buts.
    Renvoie (bloc_stats_domicile, bloc_stats_exterieur), chacun à passer à cd._valeur_stat
    pour extraire une statistique précise. None si indisponible (quota API-Football épuisé,
    panne, statistiques pas suivies pour ce match/cette ligue) — jamais inventé."""
    import collecte_donnees as cd
    try:
        blocs = cd._appel_statistiques_fixture(fixture_id_af)
    except Exception as e:
        print(f"⚠️ Stats finales API-Football indisponibles (fixture {fixture_id_af}) : {e}")
        return None
    if len(blocs) != 2:
        return None
    b0, b1 = blocs
    nom0 = unidecode(((b0.get("team") or {}).get("name") or "").lower())
    nom1 = unidecode(((b1.get("team") or {}).get("name") or "").lower())
    d = unidecode((domicile or "").lower())
    score0, score1 = fuzz.token_set_ratio(d, nom0), fuzz.token_set_ratio(d, nom1)
    if score0 == score1:
        # Noms indiscernables : attribuer au hasard le bloc 0 au domicile inverserait corners/
        # cartons -> faux verdict possible. Mieux vaut "indisponible" que faux.
        return None
    bloc_dom, bloc_ext = (b0, b1) if score0 >= score1 else (b1, b0)
    return bloc_dom.get("statistics"), bloc_ext.get("statistics")


def grader_pick_stat(categorie, handicap, selection, valeur_domicile, valeur_exterieur):
    """Jugement des marchés corners/cartons/fautes/tirs/hors-jeux — mêmes règles que
    grader_pick (juger_total/juger_handicap), mais sur une statistique de fin de match
    (recuperer_statistiques_finales_api_football) au lieu des buts. None si la statistique
    est indisponible pour ce match (pas suivie par API-Football pour cette ligue — jamais
    inventée)."""
    if valeur_domicile is None or valeur_exterieur is None:
        return None
    if categorie == "Corners 1X2":                      # quelle équipe obtient le plus de corners (audit du 14/12/2026)
        return juger_resultat(selection, valeur_domicile, valeur_exterieur)
    if categorie == "Corners Double Chance":
        return juger_double_chance(selection, valeur_domicile, valeur_exterieur)
    if categorie == "Pair/Impair Corners":              # parité du total de corners du match
        return juger_pair_impair(selection, valeur_domicile, valeur_exterieur)
    if categorie.startswith("Total") and categorie.endswith(("Équipe 1", "Équipe 2")):
        valeur = valeur_domicile if categorie.endswith("1") else valeur_exterieur
        return juger_total(handicap, selection, valeur)
    if categorie.startswith("Total"):
        return juger_total(handicap, selection, valeur_domicile + valeur_exterieur)
    if categorie.startswith("Handicap"):
        return juger_handicap(handicap, selection, valeur_domicile, valeur_exterieur) if handicap is not None else None
    return None


def trouver_etat_live_api_football(home_nom, away_nom, fixtures_af, cd):
    """Comme trouver_score_api_football, mais pour un match EN COURS (ni pas commencé, ni
    terminé) : renvoie (but_domicile, but_exterieur, minute_ecoulee, statut_court) si le match
    est trouvé ET en direct (voir STATUTS_EN_DIRECT), sinon None. minute_ecoulee peut être None
    (mi-temps, interruption...) — ne JUGE RIEN de définitif : un appelant peut évaluer "si ça
    finissait maintenant" (grader_pick) à titre INFORMATIF, jamais persisté comme résultat
    final tant que le match n'est pas réellement terminé."""
    meilleur, meilleur_score = None, 0
    for fx in fixtures_af:
        equipes = fx.get("teams") or {}
        score = cd.score_paire_equipes(home_nom, away_nom,
                                        (equipes.get("home") or {}).get("name"),
                                        (equipes.get("away") or {}).get("name"))
        if score > meilleur_score:
            meilleur, meilleur_score = fx, score
    if not meilleur or meilleur_score < cd.SEUIL_MATCH_ACCEPTABLE:
        return None
    statut = (meilleur.get("fixture") or {}).get("status") or {}
    court = statut.get("short")
    if court not in STATUTS_EN_DIRECT:
        return None
    buts = meilleur.get("goals") or {}
    if buts.get("home") is None or buts.get("away") is None:
        return None
    return buts["home"], buts["away"], statut.get("elapsed"), court


# ============================================================
# JUGEMENT DE CHAQUE JAMBE — même logique que evaluer_marches, mais appliquée
# au score réel final plutôt qu'à une probabilité Poisson.
# ============================================================

def _est_ligne_quart(ligne):
    return abs(ligne * 4 - round(ligne * 4)) < 1e-9 and abs(ligne * 2 - round(ligne * 2)) > 1e-9


def _juger_ligne_quart(juger, ligne):
    """Ligne de quart (.25/.75) = deux demi-mises sur les lignes adjacentes (ligne ± 0.25), comme le modèle (proba_over,
    proba_handicap_couvert). Verdict net si les deux moitiés concordent (gagnées ou perdues). Moitié gagnée + moitié remboursée =
    « demi_gagne » (gain de (1+cote)/2) ; moitié perdue + moitié remboursée = « demi_perdu » (la moitié de la mise est perdue) ;
    toute autre combinaison -> None (non vérifiable), jamais un faux verdict."""
    bas, haut = juger(ligne - 0.25), juger(ligne + 0.25)
    if bas == haut and bas in ("gagne", "perdu"):
        return bas
    moities = {bas, haut}
    if moities == {"gagne", "push"}:
        return "demi_gagne"
    if moities == {"perdu", "push"}:
        return "demi_perdu"
    return None


def juger_total(handicap, selection, total):
    """total déjà calculé par l'appelant (buts du match entier, d'UNE SEULE équipe, ou toute
    autre statistique comparable — corners, cartons... voir grader_pick_stat) — générique
    depuis le 03/10/2026, pour être réutilisable au-delà des buts."""
    if handicap is None or total is None:
        return None
    if _est_ligne_quart(handicap):
        return _juger_ligne_quart(lambda l: juger_total(l, selection, total), handicap)
    if abs(total - handicap) < 1e-9:
        return "push"
    est_over = "over" in selection.lower()
    gagne = (total > handicap) if est_over else (total < handicap)
    return "gagne" if gagne else "perdu"


def juger_resultat(selection, home_g, away_g):
    """Full Time Result (1X2) — 17/10/2026, demande explicite : cette categorie n'avait AUCUNE
    branche de jugement (toujours 'non_verifiable', même score final connu) — ajoutée en même
    temps que sa modélisation Python (voir analyser_et_envoyer._evaluer_marches_brut)."""
    sel_norm = re.sub(r"[^a-z0-9]", "", selection.lower())
    if sel_norm in ("1", "home"):
        return "gagne" if home_g > away_g else "perdu"
    if sel_norm in ("x", "draw"):
        return "gagne" if home_g == away_g else "perdu"
    if sel_norm in ("2", "away"):
        return "gagne" if away_g > home_g else "perdu"
    return None


def juger_btts(selection, home_g, away_g):
    sel = selection.lower()
    both = home_g > 0 and away_g > 0
    oui = sel in ("yes", "oui")
    return "gagne" if both == oui else "perdu"


def juger_double_chance(selection, home_g, away_g):
    sel_norm = re.sub(r"[^a-z0-9]", "", selection.lower())
    if sel_norm == "1x":
        return "gagne" if home_g >= away_g else "perdu"
    if sel_norm in ("x2", "2x"):
        return "gagne" if away_g >= home_g else "perdu"
    if sel_norm == "12":
        # 17/10/2026, bug confirmé en base : "12" (ni nul) est modélisé et choisi depuis le
        # 01/10/2026 (_evaluer_marches_brut, analyser_et_envoyer.py) mais n'avait AUCUNE
        # branche de jugement ici -> toujours "non_verifiable", même sur des matchs terminés
        # depuis des semaines (26 jambes réelles vérifiées, toutes bloquées malgré un score
        # final connu) — et donc invisible pour qualite_marches (qui n'agrège que gagne/perdu).
        return "gagne" if home_g != away_g else "perdu"
    return None


def juger_draw_no_bet(selection, home_g, away_g):
    if home_g == away_g:
        return "push"
    sel = selection.lower()
    home_pick = sel in ("home", "1")
    home_win = home_g > away_g
    return "gagne" if home_win == home_pick else "perdu"


def juger_handicap(handicap, selection, home_g, away_g):
    """Reproduit exactement la convention de proba_handicap_couvert : pour 'home', la marge
    est (buts domicile - buts extérieur) + handicap ; pour 'away', c'est l'inverse avec le
    handicap opposé — voir evaluer_marches et expliquer_marche dans analyser_et_envoyer.py."""
    if handicap is not None and _est_ligne_quart(handicap):
        return _juger_ligne_quart(lambda h: juger_handicap(h, selection, home_g, away_g), handicap)
    sel = selection.lower()
    if sel in ("home", "1"):
        marge = (home_g - away_g) + handicap
    elif sel in ("away", "2"):
        marge = (away_g - home_g) - handicap
    else:
        return None
    if abs(marge) < 1e-9:
        return "push"
    return "gagne" if marge > 0 else "perdu"


def juger_handicap_europeen(handicap, selection, home_g, away_g):
    """European Handicap (3 voies 1/X/2, 08/11/2026) : la ligne ENTIÈRE (référencée domicile) s'ajoute aux buts du domicile, puis le résultat du score ajusté est comparé à la sélection (1, X ou 2).
    gagné ou perdu seulement (le nul reste un résultat possible, jamais remboursé) ; ligne non entière ou sélection inconnue -> None (jamais un faux verdict). Règle UNIQUE : moteur.modeles.marches."""
    if handicap is None:
        return None
    try:
        return _marches.issue_handicap_europeen(home_g, away_g, handicap, selection)
    except ValueError:
        return None


def juger_pair_impair(selection, home_g, away_g):
    total = home_g + away_g
    sel = selection.lower()
    pair = (total % 2 == 0)
    if sel == "odd":
        return "gagne" if not pair else "perdu"
    if sel == "even":
        return "gagne" if pair else "perdu"
    return None


def juger_clean_sheet(categorie, selection, home_g, away_g):
    est_equipe1 = categorie.endswith("1")
    adverse_g = away_g if est_equipe1 else home_g
    oui = selection.lower() in ("yes", "oui")
    clean = (adverse_g == 0)
    return "gagne" if clean == oui else "perdu"


def juger_win_to_nil(categorie, selection, home_g, away_g):
    est_equipe1 = categorie.endswith("1")
    if est_equipe1:
        wtn = away_g == 0 and home_g > 0
    else:
        wtn = home_g == 0 and away_g > 0
    oui = selection.lower() in ("yes", "oui")
    return "gagne" if wtn == oui else "perdu"


ALIAS_CATEGORIES = {"Over Under Full Time": "Total", "Over Under Team 1": "Total Équipe 1", "Over Under Team 2": "Total Équipe 2",
                    "Double Chance Full Time": "Double Chance", "Résultat 1X2": "Full Time Result",
                    "Both Teams To Score": "BTTS", "Asian Handicap": "Handicap", "European Handicap": "European Handicap",
                    "Team 1 Win To Nil": "Win To Nil Équipe 1", "Team 2 Win To Nil": "Win To Nil Équipe 2",
                    "Team 1 Clean Sheet": "Clean Sheet Équipe 1", "Team 2 Clean Sheet": "Clean Sheet Équipe 2"}


def grader_pick(pick, home_g, away_g):
    categorie = ALIAS_CATEGORIES.get(pick["categorie"], pick["categorie"])
    selection = pick["selection"]
    handicap = pick.get("handicap")

    if categorie in ("Total", "Total Équipe 1", "Total Équipe 2"):
        total = {"Total": home_g + away_g, "Total Équipe 1": home_g, "Total Équipe 2": away_g}[categorie]
        return juger_total(handicap, selection, total)
    if categorie in STAT_API_FOOTBALL_PAR_CATEGORIE:
        # Corners/cartons/fautes/tirs/hors-jeux : jugés par grader_pick_stat (statistiques
        # finales API-Football), jamais ici (grader_pick ne reçoit que des buts).
        return None
    if categorie == "Full Time Result":
        return juger_resultat(selection, home_g, away_g)
    if categorie == "BTTS":
        return juger_btts(selection, home_g, away_g)
    if categorie == "Double Chance":
        return juger_double_chance(selection, home_g, away_g)
    if categorie == "Draw No Bet":
        return juger_draw_no_bet(selection, home_g, away_g)
    if categorie == "European Handicap":
        # 3 voies 1/X/2 (08/11/2026) : jamais jugé comme l'Asian Handicap (le nul n'est pas un remboursement).
        return juger_handicap_europeen(handicap, selection, home_g, away_g)
    if categorie in ("Handicap", "Handicap Européen", "Handicap Asiatique"):
        # "Handicap" : lignes entières/demi du marché OddsPapi "Asian Handicap" (onglet
        # "Handicap" sur 1xBet, voir analyser_et_envoyer._evaluer_marches_brut, 01/10/2026).
        # "Handicap Asiatique"/"Handicap Européen" : compatibilité avec les tickets persistés
        # avant ce renommage — même logique de jugement dans tous les cas.
        return juger_handicap(handicap, selection, home_g, away_g) if handicap is not None else None
    if categorie == "Pair/Impair":
        return juger_pair_impair(selection, home_g, away_g)
    if categorie in ("Pair/Impair Équipe 1", "Pair/Impair Équipe 2"):     # parité des buts d'UNE équipe (audit du 14/12/2026)
        return juger_pair_impair(selection, home_g if categorie.endswith("1") else away_g, 0)
    if categorie in ("Clean Sheet Équipe 1", "Clean Sheet Équipe 2"):
        return juger_clean_sheet(categorie, selection, home_g, away_g)
    if categorie in ("Win To Nil Équipe 1", "Win To Nil Équipe 2"):
        return juger_win_to_nil(categorie, selection, home_g, away_g)
    return None

