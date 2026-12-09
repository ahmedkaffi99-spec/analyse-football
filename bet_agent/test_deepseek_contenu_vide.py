"""14/12/2026 : DeepSeek officiel renvoyait parfois HTTP 200 sans texte (réflexion = tous les jetons de sortie) ; un seul vide le désactivait pour le reste du run et le texte passait à
Groq/Gemini. Reprises sur la plateforme DeepSeek avant tout repli. Tests locaux, sans réseau."""
import pytest

import analyser_et_envoyer as ae


@pytest.fixture(autouse=True)
def _etat(monkeypatch):
    monkeypatch.setattr(ae, "DEEPSEEK_API_KEY", "cle")
    monkeypatch.setattr(ae, "_deepseek_officiel_indisponible", False)
    monkeypatch.setattr(ae, "_deepseek_indisponible", False)
    monkeypatch.setattr(ae, "_fournisseurs_refuses", {})


def _faux(reponses, appels):
    def f(poster, fournisseur, modele, prompt, max_tokens, json_attendu, delai, reflexion=True):
        appels.append((fournisseur, max_tokens, reflexion))
        r = reponses[len(appels) - 1]
        if isinstance(r, Exception):
            raise r
        return r
    return f


def test_contenu_vide_puis_reprise_avec_plus_de_jetons(monkeypatch):
    appels = []
    monkeypatch.setattr(ae, "_requete_ia", _faux([ae.ContenuVide("vide"), "analyse ok"], appels))
    assert ae.appel_ia("p", max_tokens=2000) == "analyse ok"
    assert [a[0] for a in appels] == ["deepseek", "deepseek"] and appels[1][1] > appels[0][1] and all(a[2] for a in appels)
    assert ae._deepseek_officiel_indisponible is False          # DeepSeek n'est pas désactivé pour le reste du run


def test_deux_vides_puis_reponse_directe_sans_reflexion(monkeypatch):
    appels = []
    monkeypatch.setattr(ae, "_requete_ia", _faux([ae.ContenuVide("1"), ae.ContenuVide("2"), "directe"], appels))
    assert ae.appel_ia("p", max_tokens=2000) == "directe"
    assert [a[2] for a in appels] == [True, True, False] and all(a[0] == "deepseek" for a in appels)


def test_une_autre_erreur_n_est_pas_reessayee_et_declenche_le_repli(monkeypatch):
    appels = []
    monkeypatch.setattr(ae, "_requete_ia", _faux([RuntimeError("HTTP 500")], appels))
    monkeypatch.setattr(ae, "candidats_ia", lambda: [])                     # aucun repli disponible : la dernière erreur remonte
    with pytest.raises(Exception):
        ae.appel_ia("p", max_tokens=2000)
    assert len(appels) == 1 and ae._deepseek_officiel_indisponible is True


def test_payload_deepseek_reflexion_desactivable(monkeypatch):
    envois = []

    class R:
        status_code = 200
        def json(self):
            return {"choices": [{"message": {"content": "ok"}}]}

    def poster(url, headers, json, timeout):
        envois.append(json)
        return R()
    ae._requete_ia(poster, "deepseek", "m", "p", 100, False, 5)
    ae._requete_ia(poster, "deepseek", "m", "p", 100, False, 5, reflexion=False)
    assert [e["thinking"]["type"] for e in envois] == ["enabled", "disabled"]
