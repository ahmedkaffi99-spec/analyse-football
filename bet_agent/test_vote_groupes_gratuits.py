"""14/12/2026 : un groupe de modèles gratuits (groupe-a / groupe-b) peut participer au vote final. Tests locaux, sans réseau ni clé."""
import pytest

import ombre
import vote


class Rep:
    def __init__(self, code, corps=None):
        self.status_code, self._corps = code, corps or {}

    def json(self):
        return self._corps


OK = {"choices": [{"message": {"content": "{}"}}], "usage": {"prompt_tokens": 100, "completion_tokens": 20}}


@pytest.fixture(autouse=True)
def _cles(monkeypatch):
    for cle in ("GEMINI_API_KEY", "GROQ_API_KEY", "OPENROUTER_API_KEY"):
        monkeypatch.setenv(cle, "k-" + cle.lower())


def _poster(reponses, appels):
    def p(url, timeout=None, headers=None, json=None):
        appels.append(json["model"])
        return reponses.get(json["model"], Rep(200, OK))
    return p


def test_vote_accepte_les_noms_de_groupe(monkeypatch):
    monkeypatch.setenv("MODELES_VOTE", "groupe-b")
    assert vote.modeles_vote() == ["groupe-b"]


def test_groupe_b_essaie_ses_modeles_dans_l_ordre_et_compte_zero(monkeypatch):
    appels = []
    p = _poster({"nvidia/nemotron-3.5-super-vl:free": Rep(429), "meta/muse-ember-1.1:free": Rep(200, {"choices": [{"message": {"content": ""}}]})}, appels)
    appel = ombre.AppelGroupeGratuit("groupe-b", poster=p)
    assert appel("prompt", 500) == "{}"
    assert appels == ["nvidia/nemotron-3.5-super-vl:free", "meta/muse-ember-1.1:free", "nvidia/nemotron-3-ultra-550b-a55b:free"]     # 429, puis vide, puis réponse
    assert appel.modele_utilise == "OpenRouter/nvidia/nemotron-3-ultra-550b-a55b:free" and appel.cout_usd == 0.0 and appel.tokens_entree == 100
    appels.clear()
    appel("autre prompt", 500)
    assert appels == ["nvidia/nemotron-3-ultra-550b-a55b:free"]            # le modèle qui a répondu passe en premier


def test_groupe_a_gemini_puis_groq_jamais_en_dehors(monkeypatch):
    appels = []
    p = _poster({"gemini-3.7-flash": Rep(503), "openai/gpt-oss-120b": Rep(500)}, appels)
    appel = ombre.AppelGroupeGratuit("groupe-a", poster=p)
    with pytest.raises(RuntimeError) as e:
        appel("prompt", 500)
    assert appels == ["gemini-3.7-flash", "openai/gpt-oss-120b"] and "groupe-a" in str(e.value) and appel.erreurs
    monkeypatch.delenv("GEMINI_API_KEY")
    monkeypatch.delenv("GROQ_API_KEY")
    with pytest.raises(RuntimeError, match="aucune clé"):
        ombre.AppelGroupeGratuit("groupe-a", poster=p)("prompt", 500)


def test_composition_du_vote_utilise_l_appelable_du_groupe(monkeypatch):
    vus = []

    def faux_composer(pool, profils, appel=None, **kw):
        vus.append(appel)
        appel("p", 100)
        return None
    monkeypatch.setattr(ombre.st, "composer_coupons", faux_composer)
    monkeypatch.setattr(ombre.AppelGroupeGratuit, "_appeler", lambda self, prompt, max_tokens: setattr(self, "modele_utilise", "Gemini/gemini-3.7-flash") or "{}")
    res = ombre.composer_ombre({}, [], {}, "", modeles=["groupe-a"], duree_max_s=30)
    assert isinstance(vus[0], ombre.AppelGroupeGratuit) and res[0]["modele"] == "groupe-a (Gemini/gemini-3.7-flash)" and res[0]["cout_usd"] == 0.0


def test_une_abstention_du_modele_n_annule_pas_ses_autres_coupons(monkeypatch):
    """14/12/2026 (run 381, GPT au vote) : un profil en abstention (sans « selections ») faisait planter la lecture et perdait TOUS les coupons du modèle."""
    sel = [{"match": "A vs B", "pick": {"cote": 1.5}}, {"match": "C vs D", "pick": {"cote": 1.6}}]
    resultat = {"coupons": {"coupon1": {"selections": sel, "strategie": "s"}, "coupon2": {"abstention": "rien de défendable", "strategie": "s"}}}
    monkeypatch.setattr(ombre.st, "composer_coupons", lambda *a, **k: resultat)
    profils = [{"cle": "coupon1", "cote_totale_min": 1.0, "cote_totale_max": 10.0}, {"cle": "coupon2"}]
    res = ombre.composer_ombre({}, profils, {}, "", modeles=["groupe-b"], duree_max_s=30)
    assert res[0]["erreur"] is None and [c["profil"] for c in res[0]["coupons"]] == ["coupon1"] and res[0]["coupons"][0]["cote_totale"] == 2.4


def test_abstention_sur_tous_les_profils_est_expliquee(monkeypatch):
    resultat = {"coupons": {"coupon1": {"abstention": "pas assez de matchs pour 6 jambes", "strategie": "s"}, "coupon2": {"abstention": "idem", "strategie": "s"}}}
    monkeypatch.setattr(ombre.st, "composer_coupons", lambda *a, **k: resultat)
    res = ombre.composer_ombre({}, [{"cle": "coupon1"}, {"cle": "coupon2"}], {}, "", modeles=["groupe-b"], duree_max_s=30)
    assert res[0]["coupons"] == [] and "abstention du modèle pour tous les profils" in res[0]["erreur"] and "pas assez de matchs pour 6 jambes" in res[0]["erreur"]
