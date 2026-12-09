import os
import json
import time
import requests
import urllib3
from collections import deque
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

# OddsPapi est intercepté par un boîtier réseau (Fortinet) qui re-signe son certificat
# avec une autorité non reconnue par notre magasin de confiance (constaté le 2026-07-25 —
# le certificat leaf est signé par 'O=Fortinet, OU=Certificate Authority', pas par une CA
# publique). Le reste de l'appareil (navigateur, autres apps) fait déjà confiance à cette
# interception ; on désactive donc la vérification UNIQUEMENT pour ce domaine précis (déjà
# intercepté de toute façon, donc aucune exposition supplémentaire), jamais pour les autres
# APIs (Telegram, Groq, API-Football, Serper — toutes vérifiées normalement, non affectées).
from datetime import datetime, timedelta, timezone
from dotenv import load_dotenv
from unidecode import unidecode
from tenacity import retry, stop_after_attempt, wait_fixed, wait_exponential, RetryError, retry_if_not_exception_type

load_dotenv("envi.local")

# Vérification du certificat OddsPapi : ACTIVE par défaut (GitHub Actions, serveur, PC).
# ODDSPAPI_SSL_NON_VERIFIE=true seulement sur un réseau qui intercepte le certificat (boîtier
# Fortinet constaté sur l'ancien environnement Termux) — jamais pour les autres APIs.
VERIFIER_SSL_ODDSPAPI = os.getenv("ODDSPAPI_SSL_NON_VERIFIE", "").lower() not in ("1", "true", "oui")
if not VERIFIER_SSL_ODDSPAPI:
    urllib3.disable_warnings(urllib3.exceptions.InsecureRequestWarning)

# ------------------------------------------------------------
# SESSION PARTAGÉE avec retry automatique au niveau connexion (pas au niveau
# logique métier, qui garde ses propres @retry tenacity par-dessus). Absorbe les
# coupures/lenteurs réseau ponctuelles (timeout, connexion refusée, 429/502/503/
# 504) sans qu'on ait à réécrire une boucle de tentative à la main à chaque appel.
# Ajouté suite au constat du 2026-08-22 : ClubElo et TheSportsDB échouaient
# entièrement (0/30 équipes) alors qu'un simple test isolé passait — signe d'une
# instabilité réseau que 3 tentatives espacées de 3s n'absorbaient pas toujours.
# Ceci ne change rien pour API-Football (dont le 403 "quota journalier dépassé"
# n'est pas un problème réseau — aucun retry ne peut réparer un quota épuisé).
# ------------------------------------------------------------
_retry_reseau = Retry(
    total=4,
    backoff_factor=1.5,  # pauses ~1.5s, 3s, 6s, 12s entre les tentatives
    status_forcelist=[429, 500, 502, 503, 504],
    allowed_methods=["GET", "POST"],
)
SESSION = requests.Session()
SESSION.mount("https://", HTTPAdapter(max_retries=_retry_reseau))
SESSION.mount("http://", HTTPAdapter(max_retries=_retry_reseau))

# OddsPapi : quota de 250 requêtes/jour. Un 429 y signifie "quota du jour épuisé" (constaté :
# "You have exceeded your request limit of 250 requests"), jamais réparable par un nouvel
# essai — chaque retry sur 429 (jusqu'à 5 tentatives réseau × 3 essais métier par match)
# gaspillait du temps sans rien obtenir. Session dédiée sans 429 dans les statuts re-tentés,
# et une fois le quota constaté épuisé, plus aucun appel /odds du run (demande explicite du
# 03/10/2026 : "utilisation d'OddsPapi diminuée").
SESSION_ODDSPAPI = requests.Session()
SESSION_ODDSPAPI.mount("https://", HTTPAdapter(max_retries=Retry(
    total=3, backoff_factor=1.5, status_forcelist=[500, 502, 503, 504], allowed_methods=["GET"])))


class QuotaOddsPapiEpuise(Exception):
    pass


def _lever_si_429_oddspapi(r):
    """Deux 429 très différents chez OddsPapi : "REQUEST_LIMIT_EXCEEDED" (quota de 250/jour
    épuisé, inutile de réessayer) et "RATE_LIMITED" (trop de requêtes à la seconde, il suffit
    d'attendre — constaté le 03/10/2026, run 104 : traité à tort comme un quota épuisé, 28
    matchs sur 30 sont restés sans cotes et le coupon est parti avec 2 jambes au lieu de 8)."""
    if r.status_code != 429:
        return
    if "REQUEST_LIMIT_EXCEEDED" in r.text or "request limit of" in r.text:
        raise QuotaOddsPapiEpuise(f"429 quota OddsPapi du jour épuisé — {r.text[:150]}")
    raise ValueError(f"429 limite de vitesse OddsPapi, nouvel essai après une pause — {r.text[:100]}")


_quota_oddspapi_epuise = False

# Plan gratuit API-Football : 10 requêtes/minute (confirmé via /status le 2026-07-23).
# Avec jusqu'à 30 équipes (NB_MATCHS_MAX=15 matchs, 2 appels /leagues + /teams/statistics
# chacune) plus les 3 appels fixtures, une collecte complète dépasse largement ce quota si
# les appels partent sans pause — d'où les échecs "Aucune compétition trouvée après retries"
# observés en fin de run (le rate limit vide la réponse, ce qui ressemble à tort à une
# absence de données). Le rate limiter ci-dessous absorbe ça par des pauses, pas un échec.
#
# Surchargeable via API_FOOTBALL_QUOTA_PAR_MINUTE (envi.local ou secret/var GitHub Actions) :
# 9 = marge de sécurité sous les 10/min du plan gratuit ; le plan Pro (souscrit le 30/09/2026)
# autorise 300/min — sans surcharge, le rate limiter bridait un compte payant au débit du
# plan gratuit (constaté : un test de 5 équipes a dépassé le timeout de 5 min du workflow,
# chaque équipe prenant ~60s au lieu de quelques secondes).
API_FOOTBALL_QUOTA_PAR_MINUTE = int(os.getenv("API_FOOTBALL_QUOTA_PAR_MINUTE") or "9")
_horodatages_appels_api_football = deque()


def _respecter_rate_limit_api_football():
    maintenant = time.monotonic()
    while _horodatages_appels_api_football and maintenant - _horodatages_appels_api_football[0] > 60:
        _horodatages_appels_api_football.popleft()
    if len(_horodatages_appels_api_football) >= API_FOOTBALL_QUOTA_PAR_MINUTE:
        attente = 60 - (maintenant - _horodatages_appels_api_football[0]) + 0.5
        if attente > 0:
            time.sleep(attente)
    _horodatages_appels_api_football.append(time.monotonic())

API_FOOTBALL_KEY = os.getenv("API_FOOTBALL_KEY")
ODDSPAPI_KEY = os.getenv("ODDSPAPI_KEY")
SERPER_API_KEY = os.getenv("SERPER_API_KEY")

# ------------------------------------------------------------
# FOURNISSEUR DE COTES — réversible via variable d'environnement. Défaut "api_football"
# depuis le 13/10/2026 (demande explicite : "n'utilise pas oddspapi et utilise tout api
# football au central") : OddsPapi n'est plus appelé À AUCUNE ÉTAPE dans ce mode — ni la
# liste de fixtures du jour (sélection automatique via selectionner_matchs_du_jour_api_football,
# filtrée sur LIGUES_FILTRE_API_FOOTBALL), ni les cotes par match
# (recuperer_marches_pour_fixture_api_football). Avant cette date, "oddspapi" était le défaut
# et "api_football" ne remplaçait QUE l'appel aux cotes (bascule minimale du 10/10/2026,
# commit d19c790) — ce comportement partiel reste disponible en remettant
# FOURNISSEUR_COTES=oddspapi explicitement (aucun code retiré). Réutilise l'adaptateur isolé
# déjà validé (adaptateur_api_football.py, commit 5a31895) — jamais dupliqué ici.
#
# LIMITE CONNUE, non résolue par ce changement (voir adaptateur_api_football.py) : Asian
# Handicap n'est jamais activé via API-Football (convention de signe non confirmée) — ce
# marché est simplement absent des cotes collectées dans ce mode, jamais deviné ni simulé.
FOURNISSEUR_COTES = os.getenv("FOURNISSEUR_COTES", "api_football").strip().lower()
# SANS_API_FOOTBALL=1 : abonnement API-Football terminé — cotes et fixtures OddsPapi, stats/Elo/H2H
# calculés depuis les 5 saisons stockées (historique_local.py). Prime sur FOURNISSEUR_COTES.
SANS_API_FOOTBALL = os.getenv("SANS_API_FOOTBALL", "").strip().lower() in ("1", "true", "oui")
if SANS_API_FOOTBALL:
    FOURNISSEUR_COTES = "oddspapi"
# TTL relevé à 6h (21600s), était 120s (demande du 10/10/2026, pensé pour une comparaison
# ponctuelle à cote fraîche, jamais pour être la source réelle des cotes publiées). Constaté en
# run réel le 13/10/2026 (run 137/138) : le "update" fourni par API-Football pour CE bookmaker
# (1xBet) a systématiquement ~3h33-3h34 (12800-12840s) d'âge sur les 10 matchs du jour — avec
# 120s, AUCUN marché n'était jamais retenu, quel que soit le match (0/10 à chaque run). 6h reste
# un repli raisonnable pour une cote PRÉ-match (jamais pour un marché live) ; réversible via
# TTL_COTES_API_FOOTBALL_SECONDES si une mesure plus fine est faite plus tard.
TTL_COTES_API_FOOTBALL_SECONDES = int(os.getenv("TTL_COTES_API_FOOTBALL_SECONDES") or "21600")

# Marchés dont la conversion API-Football -> vocabulaire interne est VALIDÉE (Phase B, voir
# adaptateur_api_football.py et son rapport). Asian Handicap activé le 20/10/2026 : la convention
# de signe entre les deux sélections est confirmée sur des cotes OddsPapi réelles (le seul
# handicap de la production avait disparu de la collecte depuis le passage à API-Football) ;
# jamais substitué par l'European Handicap (qu'API-Football n'expose de toute façon pas du tout
# pour 1xBet).
MARCHES_API_FOOTBALL_VALIDES = {
    "Full Time Result", "Double Chance Full Time", "Both Teams To Score",
    "Over Under Full Time", "Over Under Team 1", "Over Under Team 2",
    "Corners - Over Under Full Time", "Yellow Cards - Over Under Full Time",
    "Shots - Over Under Full Time", "Asian Handicap",
    # Ajoutés le 22/10/2026 (voir adaptateur_api_football.MAPPING_API_FOOTBALL)
    # (handicaps de fautes/hors-jeux NON collectés : handicap = buts seulement, demande du 22/10/2026)
    "Fouls - Over Under Full Time", "Fouls - Over Under Team 1", "Fouls - Over Under Team 2",
    "Offsides - Over Under Full Time", "Offsides - Over Under Team 1", "Offsides - Over Under Team 2",
    "Corners - Over Under Team 1", "Corners - Over Under Team 2",
    "Shots On Target - Over Under Full Time",
    # 14/12/2026 (« tous les marchés, aucune diversité perdue ») : pair/impair, handicaps de corners, de fautes et de hors-jeux (ces deux derniers étaient exclus depuis le 22/10/2026).
    "Odd Even Full Time", "Corners - Handicap", "Fouls - Handicap", "Offsides - Handicap", "Cards - Over Under Full Time",
    # Audit du 14/12/2026 : marchés du match entier servis par 1xBet mais jamais branchés
    "Odd Even Team 1", "Odd Even Team 2", "Corners - Odd Even", "Corners - 1X2", "Corners - Double Chance",
}

_appels_odds_api_football_consommes = 0  # compteur réel, jamais estimé — voir rapport de run


# COMPLÉMENT BET365 (14/12/2026, demande explicite : « 1 et 2 ») : depuis le 24-25/10/2026 API-Football ne transmet plus, pour 1xBet, les tirs, tirs cadrés, hors-jeux ni fautes. Quand l'une de
# ces catégories manque dans la réponse de 1xBet, la cote de BET365 (même API, même clé, 1 appel de plus par match) est utilisée ; le nom du marché porte alors « [Bet365] » (visible sur le ticket :
# la cote 1xBet peut différer, à vérifier avant de parier). DÉSACTIVÉ PAR DÉFAUT depuis le 14/12/2026 (demande du propriétaire : « exclus tout ce qui n'est pas cote 1xBet ») ;
# SUPPLEMENT_BET365=1 le réactive.
CATEGORIES_SUPPLEMENT_BET365 = frozenset({"TIRS_TOTAL", "TIRS_CADRES_TOTAL", "HORS_JEUX_TOTAL", "HORS_JEUX_EQUIPE_DOM", "HORS_JEUX_EQUIPE_EXT",
                                          "FAUTES_TOTAL", "FAUTES_EQUIPE_DOM", "FAUTES_EQUIPE_EXT"})
BOOKMAKER_SUPPLEMENT = 8   # Bet365
SUPPLEMENT_BET365_ACTIF = os.getenv("SUPPLEMENT_BET365", "0").strip().lower() in ("1", "true", "oui", "yes")


def _supplement_bet365(fixture_id_api_football, categories_manquantes):
    """Marchés Bet365 des catégories manquantes chez 1xBet, renommés « … [Bet365] » (marche_id « b3:… »). Jamais bloquant : [] en cas d'échec."""
    global _appels_odds_api_football_consommes
    import adaptateur_api_football as adf

    _respecter_rate_limit_api_football()
    _appels_odds_api_football_consommes += 1
    r = adf.capturer_api_football_adapte(fixture_id_api_football, ttl_secondes=TTL_COTES_API_FOOTBALL_SECONDES, bookmaker_id=BOOKMAKER_SUPPLEMENT)
    if r.quota_epuise or r.erreur or r.perime:
        print(f"      ℹ️ Complément Bet365 indisponible ({'429' if r.quota_epuise else (r.erreur or 'cotes périmées')}).")
        return []
    sortie = []
    for m in r.marches:
        parties = str(m.get("marche_id", "")).split(":")
        if len(parties) >= 2 and parties[1] in categories_manquantes and m["marche"] in MARCHES_API_FOOTBALL_VALIDES:
            m2 = dict(m)
            m2["marche_id"] = ("b3:" + ":".join(parties[1:]))[:32]
            m2["marche"] = f"{m['marche']} [Bet365]"
            sortie.append(m2)
    if sortie:
        print(f"      ➕ Complément Bet365 : {len(sortie)} marché(s) ({', '.join(sorted({x['marche'].split(' [')[0] for x in sortie}))}) — cote Bet365, pas 1xBet.")
    return sortie


# Heure de MISE À JOUR des cotes par le fournisseur (champ `update` d'API-Football), par fixture : le ticket l'affiche en plus de l'heure de notre relevé (14/12/2026 : API-Football
# ne rafraîchit les cotes 1xBet qu'environ toutes les 4 h ; mesuré le 09/12 à 01:59 UTC : 1,8 h, 2,0 h et 5,8 h d'âge selon le match).
_maj_fournisseur_par_fixture = {}


def recuperer_marches_pour_fixture_api_football(fixture_id_api_football):
    """Équivalent de recuperer_marches_pour_fixture() mais source API-Football — actif
    uniquement si FOURNISSEUR_COTES=api_football. Réutilise exclusivement
    adaptateur_api_football.capturer_api_football_adapte (jamais dupliqué). Ne renvoie QUE les
    marchés de MARCHES_API_FOOTBALL_VALIDES ; une cote périmée (au-delà de
    TTL_COTES_API_FOOTBALL_SECONDES) n'est jamais renvoyée comme actuelle (le match retombe
    alors dans le chemin "aucun marché exploitable", déjà géré sans cote)."""
    global _appels_odds_api_football_consommes
    import adaptateur_api_football as adf  # import local : zéro appel réseau si jamais appelée

    _respecter_rate_limit_api_football()  # même limiteur que les autres appels API-Football
    _appels_odds_api_football_consommes += 1
    resultat = adf.capturer_api_football_adapte(fixture_id_api_football,
                                                ttl_secondes=TTL_COTES_API_FOOTBALL_SECONDES)

    if resultat.quota_epuise:
        print("      ⚠️ API-Football odds : 429 (quota/limite de débit) — aucun marché inventé, aucun retry.")
        return None
    if resultat.erreur:
        print(f"      ⚠️ API-Football odds indisponible : {resultat.erreur}")
        return None
    if resultat.perime:
        age = f"{resultat.age_secondes:.0f}s" if resultat.age_secondes is not None else "inconnu"
        print(f"      ⚠️ API-Football odds périmées (âge {age} > {TTL_COTES_API_FOOTBALL_SECONDES}s) — "
              f"jamais présentées comme actuelles.")
        return None

    _maj_fournisseur_par_fixture[fixture_id_api_football] = resultat.maj_fournisseur_utc
    if resultat.marches_indisponibles:
        print(f"      → Marchés API-Football indisponibles pour ce match : "
              f"{', '.join(resultat.marches_indisponibles)}")
    marches_valides = [m for m in resultat.marches if m["marche"] in MARCHES_API_FOOTBALL_VALIDES]
    if SUPPLEMENT_BET365_ACTIF and resultat.marches_indisponibles:
        manquants = CATEGORIES_SUPPLEMENT_BET365 & set(resultat.marches_indisponibles)
        if manquants:
            marches_valides += _supplement_bet365(fixture_id_api_football, manquants)
    return marches_valides if marches_valides else None

