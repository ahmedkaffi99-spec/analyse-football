"""14/12/2026 : test réel des modèles gratuits par groupe (Groq + Gemini / OpenRouter). Tests locaux avec réponses simulées, sans réseau ni clé."""
from types import SimpleNamespace

from app.modeles_gratuits import tache_tester_modeles_gratuits


def _rep(code, corps):
    return SimpleNamespace(status_code=code, json=lambda: corps, raise_for_status=lambda: None)


def _faux_requetes():
    def post(url, headers=None, json=None, timeout=None):
        modele = (json or {}).get("model") or url
        if "bloque" in modele:
            return _rep(403, {"error": {"message": "model blocked at project level"}})
        if "vide" in modele:
            return _rep(200, {"choices": [{"message": {"content": ""}}]})
        if "generativelanguage" in url:
            return _rep(200, {"candidates": [{"content": {"parts": [{"text": '{"ok": true}'}]}}]})
        return _rep(200, {"choices": [{"message": {"content": '{"ok": true}'}}]})

    def get(url, timeout=None):
        return _rep(200, {"data": [
            {"id": "a/defaut:free", "context_length": 1000, "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "b/extra-gros:free", "context_length": 90000, "pricing": {"prompt": "0", "completion": "0"}},
            {"id": "c/payant", "context_length": 999999, "pricing": {"prompt": "0.001", "completion": "0.001"}}]})
    return SimpleNamespace(post=post, get=get)


def test_groupes_separes_et_comptage(capsys):
    defauts = {"groq": ["g/ok", "g/bloque"], "gemini": ["gem/ok"], "openrouter": ["a/defaut:free", "o/vide:free", "openrouter/free"]}
    cles = {"groq": "k1", "gemini": "k2", "openrouter": "k3"}
    assert tache_tester_modeles_gratuits(requetes=_faux_requetes(), defauts=defauts, cles=cles) == 0
    sortie = capsys.readouterr().out
    assert "A — Groq + Gemini" in sortie and "B — OpenRouter gratuits" in sortie and "SUPPLÉMENTAIRES" in sortie
    assert "KO   | groq/g/bloque | HTTP 403" in sortie and "model blocked" in sortie
    assert "réponse vide" in sortie and "openrouter/openrouter/free" in sortie
    assert "openrouter/b/extra-gros:free" in sortie and "c/payant" not in sortie           # extra gratuit retenu, payant écarté
    assert "BILAN | 5/7" in sortie                                                         # 2 Groq/Gemini ok + a/defaut + openrouter/free + extra ; bloque, vide : non


def test_cle_absente_n_est_pas_testee(capsys):
    defauts = {"groq": ["g/ok"], "gemini": ["gem/ok"], "openrouter": ["a/defaut:free"]}
    tache_tester_modeles_gratuits(requetes=_faux_requetes(), defauts=defauts, cles={"groq": "k", "gemini": "", "openrouter": ""})
    sortie = capsys.readouterr().out
    assert "Clé gemini absente" in sortie and "Clé openrouter absente" in sortie and "gem/ok" not in sortie and "BILAN | 1/1" in sortie
