"""Adaptateur API-Football → vocabulaire interne OddsPapi-compatible (demande explicite du
10/10/2026, PHASE B de la migration progressive OddsPapi → API-Football).

RÈGLES ABSOLUES :
- CORRECTIF DOCUMENTAIRE (10/10/2026, audit de simplification) : contrairement à l'affirmation
  d'origine ci-dessous, ce fichier EST importé par un module de production —
  collecte_donnees.py:recuperer_marches_pour_fixture_api_football() (sous le flag
  FOURNISSEUR_COTES, voir collecte_donnees.py) — mais ce chemin reste inactif en pratique :
  FOURNISSEUR_COTES n'est positionné dans AUCUN workflow actuel (défaut "oddspapi"), donc
  aucun appel réel ne part d'ici tant que cette variable n'est pas explicitement activée.
  analyser_et_envoyer.py, runs.py, persistance.py et models.py, eux, ne l'importent jamais.
  Importer ce fichier ne déclenche AUCUN appel réseau : seule capturer_api_football_adapte()
  en fait, et seulement si on l'appelle explicitement (ou si FOURNISSEUR_COTES=api_football).
- Les mappings canoniques (MAPPING_API_FOOTBALL, CATEGORIES_ODDSPAPI, bookmaker 1xBet id=11,
  _normaliser_selection_api_football) vivaient dans bet_agent/shadow_capture.py (module de
  capture OddsPapi/API-Football en parallèle, 09/10/2026) — rapatriés ICI le 15/10/2026
  (simplification : OddsPapi est totalement retiré de la production depuis le 13/10/2026,
  shadow_capture.py n'avait donc plus aucune raison d'exister à part porter ces mappings
  encore utiles). Plus aucune fonction de capture réseau OddsPapi dans ce fichier.
- Ne traduit JAMAIS un marché absent vers un marché différent : HANDICAP_EUROPEEN n'a pas
  d'équivalent API-Football (confirmé par 2 tests réels) et n'est
  JAMAIS simulé à partir de HANDICAP_ASIATIQUE — invariant vérifié par construction (voir
  _NOMS_ODDSPAPI_PAR_CATEGORIE ci-dessous, qui exclut explicitement ce cas) et par test.
- Une correspondance ambiguë (même catégorie+ligne+sélection avec deux cotes différentes
  dans la même réponse) n'est jamais résolue au hasard : l'entrée est rejetée et signalée,
  jamais moyennée ni choisie arbitrairement.
- Une cote dont l'âge (mesuré depuis l'horodatage de mise à jour du fournisseur si connu,
  sinon depuis l'heure de réception) dépasse le TTL configuré n'est jamais présentée comme
  actuelle : le lot entier part dans `marches_perimes`, jamais mélangé avec `marches`.
- Sortie compatible avec le format déjà consommé par analyser_et_envoyer.py / models.Cote /
  persistance.enregistrer_collecte (liste de dicts {marche_id, marche, type, handicap,
  periode, selections:[{selection, cote}]}) — AUCUN de ces fichiers n'est modifié ici.

Asian Handicap (20/10/2026) : API-Football encode une ligne MIRORÉE par sélection ("Home -1.25"
/ "Away +1.25"), OddsPapi une seule valeur référencée au domicile. La convention est confirmée
sur des cotes OddsPapi réelles (voir _normaliser_selection_api_football) : "Home x" -> sélection
"1" à la ligne x, "Away y" -> sélection "2" à la ligne -y, ce qui fusionne les deux côtés d'une
même ligne dans UN marché à deux sélections, comme avant avec OddsPapi."""

import re
import os
from dataclasses import dataclass, field
from datetime import datetime, timezone

API_FOOTBALL_KEY = os.getenv("API_FOOTBALL_KEY")
API_FOOTBALL_BASE = "https://v3.football.api-sports.io"
API_FOOTBALL_BOOKMAKER_1XBET = 11  # confirmé par appel réel le 09/10/2026, jamais supposé
# Les 10 bookmakers que API-Football sert réellement (diagnostic bookmakers-cotes du 26/10/2026,
# 6 matchs de grandes ligues : tous les 10 sur les 6) — ids confirmés par appel réel.
BOOKMAKERS_COLLECTES = {2: "Marathonbet", 3: "Betfair", 4: "Pinnacle", 5: "SBO", 7: "William Hill",
                        8: "Bet365", 9: "Dafabet", 11: "1xBet", 32: "Betano", 36: "BetVictor"}


