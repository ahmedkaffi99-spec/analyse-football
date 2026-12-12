"""Plafond « un même pari dans UN seul coupon par jour, tous runs confondus » (14/11/2026).

Constat du 13/11/2026 : le même pari (par exemple « Mali moins de 2 buts ») figurait dans plusieurs coupons de plusieurs runs, et un seul résultat (Mali–Rwanda 3-2) faisait
perdre cinq coupons. Avant chaque run de l'agent, la base fournit les paris déjà présents dans un coupon non vide du jour d'un AUTRE run ; ils sont retirés du catalogue et refusés
par la validation. Module pur Python (aucune dépendance).

Identité d'un pari entre runs : match + catégorie + sélection + ligne, SANS le libellé du marché (« Team 1 (3.0) » et « Team 1 (3) » désignent le même pari d'un run à l'autre).
PLAFOND_PARI_JOUR=0 désactive le plafond (comparaison de modèles sur les mêmes paris)."""
import os


def plafond_actif():
    return os.getenv("PLAFOND_PARI_JOUR", "1").strip().lower() not in ("0", "non", "false", "no")


def cle_pari_jour(match, categorie, selection, handicap):
    ligne = None
    if handicap is not None:
        try:
            ligne = round(float(handicap), 2)
        except (TypeError, ValueError):
            ligne = str(handicap)
    return (str(match or "").strip(), str(categorie or "").strip(), str(selection if selection is not None else "").strip().lower(), ligne)


def cle_pari_jour_selection(selection):
    """selection : {"match": ..., "pick": {"categorie", "selection", "handicap", ...}} (forme du catalogue de l'agent)."""
    pick = selection.get("pick") or {}
    return cle_pari_jour(selection.get("match"), pick.get("categorie"), pick.get("selection"), pick.get("handicap"))


# 15/12/2026 (journée du 09/12 : 9 coupons sur 11 perdus par trois mêmes matchs, Lens–Bodø à lui seul dans 7) : plafond de coupons PAR MATCH sur la journée, tous runs confondus.
# Un match déjà présent dans MAX_COUPONS_MATCH_JOUR coupons non vides d'autres runs du jour est « saturé » et retiré du catalogue ; il voyage dans le même ensemble que les
# paris exclus, sous la clé ("__match__", nom du match). PLAFOND_PARI_JOUR=0 désactive aussi ce plafond ; MAX_COUPONS_PAR_MATCH_JOUR=0 le désactive seul.
MARQUEUR_MATCH = "__match__"


def max_coupons_match_jour():
    try:
        return int(os.getenv("MAX_COUPONS_PAR_MATCH_JOUR", "2"))
    except ValueError:
        return 2


def cle_match_sature(match):
    return (MARQUEUR_MATCH, str(match or "").strip())


def match_sature(match, exclus):
    return bool(exclus) and cle_match_sature(match) in exclus


# 15/12/2026 (audit du 10/12 : Benfica–OFI dans 3 coupons alors que le plafond est de 2 par jour) : le plafond ne comptait que les AUTRES runs et ne retirait un match qu'une fois saturé,
# donc le run suivant pouvait encore l'utiliser 2 fois (1 déjà pris + 2 = 3). Les clés ("__usage_match__", match, n) donnent le nombre de coupons déjà pris par d'autres runs ; la validation
# refuse un match dès que « usage des autres runs + coupons de CE run » atteint le plafond de la journée.
MARQUEUR_USAGE = "__usage_match__"


def cle_usage_match(match, n):
    return (MARQUEUR_USAGE, str(match or "").strip(), int(n))


def usage_match(match, exclus):
    """Nombre de coupons du jour, d'AUTRES runs, où le match figure déjà (0 si inconnu)."""
    nom = str(match or "").strip()
    return max((cle[2] for cle in (exclus or ()) if len(cle) == 3 and cle[0] == MARQUEUR_USAGE and cle[1] == nom), default=0)


def match_au_plafond_du_jour(match, exclus, coupons_de_ce_run):
    maximum, autres = max_coupons_match_jour(), usage_match(match, exclus)
    # N'agit que si d'AUTRES runs ont déjà pris le match : dans un run isolé, c'est le plafond du run (champ 18 du formulaire) qui décide.
    return maximum > 0 and autres > 0 and autres + coupons_de_ce_run >= maximum
