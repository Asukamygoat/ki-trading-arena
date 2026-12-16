import datetime as dt
import json
from types import SimpleNamespace as N

import pytest
import requests

from arena import broker, demo, lauf, quellen, trader

CFG = lauf.laden(lauf.WURZEL / "config.json")
KI = CFG["kis"]
GUELTIG = json.dumps({"marktblick": "ruhig", "ziele": [{"symbol": "AAPL", "gewicht": 0.2, "begruendung": "stabil"}]})


# ---------- Broker ----------

def test_kauf_und_verkauf_rechnen_kosten_richtig():
    d = broker.neues_depot(10000)
    broker.umschichten(d, {"A": 0.2}, {"A": 100.0}, {"A"}, 0.001, 0.02)
    assert d["cash"] == pytest.approx(10000 - 2000 - 2)
    broker.umschichten(d, {}, {"A": 110.0}, {"A"}, 0.001, 0.02)
    assert d["cash"] == pytest.approx(7998 + 2200 - 2.2)
    assert d["positionen"] == {}


def test_kein_geld_aus_dem_nichts():
    d = broker.neues_depot(1000)
    broker.umschichten(d, {"A": 1.0}, {"A": 10.0}, {"A"}, 0.001, 0.02)
    assert d["cash"] >= 0
    assert broker.wert(d, {"A": 10.0}) == pytest.approx(1000 - d["kosten"])


def test_limits():
    z = broker.begrenze({"A": 5, "B": -1, "X": 0.5, "C": float("nan")}, ["A", "B", "C"], 0.25)
    assert z == {"A": 0.25}
    z = broker.begrenze({s: 0.25 for s in "ABCDE"}, list("ABCDE"), 0.25)
    assert sum(z.values()) == pytest.approx(1)


def test_nicht_handelbar_bleibt_liegen():
    d = broker.neues_depot(1000)
    assert broker.umschichten(d, {"A": 0.5}, {"A": 10.0}, set(), 0.001, 0.02) == []


def test_split_aendert_den_wert_nicht():
    d = broker.neues_depot(1000)
    broker.umschichten(d, {"A": 0.5}, {"A": 100.0}, {"A"}, 0, 0.02)
    vorher = broker.wert(d, {"A": 100.0})
    broker.split_anwenden(d, "A", 4)
    assert broker.wert(d, {"A": 25.0}) == pytest.approx(vorher)


# ---------- Quellen ----------

def test_quartal_nimmt_einzelquartal_und_korrektur():
    e = [{"start": "2025-07-01", "end": "2025-09-30", "val": 100, "filed": "2025-11-01"},
         {"start": "2026-07-01", "end": "2026-09-30", "val": 110, "filed": "2026-11-01"},
         {"start": "2026-07-01", "end": "2026-09-30", "val": 120, "filed": "2026-11-20"},
         {"start": "2026-01-01", "end": "2026-09-30", "val": 999, "filed": "2026-11-20"}]
    q = quellen.quartal_aus_xbrl(e)
    assert q["wert"] == 120 and q["ggue_vorjahr_prozent"] == 20.0


def test_boerse_wochenende_feiertag_und_uhrzeit():
    q = demo.DemoQuellen(CFG)
    q.jetzt = demo.START
    stunden = q.kurse()[0]
    assert lauf.boerse_offen(demo.START, stunden, "SPY")
    assert not lauf.boerse_offen(demo.START + dt.timedelta(hours=8), stunden, "SPY")
    assert not lauf.boerse_offen(demo.START + dt.timedelta(days=5), stunden, "SPY")
    assert not lauf.boerse_offen(demo.START + dt.timedelta(days=1), stunden, "SPY")  # keine Kurse = Feiertag