# Les 9 autres bookmakers sont RETIRÉS (04/11/2026, demande explicite : « garde 1xBet seul ») : le backtest réel (80 matchs,
# 7 jours) montre que leur consensus ne prédit pas mieux que 1xBet seul (Brier 1X2 0,5140 contre 0,5125) et que 1xBet a la
# marge la plus basse (2,1 % en 1X2). Plus de collecte ni de consensus ni de garde-fou : seules les cotes 1xBet sont utilisées,
# et on économise un appel API-Football par match. Réactivable : COLLECTER_AUTRES_BOOKMAKERS=1.
COLLECTER_AUTRES_BOOKMAKERS = os.getenv("COLLECTER_AUTRES_BOOKMAKERS", "").strip().lower() in ("1", "true", "oui")


def recuperer_cotes_bookmakers_api_football(fixture_id_api_football):
    """Cotes des 10 bookmakers servis par API-Football pour ce match ({bookmaker: marchés}) — 1 appel /odds de
    plus par match, même limiteur. None si indisponible : n'empêche jamais la collecte ni la sélection."""
    global _appels_odds_api_football_consommes
    import adaptateur_api_football as adf

    _respecter_rate_limit_api_football()
    _appels_odds_api_football_consommes += 1
    return adf.capturer_cotes_tous_bookmakers(fixture_id_api_football)

# ------------------------------------------------------------
# SÉLECTION MANUELLE — active ce mode si tu as déjà vérifié toi-même quels matchs
# ont des marchés ouverts sur 1xbet (évite de perdre des matchs sans marché après
# coup, comme observé le 22/08 : Premier League sélectionnée automatiquement mais
# 0 marché disponible sur 4 matchs sur 4). Quand SELECTION_MANUELLE_ACTIVE=True,
# la sélection automatique (selectionner_matchs_du_jour) est COMPLÈTEMENT
# ignorée — seule la liste MATCHS_MANUELS ci-dessous est utilisée, telle quelle.
# Remets False pour revenir à la sélection automatique par ligue.
#
# MATCHS_MANUELS_DATES = le ou les jours (AAAA-MM-JJ) pour lesquels la liste a été vérifiée.
# Un autre jour, la liste est périmée (constaté : le mode manuel resté actif aurait recherché
# les matchs du 22/08 un mois plus tard) — elle est alors ignorée au profit de la sélection
# automatique. Mets à jour la liste de dates EN MÊME TEMPS que MATCHS_MANUELS — plusieurs
# valeurs si les matchs s'étalent sur 2 soirs (ex: une journée de Ligue des Champions,
# constaté le 30/09/2026 : liste réduite à UNE SEULE date alors que les matchs couvrent le
# 13 ET le 14/10, ce qui aurait fait basculer à tort sur l'automatique le second soir).
# ------------------------------------------------------------
# Désactivée le 13/10/2026 (demande explicite, après confirmation que la sélection
# automatique API-Football — selectionner_matchs_du_jour_api_football, 5 grands championnats +
# Ligue des Champions/Europa League — trouve désormais 16 matchs réels aujourd'hui, contre 10
# figés dans la liste manuelle ci-dessous, dont 1 sans correspondance API-Football). La liste
# MATCHS_MANUELS reste intacte (jamais supprimée) et sert de nouveau de filet de sécurité
# uniquement si l'automatique ne trouve rien du tout (voir selectionner_matchs_du_jour_api_
# football, repli déjà existant).
SELECTION_MANUELLE_ACTIVE = False
MATCHS_MANUELS_DATES = {"2026-10-13", "2026-10-14"}

# Si SELECTION_MANUELLE_ACTIVE=True : la liste EXACTE de matchs à collecter, dans
# l'ordre. Si False : sert uniquement de filet de sécurité si la sélection
# automatique ne trouve rien du tout parmi les grandes ligues aujourd'hui.
# Noms d'équipes : peu importe l'orthographe exacte (fuzzy matching), mais reste
# proche du nom usuel pour un bon score de correspondance.
#
# Demande explicite du 29/09/2026 : matchs de Ligue des Champions choisis par l'utilisateur
# à partir de captures d'écran 1xBet, 13-14 octobre 2026 (12 matchs, doublons retirés).
# Limité à 10 le 30/09/2026 sur demande explicite ("entre 5 et 10 pas plus") — les 2 moins
# prioritaires (Bodo/Glimt-Dortmund, Villarreal-Napoli) retirés.
MATCHS_MANUELS = [
    ("Aston Villa", "Fenerbahce"),
    ("Roma", "Real Madrid"),
    ("Real Betis", "Porto"),
    ("Manchester City", "Paris Saint-Germain"),
    ("LASK Linz", "Liverpool"),
    ("Inter Milano", "Club Brugge"),
    ("Galatasaray", "Barcelona"),
    ("Viking", "Bayern Munich"),
    ("Atletico Madrid", "Manchester United"),
    ("Arsenal", "Lille OSC"),
]

# Sélection manuelle fournie au lancement du workflow (champ "Matchs manuels" du
# workflow_dispatch), en plus de la liste codée en dur ci-dessus — demande explicite du
# 30/09/2026 pour ne plus avoir à modifier le code à chaque fois. Format : une paire par
# virgule, équipes séparées par " - " : "Equipe A - Equipe B, Equipe C - Equipe D".
# Toujours considérée "du jour" (fournie exprès pour CE run) : aucun contrôle de date comme
# MATCHS_MANUELS_DATES, qui ne s'applique qu'à la liste codée en dur. Prioritaire sur
# MATCHS_MANUELS quand elle est non vide.
MATCHS_MANUELS_ENV = os.getenv("MATCHS_MANUELS")


def _parser_matchs_manuels_env(valeur):
    paires = []
    for bloc in (valeur or "").split(","):
        bloc = bloc.strip()
        if not bloc or " - " not in bloc:
            continue
        home, away = bloc.split(" - ", 1)
        home, away = home.strip(), away.strip()
        if home and away:
            paires.append((home, away))
    return paires


# Grandes ligues européennes uniquement — MLS et Brasileirão volontairement exclus
# (leçon du développement initial, voir MEMOIRE.md : matching moins fiable, moins de
# marchés 1xbet dispo sur ces championnats). Ordre = ordre de priorité pour le tri.
LIGUES_MAJEURES = [
    2,    # UEFA Champions League
    3,    # UEFA Europa League
    39,   # Premier League (Angleterre)
    140,  # La Liga (Espagne)
    135,  # Serie A (Italie)
    78,   # Bundesliga (Allemagne)
    61,   # Ligue 1 (France)
    88,   # Eredivisie (Pays-Bas)
    94,   # Primeira Liga (Portugal)
]

# Même esprit que LIGUES_MAJEURES mais côté OddsPapi (tournamentName/categoryName) —
# nécessaire car OddsPapi a son propre système d'ID de tournoi, différent des league_id
# d'API-Football. Sert à prioriser, pas à exclure : le reste des matchs avec cotes réelles
# complète la sélection si pas assez de grandes compétitions ce jour-là (creux estival).
#
# IMPORTANT : un simple mot-clé sur le nom du tournoi ("premier league", "la liga"...) donne
# de FAUX POSITIFS — plein de pays ont une ligue locale nommée pareil (ex: Liban a sa propre
# "Premier League", constaté en pratique). D'où la vérification du PAYS (categoryName) en
# plus du nom, sauf pour les compétitions européennes dont le nom est sans ambiguïté.
COMPETITIONS_EUROPEENNES_UNIQUES = ("champions league", "europa league", "conference league")

LIGUES_DOMESTIQUES_MAJEURES = {
    "england": ("premier league",),
    "spain": ("la liga",),
    "italy": ("serie a",),
    "germany": ("bundesliga",),
    "france": ("ligue 1",),
    "netherlands": ("eredivisie",),
    "portugal": ("primeira liga", "liga portugal"),
}

# ------------------------------------------------------------
# FILTRE MULTI-LIGUES — ne collecte QUE les compétitions listées ici aujourd'hui
# (paire mot-clé tournoi + pays, sur le même principe que LIGUES_DOMESTIQUES_MAJEURES
# ci-dessus, pour éviter les faux positifs d'un autre pays ayant une ligue au même nom).
# Laisse la liste vide ([]) pour revenir au comportement normal (toutes les grandes
# ligues + repli sur le reste des matchs avec cotes réelles).
# ------------------------------------------------------------
# Restreint aux 5 championnats configurés (demande explicite du 11/10/2026, "génération
# dynamique de coupons quotidiens" — remplace le comportement par défaut du 02/10/2026) :
# Premier League (Angleterre), La Liga (Espagne), Serie A (Italie), Bundesliga (Allemagne),
# Ligue 1 (France) — exactement les 5 championnats déjà backfillés dans hist_matchs
# (docs/couverture_historique.md), jamais les 9 LIGUES_MAJEURES ni un repli sur d'autres
# compétitions (voir ACTIVER_SECOURS_HORS_FILTRE ci-dessous). Remettre à [] pour revenir au
# comportement précédent (toutes les grandes ligues + repli).
FILTRE_LIGUES_UNIQUES = [
    ("premier league", "england"),
    ("la liga", "spain"),
    ("serie a", "italy"),
    ("bundesliga", "germany"),
    ("ligue 1", "france"),
]

# Repli SECOURS désactivé tant que FILTRE_LIGUES_UNIQUES cible strictement les 5 championnats
# (demande explicite du 11/10/2026 : "ne pas inventer de matchs... si le volume est
# insuffisant, produire moins de coupons ou aucun coupon") — piocher dans les compétitions
# internationales pour compenser un jour creux des 5 grands championnats irait à l'encontre de
# cette consigne. Remettre à True pour restaurer le comportement du 02/10/2026 (repli actif).
ACTIVER_SECOURS_HORS_FILTRE = False

# Compétitions de SECOURS, utilisées seulement quand FILTRE_LIGUES_UNIQUES donne moins de
# NB_MATCHS_MIN matchs ET ACTIVER_SECOURS_HORS_FILTRE=True — typiquement pendant une trêve
# internationale, où les 5 grands championnats s'arrêtent (constaté le 2026-09-26 : 6 matchs
# seulement, tous de Serie A féminine). Même format (mot-clé du tournoi, pays ou None).
FILTRE_LIGUES_SECOURS = [
    # Compétitions d'ÉQUIPES NATIONALES, sans restriction de pays/confédération (demande
    # explicite du 02/10/2026, après un run en pleine trêve internationale où les 22 matchs
    # manuels donnés par l'utilisateur étaient TOUS des sélections nationales — Ligue des
    # Nations UEFA, Ligue des Nations CONCACAF, ASEAN Cup, matchs amicaux — alors que le
    # complément automatique n'en reconnaissait qu'une partie) : "accepte toutes les
    # compétitions d'équipe nation dans le monde entier".
    ("nations league", None),       # couvre déjà UEFA ET CONCACAF (pays_attendu=None)
    # Amicaux d'ÉQUIPES NATIONALES seulement (OddsPapi : "Friendlies"/"International
    # Friendly") — exclut explicitement "Club Friendly" (3e élément = mot-clé d'exclusion),
    # qui avait fait entrer 3 matchs de club non demandés (Aluminij Kidricevo vs NK Varazdin,
    # Gornik Zabrze vs Odra Opole, Zlin vs Prostějov — run du 02/10/2026).
    ("friendl", None, "club"),
    ("asean", None),                 # ASEAN Cup / Championship
    ("cup of nations", None),        # Africa Cup of Nations (déjà couvert ci-dessous, gardé en alias)
    ("gold cup", None),              # CONCACAF Gold Cup
    ("copa america", None),
    ("asian cup", None),
    ("gulf cup", None),              # Arabian Gulf Cup (Khaleeji Zain Cup)
    ("world cup qualif", None),      # éliminatoires Coupe du Monde (toutes confédérations)
    ("euro qualif", None),           # éliminatoires Euro (UEFA)
    ("champions league", None),      # couvre aussi "CAF Champions League" (pays_attendu=None)
    ("europa league", None),
    ("conference league", None),
    ("confederation cup", None),     # CAF Confederation Cup
    ("world cup", None),
    ("africa cup of nations", None),
    ("eredivisie", "netherlands"),
    ("primeira liga", "portugal"),
    ("liga portugal", "portugal"),
    ("championship", "england"),
    ("ligue 2", "france"),
    ("serie b", "italy"),
    ("2. bundesliga", "germany"),
    ("segunda division", "spain"),   # 2e division seulement ("segunda" seul attrapait la 4e
    ("laliga 2", "spain"),           #  division, Segunda Federación — constaté le 2026-09-26)
    ("la liga 2", "spain"),
    ("super lig", "turkey"),
    ("pro league", "belgium"),
    ("premiership", "scotland"),
    ("botola", "morocco"),
]

# Complément automatique de la sélection manuelle : désactivé par défaut (demande explicite du
# 02/10/2026). Quand True, ajoute des matchs choisis automatiquement à la suite de la liste
# manuelle si celle-ci ne suffit pas — ce comportement avait fait entrer des matchs non
# demandés (club friendlies, Botola Pro) dans des runs manuels.
COMPLEMENT_AUTOMATIQUE_ACTIF = False

# Football féminin : exclu de la sélection automatique (les filtres visent les championnats
# masculins ; "Serie A" laissait passer la Serie A féminine, dont les stats gratuites datent
# de 2022-2024). Détecté sur le nom du tournoi/pays, et sur les noms d'équipes API-Football
# ("Juventus W") au moment de la collecte.
MARQUEURS_FEMININ = ("women", "woman", "femin", "frauen", "femenin", "wsl", "liga f", "damallsvenskan")


def est_competition_feminine(*textes):
    texte = " ".join(unidecode(t or "").lower() for t in textes)
    return any(marqueur in texte for marqueur in MARQUEURS_FEMININ)


def est_equipe_feminine_api_football(nom):
    return unidecode(nom or "").strip().lower().endswith(" w")


NB_MATCHS_MIN = 8   # objectif minimum de jambes pour un coupon jugé complet
# Plafond de matchs AVEC marchés — 15 jusqu'au 03/10/2026, porté à 30 (demande explicite :
# "bien plus de 12 à 15 matchs chaque jour") : un pool plus large laisse plus de chances de
# trouver des jambes à forte probabilité. Coût : ~1 appel OddsPapi /odds par match sondé
# (quota 250/jour), rendu supportable par la réduction des autres appels OddsPapi.
NB_MATCHS_MAX = 30
# Nombre de candidats sondés : les cotes sont vérifiées EN PREMIER, un match sans marché 1xbet
# est écarté sans aucun autre appel (stats, Elo, presse). On sonde donc plus large que
# NB_MATCHS_MAX et on s'arrête dès que NB_MATCHS_MAX matchs exploitables sont trouvés
# (constaté le 2026-09-26 : 13 matchs sur 15 sans marché avaient consommé tout le quota).
NB_CANDIDATS_A_SONDER = 50
# Délai minimal avant le coup d'envoi, PENDANT LA SÉLECTION AUTOMATIQUE des matchs du jour —
# nom distinct de ae.MINUTES_MIN_FILET_SECURITE (analyser_et_envoyer.py, filet de sécurité
# juste avant l'envoi, = 0 depuis le 03/10/2026) pour ne plus confondre les deux : même nom,
# deux fichiers, deux valeurs différentes, source d'un vrai bug (Canada-Peru écarté à 44 min).
MINUTES_MIN_SELECTION_AUTO = 45

SEUIL_MATCH_ACCEPTABLE = 80  # relevé de 60 à 80 après un faux positif (équipes réserve "II" matchées à tort)

