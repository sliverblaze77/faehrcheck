# Stufe 3: Zeitfenster −2/+10 min, weitere auslassbare Halte, keine Leerfahrten

Stand 02.12.2026, Vorgabe GQ.

## Was sich ändert

| # | Skript | Änderung | Vergleich mit altem Stand |
| --- | --- | --- | --- |
| 1 | `ausfaelle_leerfahrten.py` | Zeitfenster Soll/Ist: höchstens 2 min zu früh, höchstens 10 min zu spät (Median der Abweichungen an allen gemeinsamen Halten; positiv = Verspätung). Ersetzt Stufe 2, Änderung 2 (halber Takt, symmetrisch). Gilt auch für „Fahrt liegt in der Zukunft“ und die letzte Fahrt zum Liegeplatz. | `--toleranz-fest --toleranz 7.5` (≈ Stufe 2 für 62/64) |
| 2 | `ausfaelle_leerfahrten.py`, `web/faehrinfo.py` | Auslassbar sind neben Bubendey-Ufer auch Dockland und Altona (Fischmarkt). Eine Fahrt, die nur diese Halte auslässt, gilt als gefahren. | `--auslassbar-alt` |
| 3 | `ausfaelle_leerfahrten.py`, `web/importiere_auswertung.py`, `web/quoten_berechnen.py` | Leerfahrten werden nicht mehr betrachtet: keine `leerfahrten_<datum>.csv` und `zusammenhang_<datum>.csv` mehr, kein Import, keine Kennzahlen `leer_tag`/`leer_100`. Intern erkennt das Skript Fahrten ohne Fahrgäste weiter, weil sie ausgelassene Halte und Fahrten über den Liegeplatz belegen. | – |

| 4 | `ausfaelle_leerfahrten.py`, `web/quoten_berechnen.py`, `web/app.py`, Seite | Eigene Kategorie **„zu früh abgelegt“**: Fahrten, die mehr als 2, höchstens 10 min vor dem Soll ablegen (unter den sonst nicht zugeordneten Ist-Fahrten), bekommen Status `zu_frueh`. Kein Ausfall; die Seite zeigt den Anteil unter der Ausfallquote. Die Fahrzeit zählt in Linieneinsatz und Rangliste mit. | `--zu-frueh-max 0` |

Optionen: `--frueh` (Standard 2), `--spaet` (Standard 10), `--zu-frueh-max` (Standard 10).

## Auswirkung (Testdaten 10.–16.11.2026, nur auswertbare Fahrten)

| Variante | 62 Ausfall | 62 zu früh | 64 Ausfall | 64 zu früh |
| --- | --- | --- | --- | --- |
| Stufe 2 (±7,5 min, nur Bubendey-Ufer auslassbar) | 9,1 % | – | 5,4 % | – |
| −2/+10 ohne eigene Kategorie | 10,1 % | – | 10,4 % | – |
| **Stufe 3 mit „zu früh abgelegt“** | **8,1 %** | **2,1 %** | **4,7 %** | **5,7 %** |

Ohne eigene Kategorie verdoppelt das Fenster −2/+10 die Quote der 64: Laut
AIS legten in dieser Woche 140 von 591 gefahrenen 64-Fahrten mehr als
2 min vor Fahrplan ab. Gemessen wird das Verlassen des 200-m-Kreises um den
Anleger; das liegt nach dem Ablegen, die frühen Abfahrten sind also
wahrscheinlich echt. Mit der Kategorie „zu früh abgelegt“ fallen sie aus
der Ausfallquote heraus und werden getrennt ausgewiesen.

## Einspielen

Nach dem Einspielen den ganzen Zeitraum neu rechnen, sonst mischen sich alte
und neue Methode in den Quoten:

```bash
nohup web/nacht_auswertung.sh 2026-09-03 $(date -d yesterday +%F) > neuberechnung_stufe3.log 2>&1 &
```

Danach enthält die Tabelle `leerfahrten` keine Einträge mehr für den
neu gerechneten Zeitraum.