def test_live_abrufe_mit_nachgebauten_antworten(monkeypatch):
    monkeypatch.setenv("SEC_KONTAKT", "test@example.com")
    monkeypatch.setenv("X_BEARER_TOKEN", "t")
    monkeypatch.setattr(quellen.time, "sleep", lambda _: None)

    def get(url, **kw):
        if "company_tickers" in url:
            j = {"0": {"cik_str": 320193, "ticker": "AAPL", "title": "Apple"}}
        elif "api.x.com" in url:
            assert kw["params"]["end_time"].endswith("Z")
            j = {"data": [{"text": "hi", "created_at": "2027-01-04T14:00:00Z"}]}
        else:
            assert "CIK0000320193" in url and "test@example.com" in kw["headers"]["User-Agent"]
            einheit = "USD/shares" if "EarningsPerShare" in url else "USD"
            j = {"units": {einheit: [{"start": "2026-07-01", "end": "2026-09-30", "val": 5, "filed": "2026-11-01"}]}}
        return N(status_code=200, json=lambda: j, raise_for_status=lambda: None)

    monkeypatch.setattr(quellen.requests, "get", get)
    q = quellen.Live(CFG)
    assert q.quartalszahlen()["AAPL"]["gewinn_je_aktie_usd"]["wert"] == 5
    assert q.x_posts(demo.START)[0]["text"] == "hi"


# ---------- Anbieter-Anbindungen (mit nachgebauten Antworten) ----------

def antwort(j, status=200):
    def raise_for_status():
        if status >= 400:
            raise requests.HTTPError("fehler mit geheimem Text sk-123", response=N(status_code=status))
    return N(status_code=status, json=lambda: j, raise_for_status=raise_for_status)


def test_chatgpt_anfrage_und_antwort(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "geheim")
    gesehen = {}

    def post(url, **kw):
        gesehen.update(url=url, **kw)
        return antwort({"status": "completed", "usage": {"input_tokens": 10000, "output_tokens": 2000},
                        "output": [{"type": "reasoning"},
                                   {"type": "message", "content": [{"type": "output_text", "text": GUELTIG}]}]})

    a, kosten = trader.frage(KI["chatgpt"], {"x": 1}, CFG, post=post)
    assert a["ziele"][0]["symbol"] == "AAPL"
    assert kosten == pytest.approx((10000 * 2 + 2000 * 10) / 1e6)
    b = gesehen["json"]
    assert gesehen["url"].endswith("/v1/responses") and gesehen["headers"]["Authorization"] == "Bearer geheim"
    assert b["model"] == "gpt-6.2-sol" and b["reasoning"] == {"effort": "medium"}
    assert b["text"]["format"]["strict"] is True and b["max_output_tokens"] == CFG["max_antwort_token"]
    assert "temperature" not in b


def test_gemini_anfrage_und_antwort(monkeypatch):
    monkeypatch.setenv("GEMINI_API_KEY", "geheim")
    gesehen = {}

    def post(url, **kw):
        gesehen.update(url=url, **kw)
        return antwort({"candidates": [{"finishReason": "STOP", "content": {"parts": [
            {"text": "ueberlegt", "thought": True}, {"text": GUELTIG}]}}],
            "usageMetadata": {"promptTokenCount": 10000, "candidatesTokenCount": 500, "thoughtsTokenCount": 1500}})

    a, kosten = trader.frage(KI["gemini"], {"x": 1}, CFG, post=post)
    assert a["ziele"][0]["symbol"] == "AAPL"  # Gedankenteil wird ignoriert
    assert kosten == pytest.approx((10000 * 3 + 2000 * 15) / 1e6)  # Denk-Token zaehlen als Ausgabe
    g = gesehen["json"]["generationConfig"]
    assert "gemini-4-neon:generateContent" in gesehen["url"] and gesehen["headers"]["x-goog-api-key"] == "geheim"
    assert g["thinkingConfig"] == {"thinkingLevel": "MEDIUM"} and g["maxOutputTokens"] == CFG["max_antwort_token"]
    assert g["responseMimeType"] == "application/json"


def test_claude_anfrage_und_antwort():
    gesehen = {}

    def create(**kw):
        gesehen.update(kw)
        return N(stop_reason="end_turn", content=[N(type="thinking"), N(type="text", text=GUELTIG)],
                 usage=N(input_tokens=10000, output_tokens=2000))

    client = N(messages=N(create=create))
    a, kosten = trader.frage(KI["claude"], {"x": 1}, CFG, client=client)
    assert a["ziele"][0]["symbol"] == "AAPL" and kosten == pytest.approx(0.04)
    assert gesehen["model"] == "claude-sonnet-5-5" and gesehen["output_config"]["effort"] == "medium"
    assert gesehen["max_tokens"] == CFG["max_antwort_token"]


