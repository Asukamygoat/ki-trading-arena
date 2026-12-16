"""Ein Durchgang: Daten holen, alle Teilnehmer entscheiden lassen, handeln, speichern.

    python -m arena.lauf            normaler Lauf (handelt nur bei offener US-Boerse)
    python -m arena.lauf --pruefen  testet Quellen und alle KIs mit je einer kleinen Anfrage (kostet wenige Cent)
"""
import datetime as dt
import json
import os
import random
import sys
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from zoneinfo import ZoneInfo

from . import broker, trader
from .quellen import Live

WURZEL = Path(__file__).resolve().parent.parent
STAND = WURZEL / "docs" / "data.json"
ZUFALL = WURZEL / "daten" / "zufall.json"
QUARTAL = WURZEL / "daten" / "quartal.json"
UTC, NY = dt.timezone.utc, ZoneInfo("America/New_York")
KONTROLLEN = {"regel": "Regelbot", "sp500": "S&P 500"}


def laden(pfad, sonst=None):
    return json.loads(pfad.read_text("utf-8")) if pfad.exists() else sonst


def speichern(pfad, inhalt):
    pfad.parent.mkdir(parents=True, exist_ok=True)
    tmp = pfad.with_suffix(".tmp")
    tmp.write_text(json.dumps(inhalt, ensure_ascii=False, separators=(",", ":")), "utf-8")
    tmp.replace(pfad)


def namen(cfg):
    return {**{k: ki["name"] for k, ki in cfg["kis"].items()}, **KONTROLLEN}


def boerse_offen(jetzt, stunden, benchmark):
    """Uhrzeit in New York plus Gegenprobe: Gibt es heute schon Kurse? Das erkennt auch Feiertage."""
    ny = jetzt.astimezone(NY)
    if ny.weekday() > 4 or not dt.time(9, 35) <= ny.time() < dt.time(16, 0):
        return False
    letzte = stunden[benchmark].dropna().index[-1]
    return letzte.tz_convert(NY).date() == ny.date()


def neuer_stand(cfg, jetzt):
    return {"version": 2, "demo": False, "start": jetzt.isoformat(),
            "ende": (jetzt + dt.timedelta(days=cfg["dauer_tage"])).isoformat(),
            "beendet": False, "config": cfg, "namen": namen(cfg), "ki_keys": list(cfg["kis"]),
            "depots": {k: broker.neues_depot(cfg["startkapital"]) for k in namen(cfg)},
            "verlauf": [], "trades": [], "entscheidungen": [], "splits": [],
            "ki": {k: {"kosten_usd": 0.0, "zuletzt": None} for k in cfg["kis"]}, "quellen": {}}


def quelle_holen(stand, name, funktion, sonst):
    try:
        wert = funktion()
        stand["quellen"][name] = {"status": "aus" if wert is None else "ok",
                                  "anzahl": len(wert) if wert is not None else 0}
        return sonst if wert is None else wert
    except Exception as e:
        # Nur der Fehlertyp wird veroeffentlicht, nie der Text (koennte Zugangsdaten enthalten)
        stand["quellen"][name] = {"status": "fehler", "anzahl": 0, "fehler": trader.fehlername(e)}
        return sonst


def marktdaten(cfg, kurse, stunden, tage):
    markt = {}
    for s in cfg["symbole"] + [cfg["benchmark"]]:
        t, h = tage[s].dropna(), stunden[s].dropna()
        if len(t) < 21 or len(h) < 8:
            continue
        p = kurse[s]
        markt[s] = {"kurs": round(p, 2),
                    "seit_vortag_%": round((p / t.iloc[-2] - 1) * 100, 2),
                    "5_tage_%": round((p / t.iloc[-6] - 1) * 100, 2),
                    "20_tage_%": round((p / t.iloc[-21] - 1) * 100, 2),
                    "schwankung_pro_tag_%": round(t.pct_change().tail(20).std() * 100, 2)}
    return markt


