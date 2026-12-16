"""Spielgeld-Broker. Er haelt die Regeln ein, egal was ein Trader vorschlaegt."""


def neues_depot(kapital):
    return {"cash": float(kapital), "positionen": {}, "kosten": 0.0, "trades": 0}


def wert(depot, kurse):
    return depot["cash"] + sum(p["stueck"] * kurse[s] for s, p in depot["positionen"].items())


def begrenze(ziele, erlaubt, max_gewicht):
    """Nur erlaubte Symbole, keine Shorts, Obergrenze je Aktie, Summe hoechstens 100 % (kein Hebel)."""
    sauber = {}
    for s, g in ziele.items():
        if s in erlaubt and isinstance(g, (int, float)) and g == g and g > 0:
            sauber[s] = min(float(g), max_gewicht)
    summe = sum(sauber.values())
    return {s: g / summe for s, g in sauber.items()} if summe > 1 else sauber


def umschichten(depot, ziele, kurse, handelbar, kostensatz, min_anteil):
    """Bringt das Depot Richtung Zielgewichte. Verkaeufe zuerst, dann Kaeufe. Gibt die Trades zurueck."""
    gesamt = wert(depot, kurse)
    auftraege = []
    for s in sorted(set(ziele) | set(depot["positionen"])):
        if s not in handelbar:
            continue
        ist = depot["positionen"].get(s, {"stueck": 0.0})["stueck"] * kurse[s]
        soll = ziele.get(s, 0.0) * gesamt
        # Kleinkram ignorieren, aber einen gewollten Komplettverkauf immer ausfuehren
        if abs(soll - ist) < min_anteil * gesamt and not (soll == 0 and ist > 0):
            continue
        auftraege.append((soll - ist, s))

    trades = []
    for diff, s in sorted(auftraege):
        kurs = kurse[s]
        pos = depot["positionen"].get(s)
        if diff < 0:
            stueck = pos["stueck"] if ziele.get(s, 0) == 0 else min(pos["stueck"], -diff / kurs)
            betrag = stueck * kurs
            gebuehr = betrag * kostensatz
            gewinn = stueck * (kurs - pos["einstand"]) - gebuehr
            depot["cash"] += betrag - gebuehr
            pos["stueck"] -= stueck
            if pos["stueck"] * kurs < 0.01:
                del depot["positionen"][s]
        else:
            betrag = min(diff, depot["cash"] / (1 + kostensatz))
            if betrag < 1:
                continue
            stueck = betrag / kurs
            gebuehr = betrag * kostensatz
            gewinn = None
            alt = pos or {"stueck": 0.0, "einstand": 0.0}
            neu = alt["stueck"] + stueck
            depot["positionen"][s] = {
                "stueck": neu,
                "einstand": (alt["stueck"] * alt["einstand"] + betrag + gebuehr) / neu,
            }
            depot["cash"] = max(0.0, depot["cash"] - betrag - gebuehr)
        depot["kosten"] += gebuehr
        depot["trades"] += 1
        trades.append({"symbol": s, "art": "Verkauf" if diff < 0 else "Kauf",
                       "betrag": round(betrag, 2), "kurs": round(kurs, 2),
                       "gewinn": None if gewinn is None else round(gewinn, 2)})
    return trades


def split_anwenden(depot, symbol, faktor):
    pos = depot["positionen"].get(symbol)
    if pos:
        pos["stueck"] *= faktor
        pos["einstand"] /= faktor
