"""Holt Kurse und News (Yahoo), Quartalszahlen (US-Boersenaufsicht SEC) und optional Posts von X.

Jede Quelle darf ausfallen. Der Status landet im Dashboard, damit nichts still fehlt.
"""
import datetime as dt
import os
import time

import pandas as pd
import requests

UTC = dt.timezone.utc
UMSATZ = ["RevenueFromContractWithCustomerExcludingAssessedTax", "Revenues"]


def _zeit(text):
    return dt.datetime.fromisoformat(text.replace("Z", "+00:00"))


def quartal_aus_xbrl(eintraege):
    """Neuestes Einzelquartal (80 bis 100 Tage) und Veraenderung zum Vorjahresquartal."""
    je_ende = {}
    for e in eintraege:
        if "start" not in e:
            continue
        ende = dt.date.fromisoformat(e["end"])
        if 80 <= (ende - dt.date.fromisoformat(e["start"])).days <= 100:
            if ende not in je_ende or e["filed"] >= je_ende[ende]["filed"]:
                je_ende[ende] = e
    if not je_ende:
        return None
    ende = max(je_ende)
    aktuell = je_ende[ende]
    vorjahr = next((e["val"] for d, e in je_ende.items() if 350 <= (ende - d).days <= 380), None)
    plus = round((aktuell["val"] / vorjahr - 1) * 100, 1) if vorjahr and vorjahr > 0 else None
    return {"wert": aktuell["val"], "quartalsende": str(ende),
            "gemeldet": aktuell["filed"], "ggue_vorjahr_prozent": plus}


class Live:
    def __init__(self, cfg):
        self.cfg = cfg
        self.alle = cfg["symbole"] + [cfg["benchmark"]]

    def kurse(self):
        """Stundenkurse und Tageskurse. Liefert (stunden, tage, splits)."""
        import yfinance as yf
        # threads=False: parallele Abrufe sperren sich gegenseitig den Yahoo-Zwischenspeicher
        # ("database is locked"). Fehlende Symbole werden bis zu dreimal nachgeladen.
        def laden(**kw):
            erg = None
            for _ in range(3):
                erg = yf.download(self.alle, auto_adjust=False, progress=False, threads=False, **kw)
                fehlt = [c for c, v in erg["Close"].items() if v.dropna().empty]
                if not fehlt:
                    break
                time.sleep(2)
            return erg
        stunden = laden(period="1mo", interval="1h")["Close"]
        roh = laden(period="6mo", interval="1d", actions=True)
        stunden.index = pd.to_datetime(stunden.index, utc=True)
        splits = []
        if "Stock Splits" in roh.columns.get_level_values(0):
            for s, spalte in roh["Stock Splits"].items():
                splits += [(s, str(t.date()), float(f)) for t, f in spalte.items() if f and f == f]
        if stunden.dropna(how="all").empty:
            raise RuntimeError("Yahoo lieferte keine Kurse")
        return stunden, roh["Close"], splits

    def news(self, jetzt):
        import yfinance as yf
        # Yahoo-Kurse koennen verzoegert sein. Ganz frische News wuerden sonst einen unfairen Vorsprung geben.
        bis = jetzt - dt.timedelta(minutes=self.cfg["news_mindestalter_minuten"])
        ab = jetzt - dt.timedelta(hours=72)
        aus, fehler = [], 0
        for s in self.cfg["symbole"]:
            try:
                n = 0
                for roh in yf.Ticker(s).get_news(count=10):
                    c = roh.get("content") or {}
                    if not c.get("title") or not c.get("pubDate"):
                        continue
                    t = _zeit(c["pubDate"])
                    if ab <= t <= bis and n < self.cfg["news_pro_symbol"]:
                        n += 1
                        aus.append({"symbol": s, "zeit": t.isoformat(), "titel": c["title"][:200],
                                    "text": (c.get("summary") or "")[:300],
                                    "quelle": (c.get("provider") or {}).get("displayName", "")})
            except Exception:
                fehler += 1
        if fehler == len(self.cfg["symbole"]):
            raise RuntimeError("Alle News-Abrufe fehlgeschlagen")
        return aus

    def quartalszahlen(self):
        # Unsichtbare Zeichen (Zeilenumbruch beim Einfuegen) machen den HTTP-Header ungueltig
        kontakt = "".join(c for c in os.environ.get("SEC_KONTAKT", "") if 32 < ord(c) < 127)
        if not kontakt:
            return None
        kopf = {"User-Agent": f"ki-trading-arena {kontakt}"}

        def hole(url):
            time.sleep(0.15)  # SEC erlaubt hoechstens 10 Anfragen pro Sekunde
            r = requests.get(url, headers=kopf, timeout=20)
            if r.status_code == 404:
                return None
            r.raise_for_status()
            return r.json()

        ciks = {z["ticker"]: z["cik_str"]
                for z in hole("https://www.sec.gov/files/company_tickers.json").values()}

        def kennzahl(cik, begriffe, einheit):
            kandidaten = []
            for b in begriffe:
                j = hole(f"https://data.sec.gov/api/xbrl/companyconcept/CIK{cik:010d}/us-gaap/{b}.json")
                q = quartal_aus_xbrl(j["units"].get(einheit, [])) if j else None
                if q:
                    kandidaten.append(q)
            return max(kandidaten, key=lambda q: q["quartalsende"], default=None)

        return {s: {"umsatz_usd": kennzahl(ciks[s], UMSATZ, "USD"),
                    "nettogewinn_usd": kennzahl(ciks[s], ["NetIncomeLoss"], "USD"),
                    "gewinn_je_aktie_usd": kennzahl(ciks[s], ["EarningsPerShareDiluted"], "USD/shares")}
                for s in self.cfg["symbole"] if s in ciks}

    def x_posts(self, jetzt):
        """Kostenpflichtig, laeuft nur mit X_BEARER_TOKEN."""
        token = os.environ.get("X_BEARER_TOKEN")
        if not token:
            return None
        bis = jetzt - dt.timedelta(minutes=self.cfg["news_mindestalter_minuten"])
        suche = "(" + " OR ".join("$" + s for s in self.cfg["symbole"]) + ") lang:en -is:retweet"
        r = requests.get("https://api.x.com/2/tweets/search/recent", timeout=20,
                         headers={"Authorization": f"Bearer {token}"},
                         params={"query": suche, "sort_order": "relevancy",
                                 "max_results": min(100, max(10, self.cfg["x_posts_pro_abruf"])),
                                 "end_time": bis.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ"),
                                 "tweet.fields": "created_at,public_metrics"})
        r.raise_for_status()
        return [{"zeit": p.get("created_at"), "text": p["text"][:280],
                 "likes": p.get("public_metrics", {}).get("like_count")} for p in r.json().get("data", [])]