# Un candidat contenant un de ces marqueurs, alors que la demande n'en contient aucun,
# est rejeté même si son score dépasse le seuil — évite de confondre l'équipe pro
# avec sa réserve/ses jeunes (ex: "New York City II" au lieu de "New York City FC").
INDICATEURS_EQUIPE_RESERVE = (" ii", " iii", " u18", " u19", " u20", " u21", " u23", " reserve", " reserves", " b team", " youth",
                              # Matchs VIRTUELS (Simulated Reality League, e-sport) : aucun marché 1xbet
                              # réel, et "England SRL vs Spain SRL" était apparié au vrai match
                              # (constaté le 2026-09-26 : 13 matchs sur 15 sans aucune cote)
                              " srl", " esports", " e-sports", " cyber", " virtual")


def contient_indicateur_reserve(nom):
    nom_normalise = f" {unidecode(nom).lower()} "
    return any(indicateur in nom_normalise for indicateur in INDICATEURS_EQUIPE_RESERVE)


# Noms de PAYS/sélections nationales en français -> anglais (langue des noms d'équipe
# renvoyés par API-Football et OddsPapi) — sans cette traduction, un match fourni avec des
# noms français (ex: une liste manuelle d'équipes nationales en pleine trêve internationale)
# score trop bas en fuzzy-matching pur pour dépasser SEUIL_MATCH_ACCEPTABLE, même pour un pays
# évident (constaté le 02/10/2026, run #83 : "France vs Italie" à 73%, "Lettonie vs Montenegro"
# à 46%, "Coree du Sud vs Venezuela" à 52% — 14 des 22 matchs manuels donnés en français,
# aucune correspondance trouvée sur au moins une des deux sources malgré des matchs bien réels).
TRADUCTION_PAYS_FR_EN = {
    "allemagne": "germany", "angleterre": "england", "autriche": "austria", "belgique": "belgium",
    "bosnie-herzegovine": "bosnia and herzegovina", "bosnie herzegovine": "bosnia and herzegovina",
    "bulgarie": "bulgaria", "chypre": "cyprus", "croatie": "croatia", "danemark": "denmark",
    "ecosse": "scotland", "espagne": "spain", "estonie": "estonia", "finlande": "finland",
    "georgie": "georgia", "grece": "greece", "hongrie": "hungary", "irlande": "ireland",
    "irlande du nord": "northern ireland", "islande": "iceland", "italie": "italy",
    "lettonie": "latvia", "lituanie": "lithuania", "luxembourg": "luxembourg", "malte": "malta",
    "macedoine du nord": "north macedonia", "moldavie": "moldova", "monténégro": "montenegro",
    "norvege": "norway", "pays de galles": "wales", "pays-bas": "netherlands", "pologne": "poland",
    "portugal": "portugal", "roumanie": "romania", "russie": "russia", "serbie": "serbia",
    "slovaquie": "slovakia", "slovenie": "slovenia", "suede": "sweden", "suisse": "switzerland",
    "turquie": "turkey", "ukraine": "ukraine", "andorre": "andorra", "saint-marin": "san marino",
    "azerbaidjan": "azerbaijan", "bielorussie": "belarus", "kosovo": "kosovo",
    "iles feroe": "faroe islands",
    "etats-unis": "united states", "mexique": "mexico", "jamaique": "jamaica",
    "trinite-et-tobago": "trinidad and tobago", "republique dominicaine": "dominican republic",
    "porto rico": "puerto rico", "iles caimans": "cayman islands",
    "coree du sud": "south korea", "coree du nord": "north korea", "japon": "japan",
    "viet-nam": "vietnam", "thailande": "thailand", "indonesie": "indonesia",
    "malaisie": "malaysia", "singapour": "singapore", "birmanie": "myanmar",
    "cambodge": "cambodia", "inde": "india", "chine": "china", "maurice": "mauritius",
    "ouganda": "uganda", "republique democratique du congo": "dr congo", "rd congo": "dr congo",
    "maroc": "morocco", "algerie": "algeria", "tunisie": "tunisia", "egypte": "egypt",
    "afrique du sud": "south africa", "senegal": "senegal", "cote d'ivoire": "ivory coast",
    "cameroun": "cameroon", "nouvelle-zelande": "new zealand", "australie": "australia",
}

# Alias/renommages officiels — API-Football et OddsPapi utilisent parfois le nom ADOPTÉ PAR
# LA FIFA plutôt que le nom usuel anglais (constaté le 02/10/2026, run #84 : "Belgium vs
# Turkey" toujours à 77% MÊME EN ANGLAIS, parce que la source utilise "Türkiye", le nom
# officiel depuis 2023 — aucune traduction FR->EN n'aide ici, "Turkey" est déjà l'anglais).
# "Czech Republic" -> "Czechia" (constaté le 03/10/2026 : "Spain vs Czech Republic" ne
# dépassait jamais 57-60% — une équipe nationale aussi connue qui "n'existe pas" dans les
# sources ne pouvait être qu'un problème de nom, jamais une vraie absence) : la Tchéquie a
# officiellement raccourci son nom en "Czechia" en 2016, nom repris par API-Football/OddsPapi.
ALIAS_PAYS = {
    "turkiye": "turkey", "türkiye": "turkey",
    "czech republic": "czechia", "republique tcheque": "czechia", "tchequie": "czechia",
    # Abréviations de clubs courantes dans les listes de matchs saisies à la main (14/12/2026 : « Aston Villa - PSG » n'était apparié qu'à 43 % avec « Paris Saint Germain »).
    "psg": "paris saint germain", "paris sg": "paris saint germain", "paris saint-germain": "paris saint germain", "man city": "manchester city",
    "man united": "manchester united", "man utd": "manchester united",
    # 14/12/2026 : API-Football appelle ce club « Athletic Club » ; « Rayo Vallecano - Athletic Bilbao » n'était apparié qu'à 79 % (match absent des coupons du run 376).
    "athletic bilbao": "athletic club", "ath bilbao": "athletic club", "athletic de bilbao": "athletic club",
}


def _nom_traduit(nom):
    cle = unidecode(nom or "").strip().lower()
    return TRADUCTION_PAYS_FR_EN.get(cle) or ALIAS_PAYS.get(cle) or nom


def score_paire_equipes(home_cherche, away_cherche, home_candidat, away_candidat):
    """Score de correspondance d'un match = le PLUS FAIBLE des deux scores équipe par équipe,
    EN TESTANT AUSSI L'ORDRE INVERSÉ (demande explicite du 03/10/2026, run réel : "Cameroon -
    Ivory Coast" saisi par l'utilisateur ne retrouvait PAS le fixture OddsPapi "Ivory Coast vs
    Cameroon", score 0% — la convention domicile/extérieur d'une source externe ne correspond
    pas toujours à celle de la demande, surtout pour les matchs à enjeu neutre). Comparer
    "home away" en une seule chaîne laissait une seule équipe commune suffire à dépasser le
    seuil (constaté : "SL Benfica vs CF Os Belenenses" apparié à 80% avec "Estrela vs CF Os
    Belenenses", "Malmo FF vs Hammarby IF" à 82% avec "IF Brommapojkarna vs Hammarby FF") —
    les stats de la mauvaise équipe étaient alors utilisées."""
    from rapidfuzz import fuzz

    def score(a, b):
        brut = fuzz.token_set_ratio(unidecode(a or "").lower(), unidecode(b or "").lower())
        traduit = fuzz.token_set_ratio(unidecode(_nom_traduit(a) or "").lower(), unidecode(_nom_traduit(b) or "").lower())
        return max(brut, traduit)

    ordre_direct = min(score(home_cherche, home_candidat), score(away_cherche, away_candidat))
    ordre_inverse = min(score(home_cherche, away_candidat), score(away_cherche, home_candidat))
    return max(ordre_direct, ordre_inverse)
SORTIE_JSON = "donnees_collectees.json"

MARKET_NAMES_CACHE = {}


# ============================================================
# API-FOOTBALL — 1 seul appel pour situer les 8 matchs
# ============================================================


def _cause_reelle(e):
    """Une fonction décorée par @retry (tenacity) qui échoue après tous les essais lève une
    RetryError qui masque l'exception réelle du dernier essai derrière un repr de Future peu
    lisible (ex: "RetryError[<Future ... state=finished raised ValueError>]") — sans ce
    déballage, un message d'erreur API-Football précis (quota, plan, compte suspendu) devient
    illisible dans les logs (constaté le 30/09/2026 lors du diagnostic des stats détaillées)."""
    if isinstance(e, RetryError):
        try:
            return e.last_attempt.exception()
        except Exception:
            pass
    return e


MAX_TENTATIVES_SAISON = 3  # plafonne les appels /teams/statistics par équipe (quota API-Football limité)

# Le plan GRATUIT d'API-Football rejette catégoriquement /teams/statistics pour les saisons
# hors de cette fenêtre (constaté le 2026-07-23 : erreur "Free plans do not have access to
# this season, try from 2022 to 2024" sur 2025 ET 2026) — sans ce filtre, les 2 premières
# tentatives de chaque équipe étaient systématiquement perdues avant d'atteindre une saison
# qui répond, épuisant le quota par minute avant la fin de la collecte.
# Compte passé sur un plan Pro le 30/09/2026 (saisons courantes accessibles) : aucune limite
# par défaut (2100, jamais atteint en pratique). Un futur repli sur un plan gratuit se règle
# avec la variable d'environnement SAISON_MAX_PLAN_GRATUIT=2024, pas un changement de code.
SAISON_MAX_PLAN_GRATUIT = int(os.getenv("SAISON_MAX_PLAN_GRATUIT") or "2100")


@retry(stop=stop_after_attempt(3), wait=wait_fixed(2))
def _appel_leagues_api_football(team_id):
    _respecter_rate_limit_api_football()
    r = SESSION.get("https://v3.football.api-sports.io/leagues",
                      headers={"x-apisports-key": API_FOOTBALL_KEY}, params={"team": team_id}, timeout=15)
    data = r.json()
    entrees = data.get("response", [])
    if not entrees:
        # Une réponse vide sur /leagues pour une équipe pro connue est presque toujours un
        # hoquet transitoire de l'API (constaté en pratique), pas une vraie absence de données
        # — on déclenche un retry plutôt que d'abandonner tout de suite. Mais si "errors" est
        # rempli (quota dépassé, plan insuffisant, compte suspendu — HTTP 200 quand même), le
        # retry n'y changera rien : autant le dire clairement plutôt que "réponse vide" opaque.
        erreurs = data.get("errors")
        raise ValueError(f"réponse /leagues vide{f' — API-Football : {erreurs}' if erreurs else ''}")
    return entrees


@retry(stop=stop_after_attempt(2), wait=wait_fixed(2))
def _appel_team_statistics(team_id, league_id, season):
    _respecter_rate_limit_api_football()
    r = SESSION.get("https://v3.football.api-sports.io/teams/statistics",
                      headers={"x-apisports-key": API_FOOTBALL_KEY},
                      params={"team": team_id, "league": league_id, "season": season}, timeout=15)
    data = r.json()
    erreurs = data.get("errors")
    if erreurs:
        raise ValueError(f"API-Football a renvoyé une erreur : {erreurs}")
    return data.get("response", {})


# Stats d'équipe mises en cache pour la durée du run : une même équipe (ou le même match
# listé deux fois par OddsPapi) ne coûte qu'une seule série d'appels API-Football/TheSportsDB.
_cache_stats_equipes = {}


def stats_equipe_en_cache(cle, calcul):
    if cle not in _cache_stats_equipes:
        _cache_stats_equipes[cle] = calcul()
    return _cache_stats_equipes[cle]


def trouver_ligue_et_stats(team_id, nom_affichage):
    """Reproduit la logique validée manuellement (t.py/q.py) :
    1) /leagues?team=ID pour lister toutes les compétitions/saisons de l'équipe
    2) priorité aux championnats (League, pas Cup), triés de la saison la plus récente à la plus ancienne
    3) /teams/statistics jusqu'à trouver une saison avec des matchs joués (played > 0),
       plafonné à MAX_TENTATIVES_SAISON appels pour ne pas exploser le quota.
    Chaque appel réseau a son propre retry (voir _appel_leagues_api_football et
    _appel_team_statistics) — un hoquet réseau isolé ne doit plus faire perdre les stats
    d'une équipe qui EN A réellement (constaté : Benfica/Beşiktaş/Twente etc. répondaient
    correctement en retestant juste après un échec pendant une collecte réelle)."""
    try:
        entrees = _appel_leagues_api_football(team_id)
    except Exception as e:
        print(f"      ⚠️ Aucune compétition trouvée pour {nom_affichage} (ID {team_id}) après retries : {_cause_reelle(e)}")
        return None

    # Priorité : championnats (League) avant coupes, puis saison la plus récente d'abord
    candidats = []
    for e in entrees:
        type_competition = e.get("league", {}).get("type", "")
        for saison in e.get("seasons", []):
            if saison.get("year", 0) > SAISON_MAX_PLAN_GRATUIT:
                continue  # inaccessible sur le plan gratuit — inutile de gaspiller une tentative dessus
            candidats.append((type_competition != "League", -saison.get("year", 0), e["league"], saison["year"]))
    candidats.sort(key=lambda c: (c[0], c[1]))  # championnats d'abord (False < True), puis année décroissante

    tentatives = 0
    for _, _, league, year in candidats:
        if tentatives >= MAX_TENTATIVES_SAISON:
            break
        tentatives += 1
        try:
            stats = _appel_team_statistics(team_id, league["id"], year)
        except Exception:
            continue
        if isinstance(stats, list) or not stats:
            continue
        joues = stats.get("fixtures", {}).get("played", {}).get("total", 0)
        if joues and joues > 0:
            print(f"      ✓ {nom_affichage} : [{league['id']}] {league['name']} — saison {year} "
                  f"({joues} matchs joués)")
            return {
                "league_id": league["id"], "league_name": league["name"], "league_type": league.get("type"),
                "season": year, "matchs_joues": joues,
                "buts_marques_domicile": stats.get("goals", {}).get("for", {}).get("average", {}).get("home"),
                "buts_marques_exterieur": stats.get("goals", {}).get("for", {}).get("average", {}).get("away"),
                "buts_encaisses_domicile": stats.get("goals", {}).get("against", {}).get("average", {}).get("home"),
                "buts_encaisses_exterieur": stats.get("goals", {}).get("against", {}).get("average", {}).get("away"),
                "forme": stats.get("form"),
            }
    print(f"      ⚠️ Aucune saison avec matchs joués trouvée pour {nom_affichage} après {tentatives} tentatives")
    return None


# ============================================================
# STATS DÉTAILLÉES SUR LES 10 DERNIERS MATCHS — buts, corners, cartons, fautes (et plus),
# demande explicite de l'utilisateur (30/09/2026). Seule API-Football expose ces données
# match par match (endpoint /fixtures/statistics) ; TheSportsDB/Understat/ClubElo ne
# donnent au mieux que les buts. DÉSACTIVÉ PAR DÉFAUT :
# ~11 appels API-Football par équipe (1 liste + jusqu'à 10 statistiques par match), donc
# ~22 par match — beaucoup trop coûteux en quota pour tourner par défaut sur un plan
# gratuit à 10 req/min. Activable ponctuellement via STATS_DETAILLEES_ACTIVE=true (envi.local
# ou secret/var GitHub Actions) pour un test isolé, sans devoir changer le code — bascule
# durable en dur ici une fois le compte API-Football en état de supporter ce volume à chaque
# run (plan payant).
# ============================================================

STATS_DETAILLEES_ACTIVE = os.getenv("STATS_DETAILLEES_ACTIVE", "").lower() in ("1", "true", "oui")
NB_DERNIERS_MATCHS_DETAILLES = 10
NB_MATCHS_MIN_STATS_DETAILLEES = 3  # sous ce seuil, la moyenne est trop bruitée pour être fiable


@retry(stop=stop_after_attempt(2), wait=wait_fixed(2))
def _appel_derniers_fixtures(team_id, n):
    _respecter_rate_limit_api_football()
    r = SESSION.get("https://v3.football.api-sports.io/fixtures",
                      headers={"x-apisports-key": API_FOOTBALL_KEY},
                      params={"team": team_id, "last": n, "status": "FT"}, timeout=15)
    data = r.json()
    # API-Football renvoie souvent du JSON 200 OK avec "response": [] ET un "errors" rempli
    # (quota dépassé, plan insuffisant, compte suspendu) — sans lever d'exception HTTP. Sans ce
    # contrôle, l'appelant voit juste une liste vide, indiscernable d'une équipe sans historique
    # (constaté le 30/09/2026 : 0/5 grands clubs connus, échec silencieux sans message clair).
    erreurs = data.get("errors")
    if erreurs:
        raise ValueError(f"API-Football a renvoyé une erreur : {erreurs}")
    return data.get("response", [])


