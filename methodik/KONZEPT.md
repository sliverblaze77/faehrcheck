# faehrcheck.de — Methodik der Auswertungen

Stand: 3. Dezember 2026 (Methodenstand „Stufe 3“). Dieses Dokument und der
Ordner `methodik/` machen die Zahlen auf faehrcheck.de nachprüfbar: was
gemessen wird, nach welchen Regeln, mit welchem Code — und wie man es mit
eigenen Mitteln (R oder Python) nachrechnet.

---

## 1. Worum es geht

Das Projekt dokumentiert die **Angebotsqualität der HADAG-Elbfähren** mit
Schwerpunkt Finkenwerder. Gemessen wird, welche Fahrten laut Fahrplan
stattfinden sollten und welche tatsächlich gefahren wurden.

Die Website **faehrcheck.de** zeigt:

| Bereich | Grundlage | Abschnitt |
| --- | --- | --- |
| Nächste Fähre ab Finkenwerder, weitere Schiffe im Umlauf, andere Linien | Live-Positionen, letzte 45 min | – (keine Statistik) |
| Schiffe außer Dienst (Betriebshof, Liegeplatz, Werft) | letzte Position je Schiff | 5 |
| Ausfallquote 62 und 64 mit 95-%-Intervall, Anteil „zu früh abgelegt“ | nächtliche Auswertung | 6, 7 |
| Ausfallquote je Kalenderwoche (62, 64) | nächtliche Auswertung | 7 |
| Heatmap Wochentag × Stunde (62, 64) | nächtliche Auswertung | 7 |
| Linieneinsatz je Schiff, Rangliste der Einsatzzeiten | nächtliche Auswertung | 7 |

Quoten gibt es **nur für die Linien 62 und 64**: Für die übrigen Linien
reicht die AIS-Abdeckung über aisstream.io noch nicht, solange der lokale
Empfänger in Finkenwerder nicht an den Server liefert. Die Seite zeigt
**keine absoluten Zahlen** von Ausfällen, nur Quoten.

Leitprinzip ist **methodische Ehrlichkeit**: Was ein Artefakt lückenhaften
AIS-Empfangs sein könnte, wird als „unklar“ ausgewiesen, nicht als Befund.
Die Angaben sind nicht von der HADAG bestätigt.

---

## 2. Systemüberblick

```
aisstream.io (WebSocket, AIS-Positionsmeldungen)
        │
        ▼
hadag_ais_tracker.py ── systemd-Dienst "hadag-tracker" (Python, Watchdog)
        │
        ▼
hadag_ais.sqlite ── Tabelle positions ── tägliches Backup (backup_hadag.sh)
        │
        │   + HVV-GTFS ──► gtfs_faehre_filter.py ──► gtfs/faehre_fahrplan.csv
        │   + Aushang F68 ──► fahrplan_68_erzeugen.py ──► fahrplan_68.csv
        ▼
ausfaelle_leerfahrten.py  (je Tag; web/nacht_auswertung.sh, Cron 3:20 Uhr)
        │
        ▼
auswertung/abgleich_<datum>.csv, ausfaelle_<datum>.csv
        │
        ├──► pendel_68.py            (Gegenprobe 68)
        ▼
web/importiere_auswertung.py ──► web/faehrinfo.sqlite (abgleich)
web/quoten_berechnen.py      ──► web/faehrinfo.sqlite (tag_laufzeit, quoten, verlauf)
        │
        ▼
web/app.py (FastAPI, uvicorn, hinter nginx) ──► faehrcheck.de
```

Alle Ausgaben in **Ortszeit (Europe/Berlin)**; in der Datenbank steht UTC.
Ein Verkehrstag reicht bis 3:00 Uhr des Folgetags.

---

## 3. Datenquellen

