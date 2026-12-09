"""Prépare le run du « Pipeline quotidien » à partir du formulaire « Run workflow » (06/11/2026 ; refonte du 07/11/2026). Pur Python (aucune dépendance) :
lu par le job `preparer` du workflow, qui écrit les sorties dans $GITHUB_OUTPUT. Le moteur agent produit TROIS coupons (prudent, équilibré, risque) ;
aucune cote totale cible ni cote par jambe n'est imposée : le formulaire n'a donc plus de nombre de coupons ni de bande de cote."""
import json
import os
import sys

# Les profils smart vivent à UN seul endroit (bet_agent/profils_smart.py, pur Python), partagé avec le profil de secours du moteur.
sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "..", "bet_agent"))
from profils_smart import COULEURS, NIVEAUX, analyser_intervalle, profils  # noqa: E402,F401

# 14/11/2026 : Gemini et Claude retirés du formulaire (choix de l'utilisateur après la comparaison du 13/11) ; restent DeepSeek (OpenRouter ou API officielle) et GPT-6.1 Sol.
MODELES = {"deepseek": "", "deepseek-openrouter": "deepseek/deepseek-v4.1-flash", "gpt-6.1-sol": "openai/gpt-6.1-sol",
           "groupe-a": "groupe-a", "groupe-b": "groupe-b"}   # 14/12/2026 : groupes de modèles GRATUITS (A = Gemini puis Groq, B = OpenRouter gratuits), voir bet_agent/agent_pilote.GROUPES_GRATUITS
# Modèle par défaut (formulaire et passages planifiés) : DeepSeek via l'API officielle de la plateforme DeepSeek, SANS OpenRouter (demande du 14/12/2026). Les modèles OpenRouter restent choisissables à la main.
MODELE_DEFAUT = "deepseek"
NIVEAUX_TECH = ("prudent", "equilibre", "risque")
VOTE_DEFAUT = "openai/gpt-6.1-sol"
# Participant au vote final selon le pilote (14/12/2026) : DeepSeek -> GPT (OpenRouter) ; groupe-a (Gemini + Groq gratuits) -> groupe-b (OpenRouter gratuits) ; groupe-b -> groupe-a.
VOTE_PAR_PILOTE = {"deepseek": VOTE_DEFAUT, "groupe-a": "groupe-b", "groupe-b": "groupe-a"}


def _choix(valeur, defaut="defaut"):
    v = (valeur or "").strip()
    return "" if v in ("", defaut) else v


def construire(env):
    evenement = env.get("EVENEMENT", "")
    moteur = _choix(env.get("MOTEUR"), "") or "agent"
    modele = _choix(env.get("MODELE"), "") or MODELE_DEFAUT
    if modele not in MODELES:
        raise ValueError(f"modèle inconnu : {modele}")
    modele_2 = _choix(env.get("MODELE_2"), "aucun")
    if modele_2 and (modele_2 not in MODELES or modele_2 == modele):
        raise ValueError(f"second modèle invalide ou identique au premier : {modele_2}")
    telegram = (env.get("TELEGRAM_IN") or "").strip().lower() == "true"
    vote = "aucun"
    if moteur != "agent":            # les autres moteurs ne connaissent ni pilote IA, ni profils personnalisés
        matrice = [{"etiquette": moteur, "pilote": "", "reutiliser": ""}]
    else:
        matrice = [{"etiquette": modele, "pilote": MODELES[modele], "reutiliser": ""}]
        if modele_2:   # comparaison de deux modèles dans le même lancement (07/11/2026) : l'un après l'autre, le second relit la collecte du premier (mêmes données, un seul appel API)
            matrice.append({"etiquette": modele_2, "pilote": MODELES[modele_2], "reutiliser": "1"})
        if not modele_2 and modele in VOTE_PAR_PILOTE and (env.get("VOTE_IN") or "").strip() == "oui":     # vote final (14/12/2026) : le participant dépend du pilote ; désactivé par défaut (il appelle OpenRouter)
            vote = ((env.get("VOTE_VAR") or "").strip() if modele == "deepseek" else "") or VOTE_PAR_PILOTE[modele]
    sortie = {"matrice": json.dumps(matrice, ensure_ascii=False, separators=(",", ":")), "moteur": moteur,
              "telegram": "true" if telegram else "", "vote": vote, "date_debut": "", "date_fin": "", "ttl": ""}
    if evenement == "workflow_dispatch":
        sortie["ttl"] = "43200"
        sortie["date_debut"] = (env.get("DATE_DEBUT") or "").strip()
        sortie["date_fin"] = (env.get("DATE_FIN") or "").strip()
    sortie["cote_min_jambe"] = "0"   # plus de fourchette de cote par jambe (retirée le 06/11/2026) : 0 = aucune
    sortie["cote_max_jambe"] = "0"
    sortie["depuis_run"] = (env.get("DEPUIS_RUN") or "").strip()
    sortie["ignorer_diversite"] = "true"   # diversité de catégorie entre coupons retirée le 06/11/2026 (l'anti-doublon exact reste actif)
    # Les TROIS moteurs (agent, central, déterministe) reçoivent les mêmes trois profils de risque (07/11/2026) : comparaison équitable.
    # Nombre de jambes et bandes de cote totale paramétrables (07/11/2026) ; une valeur vide ou invalide garde le défaut (5-12 jambes, 5-10 / 11-15 / 16-25).
    jambes = analyser_intervalle(env.get("JAMBES"), entier=True)
    bandes_saisies = [analyser_intervalle(x) for x in str(env.get("BANDES") or "").replace(",", " ").split("/")]
    bandes = dict(zip(NIVEAUX_TECH, bandes_saisies)) if len(bandes_saisies) == 3 and all(bandes_saisies) else None
    liste = profils(un_pari_par_match=_choix(env.get("UN_PARI_PAR_MATCH"), "actif") != "desactive", jambes=jambes, bandes=bandes,
                   familles_obligatoires=_choix(env.get("TOUTES_FAMILLES"), "non") == "oui")
    sortie["profils"] = json.dumps(liste, ensure_ascii=False, separators=(",", ":"))
    return sortie


def ecrire(sortie, chemin):
    with open(chemin, "a", encoding="utf-8") as f:
        for cle, valeur in sortie.items():
            f.write(f"{cle}={valeur}\n")


if __name__ == "__main__":
    resultat = construire(os.environ)
    ecrire(resultat, os.environ.get("GITHUB_OUTPUT") or os.devnull)
    print(f"Moteur {resultat['moteur']} · matrice {resultat['matrice']} · Telegram {resultat['telegram'] or 'non'} · "
          f"vote {resultat['vote']} · reprise {resultat['depuis_run'] or 'non'}")
    sys.exit(0)
