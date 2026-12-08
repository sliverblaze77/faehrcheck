# Stufe 4: Halteerkennung für dichte Daten

Stand 08.12.2026.

## Anlass

Der lokale Empfänger in Finkenwerder liefert Meldungen alle paar Sekunden,
aisstream im Mittel etwa eine je Minute. Im Vergleich `aisstream` gegen
`positions_kombiniert` (29.10.–06.12.2026) wechselten 162 Fahrten von
„gefahren“ oder „zu früh abgelegt“ zu „Ausfall“, die meisten auf den
Linien 68, 72 und 62. Die
Einzelfälle zeigten drei Ursachen. Alle drei liegen an der Methode und
nicht am Betrieb.

1. **Vorbeifahrt als Halt.** Jede Meldung bis 200 m vor einem Anleger oder
   Liegeplatz begann einen Halt. Mit dichten Daten fällt fast jede
   Vorbeifahrt mit einer Meldung in einen solchen Kreis. Beispiel Oortkaten,
   01.11.2026: Der Betriebshof Fischmarkt liegt 310 m vom Anleger Altona und
   direkt an der Strecke. Die Durchfahrt um 10:13 beendete die Fahrt ab
   Landungsbrücken; die Soll-Fahrt 10:10 wurde zum Ausfall. Ebenso Kirchdorf
   (65): Eine einzelne Meldung bei Airbus und eine bei Rüschpark in voller
   Fahrt machten aus der Rückfahrt von Blankenese eine Leerfahrt.
2. **Ankunft zu früh gemessen.** Als Ankunft galt die erste Meldung im
   200-m-Kreis. Bei aisstream ist das meist schon eine Meldung am Anleger,
   bei dichten Daten die Einfahrt in den Kreis, ein bis zwei Minuten vor dem
   Anlegen. Beispiel 68 ab Airbus 15:52, 29.10.: Median −2,55 statt −1,5 min,
   also aus dem Fenster −2/+10 min gefallen.
3. **Ankunft statt Abfahrt an Zwischenhalten.** Der Fahrplan nennt je Halt
   eine Zeit, an Zwischenhalten praktisch die Abfahrt. Verglichen wurde mit
   der Ankunft des Schiffs. Mit genau gemessener Ankunft wirkt jede Fahrt um
   die Liegezeit zu früh (Neuland, 62 ab Landungsbrücken 10:25 am 01.11.:
   Median −2,04 min).

Der lokale Empfänger macht dagegen echte Halte sichtbar: Die Oortkaten liegt
am 01.11. von 10:27 bis 10:29 in Neumühlen still. aisstream hatte dort nur
eine Meldung bei 551 m.

## Was sich ändert (`ausfaelle_leerfahrten.py`)

