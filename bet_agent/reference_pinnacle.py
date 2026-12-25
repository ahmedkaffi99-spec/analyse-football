"""Prix juste Pinnacle (25/12/2026) : compare chaque cote 1xBet à la probabilité SANS MARGE de Pinnacle sur le même marché et la même ligne.
Valeur = cote 1xBet × probabilité Pinnacle − 1 (en %). MODE OBSERVATION : enregistré dans hist_cotes, n'influence ni le catalogue ni le choix des paris.
Calcul pur, aucun réseau, rien n'est inventé quand Pinnacle ne cote pas la ligne."""

ISSUES_ATTENDUES = {"Full Time Result": 3, "Corners - 1X2": 3}   # tout autre marché : exactement 2 issues
DOUBLE_CHANCE = {"Double Chance Full Time": "Full Time Result", "Corners - Double Chance": "Corners - 1X2"}


def _cle(marche, handicap):
    return marche, round(float(handicap), 2) if handicap is not None else None


def probas_justes(marches_pinnacle):
    """{(marche, ligne, selection): probabilité 0-1}. Marchés incomplets ignorés ; double chance déduite du 1X2 (ses trois issues se recouvrent)."""
    sortie = {}
    for m in marches_pinnacle or []:
        nom = m.get("marche")
        if nom in DOUBLE_CHANCE:
            continue
        cotes = {s["selection"]: s["cote"] for s in m.get("selections", []) if s.get("cote") and s["cote"] > 1.0}
        if len(cotes) != ISSUES_ATTENDUES.get(nom, 2):
            continue
        somme = sum(1 / c for c in cotes.values())
        if not 1.0 <= somme <= 1.20:   # cotes incohérentes : jamais utilisées
            continue
        for sel, c in cotes.items():
            sortie[_cle(nom, m.get("handicap")) + (sel,)] = (1 / c) / somme
    for dc, base in DOUBLE_CHANCE.items():
        p = {sel: v for (nom, _, sel), v in sortie.items() if nom == base}
        if set(p) == {"1", "X", "2"}:
            for sel in ("1X", "12", "2X"):
                sortie[(dc, None, sel)] = p[sel[0]] + p[sel[1]]
    return sortie


def annoter_candidats(candidats, marches_pinnacle):
    """Ajoute proba_pinnacle_pct et ev_pinnacle_pct aux paris couverts ; renvoie leur nombre."""
    justes = probas_justes(marches_pinnacle)
    nb = 0
    for c in candidats:
        nom = c.get("marche_brut")
        p = justes.get((nom, None, c.get("selection")) if nom in DOUBLE_CHANCE else _cle(nom, c.get("handicap")) + (c.get("selection"),))
        if p is None or not c.get("cote"):
            continue
        c["proba_pinnacle_pct"] = round(100 * p, 1)
        c["ev_pinnacle_pct"] = round(100 * (c["cote"] * p - 1), 1)
        nb += 1
    return nb


def resume(candidats):
    evs = [c["ev_pinnacle_pct"] for c in candidats if c.get("ev_pinnacle_pct") is not None]
    return (f"[Pinnacle] {len(evs)}/{len(candidats)} pari(s) comparé(s) : valeur moyenne {sum(evs) / len(evs):+.1f} %, "
            f"{sum(e >= 0 for e in evs)} au-dessus du prix juste, {sum(e < -3 for e in evs)} plus de 3 % en dessous")