@retry(stop=stop_after_attempt(2), wait=wait_fixed(2))
def _appel_statistiques_fixture(fixture_id):
    _respecter_rate_limit_api_football()
    r = SESSION.get("https://v3.football.api-sports.io/fixtures/statistics",
                      headers={"x-apisports-key": API_FOOTBALL_KEY},
                      params={"fixture": fixture_id}, timeout=15)
    data = r.json()
    erreurs = data.get("errors")
    if erreurs:
        raise ValueError(f"API-Football a renvoyé une erreur : {erreurs}")
    return data.get("response", [])


def _valeur_stat(bloc_stats, type_cherche):
    """bloc_stats = liste [{'type': 'Corner Kicks', 'value': 5}, ...] pour UNE équipe d'un
    match. API-Football renvoie parfois value=None (stat non suivie pour ce match/cette
    ligue) ou une chaîne avec '%' (Ball Possession, Passes %) — on nettoie dans les deux cas."""
    if type_cherche == "Cards":     # tous les cartons = jaunes + rouges (14/12/2026) ; un rouge « None » (non suivi / zéro) compte 0 si les jaunes sont connus
        jaunes = _valeur_stat(bloc_stats, "Yellow Cards")
        return None if jaunes is None else jaunes + (_valeur_stat(bloc_stats, "Red Cards") or 0.0)
    for item in bloc_stats or []:
        if item.get("type") == type_cherche:
            valeur = item.get("value")
            if valeur is None:
                return None
            if isinstance(valeur, str):
                valeur = valeur.replace("%", "").strip()
                if not valeur:
                    return None
            try:
                return float(valeur)
            except (TypeError, ValueError):
                return None
    return None


def recuperer_stats_10_derniers_matchs(team_id, nom_affichage):
    """15 métriques moyennées sur les NB_DERNIERS_MATCHS_DETAILLES (10) derniers matchs
    JOUÉS de l'équipe, toutes compétitions confondues (contrairement à trouver_ligue_et_
    stats, limité à UNE ligue/saison) : buts, corners, cartons, fautes, tirs, possession,
    hors-jeux, passes, clean sheets et forme (points par match). Renvoie None si moins de
    NB_MATCHS_MIN_STATS_DETAILLEES matchs ont des statistiques exploitables (échantillon
    trop faible, ou statistiques non suivies pour cette compétition/ce plan)."""
    try:
        fixtures = _appel_derniers_fixtures(team_id, NB_DERNIERS_MATCHS_DETAILLES)
    except Exception as e:
        print(f"      ⚠️ Derniers matchs introuvables pour {nom_affichage} (ID {team_id}) après retries : {_cause_reelle(e)}")
        return None
    if not fixtures:
        return None

    buts_marques, buts_encaisses = [], []
    corners_pour, corners_contre = [], []
    cartons_jaunes, cartons_rouges = [], []
    fautes_commises, fautes_subies = [], []
    tirs_cadres, tirs_totaux = [], []
    possession, hors_jeux, passes_pct = [], [], []
    clean_sheets, points = 0, []

    for fx in fixtures:
        fixture_id = fx.get("fixture", {}).get("id")
        equipes = fx.get("teams", {})
        est_domicile = equipes.get("home", {}).get("id") == team_id
        buts = fx.get("goals", {})
        bp = buts.get("home") if est_domicile else buts.get("away")
        bc = buts.get("away") if est_domicile else buts.get("home")
        if bp is None or bc is None:
            continue
        buts_marques.append(bp)
        buts_encaisses.append(bc)
        if bc == 0:
            clean_sheets += 1
        gagnant = equipes.get("home", {}).get("winner") if est_domicile else equipes.get("away", {}).get("winner")
        points.append(3 if gagnant is True else (1 if gagnant is None else 0))

        try:
            stats_match = _appel_statistiques_fixture(fixture_id)
        except Exception:
            continue
        bloc = next((s.get("statistics") for s in stats_match if s.get("team", {}).get("id") == team_id), None)
        if not bloc:
            continue
        c = _valeur_stat(bloc, "Corner Kicks")
        if c is not None:
            corners_pour.append(c)
        cj = _valeur_stat(bloc, "Yellow Cards")
        if cj is not None:
            cartons_jaunes.append(cj)
        cr = _valeur_stat(bloc, "Red Cards")
        if cr is not None:
            cartons_rouges.append(cr)
        f = _valeur_stat(bloc, "Fouls")
        if f is not None:
            fautes_commises.append(f)
        tc = _valeur_stat(bloc, "Shots on Goal")
        if tc is not None:
            tirs_cadres.append(tc)
        tt = _valeur_stat(bloc, "Total Shots")
        if tt is not None:
            tirs_totaux.append(tt)
        pos = _valeur_stat(bloc, "Ball Possession")
        if pos is not None:
            possession.append(pos)
        hj = _valeur_stat(bloc, "Offsides")
        if hj is not None:
            hors_jeux.append(hj)
        pp = _valeur_stat(bloc, "Passes %")
        if pp is not None:
            passes_pct.append(pp)

        # Corners/fautes/cartons SUBIS (ou concédés) = ceux de l'adversaire sur ce match.
        bloc_adverse = next((s.get("statistics") for s in stats_match if s.get("team", {}).get("id") != team_id), None)
        if bloc_adverse:
            cc = _valeur_stat(bloc_adverse, "Corner Kicks")
            if cc is not None:
                corners_contre.append(cc)
            fs = _valeur_stat(bloc_adverse, "Fouls")
            if fs is not None:
                fautes_subies.append(fs)

    if len(buts_marques) < NB_MATCHS_MIN_STATS_DETAILLEES:
        print(f"      ⚠️ {nom_affichage} : seulement {len(buts_marques)} match(s) exploitable(s) sur "
              f"{NB_DERNIERS_MATCHS_DETAILLES} demandés (minimum {NB_MATCHS_MIN_STATS_DETAILLEES}) — ignoré.")
        return None

    def moyenne(liste):
        return round(sum(liste) / len(liste), 2) if liste else None

    resultat = {
        "source": "api_football_10_derniers_matchs",
        "matchs_avec_donnees": len(buts_marques),
        "buts_marques_moyenne": moyenne(buts_marques),
        "buts_encaisses_moyenne": moyenne(buts_encaisses),
        "corners_pour_moyenne": moyenne(corners_pour),
        "corners_contre_moyenne": moyenne(corners_contre),
        "cartons_jaunes_moyenne": moyenne(cartons_jaunes),
        "cartons_rouges_moyenne": moyenne(cartons_rouges),
        "fautes_commises_moyenne": moyenne(fautes_commises),
        "fautes_subies_moyenne": moyenne(fautes_subies),
        "tirs_cadres_moyenne": moyenne(tirs_cadres),
        "tirs_totaux_moyenne": moyenne(tirs_totaux),
        "possession_moyenne_pct": moyenne(possession),
        "hors_jeux_moyenne": moyenne(hors_jeux),
        "passes_reussies_pct_moyenne": moyenne(passes_pct),
        "clean_sheets_nombre": clean_sheets,
        "points_par_match_moyenne": moyenne(points),
    }
    print(f"      ✓ {nom_affichage} (API-Football, {len(buts_marques)}/{NB_DERNIERS_MATCHS_DETAILLES} derniers "
          f"matchs) : {resultat['buts_marques_moyenne']} buts marqués, {resultat['corners_pour_moyenne']} corners, "
          f"{resultat['cartons_jaunes_moyenne']} cartons jaunes, {resultat['fautes_commises_moyenne']} fautes "
          f"en moyenne")
    return resultat


# ============================================================
# CLASSEMENT — via API-Football (/standings), demande explicite du 30/09/2026 : tout
# consolidé sur API-Football (déjà payant pour les stats détaillées 15 métriques),
# remplace football-data.org. Réutilise le league_id/season déjà résolus par
# trouver_ligue_et_stats pour la même équipe — pas d'appel réseau supplémentaire pour
# retrouver la compétition, juste /standings sur celle déjà connue.
#
# Une seule requête par (league_id, season) par run, mise en cache.
# ============================================================

_cache_classement_api_football = {}


@retry(stop=stop_after_attempt(2), wait=wait_fixed(2))
def _appel_standings_api_football(league_id, season):
    _respecter_rate_limit_api_football()
    r = SESSION.get("https://v3.football.api-sports.io/standings",
                      headers={"x-apisports-key": API_FOOTBALL_KEY},
                      params={"league": league_id, "season": season}, timeout=15)
    data = r.json()
    erreurs = data.get("errors")
    if erreurs:
        raise ValueError(f"API-Football a renvoyé une erreur : {erreurs}")
    return data.get("response", [])


def charger_classement_api_football(league_id, season):
    cle = (league_id, season)
    if cle in _cache_classement_api_football:
        return _cache_classement_api_football[cle]
    try:
        reponse = _appel_standings_api_football(league_id, season)
        groupes = reponse[0]["league"]["standings"] if reponse else []
        table = [ligne for groupe in groupes for ligne in groupe]
    except Exception as e:
        print(f"      ⚠️ Classement API-Football indisponible pour ligue {league_id}/{season} après retries : {_cause_reelle(e)}")
        table = None
    _cache_classement_api_football[cle] = table
    return table


def trouver_classement(team_id, league_id, season, nom_affichage):
    # Pas de classement possible sans compétition résolue (ex : équipe sans stats
    # trouvées par trouver_ligue_et_stats), ou pour une phase à élimination directe sans
    # tableau de classement (ex : 8es de finale de Ligue des Champions).
    if not league_id or not season:
        return None
    table = charger_classement_api_football(league_id, season)
    if not table:
        return None

    ligne = next((l for l in table if l.get("team", {}).get("id") == team_id), None)
    if not ligne:
        print(f"      ⚠️ {nom_affichage} introuvable au classement API-Football (ligue {league_id}/{season})")
        return None

    tous = ligne.get("all", {})
    print(f"      ✓ {nom_affichage} (API-Football, classement) : {ligne.get('rank')}e, "
          f"{ligne.get('points')} pts, forme {ligne.get('form')}")

    return {
        "source": "api_football_classement",
        "position": ligne.get("rank"),
        "points": ligne.get("points"),
        "matchs_joues": tous.get("played"),
        "buts_marques": tous.get("goals", {}).get("for"),
        "buts_encaisses": tous.get("goals", {}).get("against"),
        "difference_buts": ligne.get("goalsDiff"),
        "forme_recente": ligne.get("form"),  # ex: "WWDLW" sur les derniers matchs
    }


# Quota journalier API-Football épuisé (constaté le 07/11/2026 : runs 293, 294, 297, 298 à 0 match, abandonnés sans cause lisible). Vrai dès qu'un
# appel a répondu « request limit for the day » ; lu par backend/app/services/runs.py pour réutiliser la collecte du jour ou échouer avec la vraie cause.
QUOTA_API_FOOTBALL_EPUISE = False


def quota_api_football_epuise_dans(erreurs):
    """True si le champ « errors » d'API-Football (dict, liste ou texte) indique un quota atteint."""
    texte = str(erreurs or "").lower()
    return "request limit" in texte or "limit for the day" in texte or "rate limit" in texte


def recuperer_fixtures_api_football():
    """Interroge hier/aujourd'hui/demain (3 appels) pour éviter qu'un match ne disparaisse
    de la liste à cause d'un décalage de fuseau horaire entre l'heure locale et l'API."""
    global QUOTA_API_FOOTBALL_EPUISE
    QUOTA_API_FOOTBALL_EPUISE = False
    fixtures = []
    for delta_jours in (-1, 0, 1):
        date_cible = (datetime.now() + timedelta(days=delta_jours)).strftime("%Y-%m-%d")
        try:
            url = "https://v3.football.api-sports.io/fixtures"
            headers = {"x-apisports-key": API_FOOTBALL_KEY}
            params = {"date": date_cible}
            _respecter_rate_limit_api_football()
            r = SESSION.get(url, headers=headers, params=params, timeout=15)
            data = r.json()
            erreurs = data.get("errors")
            if erreurs:
                # API-Football renvoie souvent HTTP 200 même quota dépassé — seul le champ
                # "errors" (non vide) le révèle ; sans ce contrôle, un quota épuisé donnait
                # silencieusement "0 matchs", indiscernable d'un vrai jour sans match
                # (constaté le 2026-09-26, lors du repli de vérification des résultats).
                print(f"⚠️ API-Football erreur ({date_cible}) : {erreurs}")
                if quota_api_football_epuise_dans(erreurs):
                    QUOTA_API_FOOTBALL_EPUISE = True
                continue
            fixtures.extend(data.get("response", []))
        except Exception as e:
            print(f"⚠️ API-Football erreur ({date_cible}) : {e}")
    print(f"   → {len(fixtures)} matchs API-Football (hier/aujourd'hui/demain confondus)")
    return fixtures


# ============================================================
# CONFRONTATIONS DIRECTES (head-to-head), BLESSURES/SUSPENSIONS, PRÉDICTIONS — demande
# explicite de l'utilisateur (30/09/2026, plan Pro) : appeler les endpoints API-Football
# supplémentaires pertinents pour l'analyse d'un match (pas les endpoints hors-sujet pour un
# coupon de paris : trophées, transferts, biographies d'entraîneurs, stades...). Chacun
# dépend de donnees_af["fixture_id_api_football"] (le match doit avoir été identifié sur
# API-Football) — silencieusement absent sinon, comme le reste des sources API-Football.
# ============================================================

NB_CONFRONTATIONS_H2H = 10


@retry(stop=stop_after_attempt(2), wait=wait_fixed(2))
def _appel_head_to_head(home_id, away_id, n):
    _respecter_rate_limit_api_football()
    r = SESSION.get("https://v3.football.api-sports.io/fixtures/headtohead",
                      headers={"x-apisports-key": API_FOOTBALL_KEY},
                      params={"h2h": f"{home_id}-{away_id}", "last": n}, timeout=15)
    data = r.json()
    erreurs = data.get("errors")
    if erreurs:
        raise ValueError(f"API-Football a renvoyé une erreur : {erreurs}")
    return data.get("response", [])


def recuperer_head_to_head(home_id, away_id, nom_home, nom_away):
    """Confrontations directes passées entre les deux équipes (toutes compétitions
    confondues) : victoires de chaque équipe, nuls, moyenne de buts — un signal que le
    modèle Poisson (basé sur la forme générale) ne capture pas (ex : une équipe historiquement
    dominée par son adversaire malgré une meilleure forme récente)."""
    try:
        confrontations = _appel_head_to_head(home_id, away_id, NB_CONFRONTATIONS_H2H)
    except Exception as e:
        print(f"      ⚠️ Head-to-head introuvable pour {nom_home} vs {nom_away} après retries : {_cause_reelle(e)}")
        return None
    if not confrontations:
        return None

    victoires_home, victoires_away, nuls = 0, 0, 0
    buts_home_total, buts_away_total = 0, 0
    for fx in confrontations:
        equipes = fx.get("teams", {})
        est_home_domicile = equipes.get("home", {}).get("id") == home_id
        buts = fx.get("goals", {})
        bh = buts.get("home") if est_home_domicile else buts.get("away")
        ba = buts.get("away") if est_home_domicile else buts.get("home")
        if bh is None or ba is None:
            continue
        buts_home_total += bh
        buts_away_total += ba
        if bh > ba:
            victoires_home += 1
        elif ba > bh:
            victoires_away += 1
        else:
            nuls += 1

    matchs_jour = victoires_home + victoires_away + nuls
    if matchs_jour == 0:
        return None
    resultat = {
        "source": "api_football_head_to_head",
        "matchs_analyses": matchs_jour,
        "victoires_home": victoires_home,
        "victoires_away": victoires_away,
        "nuls": nuls,
        "buts_home_moyenne": round(buts_home_total / matchs_jour, 2),
        "buts_away_moyenne": round(buts_away_total / matchs_jour, 2),
    }
    print(f"      ✓ {nom_home} vs {nom_away} (API-Football, {matchs_jour} confrontation(s)) : "
          f"{victoires_home}V/{nuls}N/{victoires_away}V pour {nom_away}, "
          f"{resultat['buts_home_moyenne']}-{resultat['buts_away_moyenne']} buts en moyenne")
    return resultat


