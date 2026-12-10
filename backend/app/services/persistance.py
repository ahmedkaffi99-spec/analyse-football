"""Écriture en base des sorties du pipeline : donnees_collectees.json (matchs + cotes +
données d'équipe) et le(s) coupon(s) (format de generer_coupons ou de ticket_du_jour.json)."""

from datetime import date, datetime, timezone

from sqlalchemy import func, select

from app.models import Coupon, Cote, Jambe, Match, Run


_UNITES_HANDICAP = {"Handicap": "", "Handicap Asiatique": "asiatique", "Handicap Corners": "corners", "Handicap Cartons": "cartons jaunes",
                    "Handicap Fautes": "fautes", "Handicap Tirs": "tirs", "Handicap Tirs Cadrés": "tirs cadrés", "Handicap Hors-jeux": "hors-jeux"}


def nom_marche_enregistre(pick, match):
    """Nom du marché enregistré en base (15/12/2026). Pour un handicap, la ligne stockée est référencée au DOMICILE (« Asian Handicap (-1.0) » pour « Bodo +1 »), ce qui se lisait
    comme un handicap de -1 pour l'extérieur : on enregistre ici l'équipe choisie avec SA ligne (« Bodo/Glimt +1 (handicap) »), comme 1xBet l'affiche. Seul l'AFFICHAGE change : la
    catégorie, la ligne brute (handicap), la sélection et la clé interne pick['marche'] restent intacts."""
    categorie, sel, ligne = pick.get("categorie"), str(pick.get("selection")), pick.get("handicap")
    if categorie not in _UNITES_HANDICAP or sel not in ("1", "2") or ligne is None:
        return pick["marche"]
    domicile, _, exterieur = (match or "").partition(" vs ")
    equipe = domicile if sel == "1" else exterieur
    if not equipe:
        return pick["marche"]
    valeur = (float(ligne) if sel == "1" else -float(ligne)) + 0.0   # « + 0.0 » : évite « -0 » pour une ligne nulle
    unite = _UNITES_HANDICAP[categorie]
    suite = "handicap" if not unite else ("handicap asiatique" if unite == "asiatique" else f"handicap de {unite}")
    return f"{equipe} {valeur:+g} ({suite})"[:160]


def parse_datetime(valeur):
    if not valeur:
        return None
    try:
        return datetime.fromisoformat(str(valeur).replace("Z", "+00:00"))
    except ValueError:
        return None


def stats_combine(selections):
    """Même calcul que analyser_et_envoyer.calculer_stats_combine (produit des cotes réelles,
    et de la probabilité modèle quand elle existe), refait ici pour que l'import ne dépende pas
    du pipeline. Depuis le 30/09/2026, une jambe peut être un marché brut sans probabilité
    calculée (voir completer_avec_marches_bruts) : la probabilité combinée devient alors None
    plutôt qu'un 0% trompeur (au moins une jambe sans probabilité modèle)."""
    cote, proba = 1.0, 1.0
    for s in selections:
        cote *= s["pick"]["cote"]
        p = s["pick"].get("proba_modele_pct")
        if p is None:
            proba = None
        elif proba is not None:
            proba *= p / 100
    return round(cote, 2), (round(proba * 100, 1) if proba is not None else None)


def enregistrer_collecte(db, run, donnees):
    """Crée les matchs et leurs cotes. Renvoie un index {fixture_id OddsPapi ou 'A vs B': Match}
    pour rattacher ensuite chaque jambe de coupon à son match."""
    index = {}
    maintenant_utc = datetime.now(timezone.utc)
    for m in donnees.get("matchs", []):
        af = m.get("api_football") or {}
        demande = m.get("match_demande") or {}
        op = m.get("oddspapi") or {}
        match = Match(
            run=run,
            domicile=af.get("home_name") or demande.get("home") or "?",
            exterieur=af.get("away_name") or demande.get("away") or "?",
            ligue=af.get("league_name"),
            # Repli sur le coup d'envoi OddsPapi quand API-Football manque (sinon NULL : 357 jambes sans coup d'envoi constatées)
            coup_envoi=parse_datetime(af.get("fixture_date")) or parse_datetime(op.get("start_time")),
            fixture_id_oddspapi=op.get("fixture_id"),
            fixture_id_api_football=af.get("fixture_id_api_football"),
            donnees={cle: m.get(cle) for cle in (
                "stats_historiques", "stats_detaillees_10_matchs", "classement", "serper",
                "head_to_head", "blessures", "predictions_api_football")},
        )
        for marche in op.get("tous_marches") or []:
            for s in marche.get("selections", []):
                match.cotes.append(Cote(
                    marche_id=str(marche.get("marche_id"))[:32], marche=(marche.get("marche") or "")[:120],
                    handicap=marche.get("handicap"),
                    periode=(str(marche.get("periode"))[:32] if marche.get("periode") is not None else None),
                    selection=str(s.get("selection"))[:64], cote=float(s.get("cote")), capture_le=maintenant_utc,
                ))
        db.add(match)
        if match.fixture_id_oddspapi:
            index[match.fixture_id_oddspapi] = match
        index[f"{match.domicile} vs {match.exterieur}"] = match

    run.nb_matchs = donnees.get("nb_matchs_demandes", len(donnees.get("matchs", [])))
    run.nb_matchs_avec_marches = donnees.get("nb_matchs_avec_marches", 0)
    run.nb_marches = donnees.get("nb_marches_total", 0)
    db.flush()
    return index