def ki_daten(stand, cfg, k, markt, kurse, news, zahlen, posts, auftrag, jetzt):
    """Der Text, den eine KI liest. Alle bekommen denselben Aufbau, nur Depot und eigene Vorentscheidungen unterscheiden sich."""
    d = stand["depots"][k]
    gesamt = broker.wert(d, kurse)
    eigene = [e for e in stand["entscheidungen"] if e["ki"] == k and "fehler" not in e][-3:]
    return {"zeit": jetzt.isoformat(), "experiment_ende": stand["ende"],
            "depot": {"wert": round(gesamt, 2), "cash_anteil": round(d["cash"] / gesamt, 3),
                      "positionen": {s: {"gewicht": round(p["stueck"] * kurse[s] / gesamt, 3),
                                         "gewinn_%": round((kurse[s] / p["einstand"] - 1) * 100, 2)}
                                     for s, p in d["positionen"].items()}},
            "sp500_depot_wert": round(broker.wert(stand["depots"]["sp500"], kurse), 2),
            "deine_letzten_entscheidungen": [{"zeit": e["zeit"], "marktblick": e.get("marktblick", "")} for e in eigene],
            "markt": markt, "quartalszahlen": zahlen, "news": news, "x_posts": posts,
            "hinweise_des_betreibers": auftrag}


def prozentil(werte, q):
    w = sorted(werte)
    i = (len(w) - 1) * q
    u = int(i)
    return w[u] + (w[min(u + 1, len(w) - 1)] - w[u]) * (i - u)