# Elo (18/10/2026, demande explicite après le constat Real Madrid-Sevilla : Elo seul=86,5%
# pour Real Madrid vs forme+H2H=57,3%, marché=78,7% — ni la forme sur 10 matchs ni le H2H ne
# capturent un écart de qualité d'effectif aussi marqué). Réutilise moteur.features.Historique.
# elo (déjà validé, walk-forward, jamais de fuite) depuis hist_matchs — PAS un recalcul depuis
# l'API-Football (coûterait des centaines d'appels par match, moins fiable qu'un historique
# complet déjà en base). Limité aux 5 championnats ayant 5 saisons d'historique en base
# (LIGUES_AVEC_HISTORIQUE_ELO) : la Ligue des Champions/Europa League n'y sont jamais répliquées.
LIGUES_AVEC_HISTORIQUE_ELO = {39, 140, 135, 78, 61}  # mêmes league_id que LIGUES_FILTRE_API_FOOTBALL, sans 2/3

_cache_historique_elo = {}  # {league_id: moteur.features.Historique} — un chargement par ligue par run


def recuperer_elo(home_id, away_id, league_id, date_match_iso):
    """{"elo_home": float, "elo_away": float} à la date du match (walk-forward, jamais de
    fuite), ou None si la compétition n'a pas d'historique 5 saisons en base, ou si la base
    est indisponible — jamais un run bloqué par cette étape (même principe que le reste des
    sources API-Football de ce module)."""
    if league_id not in LIGUES_AVEC_HISTORIQUE_ELO or not date_match_iso:
        return None
    try:
        hist = _cache_historique_elo.get(league_id)
        if hist is None:
            import sys
            from pathlib import Path
            racine_depot = Path(__file__).resolve().parent.parent
            for dossier in (str(racine_depot), str(racine_depot / "backend")):
                if dossier not in sys.path:
                    sys.path.insert(0, dossier)
            from app.database import SessionLocal
            from app.services.historique import charger_matchs
            from moteur.features import Historique
            with SessionLocal() as db:
                matchs = charger_matchs(db, competition_id=league_id)
            hist = Historique(matchs)
            _cache_historique_elo[league_id] = hist
        match_fictif = {"match_id": -1, "date": date_match_iso, "home_id": home_id, "away_id": away_id}
        elo_home, elo_away = hist.elo(match_fictif)
        return {"elo_home": round(elo_home, 1), "elo_away": round(elo_away, 1)}
    except Exception as e:
        print(f"      ⚠️ Elo indisponible (ligue {league_id}) : {_cause_reelle(e)}")
        return None


def recuperer_arbitre_cartons_moyenne(arbitre, league_id, date_match_iso):
    """{"arbitre_n": int, "arbitre_cartons_moy": float, "moy_ligue_cartons_par_equipe": float}
    à la date du match (walk-forward, jamais de fuite), ou None si l'arbitre n'est pas encore
    assigné (API-Football ne le renvoie souvent qu'à l'approche du coup d'envoi), si son
    historique est insuffisant (moins de 5 matchs), ou si la base est indisponible — jamais un
    run bloqué par cette étape (18/10/2026, "lance les deux", audit Agent 7 : réutilise
    moteur.features.construire_features, déjà validé mathématiquement, jamais une formule
    réimplémentée ici). Réutilise le même cache par ligue que recuperer_elo (un seul
    chargement par ligue par run, les deux signaux viennent du même Historique)."""
    if league_id not in LIGUES_AVEC_HISTORIQUE_ELO or not date_match_iso or not arbitre:
        return None
    try:
        hist = _cache_historique_elo.get(league_id)
        if hist is None:
            import sys
            from pathlib import Path
            racine_depot = Path(__file__).resolve().parent.parent
            for dossier in (str(racine_depot), str(racine_depot / "backend")):
                if dossier not in sys.path:
                    sys.path.insert(0, dossier)
            from app.database import SessionLocal
            from app.services.historique import charger_matchs
            from moteur.features import Historique
            with SessionLocal() as db:
                matchs = charger_matchs(db, competition_id=league_id)
            hist = Historique(matchs)
            _cache_historique_elo[league_id] = hist
        from moteur.features import construire_features
        match_fictif = {"match_id": -1, "date": date_match_iso, "home_id": 0, "away_id": 0,
                        "competition_id": league_id, "arbitre": arbitre}
        f = construire_features(match_fictif, hist)
        if not f.get("arbitre_n") or f["arbitre_n"] < 5 or not f.get("arbitre_cartons_moy"):
            return None
        moy_ligue = f["ligue"].get("yellow_cards_par_equipe")
        if not moy_ligue:
            return None
        return {"arbitre_n": f["arbitre_n"], "arbitre_cartons_moy": round(f["arbitre_cartons_moy"], 2),
                "moy_ligue_cartons_par_equipe": round(moy_ligue, 2)}
    except Exception as e:
        print(f"      ⚠️ Effet arbitre indisponible (ligue {league_id}) : {_cause_reelle(e)}")
        return None


@retry(stop=stop_after_attempt(2), wait=wait_fixed(2))
def _appel_blessures(fixture_id):
    _respecter_rate_limit_api_football()
    r = SESSION.get("https://v3.football.api-sports.io/injuries",
                      headers={"x-apisports-key": API_FOOTBALL_KEY},
                      params={"fixture": fixture_id}, timeout=15)
    data = r.json()
    erreurs = data.get("errors")
    if erreurs:
        raise ValueError(f"API-Football a renvoyé une erreur : {erreurs}")
    return data.get("response", [])


def recuperer_blessures(fixture_id, home_id, away_id, nom_home, nom_away):
    """Blessures/suspensions déclarées pour CE match précis (endpoint /injuries?fixture=),
    séparées par équipe — complémentaire aux résultats Serper (souvent plus à jour mais non
    structurés) : ici, liste exacte des joueurs et du motif (blessure/suspension) tel que
    déclaré à l'API. Une seule requête pour les deux équipes."""
    try:
        entrees = _appel_blessures(fixture_id)
    except Exception as e:
        print(f"      ⚠️ Blessures introuvables pour {nom_home} vs {nom_away} après retries : {_cause_reelle(e)}")
        return None
    if not entrees:
        return {"home": [], "away": []}

    par_equipe = {"home": [], "away": []}
    for entree in entrees:
        team_id = entree.get("team", {}).get("id")
        joueur = entree.get("player", {})
        fiche = {"nom": joueur.get("name"), "motif": joueur.get("reason"), "type": joueur.get("type")}
        if team_id == home_id:
            par_equipe["home"].append(fiche)
        elif team_id == away_id:
            par_equipe["away"].append(fiche)
    print(f"      ✓ {nom_home} vs {nom_away} (API-Football, blessures) : "
          f"{len(par_equipe['home'])} chez {nom_home}, {len(par_equipe['away'])} chez {nom_away}")
    return par_equipe


@retry(stop=stop_after_attempt(2), wait=wait_fixed(2))
def _appel_predictions(fixture_id):
    _respecter_rate_limit_api_football()
    r = SESSION.get("https://v3.football.api-sports.io/predictions",
                      headers={"x-apisports-key": API_FOOTBALL_KEY},
                      params={"fixture": fixture_id}, timeout=15)
    data = r.json()
    erreurs = data.get("errors")
    if erreurs:
        raise ValueError(f"API-Football a renvoyé une erreur : {erreurs}")
    return data.get("response", [])


def _pourcentage_api_football(valeur):
    """API-Football renvoie les pourcentages de /predictions sous forme de chaîne ("45%"),
    jamais un nombre — même nettoyage que _valeur_stat pour les stats détaillées."""
    if valeur is None:
        return None
    try:
        return float(str(valeur).replace("%", "").strip())
    except ValueError:
        return None


def recuperer_predictions(fixture_id, nom_home, nom_away):
    """Second avis probabiliste, indépendant du modèle Poisson interne : les prédictions
    propriétaires d'API-Football (vainqueur, over/under, conseil textuel) — un désaccord
    marqué entre les deux modèles est un signal utile pour l'IA stratège (moins de confiance
    sur ce marché), pas une vérité à suivre aveuglément."""
    try:
        reponse = _appel_predictions(fixture_id)
    except Exception as e:
        print(f"      ⚠️ Prédictions introuvables pour {nom_home} vs {nom_away} après retries : {_cause_reelle(e)}")
        return None
    if not reponse:
        return None

    p = reponse[0].get("predictions", {})
    pourcentages = p.get("percent") or {}
    resultat = {
        "source": "api_football_predictions",
        "vainqueur_conseille": (p.get("winner") or {}).get("name"),
        "victoire_home_pct": _pourcentage_api_football(pourcentages.get("home")),
        "victoire_away_pct": _pourcentage_api_football(pourcentages.get("away")),
        "nul_pct": _pourcentage_api_football(pourcentages.get("draw")),
        "buts_attendus_home": p.get("goals", {}).get("home"),
        "buts_attendus_away": p.get("goals", {}).get("away"),
        "over_under_conseille": p.get("under_over"),
        "conseil_texte": p.get("advice"),
    }
    print(f"      ✓ {nom_home} vs {nom_away} (API-Football, prédictions) : "
          f"{resultat['vainqueur_conseille'] or '—'}, {resultat['victoire_home_pct']}/"
          f"{resultat['nul_pct']}/{resultat['victoire_away_pct']}")
    return resultat


def assez_tot_avant_coup_envoi(depart_iso, maintenant=None):
    """Faux si le match commence dans moins de MINUTES_MIN_SELECTION_AUTO minutes (ou est
    déjà commencé). Une heure illisible ou absente n'exclut pas le match."""
    if not depart_iso:
        return True
    try:
        depart = datetime.fromisoformat(str(depart_iso).replace("Z", "+00:00"))
    except ValueError:
        return True
    if depart.tzinfo is None:
        depart = depart.replace(tzinfo=timezone.utc)
    maintenant = maintenant or datetime.now(timezone.utc)
    return depart - maintenant >= timedelta(minutes=MINUTES_MIN_SELECTION_AUTO)


def _correspond_au_filtre(fx, filtre):
    nom_tournoi = (fx.get("tournamentName") or "").lower()
    pays = (fx.get("categoryName") or "").lower()

    def _matche(entree):
        # 3e élément optionnel : mot-clé d'exclusion (ex: "friendl" + exclusion "club"
        # pour ne retenir que les amicaux d'ÉQUIPES NATIONALES, pas les amicaux de club).
        mot_cle_ligue, pays_attendu = entree[0], entree[1]
        mot_cle_exclu = entree[2] if len(entree) > 2 else None
        if mot_cle_exclu and mot_cle_exclu in nom_tournoi:
            return False
        return mot_cle_ligue in nom_tournoi and (pays_attendu is None or pays_attendu in pays)

    return any(_matche(entree) for entree in filtre)


def selectionner_matchs_du_jour(fixtures_oddspapi):
    """Sélectionne entre NB_MATCHS_MIN et NB_MATCHS_MAX matchs DIRECTEMENT depuis la liste
    de fixtures OddsPapi déjà récupérée (aucun appel réseau supplémentaire) — la découverte
    ne dépend plus d'API-Football (quota quotidien limité, et ses league_id ne couvrent que
    la saison régulière : 0 résultat pendant les creux estivaux). API-Football garde son
    rôle : enrichir avec les vraies stats historiques quand son quota le permet (voir
    trouver_ligue_et_stats), jamais pour décider quels matchs jouer aujourd'hui.

    Priorité aux grandes compétitions (COMPETITIONS_PRIORITAIRES) ; complète avec les autres
    matchs ayant des cotes réelles (hasOdds=true) si pas assez de grandes compétitions ce
    jour-là. Exclut toujours les équipes réserve/jeunes/amateurs repérables."""
    candidats_bruts = [
        fx for fx in fixtures_oddspapi
        if fx.get("hasOdds")
        and fx.get("statusName") == "Pre-Game"
        and assez_tot_avant_coup_envoi(fx.get("startTime"))
        and not contient_indicateur_reserve(fx.get("participant1Name", ""))
        and not contient_indicateur_reserve(fx.get("participant2Name", ""))
        and not est_competition_feminine(fx.get("tournamentName"), fx.get("categoryName"))
    ]

    # Dédoublonnage par paire d'équipes — OddsPapi renvoie parfois deux fois le même vrai
    # match (constaté en pratique), jamais vérifié avant faute de quoi le même match pourrait
    # être compté deux fois dans le ticket final.
    vus = set()
    candidats = []
    for fx in candidats_bruts:
        cle = (fx.get("participant1Name"), fx.get("participant2Name"))
        if cle in vus:
            continue
        vus.add(cle)
        candidats.append(fx)

    # Filtre multi-ligues (ex: les 5 grands championnats seulement aujourd'hui) — appliqué
    # AVANT le tri prioritaires/reste pour que le repli ne réintroduise pas d'autres ligues.
    if FILTRE_LIGUES_UNIQUES:
        avant = len(candidats)
        tous_candidats = candidats
        candidats = [fx for fx in tous_candidats if _correspond_au_filtre(fx, FILTRE_LIGUES_UNIQUES)]
        noms_filtre = ", ".join(f"{lg} ({p})" if p else lg for lg, p in FILTRE_LIGUES_UNIQUES)
        print(f"   🎯 Filtre multi-ligues actif : {noms_filtre} — {len(candidats)}/{avant} candidats retenus")

        if len(candidats) < NB_MATCHS_MIN and FILTRE_LIGUES_SECOURS and ACTIVER_SECOURS_HORS_FILTRE:
            deja = {id(fx) for fx in candidats}
            secours = [fx for fx in tous_candidats
                       if id(fx) not in deja and _correspond_au_filtre(fx, FILTRE_LIGUES_SECOURS)]
            candidats = candidats + secours
            print(f"   🛟 Moins de {NB_MATCHS_MIN} matchs dans les grands championnats (trêve internationale ?) — "
                  f"{len(secours)} match(s) ajouté(s) depuis les compétitions de secours "
                  f"(Ligue des nations, coupes d'Europe, 2es divisions...).")

        if not candidats and avant > 0:
            # Diagnostic : le filtre n'a RIEN retenu alors que des matchs existaient avant
            # filtrage — signe quasi certain que le nom de tournoi/pays attendu ne correspond
            # pas à ce qu'OddsPapi renvoie réellement (ex: "EPL" au lieu de "Premier League").
            # On affiche les (tournoi, pays) réels vus, triés par fréquence, pour corriger
            # FILTRE_LIGUES_UNIQUES avec les vraies valeurs plutôt que deviner.
            from collections import Counter
            paires_vues = Counter(
                (fx.get("tournamentName") or "?", fx.get("categoryName") or "?")
                for fx in candidats_bruts
            )
            print(f"   🔍 Aucun candidat ne correspond — voici les {min(20, len(paires_vues))} "
                  f"tournoi(s)/pays réellement vus par OddsPapi aujourd'hui (les plus fréquents) :")
            for (tournoi, pays), nb in paires_vues.most_common(20):
                print(f"      • \"{tournoi}\" — pays: \"{pays}\" ({nb} match(s))")
            print("   → Compare ces valeurs EXACTES à FILTRE_LIGUES_UNIQUES en haut du fichier "
                  "et corrige les mots-clés si besoin.")

    def est_prioritaire(fx):
        # Demande explicite du 03/10/2026 : en sélection automatique (aucune liste manuelle),
        # l'IA/Python choisissait parmi n'importe quel match ayant des cotes réelles — y
        # compris des clubs totalement obscurs (Comoros, J3 League japonaise, K3 League
        # coréenne...) quand aucun grand championnat européen n'était en cours à l'heure de la
        # collecte, alors que des équipes nationales ou des compétitions reconnues (Ligue des
        # Nations, Gold Cup, 2es divisions majeures...) étaient disponibles. FILTRE_LIGUES_
        # SECOURS listait déjà ces compétitions reconnues, mais seulement comme repli DERRIÈRE
        # FILTRE_LIGUES_UNIQUES (désactivé depuis le 02/10/2026) — jamais utilisé pour trier la
        # sélection automatique elle-même. Reprend cette même liste ICI, inconditionnellement,
        # pour continuer à préférer les compétitions reconnues sur les obscures même sans le
        # filtre multi-ligues actif.
        nom_tournoi = (fx.get("tournamentName") or "").lower()
        pays = (fx.get("categoryName") or "").lower()
        if any(mot_cle in nom_tournoi for mot_cle in COMPETITIONS_EUROPEENNES_UNIQUES):
            return True
        if any(mot_cle in nom_tournoi for mot_cle in LIGUES_DOMESTIQUES_MAJEURES.get(pays, ())):
            return True
        return _correspond_au_filtre(fx, FILTRE_LIGUES_SECOURS)

    prioritaires = sorted((fx for fx in candidats if est_prioritaire(fx)), key=lambda fx: fx.get("startTime", ""))
    reste = sorted((fx for fx in candidats if not est_prioritaire(fx)), key=lambda fx: fx.get("startTime", ""))

    selection = (prioritaires + reste)[:NB_CANDIDATS_A_SONDER]
    nb_prioritaires_retenus = sum(1 for fx in selection if est_prioritaire(fx))

    matchs = [(fx["participant1Name"], fx["participant2Name"]) for fx in selection]
    if matchs:
        print(f"   ✓ {len(matchs)} match(s) sélectionné(s) avec cotes réelles "
              f"({nb_prioritaires_retenus} grande(s) compétition(s) prioritaire(s), sur {len(candidats)} candidats au total) :")
        for h, a in matchs:
            print(f"      • {h} vs {a}")
        if len(matchs) < NB_MATCHS_MIN:
            print(f"   ⚠️ Seulement {len(matchs)} match(s) trouvé(s) avec cotes réelles (objectif minimum : {NB_MATCHS_MIN}).")
    else:
        print("   ⚠️ Aucun match avec cotes réelles trouvé sur OddsPapi — repli sur MATCHS_MANUELS s'il date d'aujourd'hui")
    return matchs