| Quelle | Inhalt | Besonderheiten |
| --- | --- | --- |
| **aisstream.io** | Positionsmeldungen (Lage, Fahrt über Grund, Kurs) der 28 HADAG-Schiffe in einer Box um den Hafen | Empfang **lückenhaft**: nur ein Teil der ausgesendeten Meldungen kommt an; schwankt nach Tageszeit und Ort. Vor Einbau des Watchdogs mehrwöchiger Totalausfall. |
| **Lokaler AIS-Empfänger** Finkenwerder | dieselben Meldungen, vollständiger, alle paar Sekunden; deckt vor allem den Westen ab | liefert seit 07.12.2026 in die Tabelle `positions_lokal`, ältere Daten ab 28.10.2026 nachgetragen (`docs/LOKAL_NACHTRAG.md`). Die Website rechnet noch nur mit aisstream; `--tabelle positions_kombiniert` nimmt beide Quellen (`vergleich_lokal.py`) |
| **HVV-GTFS** | Soll-Fahrplan aller Fährlinien inkl. Kalender (`calendar.txt`, `calendar_dates.txt`) | Lizenz dl-de/by-2-0, Hamburger Verkehrsverbund GmbH. Linie **68 fehlt**. Haltestellen mit Zusatz „(Fähre)“ sind oft Bushaltestellen. Bleckede/Darchau (5160/5170) sind Fremdlinien. |
| **Aushang F68** | Fahrplan Teufelsbrück–Airbus, abgetippt in `fahrplan_68_erzeugen.py` | Sommer 30.03.–01.11.2026, Winter 02.11.–11.12.2026 |
| **Flottenliste** | MMSI → Schiffsname (`HADAG_FLEET` in `hadag_ais_tracker.py`, Kopie in `referenz/flotte.csv`) | Auswertungen arbeiten mit dem Namen aus der MMSI, nicht mit dem gespeicherten AIS-Namen |

---

## 4. Datenmodell

### 4.1 `hadag_ais.sqlite` — Rohdaten

Tabelle `positions`, eine Zeile je empfangener Meldung:

| Spalte | Bedeutung |
| --- | --- |
| `mmsi` | Schiffskennung |
| `ship_name` | Name (ältere Zeilen ggf. in AIS-Schreibweise; die Methode nimmt den Namen über die MMSI) |
| `ts_utc` | UTC, Text, z. B. `2026-07-29 07:30:34.049772712 +0000 UTC` |
| `lat`, `lon` | Position |
| `sog` | Fahrt über Grund in Knoten |
| `cog`, `heading`, `nav_status` | Kurs, Vorausrichtung, AIS-Navigationsstatus |
| `raw_json` | Originalnachricht (nicht für Auswertungen laden) |

Index auf `(mmsi, ts_utc)`. Zeitraumfilter funktionieren als Textvergleich
auf `ts_utc`.

### 4.2 Fahrplandateien

`gtfs/faehre_fahrplan.csv` und `fahrplan_68.csv`, je Zeile ein Halt einer
Fahrt: `linie, trip_id, service_id, richtung, stop_sequence, haltestelle,
stop_id, ankunft, abfahrt` — Zeiten im GTFS-Format, auch über 24:00.

### 4.3 Tagesergebnisse (`auswertung/`, Trennzeichen `;`)

| Datei | Inhalt |
| --- | --- |
| `abgleich_<datum>.csv` | **jede** Soll-Fahrt: `linie, trip_id, soll_ab, von, nach, fahrtziel, status, ist_ab, schiff, bewertung`. `status` = `gefahren`, `zu_frueh`, `ausgefallen` oder `unbekannt`. |
| `ausfaelle_<datum>.csv` | nur nicht wiedergefundene Soll-Fahrten, mit Belegen: `ais_meldungen_im_fenster` (Flotte ±15 min), `meldungen_im_korridor` |
| `ausgabe_<datum>.txt` | Konsolenausgabe des Laufs |

### 4.4 `web/faehrinfo.sqlite` — Grundlage der Website

| Tabelle | Inhalt |
| --- | --- |
| `abgleich` | `datum, linie, soll_zeit, trip_id, richtung, ist_zeit, schiff, status, art, soll_min, bewertung` — wie oben, plus **Soll-Fahrzeit in Minuten** |
| `tag_laufzeit` | Tracker-Laufzeit je Tag, `auswertbar` (0/1), Grund |
| `quoten` | veröffentlichte Kennzahlen: `kennzahl, linie, zeitraum (gesamt/fenster), tage, genug, wert, ki_unten, ki_oben, spanne_unklar, soll` |
| `verlauf` | Ausfallquote je ISO-Woche mit Intervall |
| `pendel_68` | Gegenprobe 68 je Tag |

