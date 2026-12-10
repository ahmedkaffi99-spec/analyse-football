"""Base COMMUNE des trois moteurs (agent, central, déterministe) pour les trois profils de risque : prudent, équilibré, risque (07/11/2026).

Code pur (aucun réseau, aucune base). Il fournit : les règles de cohérence d'un coupon appliquées de la même façon par les trois moteurs (un pari par match,
deux jambes minimum, diversité des familles et des sens), un correctif de corrélation approché, la probabilité jointe et les fonctions d'utilité par profil.

AUCUNE cote totale ni cote individuelle n'est imposée. Les utilités ci-dessous sont des heuristiques de décision documentées, PAS des résultats validés :
leur valeur sera jugée sur des résultats réglés (voir moteur/evaluation.py) et jamais affirmée meilleure d'avance.

Une « jambe » est un dict : {"match", "competition", "categorie", "selection", "p" (0-1), "cote" (>1)} ; une jambe sans probabilité ou sans cote valide est
refusée (rien n'est inventé)."""

import math
import os


def _lire(nom, defaut):
    try:
        return max(0.0, float(os.getenv(nom) or defaut))
    except ValueError:
        return defaut


NIVEAUX = ("prudent", "equilibre", "risque")
NB_JAMBES_MIN = 2
TAILLE_REFERENCE = {"prudent": 3, "equilibre": 4, "risque": 5}      # nombre de jambes visé par le moteur déterministe (borné par les matchs disponibles)
TAILLE_MAX = {"prudent": 4, "equilibre": 5, "risque": 6}            # plafond de jambes de la recherche exhaustive du moteur central
PART_MAX_MEME_FAMILLE_SENS = 0.5                                    # au plus la moitié des jambes (minimum 2) dans la même famille ET le même sens
CORRELATION_PAIRE = 0.04                                            # perte relative de probabilité jointe par paire « même compétition, même famille et sens » (proxy)
PROBA_JOINTE_MIN = {"prudent": 0.0, "equilibre": 0.0, "risque": 0.02}   # plancher de SÉCURITÉ sur la probabilité jointe (pas une cote cible)

# Planchers de RÉMUNÉRATION, identiques à ceux de l'agent (agent_strategie.COTE_MIN_JAMBE_AGENT et COTE_TOTALE_MIN_COUPON, mêmes variables d'environnement) : aucun moteur ne
# produit un coupon à 1.04 qui gagne presque toujours mais ne rapporte rien. Planchers de sécurité, PAS des cibles (aucun plafond) ; 0 = désactivé.
COTE_MIN_JAMBE = _lire("COTE_MIN_JAMBE_AGENT", 1.20)
COTE_TOTALE_MIN_COUPON = _lire("COTE_TOTALE_MIN_COUPON", 1.60)

# Jambes de remplissage : mêmes variables et même défaut que l'agent (agent_strategie.COTE_JAMBE_REMPLISSAGE / MAX_JAMBES_REMPLISSAGE) ; 0 = pas de limite.
COTE_JAMBE_REMPLISSAGE = _lire("COTE_JAMBE_REMPLISSAGE", 1.22)
MAX_JAMBES_REMPLISSAGE = int(_lire("MAX_JAMBES_REMPLISSAGE", 2))

# Plafond de jambes « moins de buts d'UNE équipe » par coupon (14/11/2026, étude du 13/11 : 12 coupons perdus, 32 jambes de ce type empilées, un favori qui marque 3 à 5 buts
# faisait tomber plusieurs coupons d'un coup). Variable MAX_JAMBES_UNDER_EQUIPE ; 0 = pas de plafond ; un profil peut fixer « max_under_equipe ».
MAX_JAMBES_UNDER_EQUIPE = int(_lire("MAX_JAMBES_UNDER_EQUIPE", 4))

# Mix de marchés (14/12/2026, étude : depuis le 14/11 Handicap + Handicap asiatique = 38 % des jambes, Total buts match + équipe = 45 %, le reste presque absent).
# Part maximale des jambes d'un coupon par famille : handicap (classique et asiatique) 1/3, buts (totaux du match et d'une équipe) 1/2. Minimum 2 jambes par famille
# (comme la diversité famille/sens). Variables PART_MAX_HANDICAP / PART_MAX_BUTS ; 0 ou 1 = pas de plafond.
PART_MAX_FAMILLE = {"handicap": _lire("PART_MAX_HANDICAP", 0.34), "buts": _lire("PART_MAX_BUTS", 0.5),
                    "resultat": _lire("PART_MAX_RESULTAT", 0.34)}   # 15/12/2026 : double chance / draw no bet / résultat 1X2 : au plus 1/3 des jambes (run 386 : 4 doubles chances sur 8)