def test_alle_drei_bekommen_denselben_prompt(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "a")
    monkeypatch.setenv("GEMINI_API_KEY", "a")
    texte = {}
    trader.frage(KI["claude"], {"x": 1}, CFG, client=N(messages=N(create=lambda **kw: texte.update(
        claude=(kw["system"], kw["messages"][0]["content"])) or N(
        stop_reason="end_turn", content=[N(type="text", text=GUELTIG)], usage=N(input_tokens=1, output_tokens=1)))))
    trader.frage(KI["chatgpt"], {"x": 1}, CFG, post=lambda u, **kw: texte.update(
        chatgpt=(kw["json"]["instructions"], kw["json"]["input"])) or antwort(
        {"status": "completed", "output": [{"type": "message", "content": [{"type": "output_text", "text": GUELTIG}]}]}))
    trader.frage(KI["gemini"], {"x": 1}, CFG, post=lambda u, **kw: texte.update(
        gemini=(kw["json"]["systemInstruction"]["parts"][0]["text"],
                kw["json"]["contents"][0]["parts"][0]["text"])) or antwort(
        {"candidates": [{"finishReason": "STOP", "content": {"parts": [{"text": GUELTIG}]}}]}))
    assert texte["claude"] == texte["chatgpt"] == texte["gemini"]


def test_abgeschnittene_antworten_werden_nicht_gehandelt(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "a")
    monkeypatch.setenv("GEMINI_API_KEY", "a")
    a, kosten = trader.frage(KI["claude"], {}, CFG, client=N(messages=N(create=lambda **kw: N(
        stop_reason="max_tokens", content=[], usage=N(input_tokens=1000, output_tokens=16000)))))
    assert "fehler" in a and kosten == pytest.approx(0.162)
    a, _ = trader.frage(KI["chatgpt"], {}, CFG, post=lambda u, **kw: antwort(
        {"status": "incomplete", "incomplete_details": {"reason": "max_output_tokens"}, "output": []}))
    assert "max_output_tokens" in a["fehler"]
    a, _ = trader.frage(KI["gemini"], {}, CFG, post=lambda u, **kw: antwort(
        {"candidates": [{"finishReason": "MAX_TOKENS", "content": {"parts": [{"text": "{"}]}}]}))
    assert "MAX_TOKENS" in a["fehler"]
    a, _ = trader.frage(KI["gemini"], {}, CFG, post=lambda u, **kw: antwort({"candidates": []}))
    assert "fehler" in a
    a, _ = trader.frage(KI["chatgpt"], {}, CFG, post=lambda u, **kw: antwort(
        {"status": "completed", "output": [{"type": "message", "content": [{"type": "refusal", "refusal": "nein"}]}]}))
    assert "fehler" in a


def test_http_fehler_zeigen_nur_den_statuscode(monkeypatch):
    monkeypatch.setenv("OPENAI_API_KEY", "a")
    with pytest.raises(requests.HTTPError) as e:
        trader.frage(KI["chatgpt"], {}, CFG, post=lambda u, **kw: antwort({}, status=402))
    assert trader.fehlername(e.value) == "HTTP 402"
    assert trader.fehlername(RuntimeError("sk-123")) == "RuntimeError"


def test_antworten_werden_geprueft():
    s = CFG["symbole"]
    a = trader.pruefe_antwort(json.dumps({"marktblick": "x", "ziele": [
        {"symbol": "AAPL", "gewicht": 20, "begruendung": "b"}, {"symbol": "MSFT", "gewicht": 15, "begruendung": "b"}]}), s)
    assert [z["gewicht"] for z in a["ziele"]] == [0.2, 0.15]  # Prozent werden zu Anteilen
    for kaputt in ["kein json", None, '{"marktblick":"x"}',
                   json.dumps({"marktblick": "x", "ziele": [{"symbol": "XYZ", "gewicht": 0.1, "begruendung": "b"}]})]:
        assert "fehler" in trader.pruefe_antwort(kaputt, s)


# ---------- Ablauf ----------

