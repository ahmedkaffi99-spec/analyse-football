"""14/12/2026 : groupes de modèles GRATUITS proposés comme pilote (groupe-a = Gemini puis Groq ; groupe-b = OpenRouter gratuits). Tests locaux, sans réseau ni clé."""
from types import SimpleNamespace

import pytest

import agent_pilote as ap


class Rep:
    def __init__(self, code, corps=None):
        self.status_code, self._corps, self.content, self.text = code, corps or {}, b"x", "corps"

    def json(self):
        return self._corps


OK = {"choices": [{"message": {"role": "assistant", "content": "ok"}}], "usage": {}}


@pytest.fixture(autouse=True)
def _etat(monkeypatch):
    monkeypatch.setattr(ap, "_secours", {"actif": True, "choix": None})
    for cle in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(cle, "cle-" + cle.lower())


def _poster(reponses, appels):
    def p(url, headers=None, json=None, timeout=None):
        appels.append(json["model"])
        r = reponses.get(json["model"], Rep(200, OK))
        return r
    return p


def test_groupe_a_commence_par_gemini_puis_groq(monkeypatch):
    monkeypatch.setenv("PILOTE_MODELE", "groupe-a")
    assert [(c[0], c[3]) for c in ap._fournisseurs_secours()] == [("Gemini", "gemini-3.7-flash"), ("Groq", "openai/gpt-oss-120b")]
    assert ap._secours_d_emblee() is True and ap._groupe_gratuit() == "groupe-a"


def test_groupe_b_est_openrouter_gratuit_avec_openrouter_free_en_dernier(monkeypatch):
    monkeypatch.setenv("PILOTE_MODELE", "groupe-b")
    courses = ap._fournisseurs_secours()
    assert all(c[0] == "OpenRouter" for c in courses) and courses[-1][3] == "openrouter/free" and len(courses) == 5


def test_cle_absente_ecarte_le_modele(monkeypatch):
    monkeypatch.setenv("PILOTE_MODELE", "groupe-a")
    monkeypatch.delenv("GEMINI_API_KEY")
    assert [c[0] for c in ap._fournisseurs_secours()] == ["Groq"]


def test_passage_au_modele_suivant_du_groupe_et_memorisation(monkeypatch):
    monkeypatch.setenv("PILOTE_MODELE", "groupe-a")
    appels = []
    p = _poster({"gemini-3.7-flash": Rep(400, {"error": "trop long"})}, appels)
    data, _ = ap._appel_fournisseur_impose([{"role": "user", "content": "x"}], 1000, poster=p, pause=lambda s: None)
    assert data["choices"][0]["message"]["content"] == "ok" and appels == ["gemini-3.7-flash", "openai/gpt-oss-120b"]
    assert [c[0] for c in ap._fournisseurs_secours()] == ["Groq", "Gemini"]          # Groq, qui a répondu, passe en premier pour la suite du run
    appels.clear()
    ap._appel_fournisseur_impose([{"role": "user", "content": "x"}], 1000, poster=p, pause=lambda s: None)
    assert appels == ["openai/gpt-oss-120b"]


def test_jamais_en_dehors_du_groupe(monkeypatch):
    monkeypatch.setenv("PILOTE_MODELE", "groupe-a")
    appels = []
    p = _poster({"gemini-3.7-flash": Rep(400), "openai/gpt-oss-120b": Rep(400)}, appels)
    with pytest.raises(RuntimeError) as e:
        ap._appel_fournisseur_impose([{"role": "user", "content": "x"}], 1000, poster=p, pause=lambda s: None)
    assert appels == ["gemini-3.7-flash", "openai/gpt-oss-120b"] and "gemini-3.7-flash" in str(e.value) and "gpt-oss-120b" in str(e.value)


def test_cout_nul_pour_un_groupe_gratuit(monkeypatch):
    monkeypatch.setenv("PILOTE_MODELE", "groupe-b")
    assert ap._cout_appel({"prompt_tokens": 50000, "completion_tokens": 8000}) == 0.0


def test_un_modele_impose_ordinaire_garde_son_comportement(monkeypatch):
    monkeypatch.setenv("PILOTE_MODELE", "openai/gpt-6.1-sol")
    assert ap._groupe_gratuit() is None and [(c[0], c[3]) for c in ap._fournisseurs_secours()] == [("OpenRouter", "openai/gpt-6.1-sol")]