# 5 championnats domestiques (même esprit que FILTRE_LIGUES_UNIQUES côté OddsPapi) + Ligue des
# Champions/Europa League (demande explicite du 13/10/2026, après constat réel : les 5
# domestiques font tous relâche pendant les semaines de coupe d'Europe — 0 match trouvé le
# 13/10/2026 — alors que des matchs de clubs européens majeurs ont bien lieu ce jour-là,
# jusque-là seulement couverts par la liste manuelle codée en dur). IDs déjà utilisés dans
# LIGUES_MAJEURES, par league_id API-Football (système d'identifiants différent d'OddsPapi,
# qui utilise tournamentName/categoryName).
# 5 championnats domestiques seuls (les autres identifiants de LIGUES_FILTRE_API_FOOTBALL sont les coupes d'Europe).
LIGUES_DOMESTIQUES_ORDRE = (39, 140, 135, 78, 61)   # ordre du tour de rôle entre les championnats
LIGUES_DOMESTIQUES_API_FOOTBALL = set(LIGUES_DOMESTIQUES_ORDRE)
NB_MATCHS_POOL = int(os.getenv("NB_MATCHS_POOL") or "20")   # 24/10/2026 : 19 matchs ce jour-là, tous dans le pool   # matchs du pool quotidien : les 3 coupons les reprennent tous

LIGUES_FILTRE_API_FOOTBALL = {
    2,    # UEFA Champions League
    3,    # UEFA Europa League
    39,   # Premier League (Angleterre)
    140,  # La Liga (Espagne)
    135,  # Serie A (Italie)
    78,   # Bundesliga (Allemagne)
    61,   # Ligue 1 (France)
    # Coupes nationales (28/10/2026 ; la Conference League reste exclue, demande du 13/10/2026) : 18 matchs le soir de League Cup / DFB-Pokal / Serie A, 5 seulement
    # retenus faute de ces compétitions -> aucun coupon possible). Elles complètent le pool après les championnats.
    45,   # FA Cup (Angleterre)
    48,   # EFL Cup / League Cup (Angleterre)
    81,   # DFB-Pokal (Allemagne)
    137,  # Coppa Italia (Italie)
    143,  # Copa del Rey (Espagne)
    66,   # Coupe de France
}


# Matchs du JOUR seulement (21/10/2026, question explicite : "pourquoi tu intègres les matchs du
# 22 octobre, de demain ?") : la fenêtre de fixtures couvre hier/aujourd'hui/demain et la sélection
# ne filtrait que le statut "NS" puis triait par coup d'envoi — quand les matchs du jour sont
# déjà commencés (cron de l'après-midi) ou peu nombreux, ceux de demain remplissaient la liste
# (26 matchs retenus à 17h sur un jour de 10 matchs). Un run ponctuel (DATE_CIBLE_DEBUT/FIN)
# garde sa propre fenêtre ; MATCHS_UNIQUEMENT_DU_JOUR=0 rétablit l'ancien comportement.
MATCHS_UNIQUEMENT_DU_JOUR = (os.getenv("MATCHS_UNIQUEMENT_DU_JOUR") or "1").strip().lower() not in ("0", "false", "non", "no")


# PLAN B (demande de l'utilisateur, 06/11/2026) : quand AUCUN match n'est trouvé dans LIGUES_FILTRE_API_FOOTBALL
# (5 championnats + C1/C3 + coupes nationales), on élargit aux 10 meilleurs championnats européens : les 5
# ci-dessus + Eredivisie (88), Liga Portugal (94), Pro League belge (144), Süper Lig (203), Premiership écossaise (179).
# Désactivable : PLAN_B_10_CHAMPIONNATS=0.
LIGUES_PLAN_B_API_FOOTBALL = {88, 94, 144, 203, 179}
PLAN_B_10_CHAMPIONNATS = (os.getenv("PLAN_B_10_CHAMPIONNATS") or "1").strip().lower() not in ("0", "false", "non", "no")


def selectionner_matchs_du_jour_api_football(fixtures_api_football, aujourd_hui=None):
    """Sélection API-Football avec plan B : si aucun match dans les compétitions habituelles, élargit
    aux 10 meilleurs championnats européens (LIGUES_PLAN_B_API_FOOTBALL)."""
    matchs = _selectionner_api_football(fixtures_api_football, aujourd_hui, LIGUES_FILTRE_API_FOOTBALL)
    if not matchs and PLAN_B_10_CHAMPIONNATS:
        print("   ↪️ Plan B : aucun match dans les compétitions habituelles — élargissement aux 10 meilleurs "
              "championnats européens (+ Eredivisie, Liga Portugal, Pro League, Süper Lig, Premiership).")
        matchs = _selectionner_api_football(fixtures_api_football, aujourd_hui,
                                            LIGUES_FILTRE_API_FOOTBALL | LIGUES_PLAN_B_API_FOOTBALL)
    return matchs


def _selectionner_api_football(fixtures_api_football, aujourd_hui, ligues):
    """Équivalent de selectionner_matchs_du_jour, mais 100% API-Football (jamais OddsPapi) —
    actif uniquement quand FOURNISSEUR_COTES=api_football (voir collecter_donnees). Filtre sur
    LIGUES_FILTRE_API_FOOTBALL (5 championnats domestiques + Ligue des Champions/Europa
    League), statut "NS" (Not Started, jamais un match déjà commencé/terminé), délai avant
    coup d'envoi (assez_tot_avant_coup_envoi, même garde-fou que le chemin OddsPapi),
    exclusion réserve/jeunes et compétitions féminines, dédoublonnage par paire d'équipes —
    même esprit que selectionner_matchs_du_jour, source différente. AUCUN repli "secours hors
    filtre" ici (pas demandé, pas deviné) : si aucune des compétitions configurées ne joue, la
    liste est simplement vide."""
    candidats, vus = [], set()
    for fx in fixtures_api_football:
        statut = ((fx.get("fixture") or {}).get("status") or {}).get("short")
        if statut != "NS":
            continue
        league_id = (fx.get("league") or {}).get("id")
        if league_id not in ligues:
            continue
        depart = (fx.get("fixture") or {}).get("date")
        if not assez_tot_avant_coup_envoi(depart):
            continue
        if MATCHS_UNIQUEMENT_DU_JOUR and not (DATE_CIBLE_DEBUT and DATE_CIBLE_FIN):
            jour_match = _date_iso(depart)
            jour_ref = aujourd_hui or datetime.now(timezone.utc).date()
            if jour_match is not None and jour_match.astimezone(timezone.utc).date() != jour_ref:
                continue  # match d'un autre jour (demain) : jamais mélangé aux matchs du jour
        elif DATE_CIBLE_DEBUT and DATE_CIBLE_FIN:
            # Période demandée (date_debut / date_fin du workflow) : seuls les matchs DE cette période (25/10/2026 : un run
            # « 25 octobre » reprenait PSG – Lyon et Sevilla – Osasuna du 26, car les fixtures hier/aujourd'hui/demain
            # étaient toutes retenues). Date du coup d'envoi en UTC, bornes incluses.
            jour_match = _date_iso(depart)
            if jour_match is not None and not (
                    DATE_CIBLE_DEBUT <= jour_match.astimezone(timezone.utc).date().isoformat() <= DATE_CIBLE_FIN):
                continue
        home = (fx.get("teams") or {}).get("home", {}).get("name") or ""
        away = (fx.get("teams") or {}).get("away", {}).get("name") or ""
        if contient_indicateur_reserve(home) or contient_indicateur_reserve(away):
            continue
        if est_equipe_feminine_api_football(home) or est_equipe_feminine_api_football(away):
            continue
        cle = (home, away)
        if cle in vus:
            continue
        vus.add(cle)
        candidats.append((home, away, depart or "", league_id))

    # Pool de NB_MATCHS_POOL matchs (5 par défaut, demande du 22/10/2026 : « concentre-toi sur les 5 matchs
    # des grands championnats et un peu de mélange ») : un match par championnat à tour de rôle
    # (Premier League, La Liga, Serie A, Bundesliga, Ligue 1, du plus proche coup d'envoi au plus lointain)
    # pour mélanger les ligues ; si les championnats ne suffisent pas, les coupes d'Europe complètent.
    par_ligue = {lid: sorted((c for c in candidats if c[3] == lid), key=lambda c: c[2])
                 for lid in LIGUES_DOMESTIQUES_ORDRE}
    domestiques = []
    while any(par_ligue.values()) and len(domestiques) < NB_MATCHS_POOL:
        for lid in LIGUES_DOMESTIQUES_ORDRE:
            if par_ligue[lid] and len(domestiques) < NB_MATCHS_POOL:
                domestiques.append(par_ligue[lid].pop(0))
    coupes = sorted((c for c in candidats if c[3] not in LIGUES_DOMESTIQUES_API_FOOTBALL), key=lambda c: c[2])
    candidats = domestiques + coupes[:max(0, NB_MATCHS_POOL - len(domestiques))]
    matchs = [(h, a) for h, a, _, _ in candidats][:NB_CANDIDATS_A_SONDER]
    if matchs:
        print(f"   ✓ {len(matchs)} match(s) sélectionné(s) (API-Football, 5 grands championnats + C1/C3) :")
        for h, a in matchs:
            print(f"      • {h} vs {a}")
        if len(matchs) < NB_MATCHS_MIN:
            print(f"   ⚠️ Seulement {len(matchs)} match(s) trouvé(s) (objectif minimum : {NB_MATCHS_MIN}).")
    else:
        print("   ⚠️ Aucun match trouvé via API-Football dans les compétitions configurées "
              "(5 grands championnats + C1/C3) — repli sur MATCHS_MANUELS s'il date d'aujourd'hui")
    return matchs


ECART_MAX_HEURES_FIXTURES = 24


def _date_iso(valeur):
    try:
        d = datetime.fromisoformat(str(valeur).replace("Z", "+00:00"))
    except (TypeError, ValueError):
        return None
    return d if d.tzinfo else d.replace(tzinfo=timezone.utc)


def meme_rencontre_dans_le_temps(date_a, date_b, ecart_max_heures=ECART_MAX_HEURES_FIXTURES):
    """Deux fixtures (API-Football, OddsPapi) des mêmes équipes ne désignent le MÊME match que
    si leurs coups d'envoi sont proches — constaté le 03/10/2026 : Cayman Islands vs Puerto Rico
    apparié au match du 02/10 (double confrontation de qualification) alors que la cote portait
    sur celui du 04/10, d'où une mauvaise heure et des stats/H2H calculés pour le mauvais match.
    Date illisible ou absente : pas de rejet (pas de preuve d'erreur)."""
    a, b = _date_iso(date_a), _date_iso(date_b)
    if a is None or b is None:
        return True
    return abs(a - b) <= timedelta(hours=ecart_max_heures)


def _donnees_api_football(fx_af):
    return {
        "home_name": fx_af.get("teams", {}).get("home", {}).get("name"),
        "away_name": fx_af.get("teams", {}).get("away", {}).get("name"),
        "home_id": fx_af.get("teams", {}).get("home", {}).get("id"),
        "away_id": fx_af.get("teams", {}).get("away", {}).get("id"),
        "league_id": fx_af.get("league", {}).get("id"),
        "league_name": fx_af.get("league", {}).get("name"),
        "season": fx_af.get("league", {}).get("season"),
        "fixture_date": fx_af.get("fixture", {}).get("date"),
        "fixture_id_api_football": fx_af.get("fixture", {}).get("id"),
        # Arbitre (18/10/2026, "lance les deux" — effet arbitre sur les cartons, audit Agent 7) :
        # API-Football ne l'assigne souvent qu'à l'approche du coup d'envoi — None la plupart
        # du temps pour un match encore lointain, jamais inventé. Même champ que hist_matchs.
        # arbitre (moteur/features.py), pour réutiliser recuperer_arbitre_cartons_moyenne tel
        # quel avec le nom exact renvoyé par API-Football.
        "referee": fx_af.get("fixture", {}).get("referee"),
    }


def trouver_fixture_api_football(home_cherche, away_cherche, tous_fixtures):
    cible_contient_reserve = contient_indicateur_reserve(home_cherche) or contient_indicateur_reserve(away_cherche)
    meilleur_score, meilleur_fx = 0, None
    for fx in tous_fixtures:
        home_api = fx.get("teams", {}).get("home", {}).get("name", "")
        away_api = fx.get("teams", {}).get("away", {}).get("name", "")
        # Rejet immédiat : candidat "réserve/jeunes" alors que la demande ne l'est pas
        if not cible_contient_reserve and (contient_indicateur_reserve(home_api) or contient_indicateur_reserve(away_api)):
            continue
        score = score_paire_equipes(home_cherche, away_cherche, home_api, away_api)
        if score > meilleur_score:
            meilleur_score, meilleur_fx = score, fx
    if meilleur_score >= SEUIL_MATCH_ACCEPTABLE:
        return meilleur_fx, meilleur_score
    return None, meilleur_score


# ============================================================
# ODDSPAPI — 1 appel fixtures + 1 appel odds par match trouvé
# ============================================================

def verifier_quota_oddspapi():
    try:
        r = SESSION.get("https://api.oddspapi.io/v4/sports", params={"apiKey": ODDSPAPI_KEY}, timeout=(5, 10), verify=VERIFIER_SSL_ODDSPAPI)
        if r.status_code == 401:
            print("   ❌ Clé OddsPapi invalide (401) — vérifie ODDSPAPI_KEY dans envi.local")
            return False
        if r.status_code == 429:
            print(f"   ❌ Quota OddsPapi déjà épuisé — {r.text[:200]}")
            return False
        if r.status_code != 200:
            print(f"   ⚠️ OddsPapi statut inattendu au check préalable : {r.status_code}")
            return False
        return True
    except Exception as e:
        print(f"   ⚠️ Impossible de vérifier OddsPapi : {e}")
        return False


# Fenêtre de collecte normale : aujourd'hui + 2 jours. DATE_CIBLE_DEBUT/DATE_CIBLE_FIN
# (AAAA-MM-JJ) permettent de viser une période différente pour un run ponctuel — ex: demande
# explicite de l'utilisateur du 29/09/2026 de préparer un coupon pour le 10-12 octobre plutôt
# que le jour même, pendant la trêve internationale où aucun grand championnat ne joue.
DATE_CIBLE_DEBUT = os.getenv("DATE_CIBLE_DEBUT")
DATE_CIBLE_FIN = os.getenv("DATE_CIBLE_FIN")


@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=5, max=30),
       retry=retry_if_not_exception_type(QuotaOddsPapiEpuise))