---

## 5. Domänenmodell: Linien, Anleger, Liegeorte

Diese Regeln stammen aus Ortskenntnis und haben frühere Fehlannahmen
korrigiert. Sie sind in der Methode verbaut.

**Linien** (Verläufe: `referenz/linien.csv`; maßgeblich sind die
Haltefolgen aus dem Fahrplan)

- **62**: Landungsbrücken – Altona (Fischmarkt) – Dockland – Neumühlen/Övelgönne
  – Bubendey-Ufer – Finkenwerder; bedient außerdem die Achse Finkenwerder –
  Rüschpark – Teufelsbrück (teils über Airbus).
- **64**: Finkenwerder – Rüschpark – Teufelsbrück, immer über Rüschpark.
- **68**: Teufelsbrück – Airbus, Mo–Fr, nicht im GTFS. Airbus liegt im
  Empfangsschatten des lokalen Empfängers (vier Testtage: 3 375 Meldungen
  im 200-m-Umkreis gegenüber 26 708 in Teufelsbrück). Fehlt der Halt in
  Airbus, fehlen Hin- und Rückfahrt. Ab Stufe 4 belegt deshalb eine in
  Teufelsbrück beobachtete Abfahrt Richtung Airbus bzw. Ankunft von dort
  (Fenster −2/+10 min, jede Fahrt einmal) eine sonst nicht gefundene
  Soll-Fahrt: „gefahren (Beleg Teufelsbrück)“ (Vorschlag GQ 12/2026).
  Richtung Airbus heißt: auf der Airbus-Hälfte des Korridors (höchstens
  350 m neben der Verbindungslinie), damit zählen Fahrten der 64 nach
  Rüschpark nicht.
- **61** und **62** teilen Anleger (Landungsbrücken, Altona, Dockland) und
  werden strikt getrennt. **66** verkehrt nicht mehr.

**Anleger** (`referenz/anleger.csv`, Koordinaten aus HVV-GTFS `stops.txt`)

- **Auslassbar** sind **Bubendey-Ufer, Dockland und Altona (Fischmarkt)**
  (seit Stufe 3). Eine Fahrt, die nur solche Halte auslässt, gilt als
  gefahren — ab Stufe 4 nur nach einer Anfahrt (Schritt 5): Eine lückenlos
  beobachtete zügige Vorbeifahrt lässt auch einen auslassbaren Halt aus.
  Alle anderen Halte müssen bedient werden.
- **Gesperrte Anleger** (`methodik/referenz/sperrungen.csv`: Anleger,
  Zeitraum, Quelle): Ein Halt, der in der Sperrzeit ausgelassen wird, ist
  kein Ausfall (Entscheidung GQ, 12/2026). Anlass: Dockland wurde am
  23./24.11.2026 fast durchgehend zügig passiert.
- **Finkenwerder**: maßgeblich ist der Fähranleger (53.536444, 9.878914),
  nicht die GTFS-Bushaltestelle 134 m landeinwärts. Schiffe pendeln dort
  zwischen Park- und Anlegeposition → ein Aufenthalt kann als zwei Halte
  erscheinen (wird zusammengefasst).
- Landungsbrücken Brücke 1–3 gelten als ein Anleger. Waltershof und
  Bubendey-Ufer sind verschiedene Anleger.
- Liegeplätze der Auswertung (Betriebshof Fischmarkt, Liegeplatz Südost,
  Finkenwerder Süd, Finkenwerder West) sind keine Fahrgastanleger.

**Liegeorte für „Schiffe außer Dienst“** (`referenz/liegeorte.csv`, im Code
`LIEGEORTE` in `web/flotte.py`): Betriebshof, Werft Finkenwerder, Werft
Oortkaten, die Liegeplätze Finkenwerder West, Theater am Hafen,
Sandtorhöft, Veddel, Steinwerder, Kleiner Grasbrook und Steendieckkanal.
Maßgeblich ist die letzte Meldung je Schiff (bis 60 Tage zurück). Ein
Schiff gilt als außer Dienst, wenn es an einem dieser Orte still liegt
(< Stopp-Geschwindigkeit) oder wenn seine letzte Meldung älter als 45 min
ist; dann ordnet die letzte Position es einem Liegeort, einem
Fahrgastanleger oder „sonstige“ zu.

