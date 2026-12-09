"""Test réel des modèles IA GRATUITS, en deux groupes séparés (14/12/2026) : (A) Groq + Gemini, (B) OpenRouter gratuits (liste par défaut du pipeline, « openrouter/free » compris, plus
d'autres modèles gratuits pris dans la liste en direct d'OpenRouter). Chaque modèle reçoit une vraie requête (prompt minimal demandant un objet JSON) : statut HTTP, durée, texte
reçu, JSON lisible. Lecture seule, aucune base, aucune dépense (modèles gratuits uniquement). Aucune clé n'est affichée."""
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor

PROMPT = 'Réponds uniquement par un objet JSON valide, sans autre texte : {"ok": true}'
DELAI = 60
EXTRAS_OPENROUTER = 8     # modèles gratuits supplémentaires (hors liste par défaut), les plus gros contextes d'abord


def _json_lisible(texte):
    m = re.search(r"\{.*\}", texte or "", re.S)
    if not m:
        return False
    try:
        return isinstance(json.loads(m.group(0)), dict)
    except ValueError:
        return False


def _tester(requetes, fournisseur, modele, cle):
    """-> dict {fournisseur, modele, ok, http, secondes, json, detail}. Jamais d'exception."""
    debut = time.monotonic()
    sortie = {"fournisseur": fournisseur, "modele": modele, "ok": False, "http": None, "json": False, "detail": ""}
    try:
        if fournisseur == "gemini":
            r = requetes.post(f"https://generativelanguage.googleapis.com/v1beta/models/{modele}:generateContent",
                              headers={"x-goog-api-key": cle, "Content-Type": "application/json"},
                              json={"contents": [{"parts": [{"text": PROMPT}]}], "generationConfig": {"maxOutputTokens": 300, "responseMimeType": "application/json"}},
                              timeout=DELAI)
            sortie["http"] = r.status_code
            data = r.json()
            parties = ((data.get("candidates") or [{}])[0].get("content") or {}).get("parts") or []
            texte = "".join(p.get("text", "") for p in parties if not p.get("thought")).strip()
            erreur = (data.get("error") or {}).get("message")
        else:
            url = "https://api.groq.com/openai/v1/chat/completions" if fournisseur == "groq" else "https://openrouter.ai/api/v1/chat/completions"
            charge = {"model": modele, "messages": [{"role": "user", "content": PROMPT}], "max_tokens": 400}
            if fournisseur == "groq" and modele.startswith("openai/gpt-oss"):
                charge["reasoning_effort"] = "low"
            if fournisseur == "openrouter":
                charge["reasoning"] = {"effort": "low"}
            r = requetes.post(url, headers={"Authorization": f"Bearer {cle}", "Content-Type": "application/json"}, json=charge, timeout=DELAI)
            sortie["http"] = r.status_code
            data = r.json()
            data = data[0] if isinstance(data, list) and data else data
            texte = (((data.get("choices") or [{}])[0].get("message") or {}).get("content") or "").strip() if isinstance(data, dict) else ""
            erreur = (data.get("error") or {}).get("message") if isinstance(data, dict) and isinstance(data.get("error"), dict) else (data.get("error") if isinstance(data, dict) else None)
        sortie["json"] = _json_lisible(texte)
        sortie["ok"] = r.status_code == 200 and bool(texte)
        sortie["detail"] = (str(erreur)[:110] if erreur else ("réponse vide" if not texte else texte.replace("\n", " ")[:50]))
    except Exception as e:  # réseau, délai, réponse non JSON
        sortie["detail"] = f"{type(e).__name__}: {str(e)[:90]}"
    sortie["secondes"] = round(time.monotonic() - debut, 1)
    return sortie


def modeles_openrouter_gratuits_en_direct(requetes):
    """Identifiants des modèles texte gratuits d'OpenRouter, plus gros contexte d'abord ; [] si la liste est indisponible."""
    try:
        r = requetes.get("https://openrouter.ai/api/v1/models", timeout=30)
        r.raise_for_status()
        trouves = []
        for m in r.json().get("data", []):
            t = m.get("pricing") or {}
            gratuit = str(m.get("id", "")).endswith(":free") or (str(t.get("prompt")) in ("0", "0.0") and str(t.get("completion")) in ("0", "0.0"))
            if gratuit and "text" in ((m.get("architecture") or {}).get("output_modalities") or ["text"]):
                trouves.append((m.get("context_length") or 0, m["id"]))
        return [i for _, i in sorted(trouves, reverse=True)]
    except Exception as e:
        print(f"⚠️ Liste en direct d'OpenRouter indisponible : {type(e).__name__}")
        return []


def tache_tester_modeles_gratuits(args=None, requetes=None, defauts=None, cles=None):
    import requests as _requests
    requetes = requetes or _requests
    if defauts is None:
        from app.services import pipeline
        _, ae, _ = pipeline.modules()
        defauts = {"groq": list(ae.GROQ_MODELES), "gemini": list(ae.GEMINI_MODELES), "openrouter": list(ae.OPENROUTER_MODELS)}
    cles = cles if cles is not None else {"groq": os.getenv("GROQ_API_KEY", "").strip(), "gemini": os.getenv("GEMINI_API_KEY", "").strip(),
                                         "openrouter": os.getenv("OPENROUTER_API_KEY", "").strip()}
    direct = modeles_openrouter_gratuits_en_direct(requetes) if cles.get("openrouter") else []
    extras = [m for m in direct if m not in defauts["openrouter"]][:EXTRAS_OPENROUTER]
    groupes = {
        "A — Groq + Gemini (gratuits)": [("groq", m) for m in defauts["groq"]] + [("gemini", m) for m in defauts["gemini"]],
        "B — OpenRouter gratuits (liste par défaut du pipeline, openrouter/free compris)": [("openrouter", m) for m in defauts["openrouter"]],
        "B' — OpenRouter gratuits SUPPLÉMENTAIRES (liste en direct)": [("openrouter", m) for m in extras],
    }
    travaux = [(g, f, m) for g, liste in groupes.items() for f, m in liste]
    manquantes = sorted({f for _, f, _ in travaux if not cles.get(f)})
    for f in manquantes:
        print(f"⚠️ Clé {f} absente : modèles {f} non testés.")
    travaux = [t for t in travaux if cles.get(t[1])]
    with ThreadPoolExecutor(max_workers=4) as ex:
        resultats = list(ex.map(lambda t: (t[0], _tester(requetes, t[1], t[2], cles[t[1]])), travaux))
    total_ok = 0
    for g in groupes:
        lignes = [r for gg, r in resultats if gg == g]
        if not lignes:
            continue
        print(f"\n=== {g} : {sum(1 for r in lignes if r['ok'] and r['json'])}/{len(lignes)} répondent avec un JSON lisible ===")
        for r in lignes:
            etat = "OK  " if r["ok"] and r["json"] else ("TEXTE" if r["ok"] else "KO  ")
            print(f"{etat} | {r['fournisseur']}/{r['modele']} | HTTP {r['http']} | {r['secondes']} s | json {'oui' if r['json'] else 'non'} | {r['detail']}")
        total_ok += sum(1 for r in lignes if r["ok"] and r["json"])
    print(f"\nBILAN | {total_ok}/{len(resultats)} modèles gratuits répondent avec un JSON lisible")
    return 0