def _telecharger_fixtures_oddspapi():
    if DATE_CIBLE_DEBUT and DATE_CIBLE_FIN:
        date_from = f"{DATE_CIBLE_DEBUT}T00:00:00Z"
        # fin INCLUSIVE : date_debut == date_fin donnait une fenêtre vide (from == to) — OddsPapi
        # renvoyait alors des matchs sans rapport avec le jour demandé.
        date_to = (datetime.strptime(DATE_CIBLE_FIN, "%Y-%m-%d") + timedelta(days=1)).strftime("%Y-%m-%dT00:00:00Z")
    else:
        date_from = datetime.now(timezone.utc).strftime("%Y-%m-%dT00:00:00Z")
        date_to = (datetime.now(timezone.utc) + timedelta(days=2)).strftime("%Y-%m-%dT00:00:00Z")
    url = "https://api.oddspapi.io/v4/fixtures"
    params = {"apiKey": ODDSPAPI_KEY, "sportId": 10, "from": date_from, "to": date_to}
    r = SESSION_ODDSPAPI.get(url, params=params, timeout=(5, 20), verify=VERIFIER_SSL_ODDSPAPI)
    if r.status_code == 429:
        print(f"   ⚠️ OddsPapi fixtures 429 — corps: {r.text[:200]}")
    _lever_si_429_oddspapi(r)
    if r.status_code == 401:
        print(f"   ❌ OddsPapi fixtures 401 — clé invalide : {r.text[:200]}")
        return []
    if r.status_code != 200:
        print(f"   ⚠️ OddsPapi fixtures status {r.status_code} — corps: {r.text[:200]}")
        return []
    fixtures = r.json()
    return fixtures if isinstance(fixtures, list) else []


def trouver_fixture_oddspapi(home_cherche, away_cherche, fixtures_oddspapi):
    cible_contient_reserve = contient_indicateur_reserve(home_cherche) or contient_indicateur_reserve(away_cherche)
    meilleur_score, meilleur_fx = 0, None
    for fx in fixtures_oddspapi:
        p1 = fx.get("participant1Name", "")
        p2 = fx.get("participant2Name", "")
        if not cible_contient_reserve and (contient_indicateur_reserve(p1) or contient_indicateur_reserve(p2)):
            continue
        score = score_paire_equipes(home_cherche, away_cherche, p1, p2)
        if score > meilleur_score:
            meilleur_score, meilleur_fx = score, fx
    if meilleur_score >= SEUIL_MATCH_ACCEPTABLE:
        return meilleur_fx, meilleur_score
    return None, meilleur_score


def get_market_names():
    if MARKET_NAMES_CACHE:
        return MARKET_NAMES_CACHE
    try:
        r = SESSION_ODDSPAPI.get("https://api.oddspapi.io/v4/markets", params={"apiKey": ODDSPAPI_KEY}, timeout=(5, 15), verify=VERIFIER_SSL_ODDSPAPI)
        data = r.json()
        for m in data:
            if m.get("sportId") == 10:
                outcomes_map = {str(o["outcomeId"]): o["outcomeName"] for o in m.get("outcomes", [])}
                MARKET_NAMES_CACHE[str(m["marketId"])] = {
                    "name": m.get("marketName"), "type": m.get("marketType"),
                    "handicap": m.get("handicap"), "period": m.get("period"), "outcomes": outcomes_map
                }
    except Exception as e:
        print(f"⚠️ Erreur récupération noms de marchés : {e}")
    return MARKET_NAMES_CACHE


@retry(stop=stop_after_attempt(5), wait=wait_exponential(multiplier=1, min=5, max=20),
       retry=retry_if_not_exception_type(QuotaOddsPapiEpuise))
def _telecharger_odds_oddspapi(fixture_id):
    url_odds = "https://api.oddspapi.io/v4/odds"
    params_odds = {"apiKey": ODDSPAPI_KEY, "fixtureId": fixture_id, "bookmakers": "1xbet", "oddsFormat": "decimal"}
    r2 = SESSION_ODDSPAPI.get(url_odds, params=params_odds, timeout=(5, 20), verify=VERIFIER_SSL_ODDSPAPI)
    _lever_si_429_oddspapi(r2)
    if r2.status_code != 200:
        print(f"      ⚠️ OddsPapi odds status {r2.status_code} — corps: {r2.text[:200]}")
        return None
    return r2.json()


def recuperer_marches_pour_fixture(fixture_id):
    """Récupère TOUS les marchés 1xbet, y compris le 1X2 (Full Time Result) — demande
    explicite de l'utilisateur (01/10/2026) : "même 1x2 ne exclu pas du tout" — plus aucune
    exclusion par catégorie à la collecte, cohérent avec le principe déjà appliqué partout
    ailleurs depuis le 30/09/2026 ("ne filtre pas les odds, donne brut à l'IA, laisse-la
    juger"). Avant ce jour, le 1X2 était le seul marché encore filtré ici (motif jamais
    documenté) ; le vocabulaire reste brut (noms de marché et de sélection tels que fournis
    par OddsPapi, sans simplification)."""
    global _quota_oddspapi_epuise
    if _quota_oddspapi_epuise:
        print("      ⏭️ Quota OddsPapi déjà épuisé ce run — aucun nouvel appel /odds.")
        return None
    try:
        data = _telecharger_odds_oddspapi(fixture_id)
    except QuotaOddsPapiEpuise as e:
        _quota_oddspapi_epuise = True
        print(f"      ⚠️ {e} — plus aucun appel /odds pour le reste du run.")
        return None
    except Exception as e:
        print(f"      ⚠️ OddsPapi odds indisponible après retries : {_cause_reelle(e)}")
        return None
    if not data:
        print(f"      → Diagnostic : OddsPapi renvoie une réponse vide pour ce fixtureId "
              f"(aucune cote, pour aucun bookmaker — probablement pas encore ouvert chez OddsPapi).")
        return None

    noms_marches = get_market_names()
    tous_marches = []
    marches_bruts_1xbet = 0
    for event in (data if isinstance(data, list) else [data]):
        tous_bookmakers = sorted((event.get("bookmakerOdds") or {}).keys())
        bookmaker_odds = event.get("bookmakerOdds", {}).get("1xbet", {})
        markets = bookmaker_odds.get("markets", {})
        marches_bruts_1xbet += len(markets)
        if not markets:
            if tous_bookmakers:
                print(f"      → Diagnostic : OddsPapi a des cotes pour ce fixture, mais pas pour 1xbet "
                      f"(bookmakers disponibles : {', '.join(tous_bookmakers)}).")
            else:
                print(f"      → Diagnostic : OddsPapi connaît ce fixture mais AUCUN bookmaker (1xbet "
                      f"compris) n'a encore posté de cote pour ce match — pas encore ouvert, pas un "
                      f"problème de nom/correspondance.")
        for market_id, market_data in markets.items():
            info_marche = noms_marches.get(str(market_id), {})

            nom_marche_brut = info_marche.get("name", f"Marché {market_id}")
            marche_type = info_marche.get("type", "")
            handicap = info_marche.get("handicap")
            periode = info_marche.get("period")
            outcomes_noms = info_marche.get("outcomes", {})
            outcomes_data = market_data.get("outcomes", {})

            selections = []
            for outcome_id, outcome_data in outcomes_data.items():
                players = outcome_data.get("players", {})
                prix = players.get("0", {}).get("price")
                outcome_brut = outcomes_noms.get(str(outcome_id), f"Option {outcome_id}")
                if prix:
                    # Vocabulaire brut conservé tel quel, aucune traduction/simplification
                    selections.append({"selection": outcome_brut, "cote": prix})

            if selections:
                tous_marches.append({
                    "marche_id": market_id,
                    "marche": nom_marche_brut,
                    "type": marche_type,
                    "handicap": handicap,
                    "periode": periode,
                    "selections": selections,
                })
    if not tous_marches and marches_bruts_1xbet:
        print(f"      → Diagnostic : 1xbet liste {marches_bruts_1xbet} marché(s) pour ce fixture, "
              f"mais aucune cote exploitable (toutes les sélections sont à prix nul/suspendu).")
    return tous_marches if tous_marches else None


# ============================================================
# SERPER — contexte web brut (forme, blessures, preview) — 1 appel par match
# ============================================================

@retry(stop=stop_after_attempt(2), wait=wait_fixed(3))
def _appel_serper(query):
    url = "https://google.serper.dev/search"
    headers = {"X-API-KEY": SERPER_API_KEY, "Content-Type": "application/json"}
    r = SESSION.post(url, json={"q": query}, headers=headers, timeout=10)
    if r.status_code != 200:
        print(f"      ⚠️ Serper status {r.status_code}")
        return None
    return r.json()


def collecter_contexte_serper(home, away):
    if not SERPER_API_KEY:
        return None
    query = f"{home} vs {away} preview blessures forme"
    try:
        data = _appel_serper(query)
    except Exception as e:
        print(f"      ⚠️ Serper indisponible après retries : {_cause_reelle(e)}")
        return None
    if not data:
        return None
    resultats = data.get("organic", [])[:5]
    return {
        "query": query,
        "resultats": [
            {"titre": item.get("title"), "extrait": item.get("snippet"), "lien": item.get("link")}
            for item in resultats
        ],
    }


# ============================================================
# COLLECTE — pas de calcul, juste API-Football + OddsPapi + Serper bruts
# ============================================================