_SENS_MOTS = (("over", ("over", "plus")), ("under", ("under", "moins")), ("yes", ("yes", "oui")), ("no", ("no", "non")))


def famille(categorie):
    """Famille de marché : 'buts', 'btts', 'resultat', 'corners', 'cartons', 'tirs', 'fautes', 'hors_jeux', 'handicap' ou 'autre'."""
    c = (categorie or "").lower()
    for cle, mots in (("corners", ("corner",)), ("cartons", ("carton",)), ("tirs", ("tir",)), ("fautes", ("faute",)), ("hors_jeux", ("hors",)),
                      ("btts", ("btts", "both teams")), ("handicap", ("handicap",)),
                      ("resultat", ("double chance", "full time result", "draw no bet", "résultat")), ("buts", ("total", "over under", "buts", "pair"))):
        if any(m in c for m in mots):
            return cle
    return "autre"


def sens(selection):
    s = str(selection or "").lower()
    for nom, mots in _SENS_MOTS:
        if any(m in s for m in mots):
            return nom
    return "autre"


def est_under_equipe(categorie, selection):
    """Vrai pour un pari « moins de X buts » sur le total d'UNE équipe (« Total Équipe 1/2 » + Under/moins) ; jamais pour les corners ni les totaux du match."""
    c = (categorie or "").lower()
    return "total" in c and any(m in c for m in ("équipe", "equipe", "team")) and "corner" not in c and sens(selection) == "under"


def nb_under_equipe(jambes):
    return sum(1 for j in jambes if est_under_equipe(j.get("categorie"), j.get("selection")))


def valider_jambe(j):
    """Renvoie une raison de refus ou None. Jamais de probabilité ni de cote devinée."""
    p, cote = j.get("p"), j.get("cote")
    if p is None or not isinstance(p, (int, float)) or not 0.0 < p < 1.0 + 1e-9:
        return "probabilité absente ou hors de (0, 1]"
    if cote is None or not isinstance(cote, (int, float)) or cote <= 1.0:
        return "cote absente ou invalide"
    if COTE_MIN_JAMBE and cote < COTE_MIN_JAMBE:
        return f"cote {cote} sous le plancher technique {COTE_MIN_JAMBE:g}"
    if not j.get("match"):
        return "match absent"
    return None


def cle_famille_sens(j):
    return (famille(j.get("categorie")), sens(j.get("selection")))


def diversite_ok(jambes, part_max=PART_MAX_MEME_FAMILLE_SENS):
    """Au plus max(2, part_max × n) jambes dans une même (famille, sens) : évite d'empiler vingt « Over » corrélés."""
    n = len(jambes)
    if n < 3:
        return True
    plafond = max(2, math.floor(part_max * n + 1e-9))
    comptes = {}
    for j in jambes:
        k = cle_famille_sens(j)
        comptes[k] = comptes.get(k, 0) + 1
    return max(comptes.values()) <= plafond


def nb_par_famille(jambes):
    comptes = {}
    for j in jambes:
        f = famille(j.get("categorie"))
        comptes[f] = comptes.get(f, 0) + 1
    return comptes


def plafond_famille(famille_nom, n, profil=None):
    """Nombre maximal de jambes de la famille dans un coupon de n jambes (None = pas de plafond). Un profil peut fixer « part_max_famille » {famille: part}."""
    part = ((profil or {}).get("part_max_famille") or PART_MAX_FAMILLE).get(famille_nom)
    if not part or part >= 1 or n < 3:
        return None
    return max(2, math.floor(part * n + 1e-9))


def familles_en_exces(jambes, profil=None):
    """[(famille, nombre, plafond)] des familles (handicap, buts) qui dépassent leur part maximale du coupon."""
    n = len(jambes)
    return [(f, k, plafond_famille(f, n, profil)) for f, k in nb_par_famille(jambes).items()
            if plafond_famille(f, n, profil) is not None and k > plafond_famille(f, n, profil)]


def plafond_under_equipe(profil=None):
    return (profil or {}).get("max_under_equipe", MAX_JAMBES_UNDER_EQUIPE)


def nb_cote_haute(jambes, seuil=1.6):
    return sum(1 for j in jambes if (j.get("cote") or 0) >= seuil)


def cote_haute_en_exces(jambes, profil=None):
    maximum = (profil or {}).get("max_jambes_cote_haute")
    return maximum is not None and nb_cote_haute(jambes, (profil or {}).get("cote_haute_seuil", 1.6)) > maximum


def combo_admissible(jambes, profil=None):
    """Règles de construction d'un coupon appliquées jambe après jambe par les moteurs : diversité famille/sens ET plafond de « moins de buts d'une équipe » (14/11/2026)."""
    plafond = plafond_under_equipe(profil)
    return diversite_ok(jambes) and not (plafond and nb_under_equipe(jambes) > plafond) and not familles_en_exces(jambes, profil) and not cote_haute_en_exces(jambes, profil)


