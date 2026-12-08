# Prüffälle: Ergebnis

Stand 08.12.2026, Methode der Website seit 08.12.2026: Stufe 4
(`docs/STUFE4_METHODIK.md`, Fenster −2/+10 min an der Abfahrt, Bedarfshalte
nur nach Anfahrt auslassbar, gesperrte Anleger) mit den kombinierten Daten
(`positions_kombiniert`: aisstream und ab 28.10.2026 der lokale Empfänger).

Datengrundlage: die Website-Auswertung (`auswertung/`), mit
`web/nacht_auswertung.sh 2026-09-03 2026-12-07` neu gerechnet, HVV-GTFS
vom 02.10.2026. Geprüft mit `pruefaelle.py`. Erwartet ist bei allen Fällen
ein Ausfall (Beobachtung GQ; Fälle 11–20 vom 03./04.12.2026).

| Fall | Datum | Linie | Fahrt (laut Prüffall) | Fahrplanfahrt ab | Ergebnis der Methode | AIS-Meldungen ±15 min | erwartet | Abgleich |
| ---: | --- | --- | --- | --- | --- | --- | --- | --- |
| 1 | 2026-10-16 | 64 | Finkenwerder 07:01 → Teufelsbrück | Finkenwerder 07:01 | Ausfall (belastbar) | 435 Flotte / 98 Korridor | ausgefallen | ✓ stimmt |
| 2 | 2026-10-16 | 64 | Finkenwerder 07:31 → Teufelsbrück | Finkenwerder 07:31 | Ausfall (belastbar) | 380 Flotte / 82 Korridor | ausgefallen | ✓ stimmt |
| 3 | 2026-10-14 | 62 | Neumühlen/Övelgönne 21:01 → Finkenwerder | Landungsbrücken 20:45 | Ausfall (belastbar) | 415 Flotte / 579 Korridor | ausgefallen | ✓ stimmt |
| 4 | 2026-10-29 | 62 | Landungsbrücken 20:45 → Finkenwerder | Landungsbrücken 20:45 | Ausfall (belastbar) | 1298 Flotte / 1625 Korridor | ausgefallen | ✓ stimmt |
| 5 | 2026-10-29 | 62 | Landungsbrücken 22:45 → Finkenwerder | Landungsbrücken 22:45 | Ausfall (belastbar) | 1681 Flotte / 2140 Korridor | ausgefallen | ✓ stimmt |
| 6 | 2026-10-29 | 62 | Landungsbrücken 23:15 → Finkenwerder | Landungsbrücken 23:15 | Ausfall (belastbar) | 1904 Flotte / 2257 Korridor | ausgefallen | ✓ stimmt |
| 7 | 2026-10-30 | 62 | Finkenwerder 19:05 → Landungsbrücken | Finkenwerder 19:05 | Ausfall (belastbar) | 1111 Flotte / 1734 Korridor | ausgefallen | ✓ stimmt |
| 8 | 2026-11-06 | 62 | Finkenwerder 07:30 → Landungsbrücken | Finkenwerder 07:30 | Ausfall (belastbar) | 2457 Flotte / 2152 Korridor | ausgefallen | ✓ stimmt |
| 9 | 2026-11-06 | 62 | Finkenwerder 07:45 → Landungsbrücken | Finkenwerder 07:45 | Ausfall (belastbar) | 2187 Flotte / 2113 Korridor | ausgefallen | ✓ stimmt |
| 10 | 2026-11-20 | 62 | Finkenwerder 09:00 → Landungsbrücken | Finkenwerder 09:00 | Ausfall (belastbar) | 2123 Flotte / 2042 Korridor | ausgefallen | ✓ stimmt |
| 11 | 2026-12-04 | 62 | Neumühlen/Övelgönne 19:56 → Landungsbrücken | Finkenwerder 19:45 | Ausfall (belastbar) | 1225 Flotte / 911 Korridor | ausgefallen | ✓ stimmt |
| 12 | 2026-12-04 | 62 | Neumühlen/Övelgönne 20:01 → Finkenwerder | Landungsbrücken 19:45 | Ausfall (belastbar) | 1225 Flotte / 911 Korridor | ausgefallen | ✓ stimmt |
| 13 | 2026-12-04 | 62 | Neumühlen/Övelgönne 20:26 → Landungsbrücken | Finkenwerder 20:15 | Ausfall (belastbar) | 1056 Flotte / 1031 Korridor | ausgefallen | ✓ stimmt |
| 14 | 2026-12-04 | 62 | Landungsbrücken 19:15 → Finkenwerder | Landungsbrücken 19:15 | Ausfall (belastbar) — Halt Neumühlen/Övelgönne ausgelassen | 959 Flotte / 1029 Korridor | ausgefallen | ✓ stimmt |
| 15 | 2026-12-04 | 62 | Landungsbrücken 19:45 → Finkenwerder | Landungsbrücken 19:45 | Ausfall (belastbar) | 1225 Flotte / 911 Korridor | ausgefallen | ✓ stimmt |
| 16 | 2026-12-04 | 62 | Neumühlen/Övelgönne 17:11 → Landungsbrücken | Finkenwerder 17:00 | Ausfall (belastbar) | 1572 Flotte / 1090 Korridor | ausgefallen | ✓ stimmt |
| 17 | 2026-12-04 | 62 | Neumühlen/Övelgönne 17:16 → Finkenwerder | Landungsbrücken 17:00 | Ausfall (belastbar) | 1572 Flotte / 1090 Korridor | ausgefallen | ✓ stimmt |
| 18 | 2026-12-04 | 64 | Rüschpark 07:37 → Teufelsbrück | Finkenwerder 07:31 | Ausfall (belastbar) | 1638 Flotte / 1006 Korridor | ausgefallen | ✓ stimmt |
| 19 | 2026-12-04 | 64 | Rüschpark 07:50 → Finkenwerder | Teufelsbrück 07:46 | Ausfall (belastbar) | 1502 Flotte / 1027 Korridor | ausgefallen | ✓ stimmt |
| 20 | 2026-12-03 | 62 | Neumühlen/Övelgönne 18:41 → Landungsbrücken | Finkenwerder 18:30 | Ausfall (belastbar) | 1241 Flotte / 1296 Korridor | ausgefallen | ✓ stimmt |