def collecter_donnees():
    print(f"🚀 Collecte de données brutes pour {NB_MATCHS_MIN} à {NB_MATCHS_MAX} matchs "
          f"(API-Football + stats historiques + OddsPapi + Serper)...")

    # FOURNISSEUR_COTES=api_football (demande explicite du 13/10/2026 : "n'utilise pas
    # oddspapi et utilise tout api football") : OddsPapi n'est appelé à AUCUNE étape, y
    # compris cette liste de fixtures — fixtures_oddspapi reste [] pour tout le reste de la
    # collecte, et tous_fixtures_af est récupéré ICI (au lieu de plus bas) pour servir à la
    # fois à la sélection automatique (ci-dessous) et à la recherche par match (plus bas).
    if FOURNISSEUR_COTES == "api_football":
        print("   ℹ️ FOURNISSEUR_COTES=api_football — OddsPapi désactivé pour cette collecte "
              "(aucun appel, ni fixtures ni cotes).")
        fixtures_oddspapi = []
        tous_fixtures_af = recuperer_fixtures_api_football()
    else:
        print("   → Récupération de la liste des fixtures OddsPapi (1 seul appel)...")
        try:
            fixtures_oddspapi = _telecharger_fixtures_oddspapi()
            print(f"   ✓ {len(fixtures_oddspapi)} fixtures OddsPapi chargées")
        except Exception as e:
            print(f"   ⚠️ OddsPapi fixtures indisponible après retries : {_cause_reelle(e)}")
            fixtures_oddspapi = []
        tous_fixtures_af = None  # récupéré plus bas, seulement s'il y a des matchs à traiter
    matchs_manuels_env = _parser_matchs_manuels_env(MATCHS_MANUELS_ENV)
    # Comparée à la date cible du run (DATE_CIBLE_DEBUT) quand elle est fournie, sinon à
    # aujourd'hui — sans ça, une sélection manuelle préparée pour une période future (ex: un
    # run lancé le 29/09 pour des matchs du 13/10) serait toujours jugée "périmée", puisque
    # "aujourd'hui" ne correspondrait jamais à la date de la liste avant le jour J lui-même.
    date_reference = DATE_CIBLE_DEBUT or datetime.now().strftime("%Y-%m-%d")
    liste_manuelle_du_jour = date_reference in MATCHS_MANUELS_DATES
    if SELECTION_MANUELLE_ACTIVE and not liste_manuelle_du_jour and not matchs_manuels_env:
        print(f"   ⚠️ Sélection manuelle active mais MATCHS_MANUELS couvre {sorted(MATCHS_MANUELS_DATES)} "
              f"(périmée pour {date_reference}) — ignorée, bascule sur la sélection automatique.")
    # Mode manuel RÉELLEMENT utilisé ce jour-là : une liste périmée ne désactive pas les règles
    # de la sélection automatique (arrêt à NB_MATCHS_MAX, exclusion féminines / sans cotes).
    # La liste fournie via le workflow (champ "Matchs manuels") est prioritaire — donnée
    # exprès pour ce run, jamais "périmée".
    mode_manuel = bool(matchs_manuels_env) or (SELECTION_MANUELLE_ACTIVE and liste_manuelle_du_jour)
    if matchs_manuels_env:
        print(f"   🎯 Sélection manuelle fournie via le workflow — {len(matchs_manuels_env)} match(s), "
              f"sélection automatique par ligue ignorée.")
        matchs_a_traiter = matchs_manuels_env
    elif mode_manuel:
        print(f"   🎯 Sélection manuelle active — {len(MATCHS_MANUELS)} match(s) fournis directement, "
              f"sélection automatique par ligue ignorée.")
        matchs_a_traiter = MATCHS_MANUELS
    elif FOURNISSEUR_COTES == "api_football":
        print("   → Sélection des matchs du jour (source API-Football, 5 grands championnats + "
              "C1/C3, OddsPapi jamais interrogé)...")
        matchs_a_traiter = selectionner_matchs_du_jour_api_football(tous_fixtures_af)
        if not matchs_a_traiter and liste_manuelle_du_jour:
            matchs_a_traiter = MATCHS_MANUELS
    else:
        print("   → Sélection des matchs du jour (source OddsPapi, indépendante du quota API-Football)...")
        matchs_a_traiter = selectionner_matchs_du_jour(fixtures_oddspapi)
        if not matchs_a_traiter and liste_manuelle_du_jour:
            matchs_a_traiter = MATCHS_MANUELS

    # Complément automatique de la sélection manuelle — DÉSACTIVÉ (demande explicite du
    # 02/10/2026, après que ce mécanisme a ajouté 3 matchs amicaux de club non demandés par
    # l'utilisateur, en plus du problème équivalent du run 75/79 avec Botola Pro / Segunda).
    # Un run manuel traite désormais UNIQUEMENT les matchs fournis, sans aucun ajout.
    nb_manuels = len(matchs_a_traiter)
    if mode_manuel and COMPLEMENT_AUTOMATIQUE_ACTIF:
        candidats_auto = (selectionner_matchs_du_jour_api_football(tous_fixtures_af or [])
                          if FOURNISSEUR_COTES == "api_football" else selectionner_matchs_du_jour(fixtures_oddspapi))
        deja_demandes = list(matchs_a_traiter)

        def _deja_couvert(home, away):
            return any(score_paire_equipes(home, away, h2, a2) >= SEUIL_MATCH_ACCEPTABLE
                       for h2, a2 in deja_demandes)

        supplement = [(h, a) for h, a in candidats_auto if not _deja_couvert(h, a)]
        if supplement:
            print(f"   ➕ {len(supplement)} match(s) automatique(s) ajouté(s) à la suite des {nb_manuels} "
                  "manuel(s), au cas où ils ne suffiraient pas à eux seuls (jamais à la place).")
            matchs_a_traiter = matchs_a_traiter + supplement

    # Appelé seulement s'il y a au moins un candidat à traiter (constaté le 09/10/2026 : quand
    # OddsPapi est indisponible/quota épuisé, matchs_a_traiter est vide et ces 3 appels
    # API-Football (hier/aujourd'hui/demain) étaient dépensés pour un résultat jamais utilisé,
    # la boucle ci-dessous ne s'exécutant alors sur aucun match — jamais le contraire : une
    # panne OddsPapi ne fait ici que RÉDUIRE la consommation API-Football, jamais l'augmenter).
    # En mode FOURNISSEUR_COTES=api_football, tous_fixtures_af a déjà été récupéré plus haut
    # (réutilisé pour la sélection ET pour cette boucle — jamais un 2e appel équivalent).
    if tous_fixtures_af is None:
        tous_fixtures_af = (recuperer_fixtures_api_football()
                            if matchs_a_traiter and not SANS_API_FOOTBALL else [])
    if not matchs_a_traiter:
        print("   ⏭️ Aucun match candidat (OddsPapi indisponible ou sans cote) — API-Football non "
              "interrogé pour cette liste de fixtures, quota préservé.")

    resultats = []

    for indice, (home_demande, away_demande) in enumerate(matchs_a_traiter):
        est_manuel = mode_manuel and indice < nb_manuels
        if not est_manuel and sum(1 for r in resultats if r["oddspapi"]["tous_marches"]) >= NB_MATCHS_MAX:
            print(f"   ✓ {NB_MATCHS_MAX} matchs avec marchés trouvés — sondage des candidats restants arrêté.")
            break
        print(f"   → Collecte : {home_demande} vs {away_demande}")

        # --- API-Football : identité, ligue, saison, date ---
        fx_af, score_af = trouver_fixture_api_football(home_demande, away_demande, tous_fixtures_af)
        donnees_af = _donnees_api_football(fx_af) if fx_af else None
        if fx_af:
            print(f"      ✓ API-Football trouvé (score {score_af:.0f}%) : {donnees_af['home_name']} vs {donnees_af['away_name']}")
        else:
            print(f"      ⚠️ Aucune correspondance API-Football (meilleur score : {score_af:.0f}%)")

        if not est_manuel and donnees_af and (
                est_equipe_feminine_api_football(donnees_af["home_name"])
                or est_equipe_feminine_api_football(donnees_af["away_name"])):
            print(f"      ⏭️ Match féminin ({donnees_af['home_name']} vs {donnees_af['away_name']}) — ignoré.")
            continue

        # --- Cotes réelles 1xbet, tous marchés : OddsPapi (défaut) OU API-Football
        # (FOURNISSEUR_COTES=api_football, demande explicite du 13/10/2026 : "n'utilise pas
        # oddspapi et utilise tout api football") — dans ce 2e cas, OddsPapi n'est JAMAIS
        # appelé pour ce match (ni ici, ni fixtures_oddspapi en amont, qui vaut toujours []).
        fx_op = None
        tous_marches = None
        cotes_bookmakers = None
        fixture_id_oddspapi = None
        if FOURNISSEUR_COTES == "api_football":
            if donnees_af and donnees_af.get("fixture_id_api_football"):
                fixture_id_oddspapi = donnees_af["fixture_id_api_football"]  # même champ de sortie, source API-Football (voir docstring adaptateur_api_football.py)
                tous_marches = recuperer_marches_pour_fixture_api_football(donnees_af["fixture_id_api_football"])
                if tous_marches and COLLECTER_AUTRES_BOOKMAKERS:
                    cotes_bookmakers = recuperer_cotes_bookmakers_api_football(donnees_af["fixture_id_api_football"])
                    if cotes_bookmakers:
                        print(f"      ✓ Cotes de {len(cotes_bookmakers)} bookmaker(s) collectées "
                              f"({', '.join(sorted(cotes_bookmakers))})")
            else:
                print("      ⚠️ Pas de fixture API-Football identifié — aucune cote "
                      "(FOURNISSEUR_COTES=api_football).")
            if tous_marches:
                print(f"      ✓ {len(tous_marches)} marchés API-Football (1xbet) collectés")
            else:
                print("      ⚠️ Aucun marché disponible pour ce fixture (API-Football)")
        else:
            fx_op, score_op = trouver_fixture_oddspapi(home_demande, away_demande, fixtures_oddspapi)
            if fx_op:
                fixture_id_oddspapi = fx_op.get("fixtureId")
                print(f"      ✓ OddsPapi trouvé (score {score_op:.0f}%) : "
                      f"{fx_op.get('participant1Name')} vs {fx_op.get('participant2Name')}")
                if donnees_af and not meme_rencontre_dans_le_temps(donnees_af["fixture_date"], fx_op.get("startTime")):
                    print(f"      ⚠️ API-Football pointe un autre match des mêmes équipes "
                          f"({donnees_af['fixture_date']} contre {fx_op.get('startTime')} chez OddsPapi) — "
                          f"nouvelle recherche limitée aux matchs proches de cette date.")
                    proches = [f for f in tous_fixtures_af
                               if meme_rencontre_dans_le_temps((f.get("fixture") or {}).get("date"), fx_op.get("startTime"))]
                    fx_af, score_af = trouver_fixture_api_football(home_demande, away_demande, proches)
                    donnees_af = _donnees_api_football(fx_af) if fx_af else None
                    print(f"      {'✓ API-Football corrigé : ' + donnees_af['fixture_date'] if donnees_af else '⚠️ Aucun match API-Football à cette date — stats ignorées plutôt que fausses.'}")
                tous_marches = recuperer_marches_pour_fixture(fixture_id_oddspapi)
                if tous_marches:
                    print(f"      ✓ {len(tous_marches)} marchés 1xbet collectés")
                else:
                    print(f"      ⚠️ Aucun marché disponible pour ce fixture")
            else:
                print(f"      ⚠️ Aucune correspondance OddsPapi (meilleur score : {score_op:.0f}%)")

        if not tous_marches and not est_manuel:
            print("      ⏭️ Aucun marché exploitable — match écarté sans autre appel (stats, Elo, presse).")
            continue

        # --- Serper (contexte web) désactivé : demande explicite du 03/10/2026, l'analyse ne
        # doit reposer que sur notre propre modèle, jamais sur une prédiction/opinion externe
        # trouvée sur le web.
        contexte_web = None

        # --- Statistiques historiques : API-Football (saison, domicile/extérieur séparés).
        # Repli TheSportsDB retiré (demande explicite du 30/09/2026 : tout consolidé sur
        # API-Football) — sans stats API-Football, le match repose sur l'estimation par
        # les cotes plus loin dans le pipeline.
        nom_home_stats = donnees_af["home_name"] if donnees_af else home_demande
        nom_away_stats = donnees_af["away_name"] if donnees_af else away_demande

        stats_home, stats_away = None, None
        if donnees_af and donnees_af.get("home_id"):
            print(f"      → Recherche stats historiques {nom_home_stats} (API-Football)...")
            stats_home = stats_equipe_en_cache(("api_football", donnees_af["home_id"]),
                                               lambda: trouver_ligue_et_stats(donnees_af["home_id"], nom_home_stats))

        if donnees_af and donnees_af.get("away_id"):
            print(f"      → Recherche stats historiques {nom_away_stats} (API-Football)...")
            stats_away = stats_equipe_en_cache(("api_football", donnees_af["away_id"]),
                                               lambda: trouver_ligue_et_stats(donnees_af["away_id"], nom_away_stats))

        # --- Repli SANS API-Football : stats, 10 derniers matchs, H2H et Elo depuis hist_matchs.
        stats_detaillees_hist = {"home": None, "away": None}
        head_to_head_hist, elo_hist = None, None
        if SANS_API_FOOTBALL:
            import historique_local as hl
            equipe_h, equipe_a = hl.resoudre_equipe(home_demande), hl.resoudre_equipe(away_demande)
            if equipe_h and equipe_a:
                depart = (fx_op.get("startTime") if fx_op else None) or (
                    f"{DATE_CIBLE_DEBUT}T12:00:00+00:00" if DATE_CIBLE_DEBUT else None)
                avant = hl._date({"date": depart}) if depart else None
                print(f"      ✓ Historique 5 saisons : {equipe_h[1]} / {equipe_a[1]}")
                stats_home = hl.stats_equipe(equipe_h[0], equipe_h[1], equipe_h[2], avant)
                stats_away = hl.stats_equipe(equipe_a[0], equipe_a[1], equipe_a[2], avant)
                stats_detaillees_hist = {"home": hl.stats_detaillees(equipe_h[0], avant),
                                         "away": hl.stats_detaillees(equipe_a[0], avant)}
                head_to_head_hist = hl.head_to_head(equipe_h[0], equipe_a[0], avant)
                if depart and equipe_h[2] == equipe_a[2]:
                    elo_hist = recuperer_elo(equipe_h[0], equipe_a[0], equipe_h[2], depart)
            else:
                print("      ⚠️ Équipe(s) absente(s) de l'historique stocké — repli sur l'estimation par les cotes.")

        # --- Stats détaillées (10 derniers matchs) : buts, corners, cartons, fautes, tirs,
        # possession, hors-jeux, passes, clean sheets, forme — 15 métriques, demande
        # explicite du 30/09/2026. Désactivé par défaut (STATS_DETAILLEES_ACTIVE, coût en
        # quota API-Football élevé) — voir recuperer_stats_10_derniers_matchs.
        stats_detaillees_home, stats_detaillees_away = stats_detaillees_hist["home"], stats_detaillees_hist["away"]
        if STATS_DETAILLEES_ACTIVE and donnees_af and donnees_af.get("home_id"):
            print(f"      → Recherche stats détaillées {nom_home_stats} (10 derniers matchs, API-Football)...")
            stats_detaillees_home = stats_equipe_en_cache(
                ("api_football_10_matchs", donnees_af["home_id"]),
                lambda: recuperer_stats_10_derniers_matchs(donnees_af["home_id"], nom_home_stats))
        if STATS_DETAILLEES_ACTIVE and donnees_af and donnees_af.get("away_id"):
            print(f"      → Recherche stats détaillées {nom_away_stats} (10 derniers matchs, API-Football)...")
            stats_detaillees_away = stats_equipe_en_cache(
                ("api_football_10_matchs", donnees_af["away_id"]),
                lambda: recuperer_stats_10_derniers_matchs(donnees_af["away_id"], nom_away_stats))

        # --- Classement : API-Football (/standings), réutilise le league_id/season déjà
        # résolus par trouver_ligue_et_stats ci-dessus — pas d'appel réseau supplémentaire
        # pour retrouver la compétition. Renvoie None sans erreur si stats_home/away n'a
        # rien trouvé, ou si la compétition n'a pas de tableau de classement (ex : phase à
        # élimination directe de Ligue des Champions).
        classement_home, classement_away = None, None
        if donnees_af and donnees_af.get("home_id") and stats_home:
            print(f"      → Recherche classement {nom_home_stats} (API-Football)...")
            classement_home = trouver_classement(donnees_af["home_id"], stats_home.get("league_id"),
                                                  stats_home.get("season"), nom_home_stats)
        if donnees_af and donnees_af.get("away_id") and stats_away:
            print(f"      → Recherche classement {nom_away_stats} (API-Football)...")
            classement_away = trouver_classement(donnees_af["away_id"], stats_away.get("league_id"),
                                                  stats_away.get("season"), nom_away_stats)

        # --- Confrontations directes, blessures/suspensions : API-Football, demande explicite
        # du 30/09/2026 ("appelle tous les endpoints, ne limite rien"). /predictions (API-
        # Football) désactivé depuis le 03/10/2026 : c'est un pronostic externe, pas une donnée
        # brute — l'analyse ne doit reposer que sur notre propre modèle statistique.
        head_to_head, blessures, predictions = head_to_head_hist, None, None
        if donnees_af and donnees_af.get("home_id") and donnees_af.get("away_id"):
            print(f"      → Recherche confrontations directes {nom_home_stats} vs {nom_away_stats} (API-Football)...")
            head_to_head = recuperer_head_to_head(donnees_af["home_id"], donnees_af["away_id"],
                                                   nom_home_stats, nom_away_stats)
        if donnees_af and donnees_af.get("fixture_id_api_football"):
            print(f"      → Recherche blessures/suspensions {nom_home_stats} vs {nom_away_stats} (API-Football)...")
            blessures = recuperer_blessures(donnees_af["fixture_id_api_football"], donnees_af.get("home_id"),
                                             donnees_af.get("away_id"), nom_home_stats, nom_away_stats)

        elo = elo_hist
        if donnees_af and donnees_af.get("home_id") and donnees_af.get("away_id"):
            elo = recuperer_elo(donnees_af["home_id"], donnees_af["away_id"],
                                 donnees_af.get("league_id"), donnees_af.get("fixture_date"))
            if elo:
                print(f"      ✓ Elo {nom_home_stats} vs {nom_away_stats} (historique 5 saisons) : "
                      f"{elo['elo_home']} / {elo['elo_away']}")

        arbitre = None
        if donnees_af and donnees_af.get("referee"):
            arbitre = recuperer_arbitre_cartons_moyenne(donnees_af["referee"], donnees_af.get("league_id"),
                                                         donnees_af.get("fixture_date"))
            if arbitre:
                print(f"      ✓ Arbitre {donnees_af['referee']} ({arbitre['arbitre_n']} match(s) analysé(s)) : "
                      f"{arbitre['arbitre_cartons_moy']} cartons/match en moyenne")

        resultats.append({
            "match_demande": {"home": home_demande, "away": away_demande},
            "api_football": donnees_af,
            "oddspapi": {
                "fixture_id": fixture_id_oddspapi,
                # FOURNISSEUR_COTES=api_football : fx_op vaut toujours None (OddsPapi jamais
                # appelé), donc le coup d'envoi vient de l'API-Football déjà résolue — sinon
                # m["oddspapi"]["start_time"] resterait None et comparaison_moteurs.py
                # (date_iso) ne pourrait plus jamais interroger moteur/ pour ce match.
                "start_time": (fx_op.get("startTime") if fx_op
                               else (donnees_af or {}).get("fixture_date")),
                "tous_marches": tous_marches,
                "cotes_bookmakers": cotes_bookmakers,
                "cotes_maj_fournisseur": _maj_fournisseur_par_fixture.get(fixture_id_oddspapi),   # heure de mise à jour des cotes 1xBet chez API-Football (ISO), ou None
            },
            "serper": contexte_web,
            "stats_historiques": {"home": stats_home, "away": stats_away},
            "stats_detaillees_10_matchs": {"home": stats_detaillees_home, "away": stats_detaillees_away},
            "classement": {"home": classement_home, "away": classement_away},
            "head_to_head": head_to_head,
            "elo": elo,
            "arbitre": arbitre,
            "blessures": blessures,
            "predictions_api_football": predictions,
        })

    sortie = {
        "date_collecte": datetime.now(timezone.utc).isoformat(),
        # mode_manuel/nb_manuels (demande explicite du 03/10/2026 : "c'est moi qui choisis les
        # équipes ET le nombre de jambes du coupon chaque run") — transmis à generer_coupons()
        # pour qu'un run en sélection manuelle utilise TOUS les matchs donnés dans le coupon,
        # plutôt qu'un sous-ensemble choisi par la composition automatique.
        "mode_manuel": mode_manuel,
        "nb_manuels": nb_manuels if mode_manuel else 0,
        "nb_matchs_demandes": len(resultats),
        "nb_matchs_avec_marches": sum(1 for r in resultats if r["oddspapi"]["tous_marches"]),
        "nb_marches_total": sum(len(r["oddspapi"]["tous_marches"] or []) for r in resultats),
        "nb_equipes_avec_stats": sum(
            1 for r in resultats for cote in ("home", "away") if r["stats_historiques"][cote]
        ),
        "nb_equipes_avec_stats_detaillees": sum(
            1 for r in resultats for cote in ("home", "away") if r["stats_detaillees_10_matchs"][cote]
        ),
        "nb_equipes_avec_classement": sum(
            1 for r in resultats for cote in ("home", "away") if r["classement"][cote]
        ),
        "nb_matchs_avec_head_to_head": sum(1 for r in resultats if r["head_to_head"]),
        "nb_matchs_avec_elo": sum(1 for r in resultats if r["elo"]),
        "nb_matchs_avec_arbitre": sum(1 for r in resultats if r["arbitre"]),
        "nb_matchs_avec_blessures": sum(1 for r in resultats if r["blessures"] is not None),
        "nb_matchs_avec_predictions": sum(1 for r in resultats if r["predictions_api_football"]),
        "matchs": resultats,
    }

    with open(SORTIE_JSON, "w", encoding="utf-8") as f:
        json.dump(sortie, f, ensure_ascii=False, indent=2)

    print(f"\n💾 Données sauvegardées dans {SORTIE_JSON}")
    print(f"   ✓ {sortie['nb_matchs_avec_marches']}/{sortie['nb_matchs_demandes']} matchs avec marchés 1xbet collectés")
    print(f"   ✓ {sortie['nb_marches_total']} marchés au total (aucune exclusion, 1X2 inclus)")
    print(f"   ✓ {sortie['nb_equipes_avec_stats']}/{len(resultats) * 2} équipes avec stats historiques trouvées")
    if STATS_DETAILLEES_ACTIVE:
        print(f"   ✓ {sortie['nb_equipes_avec_stats_detaillees']}/{len(resultats) * 2} équipes avec stats "
              f"détaillées (10 derniers matchs, 15 métriques) trouvées")
    print(f"   ✓ {sortie['nb_equipes_avec_classement']}/{len(resultats) * 2} équipes avec classement "
          f"API-Football trouvées")
    print(f"   ✓ {sortie['nb_matchs_avec_head_to_head']}/{len(resultats)} matchs avec confrontations directes trouvées")
    print(f"   ✓ {sortie['nb_matchs_avec_elo']}/{len(resultats)} matchs avec Elo (historique 5 saisons) trouvé")
    print(f"   ✓ {sortie['nb_matchs_avec_arbitre']}/{len(resultats)} matchs avec effet arbitre (arbitre assigné + historique) trouvé")
    print(f"   ✓ {sortie['nb_matchs_avec_blessures']}/{len(resultats)} matchs avec blessures/suspensions vérifiées")
    print(f"   ✓ {sortie['nb_matchs_avec_predictions']}/{len(resultats)} matchs avec prédictions API-Football trouvées")


if __name__ == "__main__":
    collecter_donnees()