def nb_paires_correlees(jambes):
    """Paires de jambes (matchs différents) de la même compétition, de la même famille et du même sens : dépendance probable (météo, arbitrage, rythme)."""
    n = 0
    for i, a in enumerate(jambes):
        for b in jambes[i + 1:]:
            if a.get("competition") and a.get("competition") == b.get("competition") and cle_famille_sens(a) == cle_famille_sens(b):
                n += 1
    return n


def proba_jointe(jambes, corriger_correlation=True):
    """Produit des probabilités (matchs indépendants), réduit de CORRELATION_PAIRE par paire corrélée : approximation prudente, jamais présentée comme mesurée."""
    p = math.prod(j["p"] for j in jambes) if jambes else 0.0
    if corriger_correlation:
        p *= (1.0 - CORRELATION_PAIRE) ** nb_paires_correlees(jambes)
    return p


def cote_totale(jambes):
    return math.prod(j["cote"] for j in jambes) if jambes else 0.0


COTE_JAMBE_BASSE = 1.2     # cote moyenne par jambe considérée « basse » (constante propre à l'équilibre, indépendante du plancher configurable)
COTE_JAMBE_HAUTE = 2.5     # cote moyenne par jambe considérée « haute » pour l'équilibre taille / cote (heuristique, pas une cible)


def desequilibre(jambes, profil=None):
    """Écart (0 = équilibré, 1 = déséquilibre maximal) entre le NOMBRE de jambes et la COTE MOYENNE par jambe (moyenne géométrique), chacun placé dans sa fourchette.
    Demande du 07/11/2026 : ne pas viser seulement des cotes individuelles hautes OU seulement beaucoup de jambes, mais équilibrer les deux. Un coupon de 12 jambes à
    1.20 (beaucoup de jambes, cotes basses) ou de 5 jambes à 3.0 (peu de jambes, cotes hautes) est déséquilibré ; 8 jambes autour de 1.6 est équilibré. Heuristique."""
    if not jambes:
        return 1.0
    profil = profil or {}
    if not profil.get("nb_jambes"):
        return 0.0          # sans fourchette de jambes (profil libre), pas de notion d'équilibre à mesurer
    bas = profil.get("nb_jambes_min") or NB_JAMBES_MIN
    haut = profil.get("nb_jambes") or max(bas + 1, len(jambes))
    haut = min(haut, 12)
    pos_nb = 0.5 if haut <= bas else min(1.0, max(0.0, (len(jambes) - bas) / (haut - bas)))
    moyenne = cote_totale(jambes) ** (1.0 / len(jambes))
    pos_cote = min(1.0, max(0.0, (moyenne - COTE_JAMBE_BASSE) / (COTE_JAMBE_HAUTE - COTE_JAMBE_BASSE)))
    return abs(pos_nb - pos_cote)


def utilite_jambe(niveau, j):
    """Utilité d'UNE jambe selon le profil. prudent : probabilité ; équilibré : valeur espérée p×cote ; risque : ln(cote × √p) (gain visé, probabilité atténuée)."""
    p, cote = j["p"], j["cote"]
    if niveau == "prudent":
        return p
    if niveau == "equilibre":
        return p * cote
    if niveau == "risque":
        return math.log(cote) + 0.5 * math.log(p)
    raise ValueError(f"niveau de risque inconnu : {niveau!r}")


def utilite_coupon(niveau, jambes):
    """Utilité d'un coupon entier (recherche exhaustive du moteur central). prudent : ln P + 0,25 ln C ; équilibré : ln P + 0,6 ln C ; risque : 0,5 ln P + ln C."""
    p, c = proba_jointe(jambes), cote_totale(jambes)
    if p <= 0 or c <= 0:
        return float("-inf")
    poids = {"prudent": (1.0, 0.25), "equilibre": (1.0, 0.6), "risque": (0.5, 1.0)}[niveau]
    return poids[0] * math.log(p) + poids[1] * math.log(c)