**20 von 20 Prüffällen stimmen.**

Die Vergleichsläufe (`vergleich_lokal.py`, 29.10.–06.12.2026) melden 17 von
20: Die Fälle 1–3 (14. und 16.10.) liegen vor ihrem Zeitraum und fehlen
dort. Bis Stufe 3 stimmten von den Fällen 11–20 nur acht (u. a. Fall 11
„zu früh“); in Stufe 4 vor Punkt 7 war Fall 14 noch „gefahren“ (siehe
`docs/STUFE4_METHODIK.md`).

Ab 29.10. sind die Meldungszahlen hoch, weil der lokale Empfänger hinzukommt.

„Flotte“ = AIS-Meldungen aller HADAG-Schiffe im Fenster ±15 min um die
Fahrt, „Korridor“ = davon im 500-m-Korridor der Linie. Gefordert sind
mindestens 5 bzw. 3; alle Fälle liegen weit darüber. Eine Empfangslücke
scheidet als Erklärung aus.

## Empfindlichkeit (Stand 03.12.2026, Stufe 3, Fälle 1–10)

Mit einem deutlich weiteren Fenster (±15 min symmetrisch, ohne Kategorie
„zu früh“; `--toleranz-fest --toleranz 15 --zu-frueh-max 0`) bleiben alle
zehn Fälle belastbare Ausfälle. Kein Schiff hat die Fahrten also verspätet
oder verfrüht erbracht; die Befunde hängen nicht an der Fenstergrenze.

## Was im Umfeld zu sehen ist (Fälle 1–10, Stand 03.12.2026)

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
* **Fall 14 (04.12., 62):** Das Schiff fuhr ab Landungsbrücken 19:15, ließ
  aber Neumühlen/Övelgönne ohne Anfahrt aus; die Fahrt zählt deshalb als
  Ausfall.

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
