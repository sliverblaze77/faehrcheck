# faehrcheck.de auf Quoten umstellen (Stufe 1)

Stand 20.10.2026. Umsetzung des Briefings „faehrcheck.de auf Quoten mit
Konfidenzintervallen umstellen“, Stufe 1 (Darstellung, ohne Methodenänderung).

## Dateien im Paket

| Datei | Ziel auf dem VPS | Änderung |
| --- | --- | --- |
| `web/quoten_berechnen.py` | `/opt/hadag/web/` | neu: Tracker-Laufzeit je Tag (`tag_laufzeit`), Quoten mit Tages-Bootstrap (`quoten`, `zeitraeume`) |
| `web/importiere_auswertung.py` | `/opt/hadag/web/` | speichert zusätzlich die Spalte `bewertung` |
| `web/nacht_auswertung.sh` | `/opt/hadag/web/` | ruft `pendel_68.py` und `quoten_berechnen.py` auf |
| `web/app.py` | `/opt/hadag/web/` | `/api/statistik` liefert nur Quoten; `/api/heatmap` Quoten bzw. Leerfahrten je Tag, nur auswertbare Tage |
| `web/static/index.html` | `/opt/hadag/web/static/` | keine absoluten Zahlen, Tagesverlauf entfernt; Datenbasis, Methodenhinweis |
| `pendel_68.py` | `/opt/hadag/` | neue Option `--app-db` schreibt Tageswerte in Tabelle `pendel_68` |

`faehrinfo.py`, `ausfaelle_leerfahrten.py` und der Tracker bleiben unverändert.

## Einspielen

Auf dem Mac, im Ordner mit dem entpackten Paket:

```bash
scp web/quoten_berechnen.py web/importiere_auswertung.py web/nacht_auswertung.sh web/app.py hadag@<vps>:/tmp/
scp web/static/index.html pendel_68.py hadag@<vps>:/tmp/
ssh hadag@<vps>
```

Auf dem VPS:

```bash
cd /opt/hadag
# Sicherung
S=$(date +%F)
for f in web/app.py web/static/index.html web/importiere_auswertung.py web/nacht_auswertung.sh pendel_68.py; do cp -p "$f" "$f.vor-quoten-$S"; done
cp -p web/faehrinfo.sqlite web/faehrinfo.sqlite.vor-quoten-$S

# Einspielen
cp /tmp/quoten_berechnen.py /tmp/importiere_auswertung.py /tmp/app.py web/
cp /tmp/nacht_auswertung.sh web/ && chmod +x web/nacht_auswertung.sh
cp /tmp/index.html web/static/
cp /tmp/pendel_68.py .
./venv/bin/python -m py_compile web/app.py web/quoten_berechnen.py web/importiere_auswertung.py pendel_68.py && echo Syntax ok

# Einmalig: ganzen Zeitraum neu befüllen (Bewertung nachtragen, 68-Zählung, Laufzeit, Quoten)
./venv/bin/python web/importiere_auswertung.py --dir auswertung --von 2026-09-03 --bis $(date -d yesterday +%F) \
    --fahrplan gtfs/faehre_fahrplan.csv fahrplan_68.csv
./venv/bin/python pendel_68.py --von 2026-09-03 --bis $(date -d yesterday +%F) \
    --out auswertung/pendel_68_nacht.csv --app-db web/faehrinfo.sqlite
./venv/bin/python web/quoten_berechnen.py --alle

sudo systemctl restart hadag-web
curl -s http://127.0.0.1:8000/api/statistik | head -c 600; echo
```

Der Cron-Eintrag bleibt gleich (`nacht_auswertung.sh` um 3:20 Uhr).

Zurück auf den alten Stand: die `*.vor-quoten-<Datum>`-Dateien zurückkopieren
und `sudo systemctl restart hadag-web`.

## Abnahme

1. Ausgabe von `quoten_berechnen.py --alle` für den Gesamtzeitraum mit dem
   R-Ergebnis vergleichen. Für exakt 03.09.–18.10. vorübergehend in der
   Datenbank prüfen:
   ```bash
   sqlite3 web/faehrinfo.sqlite "SELECT linie, ROUND(100.0*SUM(bewertung LIKE 'Ausfall%')/COUNT(*),1)
     FROM abgleich WHERE datum BETWEEN '2026-09-03' AND '2026-10-18'
       AND datum IN (SELECT datum FROM tag_laufzeit WHERE auswertbar=1)
       AND bewertung NOT LIKE '%Zukunft%' AND linie IN ('62','64','68','73') GROUP BY linie"
   ```
   Soll: 62 7,0 · 64 2,5 · 68 6,6 · 73 0,4. Weicht ein Wert ab, zuerst die
   auswertbaren Tage vergleichen:
   `sqlite3 web/faehrinfo.sqlite "SELECT datum, laufzeit, grund FROM tag_laufzeit WHERE auswertbar=0"`.
2. Kein absolute Ausfall- oder Leerfahrtenzahl im HTML (Seite im Browser prüfen;
   die Zahlen werden per JavaScript geladen).

## Offene Entscheidungen (eingestellt auf die Vorschläge)

| Punkt | Einstellung | Wo |
| --- | --- | --- |
| Leerfahrten-Bezug | je Betriebstag | `app.py`: `LEER_BEZUG = "tag"` (oder `"100_soll"`, wird mitberechnet) |
| Zeiträume | Gesamt + gleitend 28 Tage | `quoten_berechnen.py`: `FENSTER_TAGE` |
| Mindestumfang | 10 auswertbare Tage | `quoten_berechnen.py`: `MIN_TAGE` |
| Linie 68 | Spanne aus zwei Methoden | `app.py`: `LINIE_68_MODUS = "spanne"` (oder `"untergrenze"`) |
| 25.10.2026 | von den Quoten ausgenommen | `quoten_berechnen.py`: `AUSGENOMMEN` |
| Linie 68 nach Ende des jüngsten Aushangs | keine Quote ohne Soll | `quoten_berechnen.py`: `LINIE_BIS` wird aus `fahrplan_68.csv` gelesen (Ende der jüngsten Periode) |
| Ausfälle bei fehlendem Schiff | berechnet, **nicht angezeigt** | `app.py`: `ZEIGE_SCHIFFSFEHLEN = False` |
| Liste einzelner Ausfallfahrten | gab es auf der Seite nicht; nicht neu eingebaut | – |

Ausfälle bei fehlendem Schiff: Die Definition aus `faehrcheck_F2_F4_ausfaelle.R`
lag nicht vor. `quoten_berechnen.py` nimmt als Näherung „weniger verschiedene
Schiffe in dieser Stunde als an vergleichbaren Tagen üblich“ (häufigster Wert
je Tagtyp und Stunde). Bei Linien mit nur einem Schiff im Umlauf (73) ist das
zirkulär. Erst nach Abgleich mit dem R-Skript einschalten.

Stufe 2 (Methodenänderungen 1, 2, 4, 6, 7) ist nicht umgesetzt — wartet auf Freigabe.