def maintenant_utc():
    return datetime.now(timezone.utc)


# ============================================================
# IDENTITÉS CANONIQUES DE MARCHÉ — jamais devinées par ressemblance de nom (rapatrié de
# bet_agent/shadow_capture.py, voir docstring ci-dessus).
# ============================================================

CATEGORIES_ODDSPAPI = {
    "Full Time Result": "1X2",
    "Double Chance Full Time": "DOUBLE_CHANCE",
    "Asian Handicap": "HANDICAP_ASIATIQUE",
    "European Handicap": "HANDICAP_EUROPEEN",
    "Over Under Full Time": "BUTS_TOTAL",
    "Over Under Team 1": "BUTS_EQUIPE_DOM",
    "Over Under Team 2": "BUTS_EQUIPE_EXT",
    "Both Teams To Score": "BTTS",
    "Corners - Over Under Full Time": "CORNERS_TOTAL",
    "Yellow Cards - Over Under Full Time": "CARTONS_TOTAL",
    "Shots - Over Under Full Time": "TIRS_TOTAL",
    # Ajoutés le 22/10/2026 (audit « 72 types de paris sur 82 ignorés pour 1xBet ») : fautes, hors-jeux,
    # corners par équipe, tirs cadrés. Noms internes alignés sur les mots-clés de
    # analyser_et_envoyer._evaluer_marches_brut ("foul", "offside", "on target", "team 1/2"). Les
    # handicaps s'appellent « ... - Handicap » (SANS « Asian ») : sinon la branche du handicap de buts
    # les capterait à tort.
    "Fouls - Over Under Full Time": "FAUTES_TOTAL",
    "Fouls - Over Under Team 1": "FAUTES_EQUIPE_DOM",
    "Fouls - Over Under Team 2": "FAUTES_EQUIPE_EXT",
    "Fouls - Handicap": "FAUTES_HANDICAP",
    "Offsides - Over Under Full Time": "HORS_JEUX_TOTAL",
    "Offsides - Over Under Team 1": "HORS_JEUX_EQUIPE_DOM",
    "Offsides - Over Under Team 2": "HORS_JEUX_EQUIPE_EXT",
    "Offsides - Handicap": "HORS_JEUX_HANDICAP",
    "Corners - Over Under Team 1": "CORNERS_EQUIPE_DOM",
    "Corners - Over Under Team 2": "CORNERS_EQUIPE_EXT",
    "Shots On Target - Over Under Full Time": "TIRS_CADRES_TOTAL",
    # Ajoutés le 14/12/2026 (diagnostic bets-bruts du 14/12 : 1xBet sert ces marchés sur les matchs de Ligue des champions mais ils étaient ignorés par le mapping).
    "Odd Even Full Time": "PAIR_IMPAIR",
    "Corners - Handicap": "CORNERS_HANDICAP",
    # « Cards » (TOUS les cartons du match) est un onglet DISTINCT de « Yellow Cards » sur 1xBet (capture du 09/12/2026) : catégorie à part, jamais confondue avec les jaunes.
    "Cards - Over Under Full Time": "CARDS_TOTAL",
    # 14/12/2026 (audit des 40 types servis par 1xBet) : marchés du MATCH ENTIER servis mais jamais branchés.
    "Odd Even Team 1": "PAIR_IMPAIR_EQUIPE_DOM",
    "Odd Even Team 2": "PAIR_IMPAIR_EQUIPE_EXT",
    "Corners - Odd Even": "PAIR_IMPAIR_CORNERS",
    "Corners - 1X2": "CORNERS_1X2",
    "Corners - Double Chance": "CORNERS_DC",
}