def schritt(cfg, stand, zufall, quellen, jetzt, zahlen_cache, auftrag="", fragen=None, bereit=None):
    """Ein Lauf ohne Dateizugriff, damit er testbar ist. Gibt (stand, zufall, cache, meldung) zurueck."""
    fragen = fragen or trader.frage
    if stand and stand["beendet"]:
        return stand, zufall, zahlen_cache, "Experiment ist beendet"
    stunden, tage, splits = quellen.kurse()
    if not boerse_offen(jetzt, stunden, cfg["benchmark"]):
        return stand, zufall, zahlen_cache, "Boerse geschlossen, nichts zu tun"
    alle = cfg["symbole"] + [cfg["benchmark"]]
    fehlend = [s for s in alle if stunden[s].dropna().empty]
    if fehlend:
        return stand, zufall, zahlen_cache, f"Kurse fehlen fuer {fehlend}, Lauf uebersprungen"
    if stand is None:
        stand = neuer_stand(cfg, jetzt)
        stand["splits"] = [f"{s}:{t}" for s, t, _ in splits]  # alte Splits sind schon im Kurs
        zufall = [broker.neues_depot(cfg["startkapital"]) for _ in range(cfg["zufallsbots"])]
    cfg = stand["config"]  # Regeln gelten ab Start fest, spaetere Aenderungen wirken nicht
    bereit = set(cfg["kis"]) if bereit is None else bereit

    for s, tag, faktor in splits:
        if f"{s}:{tag}" not in stand["splits"]:
            for d in list(stand["depots"].values()) + zufall:
                broker.split_anwenden(d, s, faktor)
            stand["splits"].append(f"{s}:{tag}")

    stand["quellen"]["Kurse"] = {"status": "ok", "anzahl": len(alle)}
    kurse = {s: float(stunden[s].dropna().iloc[-1]) for s in alle}
    fertig = jetzt >= dt.datetime.fromisoformat(stand["ende"])
    plaene = {}

    if not fertig:
        plaene["regel"] = trader.regelbot(stand["depots"]["regel"], stunden, tage, cfg["symbole"])
        if not stand["depots"]["sp500"]["positionen"]:
            plaene["sp500"] = {cfg["benchmark"]: 1.0}

        faellig = []
        for k, ki in cfg["kis"].items():
            s, kurz = stand["ki"][k], ki["kurz"]
            if k not in bereit:
                stand["quellen"][kurz] = {"status": "Schluessel fehlt", "anzahl": 0}
            elif s["kosten_usd"] + 0.2 > ki["budget_usd"]:
                stand["quellen"][kurz] = {"status": "Budget erreicht", "anzahl": 0}
            # 10 Minuten Toleranz, weil GitHub nicht sekundengenau startet
            elif not s["zuletzt"] or jetzt - dt.datetime.fromisoformat(s["zuletzt"]) >= dt.timedelta(
                    hours=cfg["ki_abstand_stunden"], minutes=-10):
                faellig.append(k)

        if faellig:
            heute = str(jetzt.date())
            if not zahlen_cache or zahlen_cache["tag"] != heute:
                frisch = quelle_holen(stand, "Quartalszahlen", quellen.quartalszahlen, None)
                if frisch:
                    zahlen_cache = {"tag": heute, "zahlen": frisch}
            news = quelle_holen(stand, "News", lambda: quellen.news(jetzt), [])
            posts = quelle_holen(stand, "X-Posts", lambda: quellen.x_posts(jetzt), [])
            markt = marktdaten(cfg, kurse, stunden, tage)
            zahlen = zahlen_cache["zahlen"] if zahlen_cache else {}
            auftraege = {k: ki_daten(stand, cfg, k, markt, kurse, news, zahlen, posts, auftrag, jetzt)
                         for k in faellig}

            def ruf(k):
                try:
                    return k, *fragen(cfg["kis"][k], auftraege[k], cfg)
                except Exception as e:
                    return k, {"fehler": trader.fehlername(e)}, 0.0

            # Alle gleichzeitig fragen, damit keine KI mit aelteren Kursen entscheidet als die andere
            with ThreadPoolExecutor(max_workers=len(faellig)) as pool:
                ergebnisse = list(pool.map(ruf, faellig))

            for k, antwort, kosten in ergebnisse:
                s, kurz = stand["ki"][k], cfg["kis"][k]["kurz"]
                s["kosten_usd"] = round(s["kosten_usd"] + kosten, 4)
                stand["entscheidungen"].append({"ki": k, "zeit": jetzt.isoformat(), **antwort})
                if "fehler" in antwort:  # Bestand halten, im naechsten Lauf neu versuchen
                    stand["quellen"][kurz] = {"status": "fehler", "anzahl": 0, "fehler": antwort["fehler"]}
                else:
                    s["zuletzt"] = jetzt.isoformat()
                    stand["quellen"][kurz] = {"status": "ok", "anzahl": sum(
                        1 for e in stand["entscheidungen"] if e["ki"] == k)}
                    plaene[k] = broker.begrenze({z["symbol"]: z["gewicht"] for z in antwort["ziele"]},
                                                cfg["symbole"], cfg["max_gewicht"])
            # Die KIs haben nachgedacht, inzwischen hat sich der Markt bewegt: alle handeln zum neuen Kurs
            try:
                stunden = quellen.kurse()[0]
                kurse.update({s: float(stunden[s].dropna().iloc[-1]) for s in alle
                              if not stunden[s].dropna().empty})
            except Exception:
                stand["quellen"]["Kurse"] = {"status": "ok (nicht aufgefrischt)", "anzahl": len(alle)}

    # Nur Aktien handeln, fuer die es heute schon Kurse gibt
    ny_heute = jetzt.astimezone(NY).date()
    handelbar = {s for s in alle if stunden[s].dropna().index[-1].tz_convert(NY).date() == ny_heute}
    for wer, ziele in plaene.items():
        for t in broker.umschichten(stand["depots"][wer], ziele, kurse, handelbar,
                                    cfg["kosten_pro_trade"], cfg["min_trade_anteil"]):
            stand["trades"].append({"zeit": jetzt.isoformat(), "wer": wer, **t})

    if not fertig:
        for i, d in enumerate(zufall):
            rng = random.Random(f"{i}-{jetzt.isoformat()}")
            ziele = trader.zufallsbot(d, cfg["symbole"], rng)
            if ziele:
                broker.umschichten(d, ziele, kurse, handelbar, cfg["kosten_pro_trade"], cfg["min_trade_anteil"])

    werte = {k: round(broker.wert(d, kurse), 2) for k, d in stand["depots"].items()}
    z = [broker.wert(d, kurse) for d in zufall]
    stand["verlauf"].append({"zeit": jetzt.isoformat(), **werte,
                             **{f"z{q}": round(prozentil(z, q / 100), 2) for q in (5, 50, 95)}})
    stand["besser_als_zufall"] = {k: round(100 * sum(w > x for x in z) / len(z)) for k, w in werte.items()}
    stand["kurse"] = {s: round(p, 2) for s, p in kurse.items()}
    stand["aktualisiert"] = jetzt.isoformat()
    stand["beendet"] = fertig
    return stand, zufall, zahlen_cache, "Experiment abgeschlossen" if fertig else f"Lauf ok: {werte}"


