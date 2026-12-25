"""25/12/2026 : prix juste Pinnacle comparé aux cotes 1xBet (mode observation). Tests locaux, aucun réseau."""
import adaptateur_api_football as adf
import reference_pinnacle as rp


def _m(nom, ligne, **cotes):
    return {"marche": nom, "handicap": ligne, "selections": [{"selection": s.lstrip("_"), "cote": c} for s, c in cotes.items()]}


PIN = [_m("Over Under Full Time", 2.5, Over=1.95, Under=1.95), _m("Full Time Result", None, _1=2.0, X=3.6, _2=4.0),
       _m("Double Chance Full Time", None, _1X=1.3, _12=1.3, _2X=1.9), _m("Asian Handicap", -1.5, _1=2.5), _m("Both Teams To Score", None, Yes=3.0, No=3.0)]


def test_probabilites_sans_marge():
    p = rp.probas_justes(PIN)
    assert abs(p[("Over Under Full Time", 2.5, "Over")] - 0.5) < 1e-9
    assert not any(k[0] == "Asian Handicap" for k in p)            # une seule issue : ignoré
    assert not any(k[0] == "Both Teams To Score" for k in p)       # somme des probabilités < 1 : incohérent, ignoré
    # double chance déduite du 1X2 : les trois couvertures totalisent 2
    assert abs(sum(p[("Double Chance Full Time", None, s)] for s in ("1X", "12", "2X")) - 2) < 1e-9


def test_annotation_meme_ligne_seulement():
    c = [{"marche_brut": "Over Under Full Time", "handicap": 2.5, "selection": "Over", "cote": 2.10},
         {"marche_brut": "Over Under Full Time", "handicap": 3.5, "selection": "Over", "cote": 3.0},
         {"marche_brut": "Double Chance Full Time", "handicap": None, "selection": "1X", "cote": 1.25}]
    assert rp.annoter_candidats(c, PIN) == 2
    assert c[0]["proba_pinnacle_pct"] == 50.0 and c[0]["ev_pinnacle_pct"] == 5.0
    assert "ev_pinnacle_pct" not in c[1]                           # ligne non cotée par Pinnacle : rien d'inventé
    assert "2/3" in rp.resume(c)
    assert rp.annoter_candidats(c, None) == 0


def test_un_seul_appel_donne_1xbet_et_pinnacle(monkeypatch):
    appels = []
    def bm(i, over, under):
        return {"id": i, "name": str(i), "bets": [{"id": 5, "name": "Goals Over/Under", "values": [{"value": "Over 2.5", "odd": over}, {"value": "Under 2.5", "odd": under}]}]}

    class R:
        status_code = 200
        @staticmethod
        def json():
            return {"errors": [], "response": [{"fixture": {"id": 1}, "update": adf.maintenant_utc().isoformat(), "bookmakers": [bm(11, "2.10", "1.80"), bm(4, "1.95", "1.95")]}]}

    import requests
    monkeypatch.setattr(requests, "get", lambda url, **k: appels.append(k["params"]) or R())
    r = adf.capturer_api_football_adapte(1, ttl_secondes=600)
    assert appels == [{"fixture": 1}]
    assert {s["selection"]: s["cote"] for s in r.marches[0]["selections"]} == {"Over": 2.10, "Under": 1.80}          # jamais les cotes de Pinnacle
    assert {s["selection"]: s["cote"] for s in r.marches_pinnacle[0]["selections"]} == {"Over": 1.95, "Under": 1.95}