# nom de pari API-Football EXACT (voir le test réel du 09/10/2026) -> catégorie canonique.
# Pas d'entrée pour HANDICAP_EUROPEEN : confirmé par le test réel du 09/10/2026 (3 matchs)
# qu'API-Football n'expose AUCUN pari de handicap à 3 voies pour 1xBet — volontairement
# laissé sans correspondance, jamais assimilé à l'Asian Handicap (demande explicite du
# 10/10/2026 : "ne pas considérer l'Asian Handicap comme équivalent à l'European Handicap").
MAPPING_API_FOOTBALL = {
    "Match Winner": "1X2",
    "Double Chance": "DOUBLE_CHANCE",
    "Asian Handicap": "HANDICAP_ASIATIQUE",
    "Goals Over/Under": "BUTS_TOTAL",
    "Total - Home": "BUTS_EQUIPE_DOM",
    "Total - Away": "BUTS_EQUIPE_EXT",
    "Both Teams Score": "BTTS",
    "Corners Over Under": "CORNERS_TOTAL",
    "Yellow Over/Under": "CARTONS_TOTAL",
    "Total Shots": "TIRS_TOTAL",
    # Libellés réels vus sur 1xBet (diagnostic bets-bruts-api-football du 22/10/2026, valeurs « Over 19.5 »
    # / « Home -1.5 » identiques à celles déjà gérées) — note le POINT dans « Fouls. ».
    "Fouls. Total": "FAUTES_TOTAL",
    "Fouls. Home Total": "FAUTES_EQUIPE_DOM",
    "Fouls. Away Total": "FAUTES_EQUIPE_EXT",
    "Fouls. Handicap": "FAUTES_HANDICAP",
    "Offsides Total": "HORS_JEUX_TOTAL",
    "Offsides Home Total": "HORS_JEUX_EQUIPE_DOM",
    "Offsides Away Total": "HORS_JEUX_EQUIPE_EXT",
    "Offsides Handicap": "HORS_JEUX_HANDICAP",
    "Home Corners Over/Under": "CORNERS_EQUIPE_DOM",
    "Away Corners Over/Under": "CORNERS_EQUIPE_EXT",
    "Total ShotOnGoal": "TIRS_CADRES_TOTAL",
    # 14/12/2026 : libellés réellement servis par 1xBet sur les matchs de Ligue des champions (diagnostic bets-bruts-api-football). « Yellow Over/Under » (ci-dessus) n'y est PAS servi,
    # « Cards Over/Under » l'est : c'est l'onglet « Cards » de 1xBet (tous les cartons), DISTINCT de « Yellow Cards » (jaunes seuls) : catégorie CARDS_TOTAL, jugée sur jaunes + rouges.
    "Cards Over/Under": "CARDS_TOTAL",
    "Home Odd/Even": "PAIR_IMPAIR_EQUIPE_DOM",       # parité des buts de l'équipe à domicile seule
    "Away Odd/Even": "PAIR_IMPAIR_EQUIPE_EXT",
    "Corners. Odd/Even": "PAIR_IMPAIR_CORNERS",      # parité du total de corners du match
    "Corners 1x2": "CORNERS_1X2",                    # quelle équipe obtient le plus de corners (1 / X / 2)
    "Corners. Double Chance": "CORNERS_DC",
    "Odd/Even": "PAIR_IMPAIR",
    "Corners Asian Handicap": "CORNERS_HANDICAP",
}

# Catégories à sélections « Home x / Away y » (handicap miroité, ramené à une ligne référencée au domicile)
CATEGORIES_HANDICAP = ("HANDICAP_ASIATIQUE", "FAUTES_HANDICAP", "HORS_JEUX_HANDICAP", "CORNERS_HANDICAP")
# Catégories à sélections « Over x / Under x »
CATEGORIES_OVER_UNDER = ("BUTS_TOTAL", "BUTS_EQUIPE_DOM", "BUTS_EQUIPE_EXT", "CORNERS_TOTAL", "CARTONS_TOTAL", "CARDS_TOTAL",
                         "TIRS_TOTAL", "TIRS_CADRES_TOTAL", "CORNERS_EQUIPE_DOM", "CORNERS_EQUIPE_EXT",
                         "FAUTES_TOTAL", "FAUTES_EQUIPE_DOM", "FAUTES_EQUIPE_EXT",
                         "HORS_JEUX_TOTAL", "HORS_JEUX_EQUIPE_DOM", "HORS_JEUX_EQUIPE_EXT")

_RE_LIGNE = re.compile(r"([+-]?\d+(?:\.\d+)?)")