**Betrieb**

- Schiffswechsel nur in Teufelsbrück, Finkenwerder oder Landungsbrücken
  (anderswo nur bei Defekt).
- Die letzte Fahrt des Tages, die an einem Liegeplatz neben dem Ziel endet,
  gilt als **erbracht**.
- Die *Rafiki* ist nicht im Hafen unterwegs und gehört nicht in die
  Einsatzverteilung.

---

## 6. Methode je Tag (`ausfaelle_leerfahrten.py`)

Der Dateiname stammt aus der Zeit, als auch Leerfahrten ausgewertet wurden.
Seit Stufe 3 (12/2026) werden **Leerfahrten nicht mehr betrachtet**; intern
erkennt das Skript Fahrten ohne Fahrgastbetrieb weiter, weil sie
ausgelassene Halte und Fahrten über den Liegeplatz belegen.

1. **Geofence:** Jede Meldung wird dem nächstgelegenen Anleger/Liegeplatz
   innerhalb **200 m** zugeordnet, sonst „freie Strecke“.
2. **Halte:** Aufeinanderfolgende Meldungen am selben Ort = ein Halt.
   Ankunft und Abfahrt sind die erste und letzte **langsame** Meldung im
   Geofence (unter **3 kn**, auch gemittelt zwischen zwei aufeinander
   folgenden Meldungen); gibt es keine, die erste und letzte Meldung
   überhaupt. Ohne langsame Meldung und bei lückenloser Beobachtung (von
   der Meldung davor bis zur Meldung danach höchstens **45 s** zwischen
   zwei Meldungen) ist es **kein Halt, sondern eine Durchfahrt**; ebenso,
   wenn jede Meldung im Kreis und jede Strecke von der Meldung davor bis
   zur Meldung danach mindestens **8 kn** schnell war (**zügig**: dann
   reicht auch eine Meldungslücke nicht für einen Halt). Folgt auf die
   letzte Meldung am Anleger eine Lücke von 45 s bis 20 min, liegt die
   Abfahrt in einem **Zeitfenster**: frühestens die letzte Meldung,
   spätestens die nächste Meldung minus Strecke bei **14 kn** (Oortkaten
   04.11.: letzte Meldung an den Landungsbrücken 13:34, nächste 13:47:12
   in 319 m — Fenster 13:34–13:46). Der Fahrplanvergleich nimmt den
   Zeitpunkt im Fenster, der dem Fahrplan am nächsten liegt; die
   Zeitbilanz zwischen zwei Halten die letzte beobachtete Meldung (R:
   `abfahrt` beobachtet, `abfahrt_spaetestens` Ende des Fensters). Gleicher
   Ort mit Lücke ≤ 12 min wird zusammengefasst (Finkenwerder-Pendeln).
   Begründung (Stufe 4, `docs/STUFE4_METHODIK.md`): Bei dichten Daten fällt
   fast jede Vorbeifahrt mit einer Meldung in einen 200-m-Kreis, und die
   erste Meldung im Kreis liegt ein bis zwei Minuten vor dem Anlegen. Bei
   dünnen Daten (aisstream) ändert sich wenig.
3. **Liniennetz aus dem Fahrplan:** Zulässige Fahrgastverbindungen werden
   aus den Haltefolgen des Fahrplans abgeleitet, nicht fest verdrahtet.
   Zwischen zwei Halten dürfen nur auslassbare oder im Geofence nicht
   abgebildete Halte liegen.
4. **Ist-Fahrten bilden:** Abschnitte zwischen zwei Halten werden zu
   Ist-Fahrten verkettet. Verworfen: Lücken > 60 min, Sprünge > 18 kn.