def auftrag_lesen():
    datei = WURZEL / "auftrag.md"
    text = datei.read_text("utf-8").split("\n---\n", 1)[-1].strip() if datei.exists() else ""
    return (text + "\n" + os.environ.get("AUFTRAG", "")).strip()[:20000]


def pruefen(cfg, quellen):
    """Probelauf: Quellen abrufen und jede KI einmal mit dem echten Prompt befragen. Es wird nichts gehandelt."""
    jetzt, ok = dt.datetime.now(UTC), True
    for name, f, pflicht in [("Kurse", lambda: quellen.kurse()[0], True), ("News", lambda: quellen.news(jetzt), False),
                             ("Quartalszahlen", quellen.quartalszahlen, False),
                             ("X-Posts", lambda: quellen.x_posts(jetzt), False)]:
        try:
            w = f()
            print(f"{name}: " + ("aus (kein Schluessel hinterlegt)" if w is None else f"ok, {len(w)} Eintraege"))
        except Exception as e:
            ok = ok and not pflicht
            print(f"{name}: FEHLER {trader.fehlername(e)}")
    test = {"hinweis": "Das ist nur ein Verbindungstest. Antworte mit einem kurzen Marktblick und leerer Zielliste."}
    for k, ki in cfg["kis"].items():
        if not os.environ.get(ki["schluessel"]):
            print(f"{ki['kurz']}: FEHLER Secret {ki['schluessel']} fehlt")
            ok = False
            continue
        try:
            antwort, kosten = trader.frage(ki, test, cfg)
        except Exception as e:
            antwort, kosten = {"fehler": trader.fehlername(e)}, 0.0
        if "fehler" in antwort:
            print(f"{ki['kurz']}: FEHLER {antwort['fehler']}")
            ok = False
        else:
            print(f"{ki['kurz']}: ok ({ki['modell']}), Kosten dieser Anfrage ca. {kosten:.3f} $")
    return 0 if ok else 1


def main():
    cfg = laden(WURZEL / "config.json")
    quellen = Live(cfg)
    if "--pruefen" in sys.argv:
        return pruefen(cfg, quellen)
    bereit = {k for k, ki in cfg["kis"].items() if os.environ.get(ki["schluessel"])}
    if not STAND.exists() and len(bereit) < len(cfg["kis"]):
        fehlt = [cfg["kis"][k]["schluessel"] for k in cfg["kis"] if k not in bereit]
        print("Das Experiment startet erst, wenn alle Teilnehmer bereit sind. Es fehlt:", ", ".join(fehlt))
        return 1
    stand, zufall, cache, meldung = schritt(
        cfg, laden(STAND), laden(ZUFALL), quellen, dt.datetime.now(UTC), laden(QUARTAL),
        auftrag_lesen(), bereit=bereit)
    print(meldung)
    if stand:
        speichern(STAND, stand)
        speichern(ZUFALL, zufall)
    if cache:
        speichern(QUARTAL, cache)
    return 0


if __name__ == "__main__":
    sys.exit(main())