def _normaliser_selection_api_football(categorie, valeur_brute):
    """(selection_canonique, ligne) ou (None, None) si non reconnu — jamais deviné."""
    if categorie == "1X2":
        return {"Home": "1", "Draw": "X", "Away": "2"}.get(valeur_brute), None
    if categorie == "DOUBLE_CHANCE":
        return {"Home/Draw": "1X", "Home/Away": "12", "Draw/Away": "2X"}.get(valeur_brute), None
    if categorie in CATEGORIES_HANDICAP:
        m = re.match(r"^(Home|Away)\s+([+-]?\d+(?:\.\d+)?)$", valeur_brute)
        if not m:
            return None, None
        ligne = float(m.group(2))
        # BUG CORRIGÉ le 22/10/2026 : API-Football étiquette les DEUX côtés d'une même ligne avec la MÊME
        # valeur, référencée au domicile — « Home -1.5 @2.28 » et « Away -1.5 @1.69 » sont les deux issues
        # complémentaires du handicap -1.5 (1/2.28 + 1/1.69 = 1.03), « Away -1.5 » signifiant Away +1.5 pour
        # l'extérieur. Constaté sur les fautes (Home -1.5 @2.55 / Away -1.5 @1.42) et sur les cotes stockées
        # (écart moyen à la complémentarité 0.38 sur 131 lignes). L'ancienne version inversait le signe
        # (« Away y » -> ligne -y) et rangeait donc le côté extérieur sur la MAUVAISE ligne : le modèle
        # évaluait « Away +h » avec la cote de « Away -h » (edges aberrants, vetoés heureusement).
        # Convention interne inchangée : UNE valeur par marché, "1" = Home h, "2" = Away h-complément.
        return ("1" if m.group(1) == "Home" else "2"), ligne
    if categorie in CATEGORIES_OVER_UNDER:
        m = re.match(r"^(Over|Under)\s+(\d+(?:\.\d+)?)$", valeur_brute)
        if not m:
            return None, None
        return m.group(1), float(m.group(2))
    if categorie == "BTTS":
        return ({"Yes": "Yes", "No": "No"}).get(valeur_brute), None
    if categorie in ("PAIR_IMPAIR", "PAIR_IMPAIR_EQUIPE_DOM", "PAIR_IMPAIR_EQUIPE_EXT", "PAIR_IMPAIR_CORNERS"):
        return ({"Odd": "Odd", "Even": "Even"}).get(valeur_brute), None
    if categorie == "CORNERS_1X2":
        return {"Home": "1", "Draw": "X", "Away": "2"}.get(valeur_brute), None
    if categorie == "CORNERS_DC":
        return {"Home/Draw": "1X", "Home/Away": "12", "Draw/Away": "2X"}.get(valeur_brute), None
    return None, None


# Inverse de CATEGORIES_ODDSPAPI (catégorie canonique -> nom de marché style OddsPapi) —
# EXCLUT explicitement HANDICAP_EUROPEEN : API-Football n'a jamais produit cette catégorie
# (absente de MAPPING_API_FOOTBALL.values(), confirmé par 2 tests réels), donc elle ne peut
# jamais apparaître ici — exclusion défensive supplémentaire, jamais une substitution.
_NOMS_ODDSPAPI_PAR_CATEGORIE = {cat: nom for nom, cat in CATEGORIES_ODDSPAPI.items()
                                if cat != "HANDICAP_EUROPEEN"}

CATEGORIES_SANS_LIGNE = {"1X2", "DOUBLE_CHANCE", "BTTS", "PAIR_IMPAIR", "PAIR_IMPAIR_EQUIPE_DOM", "PAIR_IMPAIR_EQUIPE_EXT", "PAIR_IMPAIR_CORNERS", "CORNERS_1X2", "CORNERS_DC"}


@dataclass
class ResultatAdaptateur:
    """Sortie complète d'un appel à l'adaptateur — distingue explicitement ce qui est prêt à
    consommer de ce qui est exclu (périmé, ambigu) ou absent (indisponible) : jamais fusionné
    silencieusement dans `marches`."""
    marches: list = field(default_factory=list)              # prêts à consommer, frais, non ambigus
    marches_indisponibles: list = field(default_factory=list)  # catégories canoniques absentes de cette réponse
    marches_perimes: list = field(default_factory=list)        # marchés trouvés mais trop anciens
    marches_ambigus: list = field(default_factory=list)        # (categorie, ligne, selection) à cotes incohérentes, rejetés
    fournisseur: str = "api_football"
    fixture_id: int | None = None
    bookmaker: str = "1xBet"
    statut_http: int | None = None
    erreur: str | None = None
    quota_epuise: bool = False
    recu_le_utc: datetime | None = None
    maj_fournisseur_utc: str | None = None
    perime: bool = False
    age_secondes: float | None = None
    nb_appels_consommes: int = 0