5. **Nicht empfangener Zwischenhalt — Zeitbilanz:** Liegt laut Fahrplan ein
   Halt dazwischen, wird zwischen den Meldungen interpoliert: Reicht die
   Zeit für den Umweg über den Anleger plus Halt?
   - Reserve ≥ **+45 s** → Halt gilt als bedient (nur nicht empfangen)
   - Reserve ≤ **−60 s** → Halt **nachweislich ausgelassen** → Soll-Fahrt
     zählt als Ausfall (außer bei auslassbaren Halten)
   - dazwischen → grenzwertig, ohne Ausfall gewertet
   - Eine Meldung ≤ 150 m am Anleger oder < 5 kn im 250-m-Umkreis gilt als
     Haltbeleg.
   - Ist die Vorbeifahrt im 250-m-Umkreis lückenlos beobachtet (≤ 45 s
     zwischen zwei Meldungen) und nirgends langsam, und kam das Schiff dem
     Anleger nicht näher als 150 m, ist der Halt **nachweislich
     ausgelassen**, auch ohne Zeitbilanz. Ebenso bei einer **zügigen**
     Vorbeifahrt (Schritt 2: alles ≥ 8 kn), auch näher als 150 m.
   - Halte dürfen grundsätzlich ausgelassen werden, wenn niemand wartet.
     Die Schiffsführer fahren dann an den Anleger heran, um zu sehen, ob
     jemand dort steht, und legen nicht an (Auskunft GQ, 12/2026; in den
     Daten etwa Rüschpark spät abends: mit 5 kn bis auf 16–45 m heran).
     Eine solche Anfahrt bis 150 m gilt deshalb als **bedient**, auch ohne
     Anlegen. Fährt das Schiff dagegen nicht heran (weiter als 150 m, ohne
     abzubremsen), hätte niemand zusteigen können: Der Halt ist ausgelassen,
     die Soll-Fahrt zählt als Ausfall (Entscheidung GQ, 12/2026).
   - Eine Anfahrt braucht Abbremsen unter 8 kn. Das Fahrwasser führt an
     Neumühlen auf 70–150 m am Anleger vorbei; Vorbeifahrten liegen dort
     bei 8–13 kn, Anfahrten zum Nachsehen bei 5–7 kn (Altenwerder 22.11.:
     6,9 kn in 73 m). Wer zügig vorbeifährt, hat nicht nachgesehen (Prüffall
     14: Reeperbahn 04.12. 19:29, 150 m mit 12,2 kn). Als Anfahrt gilt
     auch: bis **50 m** heran und dabei um mindestens **3 kn** langsamer
     geworden (Altona 01.11. an Dockland: von 12,3 auf 8,3 kn, bis 11 m;
     Entscheidung GQ, 12/2026).
   - Das gilt auch für **auslassbare Halte** (Altona, Dockland,
     Bubendey-Ufer): Auslassen ist nur nach einer Anfahrt in Ordnung. Eine
     zügige Vorbeifahrt ohne Anfahrt ist ein ausgelassener Halt, die
     Soll-Fahrt ein Ausfall (Auskunft GQ, 12/2026). Hier nur bei lückenloser
     Beobachtung (≤ 45 s): Bei einer Meldung je Minute fällt das kurze
     Abbremsen zum Nachsehen durch, im Test entstanden so rund 40
     Schein-Auslassungen an Bubendey-Ufer an vier Tagen.
6. **Soll/Ist-Abgleich:** Jede Soll-Fahrt bekommt höchstens eine Ist-Fahrt.
   Verglichen wird ab Stufe 4 die **Abweichung am ersten gemeinsamen
   Halt**, in der Regel die Abfahrt am Anfangshalt der Soll-Fahrt
   (positiv = verspätet; Sicht des Fahrgasts am Abfahrtsanleger,
   Entscheidung GQ 12/2026). Vorher war es der Median der Abweichung
   an allen gemeinsamen Halten; bei dichten Daten zählte damit eine Fahrt,
   die unterwegs Verspätung sammelt, als Ausfall (Kehrwieder 21.11., 62
   ab Finkenwerder 12:45: ab +6,2 min, Neumühlen +10,8, an Landungsbrücken
   +10,3). Der Fahrplan nennt je Halt eine Zeit;
   verglichen wird am Anfangs- und an Zwischenhalten die Abfahrt, am
   Endhalt die Ankunft (bis Stufe 3: an Zwischenhalten die Ankunft).
   Lässt die zugeordnete Ist-Fahrt einen Halt nachweislich aus, wird die
   Soll-Fahrt einer anderen freien Ist-Fahrt im Fenster zugeordnet, wenn
   ein anderes Schiff sie ohne ausgelassenen Halt erbracht hat (Stufe 4;
   zwei Schiffe legen gelegentlich kurz nacheinander ab, eines davon zur
   Überführung). Zugeordnet wird nur im Fenster
   **höchstens 2 min zu früh, höchstens 10 min zu spät**. Fremde Halte
   schließen eine Zuordnung aus (61/62-Verwechslung).