def test_ausfall_einer_ki_betrifft_nur_diese_ki():
    ok = demo.DemoKI()

    def fragen(ki, daten, cfg):
        if ki["modell"] == "gpt-6.2-sol":
            raise RuntimeError("geheimer Schluessel sk-123")
        return ok(ki, daten, cfg)

    q = demo.DemoQuellen(CFG)
    s, z, c, _ = lauf.schritt(CFG, None, None, q, demo.START, None, fragen=fragen)
    assert s["depots"]["chatgpt"]["cash"] == 10000 and s["ki"]["chatgpt"]["zuletzt"] is None
    assert s["quellen"]["ChatGPT"]["status"] == "fehler"
    assert s["depots"]["claude"]["positionen"] and s["depots"]["gemini"]["positionen"]
    assert "sk-123" not in json.dumps(s)
    # beim naechsten Lauf wird nur ChatGPT erneut gefragt
    aufrufe = []
    q.jetzt = demo.START + dt.timedelta(hours=1)
    lauf.schritt(CFG, s, z, q, q.jetzt, c, fragen=lambda ki, d, cfg: aufrufe.append(ki["modell"]) or ok(ki, d, cfg))
    assert aufrufe == ["gpt-6.2-sol"]


def test_fehlender_schluessel_und_budget():
    cfg = json.loads(json.dumps(CFG))
    cfg["kis"]["gemini"]["budget_usd"] = 0.1
    q = demo.DemoQuellen(cfg)
    s, *_ = lauf.schritt(cfg, None, None, q, demo.START, None, fragen=demo.DemoKI(), bereit={"claude", "gemini"})
    assert s["quellen"]["ChatGPT"]["status"] == "Schluessel fehlt" and s["depots"]["chatgpt"]["trades"] == 0
    assert s["quellen"]["Gemini"]["status"] == "Budget erreicht" and s["depots"]["gemini"]["trades"] == 0
    assert s["depots"]["claude"]["trades"] > 0


def test_split_im_lauf_nur_einmal():
    q = demo.DemoQuellen(CFG)
    ki = demo.DemoKI()
    s, z, c, _ = lauf.schritt(CFG, None, None, q, demo.START, None, fragen=ki)
    vorher = s["depots"]["sp500"]["positionen"]["SPY"]["stueck"]
    original = q.kurse
    q.kurse = lambda: (*original()[:2], [("SPY", "2027-01-04", 2.0)])
    for h in (1, 2):
        q.jetzt = demo.START + dt.timedelta(hours=h)
        s, z, c, _ = lauf.schritt(CFG, s, z, q, q.jetzt, c, fragen=ki)
    assert s["depots"]["sp500"]["positionen"]["SPY"]["stueck"] == pytest.approx(2 * vorher)


def test_ganzer_monat():
    s = demo.simuliere(CFG)
    assert s["beendet"] and len(s["verlauf"]) > 140
    assert s["depots"]["sp500"]["trades"] == 1
    for k, d in s["depots"].items():
        assert d["cash"] >= 0
        assert broker.wert(d, s["kurse"]) == pytest.approx(s["verlauf"][-1][k], rel=1e-3)
    for k, ki in CFG["kis"].items():
        assert s["ki"][k]["kosten_usd"] < ki["budget_usd"]
        zeiten = [dt.datetime.fromisoformat(e["zeit"]) for e in s["entscheidungen"] if e["ki"] == k]
        assert len(zeiten) > 50
        assert min(b - a for a, b in zip(zeiten, zeiten[1:])) >= dt.timedelta(hours=2, minutes=50)
    assert {e["zeit"] for e in s["entscheidungen"] if e["ki"] == "claude"} == \
           {e["zeit"] for e in s["entscheidungen"] if e["ki"] == "gemini"}  # alle zur selben Zeit gefragt


def test_probelauf_meldet_fehler(monkeypatch, capsys):
    for ki in KI.values():
        monkeypatch.setenv(ki["schluessel"], "a")
    monkeypatch.setenv("GEMINI_API_KEY", "")
    monkeypatch.setattr(trader, "frage", lambda ki, d, cfg: (
        ({"fehler": "HTTP 401"}, 0.0) if ki["modell"] == "gpt-6.2-sol" else ({"marktblick": "x", "ziele": []}, 0.01)))
    assert lauf.pruefen(CFG, demo.DemoQuellen(CFG)) == 1
    aus = capsys.readouterr().out
    assert "ChatGPT: FEHLER HTTP 401" in aus and "Gemini: FEHLER Secret GEMINI_API_KEY fehlt" in aus
    assert "Claude: ok" in aus