def _parser_age_iso(horodatage_iso):
    """datetime UTC ou None si absent/non parseable — jamais une valeur inventée."""
    if not horodatage_iso:
        return None
    try:
        dt = datetime.fromisoformat(str(horodatage_iso).replace("Z", "+00:00"))
        return dt if dt.tzinfo else dt.replace(tzinfo=timezone.utc)
    except (ValueError, TypeError):
        return None


def calculer_age_secondes(maintenant, recu_le_utc, maj_fournisseur_utc=None):
    """Âge de la donnée : priorité à l'horodatage de MISE À JOUR du fournisseur (reflète la
    fraîcheur réelle de la cote elle-même) ; repli sur l'heure de RÉCEPTION (reflète seulement
    la latence réseau de cet appel, jamais garanti refléter la fraîcheur réelle — c'est un
    repli, pas une mesure équivalente)."""
    maj = _parser_age_iso(maj_fournisseur_utc)
    reference = maj if maj is not None else recu_le_utc
    if reference is None:
        return None
    return (maintenant - reference).total_seconds()


def extraire_cotations_brutes(data, bookmaker_id=API_FOOTBALL_BOOKMAKER_1XBET):
    """Parsing PUR (aucun appel réseau) du corps JSON déjà reçu de GET /odds — isolé pour être
    testable avec un JSON synthétique. Renvoie (cotations_brutes, maj_fournisseur_utc, erreur).
    cotations_brutes : [{"categorie", "selection", "ligne", "cote", "marche_id"}] — un marché
    brut non reconnu par MAPPING_API_FOOTBALL est IGNORÉ ici (jamais deviné) ; il sera comptabilisé
    comme "non_mappe" par l'appelant si besoin, jamais comme une catégorie inventée."""
    if not isinstance(data, dict):
        return [], None, "réponse non-dict"
    if data.get("errors"):
        return [], None, str(data["errors"])
    reponses = data.get("response", [])
    if not reponses:
        return [], None, "réponse vide"

    cotations, maj_fournisseur = [], None
    for rep in reponses:
        if maj_fournisseur is None:
            maj_fournisseur = rep.get("update")
        bookmaker = next((bm for bm in rep.get("bookmakers", []) if bm.get("id") == bookmaker_id), None)
        if not bookmaker:
            continue
        for bet in bookmaker.get("bets", []):
            nom_pari = bet.get("name")
            categorie = MAPPING_API_FOOTBALL.get(nom_pari, "non_mappe")
            if categorie == "non_mappe" or categorie not in _NOMS_ODDSPAPI_PAR_CATEGORIE:
                continue
            for v in bet.get("values", []):
                valeur_brute, cote_brute = v.get("value"), v.get("odd")
                selection, ligne = _normaliser_selection_api_football(categorie, valeur_brute)
                if selection is None:
                    continue
                try:
                    cote = float(cote_brute)
                except (TypeError, ValueError):
                    continue
                if cote <= 1.0:  # cote invalide : une cote décimale réelle est toujours > 1.0
                    continue
                cotations.append({"categorie": categorie, "selection": selection, "ligne": ligne,
                                  "cote": cote, "marche_id": str(bet.get("id"))})
    return cotations, maj_fournisseur, None


def cotes_par_bookmaker(data, bookmakers=None):
    """Parsing PUR d'un GET /odds?fixture= SANS filtre bookmaker : {nom_bookmaker: marches} au format
    traduire_en_marches_oddspapi, pour chaque bookmaker de `bookmakers` ({id: nom}, défaut
    BOOKMAKERS_COLLECTES) qui a servi au moins un marché reconnu. Rien n'est deviné ni complété."""
    sortie = {}
    for bid, nom in (bookmakers or BOOKMAKERS_COLLECTES).items():
        cotations, _, erreur = extraire_cotations_brutes(data, bookmaker_id=bid)
        if erreur or not cotations:
            continue
        marches, _ = traduire_en_marches_oddspapi(cotations)
        if marches:
            sortie[nom] = marches
    return sortie