7. **Zu früh abgelegt:** Unter den danach noch nicht zugeordneten
   Ist-Fahrten bekommt eine Soll-Fahrt, deren Ist-Fahrt **mehr als 2,
   höchstens 10 min vor dem Soll** ablegte, den Status `zu_frueh`. Sie ist
   **kein Ausfall** und wird getrennt ausgewiesen. Gemessen wird die letzte
   langsame Meldung am Anleger (ohne langsame Meldung das Verlassen des
   200-m-Kreises); beides liegt nach dem Ablegen — eine frühe Abfahrt ist
   also eher noch früher gewesen.
   Ab Stufe 4 gilt das auch an **Zwischenhalten**, auf der **62** in
   Neumühlen/Övelgönne, Finkenwerder und Landungsbrücken, auf der **64**
   an allen Halten (nicht am Endhalt; Entscheidung GQ 12/2026): Legt ein
   zugeordnetes Schiff dort mehr als 2, höchstens 10 min zu früh ab, ist
   die Fahrt ebenfalls `zu_frueh` („zu früh abgelegt in
   Neumühlen/Övelgönne (−3,0 min)“). Die Bedarfshalte der 62 zählen
   nicht: Dort sind die Schiffe oft 2–3 min vor dem Fahrplan. Mit dünnen
   Daten greift die Regel seltener (Abfahrt an Zwischenhalten ungenau,
   eher zu spät gemessen).
8. **Bewertung nicht gefundener Fahrten** (`status` `ausgefallen` oder
   `unbekannt`):
   - **Ausfall (belastbar):** mindestens **5 Flottenmeldungen** im Fenster
     ±15 min **und** mindestens **3 Meldungen im Korridor der Linie**
     (500 m neben der Linie über die Anleger, Soll ab −15 min bis Soll an
     +15 min) **und** keine flottenweite Funkstille > 30 min in höchstens
     30 min Abstand — oder ein Halt wurde nachweislich ausgelassen.
   - **unklar (Tracker-Lücke)**, **unklar (kein Empfang im
     Linienkorridor)**, **unklar (AIS-Lücke)**: eine Bedingung fehlt.
   - **unklar (kein 68-Betrieb erkennbar):** keine einzige 68-Fahrt am Tag →
     vermutlich Airbus-Schließtag.
   - **unklar (Liegeplatz):** Fahrt beginnt/endet am Liegeplatz statt am
     Anleger.
   - **Fahrt liegt in der Zukunft:** nach Ende des Verkehrstags; zählt nicht.

Alle Schwellen sind Aufrufoptionen (`--frueh`, `--spaet`, `--zu-frueh-max`,
`--min-meldungen`, `--min-korridor`, `--korridor`, `--tracker-luecke`,
`--radius`, `--nah`). Für Vorher-nachher-Vergleiche lässt sich jede
Methodenänderung einzeln abschalten (`--toleranz-fest`, `--auslassbar-alt`,
`--alt-belastbar`, `--namen-roh`, `--bezug-jetzt`, `--halte-alt`); die
Geschichte steht in `docs/STUFE1_QUOTEN.md`, `docs/STUFE2_METHODIK.md`,
`docs/STUFE3_METHODIK.md`, `docs/STUFE4_METHODIK.md`. Die Datenquelle wählt
`--tabelle positions | positions_kombiniert`.

---

## 7. Kennzahlen der Website (`web/quoten_berechnen.py`, `web/app.py`)

**Auswertbare Tage.** Tracker-Laufzeit im Betriebsfenster 5–24 Uhr
Ortszeit: Jede flottenweite Funkstille von mehr als 30 min zählt ganz als
Ausfall. Auswertbar ist ein Tag mit **Laufzeit ≥ 95 %**. Der 25.10.2026
(Zeitumstellung) ist ausgenommen. Alle Kennzahlen nutzen nur auswertbare
Tage.

