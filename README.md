# KI-Trading-Arena

Drei KIs handeln 30 Tage lang mit je 10.000 $ **Spielgeld** an der US-Börse und treten gegen den S&P 500, einen einfachen Regelbot und 100 Zufallsbots an. Ein Dashboard zeigt live, wer vorne liegt und warum die KIs so gehandelt haben.

| Teilnehmer | Modell |
|---|---|
| Claude | Claude Sonnet 5.5 |
| ChatGPT | GPT-6.2 Sol |
| Gemini | Gemini 4 Neon |
| Regelbot | Momentum-Regel, kein KI-Aufruf |
| S&P 500 | SPY kaufen und halten |
| 100 Zufallsbots | Glücks-Vergleich (Band im Diagramm, Kennzahl „Besser als Zufall“) |

**Es wird nie echtes Geld gehandelt.** Es gibt keine Broker-Anbindung. Gib niemals Zugangsdaten eines echten Kontos irgendwo ein.

## Fairness-Regeln

- Alle drei KIs bekommen denselben Prompt und dieselben Daten (Kurse, Quartalszahlen, News, optional X-Posts).
- Gleiche Einstellungen: Denkaufwand `medium`, gleiche maximale Antwortlänge.
- Sie werden im selben Lauf gefragt und handeln zu denselben Kursen.
- News müssen mindestens 20 Minuten alt sein, die Konfiguration ist ab Start eingefroren.
- Regeln: nur die 20 Aktien in `config.json` plus SPY, kein Leerverkauf, kein Hebel, maximal 25 % pro Aktie, 0,1 % Kosten pro Trade.
- Fällt eine KI aus, hält ihr Depot den Bestand. Die anderen laufen weiter.

## Einrichtung

1. **Secrets** (Settings → Secrets and variables → Actions → *Secrets*):
   `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `GEMINI_API_KEY`, `SEC_KONTAKT` (deine E-Mail, die SEC verlangt eine Kontaktangabe). Optional: `X_BEARER_TOKEN`.
2. **GitHub Pages**: Settings → Pages → Branch `main`, Ordner `/docs`.
3. **Probelauf**: Actions → „Trading-Lauf“ → Run workflow → Modus `pruefen`. Das testet alle Quellen und schickt je eine kleine echte Anfrage an die drei KIs (kostet wenige Cent). Jede Zeile muss `ok` zeigen.
4. **Start**: Settings → Secrets and variables → Actions → *Variables* → `ARENA_AKTIV` = `ja`. Ab dann läuft der Plan stündlich zur US-Börsenzeit. Die KIs werden alle 3 Stunden gefragt.
5. Den Monat über nichts an Code und Konfiguration ändern.

Zum Beenden: Variable `ARENA_AKTIV` löschen oder auf `nein` setzen.

## Kosten

Bei Abfrage alle 3 Stunden etwa 3,50 $ (Claude), 3,50 $ (ChatGPT) und 5 $ (Gemini) pro Monat. Jede KI hat ein Budget in `config.json` (4,50 / 4,50 / 9 $) und hört bei Erreichen auf zu handeln. Empfohlenes Guthaben: 5 $ Claude, 5 $ OpenAI, 10 $ Gemini. **Auto-Aufladen bei den Anbietern ausgeschaltet lassen.**

## Lokal ausprobieren

```
pip install -r requirements.txt
python -m arena.demo        # erfundene Daten nach docs/demo.json
python -m pytest
```

Das Dashboard mit Demo-Daten: `…/index.html?demo`.

## Grenzen

Ein Monat ist statistisch sehr kurz. Das Ergebnis zeigt keine Anlageeignung der Modelle. Keine Steuern, Dividenden und Wechselkurse. Keine Anlageberatung.