# 15/12/2026 : le flux 1xBet d'API-Football contient des lignes extrêmes que le site n'affiche pas (ex. corners
# équipe 2 sous 7.5 @1.24, handicap corners @1.23) : le site ne montre que la fenêtre autour de la ligne
# centrale. Pour les marchés « échelle » hors buts, une ligne dont le côté court cote moins que ce seuil est
# hors fenêtre et écartée (seuil réglable par COTE_MIN_COTE_COURT ; 0 = désactivé).
CATEGORIES_FENETRE_SITE = tuple(c for c in CATEGORIES_OVER_UNDER + CATEGORIES_HANDICAP
                                if not c.startswith("BUTS_") and c != "HANDICAP_ASIATIQUE")
COTE_MIN_COTE_COURT = float(os.environ.get("COTE_MIN_COTE_COURT", "1.30") or 0)


def hors_fenetre_site(categorie, selections):
    """True si la ligne est un extrême d'échelle absent du site (côté court sous le seuil, les deux côtés cotés)."""
    if categorie not in CATEGORIES_FENETRE_SITE or COTE_MIN_COTE_COURT <= 0 or len(selections) < 2:
        return False
    return min(selections.values()) < COTE_MIN_COTE_COURT


def traduire_en_marches_oddspapi(cotations_brutes):
    """Regroupe les cotations canoniques en marchés au format OddsPapi (marche_id, marche,
    type, handicap, periode, selections) — compatible avec analyser_et_envoyer.py SANS le
    modifier. Renvoie (marches, marches_ambigus) : une (categorie, ligne, selection) avec
    deux cotes DIFFÉRENTES dans le même lot est rejetée (jamais moyennée/choisie au hasard)."""
    groupes = {}            # (categorie, ligne) -> {selection: cote}
    rejets = {}              # (categorie, ligne) -> set(selections ambiguës)
    for c in cotations_brutes:
        cle_marche = (c["categorie"], c["ligne"])
        cle_selection = c["selection"]
        groupe = groupes.setdefault(cle_marche, {})
        if cle_selection in groupe and groupe[cle_selection] != c["cote"]:
            rejets.setdefault(cle_marche, set()).add(cle_selection)
            continue
        groupe[cle_selection] = c["cote"]

    marches, marches_ambigus = [], []
    for (categorie, ligne), selections in groupes.items():
        ambiguës = rejets.get((categorie, ligne), set())
        selections_valides = {s: cote for s, cote in selections.items() if s not in ambiguës}
        for s in ambiguës:
            marches_ambigus.append({"categorie": categorie, "ligne": ligne, "selection": s})
        if not selections_valides or hors_fenetre_site(categorie, selections_valides):
            continue
        marches.append({
            "marche_id": f"af:{categorie}:{ligne}",  # cotes.marche_id = VARCHAR(32) : "api_football:HANDICAP_ASIATIQUE:-1.25" (37) faisait échouer tout le run
            "marche": _NOMS_ODDSPAPI_PAR_CATEGORIE[categorie],
            "type": "",
            "handicap": ligne,
            "periode": None,  # periode=None -> "fulltime" par défaut côté analyser_et_envoyer.py
            "selections": [{"selection": s, "cote": cote} for s, cote in selections_valides.items()],
        })
    return marches, marches_ambigus


def categories_indisponibles(cotations_brutes):
    """Catégories canoniques ayant un équivalent API-Football connu (MAPPING_API_FOOTBALL)
    mais totalement absentes de cette réponse précise — jamais une catégorie inventée en
    remplacement, seulement un signalement explicite."""
    presentes = {c["categorie"] for c in cotations_brutes}
    toutes_possibles = set(MAPPING_API_FOOTBALL.values())
    return sorted(toutes_possibles - presentes)


