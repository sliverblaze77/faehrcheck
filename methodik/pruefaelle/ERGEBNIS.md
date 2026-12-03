# Prüffälle: Ergebnis

Stand 03.12.2026, aktuelle Methode (Stufe 3: Fenster −2/+10 min,
Bubendey-Ufer, Dockland und Altona (Fischmarkt) auslassbar, eigene
Kategorie „zu früh abgelegt“).

Datengrundlage: Kopie der Tracker-Datenbank vom 24.11.2026 und HVV-GTFS
vom 02.10.2026, Linien 62 und 64. Die Prüftage wurden mit
`ausfaelle_leerfahrten.py` einzeln gerechnet, dann mit `pruefaelle.py`
geprüft. Erwartet ist bei allen Fällen ein Ausfall (Beobachtung GQ).

| Fall | Datum | Linie | Fahrt (laut Prüffall) | Fahrplanfahrt ab | Ergebnis der Methode | AIS-Meldungen ±15 min | erwartet | Abgleich |
| ---: | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 2026-10-16 | 64 | Finkenwerder 07:01 → Teufelsbrück | Finkenwerder 07:01 | Ausfall (belastbar) | 435 Flotte / 98 Korridor | ausgefallen | ✓ stimmt |
| 2 | 2026-10-16 | 64 | Finkenwerder 07:31 → Teufelsbrück | Finkenwerder 07:31 | Ausfall (belastbar) | 380 Flotte / 82 Korridor | ausgefallen | ✓ stimmt |
| 3 | 2026-10-14 | 62 | Neumühlen/Övelgönne 21:01 → Finkenwerder | Landungsbrücken 20:45 | Ausfall (belastbar) | 415 Flotte / 579 Korridor | ausgefallen | ✓ stimmt |
| 4 | 2026-10-29 | 62 | Landungsbrücken 20:45 → Finkenwerder | Landungsbrücken 20:45 | Ausfall (belastbar) | 289 Flotte / 400 Korridor | ausgefallen | ✓ stimmt |
| 5 | 2026-10-29 | 62 | Landungsbrücken 22:45 → Finkenwerder | Landungsbrücken 22:45 | Ausfall (belastbar) | 275 Flotte / 325 Korridor | ausgefallen | ✓ stimmt |
| 6 | 2026-10-29 | 62 | Landungsbrücken 23:15 → Finkenwerder | Landungsbrücken 23:15 | Ausfall (belastbar) | 271 Flotte / 349 Korridor | ausgefallen | ✓ stimmt |
| 7 | 2026-10-30 | 62 | Finkenwerder 19:05 → Landungsbrücken | Finkenwerder 19:05 | Ausfall (belastbar) | 275 Flotte / 366 Korridor | ausgefallen | ✓ stimmt |
| 8 | 2026-11-06 | 62 | Finkenwerder 07:30 → Landungsbrücken | Finkenwerder 07:30 | Ausfall (belastbar) | 257 Flotte / 294 Korridor | ausgefallen | ✓ stimmt |
| 9 | 2026-11-06 | 62 | Finkenwerder 07:45 → Landungsbrücken | Finkenwerder 07:45 | Ausfall (belastbar) | 234 Flotte / 303 Korridor | ausgefallen | ✓ stimmt |
| 10 | 2026-11-20 | 62 | Finkenwerder 09:00 → Landungsbrücken | Finkenwerder 09:00 | Ausfall (belastbar) | 278 Flotte / 326 Korridor | ausgefallen | ✓ stimmt |

**10 von 10 Prüffällen stimmen.**

„Flotte“ = AIS-Meldungen aller HADAG-Schiffe im Fenster ±15 min um die
Fahrt, „Korridor“ = davon im 500-m-Korridor der Linie. Gefordert sind
mindestens 5 bzw. 3; alle Fälle liegen weit darüber. Eine Empfangslücke
scheidet als Erklärung aus.

## Empfindlichkeit

Mit einem deutlich weiteren Fenster (±15 min symmetrisch, ohne Kategorie
„zu früh“; `--toleranz-fest --toleranz 15 --zu-frueh-max 0`) bleiben alle
zehn Fälle belastbare Ausfälle. Kein Schiff hat die Fahrten also verspätet
oder verfrüht erbracht; die Befunde hängen nicht an der Fenstergrenze.

## Was im Umfeld zu sehen ist

* **Fall 1, 2 (16.10., 64):** Zwischen 6:46 und 7:46 fuhr nur die
  *Reeperbahn* auf der 64. Sie erbrachte die Fahrten ab Finkenwerder zu
  :16 und :46 und ab Teufelsbrück zu :01 und :31; die Gegenrichtungen —
  darunter die beiden Prüffälle — fielen aus. Das Muster passt zu einem
  fehlenden zweiten Schiff im 15-min-Takt.
* **Fall 3 (14.10., 62):** Die Fahrt ab Neumühlen 21:01 ist die Fahrt ab
  Landungsbrücken 20:45. Auch die Gegenfahrt Finkenwerder 20:45 fiel aus.
* **Fall 4–6 (29.10., 62):** Am Abend fiel jeweils eine der beiden
  Richtungen aus; um 23:15 beide.
* **Fall 7 (30.10., 62):** Die nächste Fahrt ab Landungsbrücken (19:10)
  legte 3 min zu früh ab und steht als „zu früh abgelegt“, nicht als Ausfall.
* **Fall 8, 9 (06.11., 62):** Ab Landungsbrücken fuhren 7:30 und 7:45, ab
  Finkenwerder fielen sie aus; 8:00 fuhr wieder in beide Richtungen.
* **Fall 10 (20.11., 62):** Beide Richtungen um 9:00 fielen aus.

## Nachprüfen

Auf dem Server, nach der nächtlichen Auswertung:

```bash
cd /opt/hadag
./venv/bin/python methodik/pruefaelle/pruefaelle.py \
    --fahrplan gtfs/faehre_fahrplan.csv fahrplan_68.csv \
    --auswertung auswertung --umfeld 15
```

Rückgabewert 0 = alle Fälle stimmen. In R: `source("R/05_pruefaelle.R");
pruefe_faelle()` im Ordner `methodik/`.

Neue Fälle als Zeile in `pruefaelle.csv` anhängen. Die Uhrzeit ist die
Abfahrt laut Fahrplan an `ab_halt`, `nach` ein späterer Halt derselben
Fahrt, `erwartet` einer von `gefahren`, `zu_frueh`, `ausgefallen`,
`unbekannt`.