| # | Änderung |
| --- | --- |
| 1 | Ankunft und Abfahrt eines Halts sind die erste und letzte **langsame** Meldung im Geofence: unter 3 kn, oder zwei aufeinanderfolgende Meldungen, zwischen denen das Schiff im Mittel langsamer als 3 kn war (ein kurzer Halt kann zwischen zwei Meldungen liegen). Gibt es keine langsame Meldung, gelten wie bisher die erste und letzte Meldung. |
| 2 | Ohne langsame Meldung und bei **lückenloser Beobachtung** (von der Meldung davor bis zur Meldung danach höchstens 45 s zwischen zwei Meldungen) ist es eine **Durchfahrt** und kein Halt. Ein Halt dauert mit Bremsen und Anfahren über eine Minute unter 3 kn; er wäre nicht unbemerkt geblieben. |
| 3 | Eine lückenlos beobachtete Durchfahrt ohne langsame Meldung, weiter als 150 m vom Anleger entfernt, belegt einen **ausgelassenen Halt**, auch ohne Zeitbilanz. Die Nähe-Regel bleibt vorrangig: Halte dürfen grundsätzlich ausgelassen werden, wenn niemand wartet; die Schiffsführer fahren an den Anleger heran, um zu sehen, ob jemand dort steht, und legen dann nicht an (Auskunft GQ). In den Daten etwa Rüschpark spät abends, mit 5 kn bis auf 16–45 m. Eine Anfahrt bis 150 m gilt deshalb als bedient. Eine Vorbeifahrt ohne Anfahrt (weiter als 150 m, ohne Abbremsen) bleibt ein Ausfall: Wer wartet, kommt nicht mit (Entscheidung GQ; Beispiel Hafencity 10.11. 17:38, Neumühlen in 189 m mit 9,9 kn). |
| 4 | Abgleich: Am Anfangs- und an Zwischenhalten wird die **Abfahrt** mit dem Fahrplan verglichen, am Endhalt die Ankunft (vorher an Zwischenhalten die Ankunft). |
| 5 | Koordinate **Neumühlen/Övelgönne** wie in `web/faehrinfo.py` (53.543468, 9.914235; vorher 53.54430, 9.91496). Die Schiffe liegen 131 m neben dem alten Wert (Median von 40 477 Stillstand-Meldungen des lokalen Empfängers). Mit dem alten Wert lag eine Anfahrt zum Nachsehen über 150 m (Altenwerder 22.11.: 64 m am Liegeplatz, 175 m am alten Wert) und galt als ausgelassener Halt. Teufelsbrück, Neuhof und Bubendey-Ufer sind in `faehrinfo.py` ebenfalls korrigiert, hier aber nicht übernommen: Die neue Teufelsbrück-Koordinate liegt näher am Fahrweg der 65 und erzeugte bei dünnen Daten Schein-Halte. |
| 6 | Fällt die zugeordnete Ist-Fahrt wegen eines ausgelassenen Halts heraus, wird die Soll-Fahrt einer anderen freien Ist-Fahrt im Fenster −2/+10 min zugeordnet, wenn ein anderes Schiff sie ohne ausgelassenen Halt erbracht hat. Beispiel 62 ab Finkenwerder 11:45 am 20.11.: Elbmeile legte 11:44:42 ab und fuhr an Neumühlen vorbei (Überführung), Oortkaten fuhr 11:46:17 die Linienfahrt mit Halt; zugeordnet war zuerst die zeitlich nähere Elbmeile. |
| 7 | **Zügige Durchfahrt:** Sind alle Meldungen im Umkreis und die Strecken von der Meldung davor bis zur Meldung danach mindestens 8 kn schnell, ist es eine Durchfahrt, auch über eine Meldungslücke (für einen Halt bliebe keine Zeit), und auch näher als 150 m: Eine Anfahrt zum Nachsehen braucht Abbremsen. An Neumühlen führt das Fahrwasser auf 70–150 m am Anleger vorbei; dort liegen Vorbeifahrten bei 8–13 kn, Anfahrten zum Nachsehen bei 5–7 kn (Altenwerder 22.11.: 6,9 kn in 73 m; Rüschpark spät abends 5 kn). Anlass Prüffall 14: Reeperbahn 04.12. um 19:29 in 150 m mit 12,2 kn an Neumühlen vorbei, danach 161 s ohne Meldung, um 19:32 918 m weiter mit 12,1 kn. Die einzelne Meldung im Kreis galt als Halt, die 62 ab Landungsbrücken 19:15 als gefahren. Ausnahme (Entscheidung GQ): Bis 50 m heran und dabei um mindestens 3 kn langsamer geworden gilt als Anfahrt (Altona 01.11. an Dockland: 12,3 → 8,3 kn, bis 11 m). |
| 8 | **Auslassbare Halte nur nach Anfahrt:** Altona, Dockland und Bubendey-Ufer dürfen ausgelassen werden, wenn das Schiff heranfährt und nachsieht, ob jemand wartet; eine zügige Vorbeifahrt (Punkt 7) lässt den Halt aus, die Fahrt ist ein Ausfall (Auskunft GQ). Nur bei lückenloser Beobachtung (≤ 45 s): Bei einer Meldung je Minute fällt das Abbremsen durch (Test: 40 Schein-Auslassungen an Bubendey-Ufer auf den ausgedünnten Daten). Testtage dicht: 5 Fahrten mehr Ausfall (vier 62 am 01.11. an Bubendey-Ufer, 72–111 m mit 8–13,5 kn; eine 61 am 20.11. an Dockland); bei dünnen Daten keine Änderung. |
| 9 | **Abweichung an der Abfahrt:** Die Zuordnung Soll/Ist (Fenster −2/+10 min, „zu früh“ bis −10 min) misst die Abweichung am ersten gemeinsamen Halt, in der Regel der Abfahrt am Anfangshalt, statt des Medians über alle Halte (Entscheidung GQ). Anlass: 16 Fahrten der 62, die mit aisstream „gefahren“, mit den kombinierten Daten „Ausfall“ waren; das Schiff fuhr mit allen Halten, sammelte aber unterwegs Verspätung (Reeperbahn 03.11. 13:45: ab Finkenwerder +9,0, Neumühlen +10,9, Landungsbrücken +12,0 min). Nebenwirkung: Wer am Anfangshalt mehr als 2 min zu früh ablegt, ist jetzt „zu früh abgelegt“, auch wenn er später im Plan liegt (62 dicht 0,9 % → 3,0 %, dünn 2,8 %). |
| 9a | **Abfahrt nach Meldungslücke:** Folgt auf die letzte Meldung am Anleger eine Lücke von 45 s bis 20 min, liegt die Abfahrt in einem Zeitfenster: frühestens die letzte Meldung am Anleger, spätestens die nächste Meldung minus Strecke bei 14 kn. Im Fahrplanvergleich zählt der Zeitpunkt im Fenster, der dem Fahrplan am nächsten liegt; „zu früh“ heißt also: auch die spätestmögliche Abfahrt lag mehr als 2 min vor dem Fahrplan. Deckt ein Fenster zwei Fahrplanzeiten ab, entscheidet die spätestmögliche Abfahrt (Altona 29.10., Airbus 17:59–18:07 für 18:00 und 18:07). Als Ist-Abfahrt ausgegeben wird die spätestmögliche. Die Zeitbilanz zwischen zwei Halten (welche Anleger dazwischen ausgelassen wurden) rechnet mit der letzten beobachteten Meldung. Zwei Zwischenstände auf dem Server zeigen, warum beides nötig ist: Mit der Obergrenze als Abfahrt auch in der Zeitbilanz galten bei aisstream allein Rüschpark und Neumühlen scheinbar als ausgelassen (139 bzw. 101 Fahrten). Mit der Obergrenze nur bei nächster Meldung ≤ 1 500 m und ≥ 5 kn kehrte der Scheinbefund „zu früh“ zurück (je rund 150 Fahrten der 62 und 64). Nötig für Punkt 9: Der lokale Empfänger sieht die Landungsbrücken schlecht; die Oortkaten meldete am 04.11. dort zuletzt 13:34, dann 13:47:12 in 319 m mit 12,8 kn. Ohne Rückrechnung galt die Fahrt als 11 min zu früh, die Soll-Fahrt als Ausfall (im Vergleich über 39 Tage 103 Fahrten der 62 „gefahren“ mit aisstream, „Ausfall“ kombiniert). Längere Lücken nicht: Tollerort 04.12. lag 17:28 an den Landungsbrücken und meldete erst 19:53 wieder, auf dem Weg zum Betriebshof. |
| 11 | **Linie 68, Beleg Teufelsbrück:** Airbus liegt im Empfangsschatten des lokalen Empfängers (Testtage: 3 375 Meldungen im 200-m-Umkreis, Teufelsbrück 26 708). Beispiel Neuland 29.10.: ab Teufelsbrück 12:44, 12:47 noch 335 m vor Airbus, 6 min keine Meldung, 12:57 wieder in Teufelsbrück — der Halt in Airbus fehlt, Hin- und Rückfahrt galten als Ausfall. Eine Soll-Fahrt ohne Treffer gilt als „gefahren (Beleg Teufelsbrück)“, wenn dort eine Abfahrt Richtung Airbus bzw. Ankunft aus Richtung Airbus im Fenster −2/+10 min beobachtet ist (jede beobachtete Fahrt einmal, nicht schon von einer Ist-Fahrt belegt; Vorschlag GQ). Vorprüfung: 413 von 430 gefahrenen 68-Fahrten in Teufelsbrück so belegt. Testtage dicht: 68 Ausfall 11,5 % → 8,2 % (16 Fahrten), dünn ebenfalls 8,2 %; andere Linien unverändert. |
| 10 | **Zu früh an Zwischenhalten:** Legt das zugeordnete Schiff an einem Zwischenhalt mehr als 2, höchstens 10 min vor dem Fahrplan ab, ist die Fahrt „zu früh abgelegt in <Halt>“ (Status `zu_frueh`, kein Ausfall). Nur auf der 62 in Neumühlen/Övelgönne, Finkenwerder und Landungsbrücken und auf der 64 an allen Halten (`ZU_FRUEH_HALTE`; Entscheidung GQ). An allen Halten aller Linien wären es auf den Testtagen 32 Fahrten gewesen, vor allem an den Bedarfshalten Altona und Bubendey-Ufer (2–3,5 min vor dem Fahrplan). So: 3 Fahrten dicht, 4 dünn, alle 62 in Neumühlen (−2,3 bis −4,0 min); 64 keine. |
| 12 | **Gesperrte Anleger:** Ein Halt, der während einer Sperrung ausgelassen wird, zählt nicht als Ausfall (Entscheidung GQ). Die Sperrzeiten stehen in `methodik/referenz/sperrungen.csv` (Anleger, von, bis, Quelle). Anlass: Im Vergleich über 39 Tage waren 94 Fahrten der 62 mit aisstream „gefahren“, kombiniert „Ausfall“; 35 davon wegen Dockland, 31 am 23./24.11. Die übrigen sind gewollt: 40 zügige Vorbeifahrten an Bubendey-Ufer, die nur die dichten Daten belegen können, und Abfahrten mehr als 10 min nach Plan, die aisstream wegen des Zeitfensters (Punkt 9a) noch als pünktlich gelten lässt. |

