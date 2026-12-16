"""Erzeugt docs/demo.json: 30 Tage mit ERFUNDENEN Kursen und Platzhaltern statt echter KIs.

    python -m arena.demo
"""
import datetime as dt
import random

import numpy as np
import pandas as pd

from .lauf import NY, UTC, WURZEL, laden, schritt, speichern

START = dt.datetime(2027, 1, 4, 9, 40, tzinfo=NY)


class DemoQuellen:
    def __init__(self, cfg, seed=3):
        rng = np.random.default_rng(seed)
        alle = cfg["symbole"] + [cfg["benchmark"]]
        tage = pd.bdate_range(START.date() - dt.timedelta(days=180), START.date() + dt.timedelta(days=45))
        self.index = pd.DatetimeIndex([pd.Timestamp(t.year, t.month, t.day, h, 30, tz=NY)
                                       for t in tage for h in range(9, 16)]).tz_convert("UTC")
        markt = rng.normal(0.00006, 0.0032, len(self.index))
        self.df = pd.DataFrame({s: 100 * np.exp(np.cumsum(
            markt * (1 if s == "SPY" else rng.uniform(0.7, 1.5))
            + (0 if s == "SPY" else rng.normal(0, 0.005, len(self.index))))) for s in alle}, index=self.index)
        self.jetzt = START

    def kurse(self):
        h = self.df[self.df.index <= pd.Timestamp(self.jetzt)]
        tage = h.groupby(h.index.tz_convert(NY).date).last()
        return h.tail(150), tage, []

    def news(self, jetzt):
        return [{"symbol": "AAPL", "zeit": jetzt.isoformat(), "titel": "Demo-Meldung", "text": "", "quelle": "Demo"}]

    def quartalszahlen(self):
        return {"AAPL": {}}

    def x_posts(self, jetzt):
        return None


class DemoKI:
    """Kein echtes Modell. Jede KI waehlt zufaellig (mit eigenem Startwert) und begruendet mit Platzhaltern."""

    def __init__(self):
        self.rng, self.wahl = {}, {}

    def __call__(self, ki, daten, cfg):
        symbole = cfg["symbole"]
        rng = self.rng.setdefault(ki["modell"], random.Random(ki["modell"]))
        wahl = self.wahl.setdefault(ki["modell"], [])
        if not wahl:
            wahl += rng.sample(symbole, 5)
        elif rng.random() < 0.3:
            wahl[rng.randrange(5)] = rng.choice([s for s in symbole if s not in wahl])
        kosten = (14000 * ki["preis_input_pro_mio"] + 2500 * ki["preis_output_pro_mio"]) / 1e6
        return {"marktblick": "Platzhalter: Hier steht später die Einschätzung des Marktes.",
                "ziele": [{"symbol": s, "gewicht": 0.18, "begruendung": "Platzhalter für die Begründung."}
                          for s in wahl]}, kosten


def simuliere(cfg, bis_tag=30):
    quellen, fragen = DemoQuellen(cfg), DemoKI()
    stand = zufall = cache = None
    for tag in range(bis_tag + 3):
        for stunde in range(7):
            quellen.jetzt = START + dt.timedelta(days=tag, hours=stunde)
            stand, zufall, cache, _ = schritt(cfg, stand, zufall, quellen, quellen.jetzt.astimezone(UTC), cache,
                                              fragen=fragen)
    return stand


if __name__ == "__main__":
    s = simuliere(laden(WURZEL / "config.json"))
    s["demo"] = True
    speichern(WURZEL / "docs" / "demo.json", s)
    print("Demo geschrieben:", s["verlauf"][-1], s["besser_als_zufall"])