def regles_coupon(jambes, niveau=None, profil=None):
    """Règles de cohérence COMMUNES aux trois moteurs. Renvoie la liste des problèmes (vide = coupon cohérent)."""
    problemes = []
    profil = profil or {}
    minimum = profil.get("nb_jambes_min") or NB_JAMBES_MIN
    maximum = profil.get("nb_jambes")
    if len(jambes) < minimum:
        problemes.append(f"{len(jambes)} jambe(s) : minimum {minimum}")
    if maximum and len(jambes) > maximum:
        problemes.append(f"{len(jambes)} jambe(s) : maximum {maximum}")
    matchs = [j.get("match") for j in jambes]
    if len(matchs) != len(set(matchs)):
        problemes.append("plusieurs paris sur le même match")
    for j in jambes:
        raison = valider_jambe(j)
        if raison:
            problemes.append(f"{j.get('match')} : {raison}")
    if not diversite_ok(jambes):
        problemes.append("trop de jambes de la même famille et du même sens")
    for f, k, plafond_f in familles_en_exces(jambes, profil):
        problemes.append(f"{k} jambes de la famille « {f} » : maximum {plafond_f} sur {len(jambes)} (varie avec Double Chance, corners, BTTS, buts d'une équipe, etc.)")
    if cote_haute_en_exces(jambes, profil):
        problemes.append(f"{nb_cote_haute(jambes, profil.get('cote_haute_seuil', 1.6))} jambes de cote >= {profil.get('cote_haute_seuil', 1.6):g} : maximum {profil['max_jambes_cote_haute']} pour ce profil")
    plafond_under = plafond_under_equipe(profil)
    if plafond_under and nb_under_equipe(jambes) > plafond_under:
        problemes.append(f"{nb_under_equipe(jambes)} jambes « moins de buts d'une équipe » : maximum {plafond_under} par coupon (complète avec d'autres types de paris)")
    if MAX_JAMBES_REMPLISSAGE:
        remplissage = sum(1 for j in jambes if j.get("cote") is not None and float(j["cote"]) <= COTE_JAMBE_REMPLISSAGE)
        if remplissage > MAX_JAMBES_REMPLISSAGE:
            problemes.append(f"{remplissage} jambes de remplissage (cote ≤ {COTE_JAMBE_REMPLISSAGE:g}) : maximum {MAX_JAMBES_REMPLISSAGE}")
    bas, haut = profil.get("cote_totale_min"), profil.get("cote_totale_max")
    if jambes and bas and cote_totale(jambes) < bas:
        problemes.append(f"cote totale {cote_totale(jambes):.2f} sous le minimum {bas:g} du profil")
    elif jambes and not bas and COTE_TOTALE_MIN_COUPON and cote_totale(jambes) < COTE_TOTALE_MIN_COUPON:
        problemes.append(f"cote totale {cote_totale(jambes):.2f} sous le plancher de rémunération {COTE_TOTALE_MIN_COUPON:g}")
    if jambes and haut and cote_totale(jambes) > haut:
        problemes.append(f"cote totale {cote_totale(jambes):.2f} au-dessus du maximum {haut:g} du profil")
    if niveau and jambes and proba_jointe(jambes) < PROBA_JOINTE_MIN.get(niveau, 0.0):
        problemes.append(f"probabilité jointe {proba_jointe(jambes):.3f} sous le plancher de sécurité du profil {niveau}")
    return problemes


def pari_exact(j):
    return (j["match"], j.get("categorie"), j.get("selection"))


def plafond_coupons_par_match(profils):
    """Plafond de coupons par match demandé par les profils (le plus bas des plafonds donnés), ou None. Sans effet quand les matchs ne peuvent pas se répéter."""
    valeurs = [p.get("max_coupons_par_match") for p in profils if p.get("max_coupons_par_match")]
    return min(valeurs) if valeurs else None


def regles_entre_coupons(coupons, match_repete_autorise=False, plafond_par_match=None):
    """coupons : liste de listes de jambes d'un même run. Par défaut un match n'apparaît que dans un coupon ; avec match_repete_autorise (demande du 07/11/2026) un match peut
    figurer dans plusieurs coupons mais jamais avec le MÊME pari exact. Deux coupons ne sont jamais identiques. Renvoie les problèmes."""
    problemes, vus, empreintes, exacts = [], {}, set(), {}
    if plafond_par_match:
        for match in {j["match"] for jambes in coupons for j in jambes}:
            nb = sum(1 for jambes in coupons if any(j["match"] == match for j in jambes))
            if nb > plafond_par_match:
                problemes.append(f"match {match} dans {nb} coupons (maximum {plafond_par_match})")
    for i, jambes in enumerate(coupons):
        for j in jambes:
            if match_repete_autorise:
                if exacts.get(pari_exact(j), i) != i:
                    problemes.append(f"pari {pari_exact(j)} dans deux coupons")
                exacts[pari_exact(j)] = i
                continue
            if j["match"] in vus and vus[j["match"]] != i:
                problemes.append(f"match {j['match']} dans deux coupons")
            vus[j["match"]] = i
        e = frozenset((j["match"], j.get("categorie"), j.get("selection")) for j in jambes)
        if e and e in empreintes:
            problemes.append("deux coupons identiques")
        empreintes.add(e)
    return problemes