Abschalten für Vergleiche: `--halte-alt`. Die Kopfzeile der Tagesausgabe
zeigt „Halte Stufe 4: an/aus“. Der R-Nachbau (`methodik/R/02_halte_erkennen.R`,
`halte_bilden(stufe4 = TRUE)`) rechnet dieselben Halte, auf Testdaten Halt
für Halt identisch.

## Test mit Daten des lokalen Empfängers

Vier Tage (29.10., 01.11., 04.11., 10.11.2026), alle Linien, 2 086
Soll-Fahrten. „dicht“ sind die Meldungen des lokalen Empfängers, „dünn“
dieselben auf eine Meldung je Schiff und Minute ausgedünnt, also etwa so
dicht wie aisstream. Da die Testdaten nur vom lokalen Empfänger stammen,
sind die Quoten der östlichen Linien (72, 73, 75) nicht aussagekräftig.
Entscheidend ist die Übereinstimmung von dicht und dünn.

| | Bewertungen dicht ≠ dünn |
| --- | ---: |
| bis Stufe 3 | 91 |
| Stufe 4 bis Punkt 6 | 28 |
| Stufe 4 bis Punkt 7 | 25 |
| Stufe 4 bis Punkt 8 | 29 |
| Stufe 4 bis Punkt 9 | 27 |
| Stufe 4 bis Punkt 10 | 28 |
| Stufe 4 bis Punkt 9a | 34 |
| **Stufe 4** | **24** |