def jour_du_coupon(selections, index_matchs, aujourd_hui=None):
    """Jour RÉEL du coupon = le plus tôt des coups d'envoi de ses matchs (UTC), et non la date du run : un run lancé tard ou pour demain ne doit
    pas dater ses coupons d'aujourd'hui. Repli sur la date du jour seulement si aucun coup d'envoi n'est connu (jamais inventé autrement)."""
    dates = []
    for s in selections or []:
        match = (index_matchs or {}).get(s.get("fixture_id_oddspapi")) or (index_matchs or {}).get(s.get("match"))
        coup_envoi = getattr(match, "coup_envoi", None)
        if coup_envoi is not None:
            dates.append((coup_envoi if coup_envoi.tzinfo else coup_envoi.replace(tzinfo=timezone.utc)).astimezone(timezone.utc).date())
    return min(dates) if dates else (aujourd_hui or date.today())


def enregistrer_coupons(db, run, resultats_profils, index_matchs=None, textes=None, jour=None):
    """resultats_profils : liste de {"profil": {cle, nom, cote_min, cote_max}, "selections": [...]},
    le format renvoyé par analyser_et_envoyer.generer_coupons. textes[i] = ticket rédigé
    pour le profil i (même ordre, comme agent4_rediger_coupons)."""
    index_matchs = index_matchs or {}
    # Idempotence (Phase 4) : un run qui a déjà ses coupons n'en reçoit jamais une seconde série (reprise, double appel).
    if getattr(run, "id", None) is not None and db.scalar(select(func.count(Coupon.id)).where(Coupon.run_id == run.id)):
        print(f"ℹ️ Run {run.id} : coupons déjà enregistrés — aucun doublon créé.")
        return []
    coupons = []
    for i, item in enumerate(resultats_profils):
        profil, selections = item["profil"], item["selections"]
        cote_totale, proba = stats_combine(selections) if selections else (None, None)
        coupon = Coupon(
            run=run, jour=jour or jour_du_coupon(selections, index_matchs), profil=profil["cle"], nom=profil["nom"],
            cote_min=profil.get("cote_min"), cote_max=profil.get("cote_max"),
            cote_totale=cote_totale, proba_combinee_pct=proba,
            texte=textes[i] if textes and i < len(textes) else None,
            statut="en_attente" if selections else "vide",
        )
        for s in selections:
            pick = s["pick"]
            fixture_id = s.get("fixture_id_oddspapi")
            coupon.jambes.append(Jambe(
                match=index_matchs.get(fixture_id) or index_matchs.get(s.get("match")),
                libelle_match=s.get("match") or "?", domicile=s.get("home_nom"),
                fixture_id_oddspapi=fixture_id, categorie=pick["categorie"], marche=nom_marche_enregistre(pick, s.get("match")),
                handicap=pick.get("handicap"), selection=str(pick["selection"]), cote=float(pick["cote"]),
                proba_modele_pct=pick.get("proba_modele_pct"), edge_pct=pick.get("edge_pct"),
                proba_modele_seul_pct=pick.get("proba_poisson_pct"), proba_marche_pct=pick.get("proba_marche_pct"),
                collecte_le=datetime.now(timezone.utc),
                guide=pick.get("guide"), onglet=pick.get("onglet"),
            ))
        db.add(coupon)
        coupons.append(coupon)
    db.flush()
    return coupons


def importer_fichiers(db, collecte=None, ticket=None):
    """Importe les fichiers produits par le pipeline sur Termux (donnees_collectees.json et/ou
    ticket_du_jour.json) dans un run 'import'. Les deux peuvent être importés ensemble pour
    que les jambes soient rattachées à leurs matchs."""
    if not collecte and not ticket:
        raise ValueError("Rien à importer : fournir 'collecte' et/ou 'ticket'.")
    lance_le = parse_datetime((ticket or {}).get("genere_a")) or parse_datetime((collecte or {}).get("date_collecte"))
    run = Run(source="import", statut="termine", lance_le=lance_le or datetime.now(timezone.utc),
              termine_le=datetime.now(timezone.utc))
    db.add(run)
    index = enregistrer_collecte(db, run, collecte) if collecte else {}
    if ticket:
        profils = [{"profil": {"cle": p["cle"], "nom": p["nom"]}, "selections": p.get("selections") or []}
                   for p in ticket.get("profils", [])]
        jour = date.fromisoformat(ticket["date"]) if ticket.get("date") else None
        enregistrer_coupons(db, run, profils, index, jour=jour)
    db.commit()
    return run
