# faehrcheck.de — Fährinfo Finkenwerder

Live-Auskunft und Ausfallstatistik für die HADAG-Fähren rund um Finkenwerder,
ermittelt aus öffentlichen AIS-Positionsdaten. Die Angaben sind **nicht von der
HADAG bestätigt**.

## Was die Seite zeigt

| Bereich | Endpunkt | Grundlage |
| --- | --- | --- |
| Nächste Fähre ab Finkenwerder (62, 64) mit weiteren Schiffen im Umlauf | `/api/live` | alle AIS-Quellen (aisstream, lokal, Open Waters), letzte 45 min |
| Schiffe auf den anderen Linien (61, 65, 68, 72, 73, 75) | `/api/live` | alle AIS-Quellen (aisstream, lokal, Open Waters), letzte 45 min |
| Schiffe außer Dienst: Betriebshof, Liegeplatz, Werft | `/api/flotte` | letzte Position je Schiff (bis 60 Tage) |
| Ausfallquote 62 und 64 mit 95-%-Intervall | `/api/statistik` | nächtliche Auswertung |
| Ausfallquote je Kalenderwoche (62, 64) | `/api/verlauf` | nächtliche Auswertung |
| Heatmap Wochentag × Stunde (62, 64) | `/api/heatmap` | nächtliche Auswertung |
| Linieneinsatz je Schiff (Netzdiagramm) | `/api/linieneinsatz` | nächtliche Auswertung |
| Einsatzzeiten: Rangliste der Fahrzeit je Schiff | `/api/rangliste` | nächtliche Auswertung |

Die Seite zeigt keine absoluten Zahlen von Ausfällen oder Leerfahrten, nur
Quoten aus Tagen mit vollständiger Datenerfassung. Ausfallquoten gibt es nur für
die 62 und 64: Für die übrigen Linien reicht die AIS-Abdeckung noch nicht,
solange der lokale Empfänger in Finkenwerder nicht an den Server liefert.

## Methodik nachprüfen

`methodik/KONZEPT.md` beschreibt Datenquellen, Regeln und Kennzahlen
vollständig. Im selben Ordner: R-Skripte, die die Quoten der Website aus
deren Datenbank nachrechnen (`methodik/R/`), Referenztabellen (Anleger,
Liegeorte, Flotte, Linien) und Prüffälle mit bekanntem Ergebnis samt
Prüfskript (`methodik/pruefaelle/`, Ergebnis in `ERGEBNIS.md`).

## Aufbau

Das Repository bildet `/opt/hadag` auf dem Server ab.

```
hadag_ais_tracker.py        AIS-Tracker (aisstream.io) -> hadag_ais.sqlite
ais_lokal_empfang.py        lokaler AIS-Empfänger -> positions_lokal
ais_lokal_auszug.py         ältere Daten des Empfängers -> Auszug (Mac)
ais_lokal_einspielen.py     Auszug -> positions_lokal (docs/LOKAL_NACHTRAG.md)
ausfaelle_leerfahrten.py    Soll-Ist-Abgleich je Tag -> auswertung/*.csv
pendel_68.py                Überfahrtszählung Linie 68
zusammenfassung.py          Zusammenfassung über Zeiträume
fahrplan_68_erzeugen.py     Soll-Fahrplan 68 aus dem Aushang
gtfs_faehre_filter.py       HVV-GTFS -> gtfs/faehre_fahrplan.csv
web/app.py                  FastAPI: Website und API
web/faehrinfo.py            Anleger, Linien, Halteerkennung, Live-Logik
web/flotte.py               Liegeorte und Schiffe außer Dienst
web/importiere_auswertung.py  auswertung/*.csv -> faehrinfo.sqlite
web/quoten_berechnen.py     Quoten, Intervalle, Wochenverlauf (nachts)
web/nacht_auswertung.sh     nächtlicher Lauf (Cron 3:20 Uhr)
web/static/index.html       die Seite
docs/                       Umstellungsnotizen (Stufe 1 bis 3, Git)
methodik/                   Methodik, Nachrechnen in R, Prüffälle
```

Nicht im Repository (siehe `.gitignore`): Datenbanken, Auswertungen,
GTFS-Rohdaten, `venv/`, Sicherungen.

## Einrichtung

Siehe `web/EINRICHTUNG.md`. Kurz:

```bash
python3 -m venv venv
./venv/bin/pip install fastapi uvicorn websockets
export AISSTREAM_API_KEY=...        # nie ins Repository
./venv/bin/uvicorn app:app --app-dir web --host 127.0.0.1 --port 8000
```

Umgebungsvariablen: `HADAG_TRACKER_DB`, `HADAG_APP_DB`, `HADAG_TRACKER_SKRIPT`,
`HADAG_LIVE_TABELLEN` (Quellen für Live und Flotte, Standard
`positions,positions_lokal,positions_openwaters`).

Impressum und Datenschutz (`/impressum`, `/datenschutz`) füllt der Server aus
`web/betreiber.json` (Vorlage `web/betreiber.example.json`). Die Datei steht
in `.gitignore`, damit Name und Anschrift nicht im öffentlichen Repository
landen.

## Liegeorte

`web/flotte.py` führt in `LIEGEORTE` Betriebshof, die Werften Finkenwerder und
Oortkaten sowie die Liegeplätze (Finkenwerder West, Theater am Hafen,
Sandtorhöft, Veddel, Steinwerder, Kleiner Grasbrook, Steendieckkanal). Ein
neuer Ort bekommt dort Typ (`betriebshof`, `liegeplatz`, `werft`), Position und
Radius. `faehrinfo.DEPOTS` bleibt davon unberührt, weil es die Auswertung
steuert.

## Stand

Der Server lief bis zur Umstellung auf GitHub mit dem Stand vom 08.10.2026
(erster Commit). Stufe 1 (Quoten) und Stufe 2 (Methodenänderungen) lagen als
Pakete vor, waren aber nicht eingespielt; sie sind als eigene Commits
enthalten, ebenso Stufe 3 (`docs/STUFE3_METHODIK.md`). Die Umstellung des
Servers auf dieses Repository beschreibt `docs/UMSTELLUNG_GIT.md`.