| Linie 62 | Ausfall | zu früh |
| --- | ---: | ---: |
| bis Stufe 3, dünn | 8,9 % | 3,0 % |
| bis Stufe 3, dicht | 8,9 % | 10,4 % |
| Stufe 4, dünn | 8,5 % | 0,8 % |
| Stufe 4, dicht | 9,1 % | 0,8 % |

Bei dünnen Daten ändert Stufe 4 wenig (46 von 2 086 Bewertungen, vor allem
„zu früh“ → „gefahren“ durch Punkt 4). Bei dichten Daten verschwindet der
Scheinbefund „zu früh abgelegt“.

## Prüffälle 11–20 (03./04.12.2026)

Gerechnet mit den Daten des lokalen Empfängers allein: Mit Punkt 7 stimmen
alle zehn, vorher neun (Fall 14 „gefahren“, siehe Punkt 7); bis Stufe 3
acht (Fall 11 „zu früh“). Punkt 7 ändert an den Testtagen sonst vor allem
Zuordnungen zwischen 72 und 73 (dasselbe Schiff) und einzelne Fahrten der
65; auf der 62 wird z. B. 04.12. ab Landungsbrücken 21:15 zum Ausfall
(Altenwerder fuhr 21:16–21:25 mit 9–11 kn ohne Halt an Altona, Dockland
und Neumühlen vorbei; vorher „zu früh“).

## Website

Seit 08.12.2026 rechnet die Website mit Stufe 4 und den kombinierten Daten
(`web/nacht_auswertung.sh`: `HALTE=stufe4`, `TABELLE=positions_kombiniert`;
Freigabe GQ nach Vergleichslauf stufe4g, 17 von 20 Prüffällen). Zurück
zum alten Stand mit `HALTE=alt` bzw. `TABELLE=positions`.

Prüfen auf dem Server:

```bash
nohup nice ./venv/bin/python vergleich_lokal.py --von 2026-10-29 --bis 2026-12-06 \
    --ziel auswertung_vergleich_stufe4 > vergleich_stufe4.log 2>&1 &
```

Verglichen mit `auswertung_vergleich_lokal/` (bis Stufe 3) zeigt das, was
Stufe 4 auf der Website ändert (`aisstream`) und was danach der lokale
Empfänger bringt (`kombiniert`).

## Offen

- Prüffälle und der Vergleich `vergleich_lokal.py` müssen auf dem Server mit
  den echten Daten (aisstream und lokal) neu laufen, bevor die Website auf
  Stufe 4 oder auf `positions_kombiniert` umgestellt wird.
- `linienzuordnung.py` (Linieneinsatz, Rangliste) und `web/faehrinfo.py`
  (Live-Auskunft) haben eigene Halteerkennungen und sind nicht angepasst.
- Ist eine Soll-Fahrt keinem Schiff zugeordnet, darf `ausgelassener_halt`
  als Begründung eine Leerfahrt eines anderen Schiffs heranziehen. Das hat
  im Vergleich irreführende Begründungen erzeugt („Halt Neumühlen
  ausgelassen“ für eine nicht gefundene Fahrt).