def construire_resultat(data, fixture_id, statut_http, erreur_http, recu_le_utc,
                        nb_appels_consommes=1, ttl_secondes=90, maintenant=None, bookmaker_id=API_FOOTBALL_BOOKMAKER_1XBET):
    """Point d'entrée PUR (aucun appel réseau) : prend un corps JSON déjà reçu (ou None en cas
    d'échec réseau/HTTP) et produit un ResultatAdaptateur complet. Séparé de l'appel HTTP lui-
    même pour être testable avec des réponses synthétiques, y compris les cas d'erreur."""
    maintenant = maintenant or maintenant_utc()
    resultat = ResultatAdaptateur(fixture_id=fixture_id, statut_http=statut_http,
                                  recu_le_utc=recu_le_utc, nb_appels_consommes=nb_appels_consommes)

    if statut_http == 429:
        resultat.erreur = "quota_api_football_epuise_ou_limite_debit"
        resultat.quota_epuise = True
        return resultat
    if erreur_http:
        resultat.erreur = erreur_http
        return resultat
    if data is None:
        resultat.erreur = "aucune donnee"
        return resultat

    cotations_brutes, maj_fournisseur, erreur_parsing = extraire_cotations_brutes(data, bookmaker_id=bookmaker_id)
    resultat.maj_fournisseur_utc = maj_fournisseur
    if erreur_parsing:
        resultat.erreur = erreur_parsing
        return resultat

    age = calculer_age_secondes(maintenant, recu_le_utc, maj_fournisseur)
    resultat.age_secondes = age
    if age is not None and age > ttl_secondes:
        # Lot entier marqué périmé : jamais un mélange de cotes fraîches et périmées dans
        # `marches` — toute cette capture est trop ancienne pour être présentée comme actuelle.
        resultat.perime = True
        marches_brutes, _ = traduire_en_marches_oddspapi(cotations_brutes)
        resultat.marches_perimes = marches_brutes
        resultat.marches_indisponibles = categories_indisponibles(cotations_brutes)
        return resultat

    marches, marches_ambigus = traduire_en_marches_oddspapi(cotations_brutes)
    resultat.marches = marches
    resultat.marches_ambigus = marches_ambigus
    resultat.marches_indisponibles = categories_indisponibles(cotations_brutes)
    return resultat


# ============================================================
# APPEL RÉSEAU RÉEL — jamais exécuté à l'import, jamais appelé par ce fichier lui-même.
# ============================================================

def capturer_cotes_tous_bookmakers(fixture_id_api_football):
    """1 appel réel GET /odds?fixture= (sans filtre bookmaker) -> {nom_bookmaker: marches}, ou None si
    l'appel échoue (429, réseau, réponse illisible) — jamais d'exception, jamais de cote inventée."""
    import requests

    try:
        r = requests.get(f"{API_FOOTBALL_BASE}/odds", headers={"x-apisports-key": API_FOOTBALL_KEY or ""},
                         params={"fixture": fixture_id_api_football}, timeout=20)
        if r.status_code != 200:
            return None
        return cotes_par_bookmaker(r.json()) or None
    except Exception:
        return None


def capturer_api_football_adapte(fixture_id_api_football, ttl_secondes=90, bookmaker_id=API_FOOTBALL_BOOKMAKER_1XBET):
    """1 appel réel GET /odds?fixture=&bookmaker=11 + construit un ResultatAdaptateur. Jamais
    de retry automatique ici : en cas de 429, l'appelant décide s'il réessaie plus tard, ce
    fichier ne le fait jamais lui-même."""
    import requests  # import local : aucun appel réseau tant que cette fonction n'est pas appelée

    recu_le = maintenant_utc()
    try:
        r = requests.get(f"{API_FOOTBALL_BASE}/odds",
                         headers={"x-apisports-key": API_FOOTBALL_KEY or ""},
                         params={"fixture": fixture_id_api_football, "bookmaker": bookmaker_id},
                         timeout=20)
    except Exception as e:
        return construire_resultat(None, fixture_id_api_football, None, str(e), recu_le, ttl_secondes=ttl_secondes)

    if r.status_code == 429:
        return construire_resultat(None, fixture_id_api_football, 429, None, recu_le, ttl_secondes=ttl_secondes)

    try:
        data = r.json()
    except ValueError:
        return construire_resultat(None, fixture_id_api_football, r.status_code, "réponse non-JSON",
                                   recu_le, ttl_secondes=ttl_secondes)

    return construire_resultat(data, fixture_id_api_football, r.status_code, None, recu_le,
                               ttl_secondes=ttl_secondes, bookmaker_id=bookmaker_id)