**Ausfallquote** je Linie = Fahrten mit Bewertung „Ausfall …“ / alle
Soll-Fahrten (ohne „Fahrt liegt in der Zukunft“). Unklare Fahrten bleiben
im Nenner; `spanne_unklar` zeigt die Quote, wenn alle unklaren Fahrten
Ausfälle wären (Obergrenze).

**Zu früh abgelegt** = Fahrten mit Status `zu_frueh` / alle Soll-Fahrten.

**Intervall:** 95-%-Intervall per **Tages-Bootstrap** — Tage mit
Zurücklegen ziehen (so viele wie Tage im Zeitraum), Quote der Stichprobe
(Summe Ausfälle / Summe Soll), 2000-mal, fester Seed 20261020;
2,5- und 97,5-%-Quantil (Typ 7 wie R). Tage als Einheit, weil Ausfälle
innerhalb eines Tages zusammenhängen (ein fehlendes Schiff trifft viele
Fahrten).

**Zeiträume:** gesamt und die letzten 28 Tage. Unter **10 auswertbaren
Tagen** keine Quote.

**Wochenverlauf:** dieselbe Quote je ISO-Kalenderwoche; eine Woche braucht
mindestens 4 auswertbare Tage.

**Heatmap:** Ausfallquote je Wochentag × Stunde der Soll-Abfahrt, Linien 62
und 64, Gesamtzeitraum; unter 20 Soll-Fahrten je Feld keine Quote. Eine
Fahrt nach Mitternacht gehört zum Wochentag des Verkehrstags.

**Linieneinsatz und Einsatzzeiten:** Gewicht jeder gefahrenen (auch zu früh
abgelegten) Fahrplanfahrt ist ihre **Soll-Fahrzeit**, nicht die Zahl der
Fahrten — Soll statt AIS-Zeit, weil bei Empfangslücken Anfang und Ende
fehlen. Die Rangliste summiert diese Fahrzeit je Schiff über alle Linien
und zeigt auch Schiffe ohne Einsatz im Zeitraum.

---

## 8. Datenqualität und Grenzen

- Der Empfang über aisstream.io ist dünn und schwankt. Eine fehlende Fahrt
  ist kein Ausfall, solange eine Empfangslücke sie erklären könnte (Abschnitt
  6, Punkt 8).
- Die Halteerkennung hängt von der Meldedichte ab. Stufe 4 macht sie für
  dichte und dünne Daten vergleichbar: Auf Testdaten des lokalen Empfängers
  (29.10., 01.11., 04.11., 10.11.2026) weichen dichte und auf eine Meldung
  je Minute ausgedünnte Daten in 24 statt 91 von 2 086 Bewertungen
  voneinander ab (ein Drittel davon auf der 68, die die Website
  ohnehin über die Pendelzählung auswertet).
- Die Quoten sind **Untergrenzen** im Sinne der Methode: Unklare Fahrten
  zählen nicht als Ausfall.
- Ausfälle hängen innerhalb eines Tages zusammen; deshalb das Intervall über
  Tage, nicht über Einzelfahrten.
- Im dichten 68-Takt fallen kurze Halte leicht durchs Raster; deshalb zeigt
  die Seite die 68 nicht, und `pendel_68.py` dient als Gegenprobe.
- Ohne `calendar_dates.txt` fehlen Feiertagsregeln; Airbus-Schließtage
  müssen per `--airbus-frei` übergeben werden.
- Die Prüffälle (Abschnitt 9) sind Einzelbeobachtungen. Sie zeigen, dass
  die Methode bekannte Ausfälle erkennt; eine Fehlerquote der Methode lässt
  sich daraus nicht ableiten.

---

## 9. Prüffälle

`pruefaelle/pruefaelle.csv` sammelt Fahrten mit bekanntem Ergebnis.
`pruefaelle/pruefaelle.py` (oder `R/05_pruefaelle.R`) sucht jede Fahrt im
Fahrplan — die Uhrzeit darf die eines Zwischenhalts sein — und vergleicht
das Ergebnis der Methode. Rückgabewert 1 bei Abweichung: nach jeder
Methodenänderung als Regressionstest laufen lassen. Ergebnis des letzten
Laufs: `pruefaelle/ERGEBNIS.md` (Stand 03.12.2026: 10 von 10 stimmen).

---

## 10. Nachrechnen mit R

