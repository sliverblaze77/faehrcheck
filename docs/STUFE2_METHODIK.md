# Stufe 2: Methodenänderungen 1, 2, 4, 5, 6, 7

Stand 20.10.2026, freigegeben von GQ. Setzt Stufe 1 voraus (`UMSTELLUNG.md`).

## Was sich ändert

| # | Skript | Änderung | Abschalten |
| --- | --- | --- | --- |
| 1 | `ausfaelle_leerfahrten.py` | „Ausfall (belastbar)“ nur noch, wenn zusätzlich mindestens 3 Meldungen im Korridor der Linie ankamen (500 m neben der Linie über die Anleger, Fenster Soll ab −15 min bis Soll an +15 min) und die Fahrt nicht höchstens 30 min neben einer flottenweiten Stille von über 30 min liegt. Neue Bewertungen: „unklar (Tracker-Lücke)“, „unklar (kein Empfang im Linienkorridor)“. | `--alt-belastbar` |
| 2 | `ausfaelle_leerfahrten.py` | Toleranz Soll/Ist je Linie = halber Takt (Median der Abstände am Stichtag), mindestens 3, höchstens 25 min. 62/64 ≈ 7,5 min, 68 ≈ 3,5–4 min, 73 bleibt bei 25. | `--toleranz-fest` |
| 4 | `zusammenfassung.py` | Auswertbare Tage nach F0 (Tracker-Laufzeit ≥ 95 %) statt „≤ 5 % unklar“ | `--alt-empfang` |
| 5 | `zusammenfassung.py` | Quoten mit 95-%-Intervall (Tages-Bootstrap wie die Website) | – |
| 6 | `ausfaelle_leerfahrten.py` | Schiffsname über die MMSI aus `HADAG_FLEET` in `hadag_ais_tracker.py` | `--namen-roh` |
| 7 | `ausfaelle_leerfahrten.py` | „Fahrt liegt in der Zukunft“ und Liegeplatz-Prüfung beziehen sich auf das Ende des Verkehrstags (Folgetag 03:00), nicht auf die Uhrzeit des Laufs | `--bezug-jetzt` |

Die Abschalt-Optionen sind für den Vorher-nachher-Vergleich da;
`nacht_auswertung.sh` läuft ohne sie, also mit allen Änderungen.

Neue Spalte in `ausfaelle_<datum>.csv`: `meldungen_im_korridor`.
Die R-Skripte lesen die neuen „unklar“-Bewertungen automatisch als unklar.

## Achtung bei Änderung 2

Eine Fahrt, die mehr als den halben Takt verspätet ist, wird nicht mehr der
Soll-Fahrt zugeordnet. Sie zählt dann als Ausfall, und der Lauf erscheint als
„Ist-Fahrt ohne Soll“. Im Test mit einem simulierten Tag (Schiff 9 min zu
spät im 15-min-Takt) stieg die Ausfallquote der 64 dadurch von 14,6 % auf
22,9 %. Ob das in den echten Daten eine Rolle spielt, zeigt der Vergleich:
Steigt bei `nur2` die Zahl der Ist-Fahrten ohne Soll deutlich, sind es
Verspätungen, keine Ausfälle — dann die Untergrenze anheben
(`--toleranz-min` in `nacht_auswertung.sh`) oder Änderung 2 abschalten.

## Einspielen

Auf dem Mac:

```bash
cd faehrcheck
ls ausfaelle_leerfahrten.py zusammenfassung.py vergleich_stufe2.py
scp ausfaelle_leerfahrten.py zusammenfassung.py vergleich_stufe2.py hadag@<vps>:/tmp/
ssh hadag@<vps>
```

Auf dem VPS:

```bash
cd /opt/hadag
S=$(date +%F)
cp -p ausfaelle_leerfahrten.py ausfaelle_leerfahrten.py.vor-stufe2-$S
cp -p zusammenfassung.py zusammenfassung.py.vor-stufe2-$S
cp /tmp/ausfaelle_leerfahrten.py /tmp/zusammenfassung.py /tmp/vergleich_stufe2.py .
./venv/bin/python -m py_compile ausfaelle_leerfahrten.py zusammenfassung.py vergleich_stufe2.py && echo Syntax ok
grep -q HADAG_FLEET hadag_ais_tracker.py && echo Flottenliste vorhanden || echo 'WARNUNG: HADAG_FLEET fehlt'
```

Ab jetzt rechnet der nächtliche Lauf mit der neuen Methode.

## Vergleich (vor der Neuberechnung der Website)

Zwei Wochen, alle Varianten — dauert eine Weile, deshalb mit `nohup`:

```bash
cd /opt/hadag
nohup nice ./venv/bin/python vergleich_stufe2.py --von 2026-10-05 --bis 2026-10-18 > vergleich_stufe2.log 2>&1 &
tail -f vergleich_stufe2.log      # beenden mit Strg+C, der Lauf geht weiter
```

Am Ende steht je Variante und Linie: Ausfallquote, Anteil unklar, Abweichung
zu „alt“ in Prozentpunkten, Fahrten mit geänderter Bewertung bzw. geändertem
Schiff. Die Tabelle liegt auch in `auswertung_vergleich/vergleich_stufe2.csv`.
Der Vergleich ändert weder `auswertung/` noch die Website.

Wenn das Ergebnis passt, den ganzen Zeitraum neu rechnen und die Website
befüllen (läuft ebenfalls länger):

```bash
nohup web/nacht_auswertung.sh 2026-09-03 $(date -d yesterday +%F) > neuberechnung_stufe2.log 2>&1 &
```

Danach zeigt die Website die Quoten nach neuer Methode. Die Abnahmewerte aus
Stufe 1 (62: 7,0 %, 64: 2,5 %, 68: 6,6 %, 73: 0,4 %) gelten dann nicht mehr —
sie beziehen sich auf die alte Methode. Für den Abgleich mit R vorher die
Stufe-1-Abnahme machen.

## Zurück

```bash
cd /opt/hadag
cp -p ausfaelle_leerfahrten.py.vor-stufe2-<Datum> ausfaelle_leerfahrten.py
cp -p zusammenfassung.py.vor-stufe2-<Datum> zusammenfassung.py
```
