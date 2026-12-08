# Lokaler Empfänger: ältere Daten nachtragen und `--tabelle` einbauen

Stand 08.12.2026.

Der lokale Empfänger in Finkenwerder (AIS-catcher) liefert seit dem
07.12.2026 15:59:47 UTC live in die Tabelle `positions_lokal`. Er hat aber
schon seit dem 28.10.2026 empfangen und das in einer eigenen
AIS-catcher-Datenbank (`ais.db`) gespeichert. Diese älteren Daten werden
nachgetragen, damit `positions_kombiniert` den ganzen Zeitraum abdeckt.

## Dateien

| Datei | Zweck |
| --- | --- |
| `ais_lokal_auszug.py` | auf dem Mac: zieht die HADAG-Positionen aus der `ais.db` in eine kleine SQLite-Datei mit dem Format von `positions_lokal` |
| `ais_lokal_einspielen.py` | auf dem VPS: Zeitzonen-Prüfung gegen aisstream, Nachtrag in Blöcken, Protokoll und Rückgängig |
| `lokal_einbinden.py` | hat `--tabelle positions \| positions_kombiniert` in `ausfaelle_leerfahrten.py`, `pendel_68.py` und `web/nacht_auswertung.sh` eingebaut (über das Repository, nicht auf dem Server) |

Ohne `--tabelle` rechnen die Skripte wie bisher. `web/nacht_auswertung.sh`
steht seit 08.12.2026 auf `TABELLE=positions_kombiniert` (Freigabe GQ nach
dem Vergleichslauf). Fällt der lokale Empfänger aus, enthält die Tabelle nur
noch aisstream; die Quote der 68 steigt dann wieder (Airbus ohne Empfang).

## Was am 08.12.2026 eingespielt wurde

- 2 632 462 Positionen, 28.10.2026 19:29 bis 07.12.2026 15:59:47 UTC
- 9 offensichtlich falsch dekodierte Positionen außerhalb Hamburgs verworfen
- `raw` ist leer, weil die AIS-catcher-Datenbank keine NMEA-Sätze speichert
- Zeitzonen-Prüfung (600 Stichproben fahrender Schiffe gegen aisstream):
  ohne Versatz 93 % näher als 150 m (Median 74 m), bei ±1 h oder ±2 h nur
  7–13 % (Median über 2 km). Die Zeiten sind also UTC.
- Ab der ersten Live-Zeile wird nichts übernommen: Dort überschneiden sich
  beide Quellen, 571 Zeilen wurden deshalb verworfen.

Der Nachtrag steht in der Tabelle `import_protokoll`. Vor dem Nachtrag wurde
`hadag_ais.sqlite` als `hadag_ais.sqlite.vor-…` gesichert.

## Ablauf

Auf dem Mac, im Repository:

```bash
python3 ais_lokal_auszug.py --quelle <pfad>/ais.db --flotte hadag_flotte_mmsi.csv \
    --von 2026-10-28 --ziel ais_lokal_auszug.sqlite
gzip -k ais_lokal_auszug.sqlite
scp ais_lokal_auszug.sqlite.gz hadag@<vps>:/tmp/
```

Auf dem VPS, in `/opt/hadag`, nach `git pull`:

```bash
gunzip -k /tmp/ais_lokal_auszug.sqlite.gz
sqlite3 hadag_ais.sqlite ".backup hadag_ais.sqlite.vor-nachtrag-$(date +%F)"
./venv/bin/python ais_lokal_einspielen.py --auszug /tmp/ais_lokal_auszug.sqlite              # nur prüfen
./venv/bin/python ais_lokal_einspielen.py --auszug /tmp/ais_lokal_auszug.sqlite --einspielen
```

Ein zweiter Nachtrag desselben Auszugs wird abgelehnt.

Rückgängig machen:

```bash
./venv/bin/python ais_lokal_einspielen.py --rueckgaengig
```

Das löscht alle Zeilen von `positions_lokal` vor der Grenze, also vor der
ersten Live-Zeile. Die Live-Daten bleiben erhalten.

## Vergleich

```bash
nohup nice ./venv/bin/python vergleich_lokal.py --von 2026-10-29 --bis 2026-12-06 \
    > vergleich_lokal.log 2>&1 &
```