```bash
cd methodik
HADAG_SERVER=benutzer@server ./hole_daten.sh   # Daten nach daten/vps/ (SSH nötig)
```

```r
# RStudio-Projekt in methodik/ anlegen, dann:
source("R/03_auswertung_csv.R")
quoten_nachrechnen("gesamt")    # eigene Rechnung neben den Werten der Website
source("R/05_pruefaelle.R")
pruefe_faelle()
# R/04_beispiele.R abschnittsweise ausführen
```

Ohne Server-Zugang: Ordner mit denselben Dateien anlegen und
`Sys.setenv(HADAG_DATEN = "pfad")` vor `source()` setzen.

| Skript | Inhalt |
| --- | --- |
| `R/00_setup.R` | Pakete, Pfade, alle Festlegungen aus Abschnitt 6 und 7 |
| `R/01_ais_laden.R` | `lade_positionen()`, `uebersicht_schiffe()`, `empfangsdichte()`, `laufzeit_tag()` |
| `R/02_halte_erkennen.R` | Geofence, Halte, Doppelhalte, Fahrtabschnitte (Nachbau der Schritte 1–4) |
| `R/03_auswertung_csv.R` | `lade_abgleich_csv()`, `lade_abgleich_db()`, `tageswerte()`, `quoten()`, `tages_bootstrap()`, `quoten_nachrechnen()`, `wochenverlauf()`, `einsatz_je_schiff()` |
| `R/04_beispiele.R` | Datenlage, Halte, Quoten, Wochenverlauf, Heatmap, Einsatz |
| `R/05_pruefaelle.R` | `pruefe_faelle()` |

Geprüft am 03.12.2026 mit einer Kopie der Website-Datenbank:
`quoten_nachrechnen()` trifft Ausfallquote, Spanne und Anteil „zu früh“ der
Website exakt; die Intervallgrenzen weichen um höchstens 0,3 Prozentpunkte
ab, weil R einen anderen Zufallsgenerator nutzt als Python.

**Regeln für eigene Auswertungen**

1. Immer Ortszeit ausweisen.
2. Nur auswertbare Tage; Quoten mit Intervall und Spanne.
3. 61 und 62 nie zusammenlegen, 66 weglassen, Rafiki aus Schiffsvergleichen
   herausnehmen.
4. Schiffseinsatz nach Soll-Fahrzeit gewichten, nicht nach Fahrtenzahl.
5. Befunde bevorzugen, die gegen den Einwand „Empfangslücke“ immun sind.

Den Soll/Ist-Abgleich selbst baut R nicht nach. Wer die Methode ändern will,
ändert `ausfaelle_leerfahrten.py` und prüft mit den Prüffällen.

---

## 11. Inhalt

```
methodik/
  KONZEPT.md                 diese Beschreibung
  hole_daten.sh              Daten vom Server holen (konsistente SQLite-Kopie)
  R/                         Nachrechnen in R (Abschnitt 10)
  referenz/anleger.csv       Anleger + Liegeplätze der Auswertung: Koordinaten,
                             Ufer, Finkenwerder-Seite, auslassbar
  referenz/liegeorte.csv     Liegeorte für „Schiffe außer Dienst“
  referenz/flotte.csv        28 Schiffe: MMSI, Name, Hinweise
  referenz/linien.csv        Linienverläufe zur Orientierung
  pruefaelle/                Prüffälle, Prüfskript, letztes Ergebnis

im Repository-Wurzelverzeichnis:
  ausfaelle_leerfahrten.py   die Methode (Referenzimplementierung)
  gtfs_faehre_filter.py      GTFS → faehre_fahrplan.csv
  fahrplan_68_erzeugen.py    Aushang F68 → fahrplan_68.csv
  pendel_68.py               Gegenprobe 68
  zusammenfassung.py         Zeitraumauswertung auf der Konsole
  hadag_ais_tracker.py       Tracker (Schema, Flottenliste)
  web/quoten_berechnen.py    Quoten, Intervalle, Wochenverlauf
  web/app.py                 Website und API (Heatmap, Einsatz, Rangliste)
```

Nicht im Repository: die Rohdaten (Tracker-Datenbank, mehrere GB) und die
Tagesergebnisse. Sie liegen auf dem Server und kommen per `hole_daten.sh`.
