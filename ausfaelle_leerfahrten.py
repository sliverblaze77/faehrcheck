#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Ausfälle — Stichtagsauswertung
==============================

Ziel: Ausfälle auf den Linien 62/64 (und weiteren Linien) an einem
Stichtag ermitteln. Der Dateiname stammt aus der Zeit, als das Skript auch
Leerfahrten ausgewertet hat; seit 12/2026 werden Leerfahrten nicht mehr
betrachtet (siehe docs/STUFE3_METHODIK.md). Intern erkennt das Skript
Fahrten ohne Fahrgastbetrieb weiterhin, weil sie ausgelassene Halte und
Fahrten über den Liegeplatz belegen; ausgegeben werden sie nicht mehr.

Erzeugt zwei Tabellen:

  1. ausfaelle_<datum>.csv     — Soll-Fahrten ohne AIS-Entsprechung
     (Linie, Uhrzeit, Richtung, Bewertung)
  2. abgleich_<datum>.csv      — jede Soll-Fahrt mit Status (Website)

Datengrundlage
--------------
  * hadag_ais.sqlite     — Tabelle positions (mmsi, ship_name, ts_utc, lat, lon, …)
  * faehre_fahrplan.csv  — Ausgabe von gtfs_faehre_filter.py
  * fahrplan_68.csv      — Ausgabe von fahrplan_68_erzeugen.py (Linie 68
                           fehlt im HVV-GTFS; Quelle: HVV-Linienfahrplan F68)
  * calendar.txt / calendar_dates.txt aus dem GTFS-Ordner
  * hadag_ais_tracker.py — HADAG_FLEET (MMSI -> Schiffsname)

Das Liniennetz wird NICHT fest verdrahtet, sondern aus den tatsächlichen
Haltestellenfolgen des Fahrplans abgeleitet. Nur so sind Varianten
wie die 62 über Rüschpark/Airbus/Teufelsbrück korrekt erfasst — und nur so
lässt sich sauber sagen, welche Elbquerung eben KEINE Fahrgastverbindung
ist und damit eine Leerfahrt sein muss.

Aufruf
------
    python3 ausfaelle_leerfahrten.py \\
        --db hadag_ais.sqlite \\
        --fahrplan faehre_fahrplan.csv fahrplan_68.csv \\
        --gtfs-dir . \\
        --linien 62,64,68,73 \\
        --datum 2026-09-21

    Airbus-Schließtage (kein 68-Betrieb), falls bekannt:
        --airbus-frei 2026-12-21..2027-01-01,2026-10-02

Methodische Vorsicht
--------------------
Der AIS-Empfang über aisstream.io ist lückenhaft. Eine fehlende Fahrt ist
deshalb nicht automatisch ein Ausfall. Jede nicht wiedergefundene Soll-Fahrt
wird bewertet:

    "Ausfall (belastbar)" — im Zeitfenster lagen flottenweit AIS-Daten vor
        und auch im Korridor der Linie, kein Tracker-Ausfall in der Nähe;
        die Fahrt selbst fehlt aber.
    "unklar (Tracker-Lücke)" — die Fahrt liegt höchstens 30 min neben einer
        flottenweiten Funkstille von mehr als 30 min.
    "unklar (kein Empfang im Linienkorridor)" — im Fenster kam aus dem
        Korridor der Linie zu wenig an.
    "unklar (AIS-Lücke)"  — im Zeitfenster kaum oder keine Positionsmeldungen.
    "unklar (kein 68-Betrieb erkennbar)" — an diesem Tag wurde keine einzige
        68-Fahrt beobachtet; wahrscheinlicher ein Airbus-Schließtag als 145
        Ausfälle.

Methodenänderungen Stufe 2 (Briefing vom 20.10.2026, freigegeben von GQ)
------------------------------------------------------------------------
Jede Änderung lässt sich für den Vorher-nachher-Vergleich einzeln
abschalten:

  1  Belastbarkeit: zusätzlich Meldungen im Korridor der Linie verlangen
     (--min-korridor, --korridor) und Fahrten an einer Tracker-Lücke als
     unklar werten (--tracker-luecke).      Abschalten: --alt-belastbar
  2  (ersetzt in Stufe 3) Zeitfenster Soll/Ist: eine Fahrt darf höchstens
     --frueh Minuten vor und --spaet Minuten nach dem Soll liegen
     (Standard −2/+10). Altes symmetrisches Fenster ±--toleranz:
     --toleranz-fest
  6  Schiffsnamen über die MMSI aus HADAG_FLEET (--flotte-skript), nicht
     aus der gespeicherten ship_name-Spalte.  Abschalten: --namen-roh
  Stufe 3: Fahrten, die mehr als --frueh, aber höchstens --zu-frueh-max
     Minuten vor dem Soll ablegen, bekommen den Status „zu_frueh“
     (Bewertung „zu früh abgelegt“). Sie zählen nicht als Ausfall, die
     Website weist ihren Anteil getrennt aus.
  7  Bezugszeitpunkt für „Fahrt liegt in der Zukunft“ und Liegeplatz-
     Prüfung ist das Ende des Verkehrstags (Folgetag 03:00), nicht die
     Uhrzeit des Laufs. Fester Wert: --bezugszeit; alte Logik: --bezug-jetzt
  Stufe 4: Halte aus dichten Daten (lokaler Empfänger, Meldungen alle paar
     Sekunden). Ankunft/Abfahrt = erste/letzte langsame Meldung (< 3 kn,
     auch gemittelt zwischen zwei Meldungen) im Geofence statt erste/letzte
     Meldung überhaupt; eine lückenlos
     beobachtete Durchfahrt ohne langsame Meldung ist kein Halt, sondern
     belegt einen ausgelassenen Halt. An Zwischenhalten wird die Abfahrt
     mit dem Fahrplan verglichen (vorher die Ankunft). Bei dünnen Daten
     ändert sich wenig. Dazu die Koordinate Neumühlen/Övelgönne wie in
     web/faehrinfo.py, und eine Fahrt, deren zugeordnetes Schiff einen Halt
     auslässt, wird einem anderen Schiff im Fenster zugeordnet, wenn eines
     sie erbracht hat. Abschalten: --halte-alt
"""

from __future__ import annotations

import argparse
import ast
import bisect
import csv
import math
import os
import sqlite3
import statistics
import sys
import unicodedata
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, datetime, time, timedelta, timezone
from typing import Iterable, Optional

try:
    from zoneinfo import ZoneInfo
except ImportError:
    sys.exit("Python 3.9+ mit zoneinfo erforderlich.")

TZ = ZoneInfo("Europe/Berlin")
UTC = timezone.utc

# ---------------------------------------------------------------------------
# ANLEGESTELLEN (Geofence) — Koordinaten aus HVV-GTFS stops.txt
# ---------------------------------------------------------------------------

STOPS: dict[str, tuple[float, float]] = {
    "Landungsbrücken Brücke 1": (53.54462, 9.97219),
    "Landungsbrücken Brücke 2": (53.54503, 9.97062),
    "Landungsbrücken Brücke 3": (53.54510, 9.96985),
    "Altona (Fischmarkt)":      (53.54409, 9.95244),
    "Dockland":                 (53.54303, 9.93549),
    "Waltershof":               (53.52565, 9.93720),
    "Köhlbrandhöft":            (53.53989, 9.93812),
    "Neuhof":                   (53.52490, 9.94199),
    "Neumühlen/Övelgönne":      (53.54430, 9.91496),
    "Bubendey-Ufer":            (53.53963, 9.88489),
    # HVV-GTFS-Station 51980 (Stege 519304/519305) — der tatsächlich
    # angefahrene Fähranleger. Der frühere Wert 53.53524/9.87902 stammte
    # aus Station 51014 "Finkenwerder (Fähre)", der BUSHALTESTELLE 134 m
    # landeinwärts. Empirisch bestätigt: erkannte Halte liegen im Median
    # 16 m von dieser Koordinate entfernt, aber 148 m von der alten.
    "Finkenwerder":             (53.536444, 9.878914),
    "Rüschpark":                (53.54161, 9.86336),
    "Teufelsbrück":             (53.54756, 9.86366),
    "Airbus (Schiffsanleger)":  (53.54480, 9.84095),
    "Blankenese":               (53.55704, 9.80383),
    "Cranz":                    (53.53597, 9.77969),
    "Elbphilharmonie":          (53.54034, 9.98661),
    "Arningstraße":             (53.53743, 9.98458),
    "Steinwerder":              (53.54007, 9.96605),
    "Argentinienbrücke":        (53.52812, 9.97382),
    "Ernst-August-Schleuse":    (53.52338, 9.98284),
    # Musicalanleger, drei Liegeplätze; Koordinate = mittlerer Liegeplatz
    # (Angabe GQ). Mit 200 m Radius sind die äußeren Plätze mit abgedeckt,
    # Landungsbrücken Brücke 1 (~480 m) und Steinwerder (~575 m) bleiben
    # sauber getrennt.
    "Theater im Hafen":         (53.540572, 9.974721),
}

LANDUNGSBRUECKEN = {"Landungsbrücken Brücke 1",
                    "Landungsbrücken Brücke 2",
                    "Landungsbrücken Brücke 3"}

DEPOTS: dict[str, tuple[float, float]] = {
    "Betriebshof Fischmarkt": (53.54489, 9.95693),
    "Liegeplatz Südost":      (53.44764, 10.09572),
    "Liegeplatz Finkenwerder Süd": (53.53292, 9.88381),
    "Liegeplatz Finkenwerder West": (53.53657, 9.87079),
}

# Nord- und Südufer. Eine Fahrt zwischen den Gruppen quert die Elbe.
NORDUFER = {
    "Landungsbrücken", "Altona (Fischmarkt)", "Dockland",
    "Neumühlen/Övelgönne", "Teufelsbrück", "Blankenese",
    "Elbphilharmonie", "Betriebshof Fischmarkt",
}
SUEDUFER = {
    "Finkenwerder", "Rüschpark", "Bubendey-Ufer", "Waltershof", "Neuhof",
    "Airbus (Schiffsanleger)", "Cranz", "Köhlbrandhöft", "Steinwerder",
    "Argentinienbrücke", "Ernst-August-Schleuse", "Arningstraße",
    "Theater im Hafen",
    "Liegeplatz Finkenwerder Süd", "Liegeplatz Finkenwerder West",
}

# Halte, die im Fahrgastbetrieb bedarfsweise ausgelassen werden dürfen
# (Stufe 3: neben Bubendey-Ufer auch Dockland und Altona (Fischmarkt) auf
# der 62). Eine Fahrt, die nur solche Halte auslässt, gilt als gefahren.
AUSLASSBAR = {"Bubendey-Ufer", "Dockland", "Altona (Fischmarkt)"}

# Gesperrte Anleger (methodik/referenz/sperrungen.csv): Ein Halt, der in
# einer Sperrzeit ausgelassen wird, ist kein Ausfall (Entscheidung GQ
# 12/2026, Dockland 23./24.11.2026). Anleger -> [(von, bis)], Ortszeit.
SPERRUNGEN: dict[str, list[tuple[datetime, datetime]]] = {}
SPERRUNGEN_DATEI = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                "methodik", "referenz", "sperrungen.csv")


def lade_sperrungen(pfad: str) -> dict[str, list[tuple[datetime, datetime]]]:
    out: dict[str, list[tuple[datetime, datetime]]] = defaultdict(list)
    if not pfad or not os.path.exists(pfad):
        return out
    with open(pfad, encoding="utf-8") as f:
        for r in csv.DictReader((z for z in f if not z.startswith("#")), delimiter=";"):
            von = datetime.fromisoformat(r["von"]).replace(tzinfo=TZ)
            bis = datetime.fromisoformat(r["bis"]).replace(tzinfo=TZ)
            out[r["anleger"].strip()].append((von, bis))
    return out


def gesperrt(stop: str, t: datetime) -> bool:
    return any(von <= t <= bis for von, bis in SPERRUNGEN.get(stop, ()))

# Leerfahrten im Sinne der Auswertung haben immer einen Finkenwerder-Bezug:
# Ableger oder Anleger liegt auf der Finkenwerder Seite. Fahrten ohne
# Fahrgäste ohne diesen Bezug (z.B. Elbphilharmonie <-> Theater im Hafen
# beim Wechsel 72/73, Betriebshof -> Hafenanleger) sind Umsetzfahrten und
# zählen weder als Leerfahrt noch im Zusammenhang mit Ausfällen.
FINKENWERDER_SEITE = {
    "Finkenwerder", "Rüschpark", "Airbus (Schiffsanleger)",
    "Liegeplatz Finkenwerder Süd", "Liegeplatz Finkenwerder West",
}

# Räumlicher Bezug Leerfahrt <-> Ausfall: mindestens ein Ende der Leerfahrt
# muss so nah an einem Halt der ausgefallenen Fahrt liegen.
ZUSAMMENHANG_RADIUS_M = 2000.0

# Zeitbilanz für nicht empfangene Zwischenhalte (Sekunden Reserve nach
# Umweg über den Anleger bei Reisegeschwindigkeit):
HALT_MOEGLICH_S = 45.0      # ab hier gilt der Halt als bedient
HALT_UNMOEGLICH_S = -60.0   # bis hier gilt er als nachweislich ausgelassen

# Stufe 4 — Halte aus dichten Daten. Ein Halt dauert mit Bremsen und
# Anfahren über eine Minute unter LANGSAM_KN (Neumühlen 01.11.: 78 s). Liegen
# alle Meldungen einer Durchfahrt höchstens DICHT_S auseinander und ist
# keine davon langsam, hätte ein Halt nicht unbemerkt bleiben können.
LANGSAM_KN = 3.0
DICHT_S = 45.0
# Zügige Durchfahrt: Sind alle Meldungen im Umkreis und die Strecken zur
# Meldung davor und danach mindestens ZUEGIG_KN schnell, blieb auch über
# eine Meldungslücke keine Zeit für einen Halt — und das Schiff ist nicht
# zum Nachsehen herangefahren. Fahrwasser-Vorbeifahrten an Neumühlen kommen
# mit 8–13 kn bis auf 70–150 m heran; Anfahrten zum Nachsehen liegen bei
# 5–7 kn (Rüschpark spät abends 5 kn, Altenwerder 22.11. 6,9 kn in 73 m).
# Beispiel Reeperbahn 04.12. 19:29: 150 m, 12,2 kn, danach 161 s Lücke.
ZUEGIG_KN = 8.0
# Abfahrt nach einer Meldungslücke: Folgt auf die letzte Meldung am
# Anleger eine Lücke > DICHT_S, hat das Schiff spätestens um
# (nächste Meldung − Strecke / VMAX_KN) abgelegt. Beispiel Oortkaten
# 04.11.: letzte Meldung an den Landungsbrücken 13:34, nächste 13:47:12
# in 319 m mit 12,8 kn — abgelegt zwischen 13:34 und etwa 13:46.
VMAX_KN = 14.0
# Nur bis zu dieser Lücke: Bei längerer Lücke ist nicht anzunehmen, dass
# das Schiff am Anleger lag (Tollerort 04.12.: 17:28 Landungsbrücken,
# nächste Meldung 19:53 — dazwischen unbekannt, danach zum Betriebshof).
ABFAHRT_LUECKE_MAX_MIN = 20.0
# Die Obergrenze kann weit nach der echten Abfahrt liegen (72
# Landungsbrücken–Elbphilharmonie: nächste Meldung nach 14 min schon am
# nächsten Anleger). Deshalb gilt sie nicht als Abfahrtszeit, sondern als
# Ende eines Zeitfensters, das bei der letzten Meldung beginnt
# (ab_abweichung).
# Anfahrt trotz ≥ ZUEGIG_KN: bis ANFAHRT_M an den Anleger heran und dabei um
# mindestens ANFAHRT_BREMS_KN langsamer geworden (Entscheidung GQ 12/2026;
# Altona 01.11. 21:37 an Dockland: von 12,3 auf 8,3 kn, bis 11 m).
ANFAHRT_M = 50.0
# Stufe 4: Halte, an denen eine zu frühe Abfahrt auch als Zwischenhalt
# zählt (Entscheidung GQ 12/2026). None = alle Halte der Linie. Linien
# ohne Eintrag: nur der Anfangshalt (über die Zuordnung).
ZU_FRUEH_HALTE: dict[str, Optional[set[str]]] = {
    "62": {"Neumühlen/Övelgönne", "Finkenwerder", "Landungsbrücken"},
    "64": None,
}
ANFAHRT_BREMS_KN = 3.0
HALTE_DICHT = True          # --halte-alt schaltet ab
# Stufe 4: Scheinhalte an Anlegern im Fahrweg. Die 72 fährt auf dem direkten
# Weg Landungsbrücken -> Elbphilharmonie rund 70 m an Theater im Hafen und
# 130 m an der Arningstraße vorbei, oft mit 4–8 kn (unter ZUEGIG_KN). Bei
# Meldungslücken > DICHT_S wird daraus ein Halt, und die Fahrt passt nicht
# mehr zur direkten Soll-Fahrt (Mo 21.12.2026: 14 von 19 Direktfahrten als
# Ausfall). Ein Halt an diesen Anlegern ohne langsame Meldung („unsicher“)
# 1. entfällt, wenn die Verbindung vorher -> nachher eine Fahrgastverbindung
#    ist, vorher -> Anleger -> nachher aber keine (Theater auf der 72), und
# 2. schließt sonst eine Soll-Fahrt ohne diesen Halt nicht aus (Arningstraße
#    als Variante der 72).
# Halte mit langsamer Meldung (Linie 73, Musicalpendel) bleiben unberührt.
SCHEINHALT_ANLEGER = {"Theater im Hafen", "Arningstraße"}
SCHEINHALT_FOLGELUECKE_S = 300.0

# Stufe 4 — Koordinate Neumühlen/Övelgönne wie in web/faehrinfo.py (dort
# schon korrigiert, hier bisher nicht). Die Schiffe liegen 131 m neben dem
# alten Wert (Median der Stillstand-Meldungen < 0,5 kn des lokalen
# Empfängers 28.10.–07.12.2026, n = 40 477; zum neuen Wert 45 m). Mit der
# alten Koordinate lag eine Anfahrt zum Nachsehen über 150 m (Altenwerder
# 22.11.: 64 m am Liegeplatz, 175 m am alten Wert) und galt als
# ausgelassener Halt. Teufelsbrück, Neuhof und Bubendey-Ufer sind in
# faehrinfo.py ebenfalls korrigiert, hier aber noch nicht übernommen: Die
# neue Teufelsbrück-Koordinate liegt näher am Fahrweg der 65 und erzeugt
# bei dünnen Daten Schein-Halte (Test 01.11.2026). --halte-alt stellt den
# alten Wert her.
ANLEGER_STUFE4: dict[str, tuple[float, float]] = {
    "Neumühlen/Övelgönne": (53.543468, 9.914235),
}
ANLEGER_ALT: dict[str, tuple[float, float]] = {k: STOPS[k] for k in ANLEGER_STUFE4}
STOPS.update(ANLEGER_STUFE4)

# Rückfall, falls fahrplan_68.csv nicht übergeben wird: dann ist die 68
# wenigstens als Fahrgastverbindung bekannt (keine Schein-Leerfahrten),
# hat aber kein Soll.
ZUSATZLINIEN: dict[str, dict[str, list[str]]] = {
    "68": {"Airbus (Schiffsanleger)": ["Teufelsbrück", "Airbus (Schiffsanleger)"],
           "Teufelsbrück": ["Airbus (Schiffsanleger)", "Teufelsbrück"]},
}

# Verkehrstage, die nicht aus dem GTFS-Kalender kommen.
SONDER_SERVICES = {"68_MOFR"}   # Präfix; Gültigkeit steht in der service_id

# Linien im GTFS, die nicht zur HADAG-Elbflotte gehören (Bleckede, Darchau).
FREMDLINIEN = {"5160", "5170"}

# Stufe 2, Änderung 7: Ende des Verkehrstags (Folgetag, Ortszeit). Die
# nächtliche Auswertung läuft um 3:20 Uhr, also danach.
VERKEHRSTAG_ENDE = time(3, 0)

# ---------------------------------------------------------------------------
# NAMENSNORMALISIERUNG (GTFS -> kanonischer Anleger)
# ---------------------------------------------------------------------------

NAME_KEYS: list[tuple[str, str]] = [
    ("theater im hafen", "Theater im Hafen"),
    ("ruschpark", "Rüschpark"),
    ("rusch", "Rüschpark"),
    ("airbus", "Airbus (Schiffsanleger)"),
    ("teufelsbruck", "Teufelsbrück"),
    ("bubendey", "Bubendey-Ufer"),
    ("ovelgonne", "Neumühlen/Övelgönne"),
    ("neumuhlen", "Neumühlen/Övelgönne"),
    ("dockland", "Dockland"),
    ("fischereihafen", "Dockland"),
    ("fischmarkt", "Altona (Fischmarkt)"),
    ("altona", "Altona (Fischmarkt)"),
    ("landungsbrucken", "Landungsbrücken"),
    ("blankenese", "Blankenese"),
    ("cranz", "Cranz"),
    ("waltershof", "Waltershof"),
    ("neuhof", "Neuhof"),
    ("kohlbrand", "Köhlbrandhöft"),
    ("steinwerder", "Steinwerder"),
    ("argentinien", "Argentinienbrücke"),
    ("ernst-august", "Ernst-August-Schleuse"),
    ("ernst august", "Ernst-August-Schleuse"),
    ("arningstrasse", "Arningstraße"),
    ("elbphilharmonie", "Elbphilharmonie"),
    ("finkenwerder", "Finkenwerder"),
]


def _fold(s: str) -> str:
    s = (s or "").lower().replace("ß", "ss")
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c))


def norm_stop(raw: str) -> Optional[str]:
    """GTFS-Haltestellenname -> kanonischer Anleger. None = im AIS-Geofence
    nicht abgebildet."""
    f = _fold(raw)
    for key, canon_name in NAME_KEYS:
        if key in f:
            return canon_name
    return None


def canon(stop: Optional[str]) -> Optional[str]:
    return "Landungsbrücken" if stop in LANDUNGSBRUECKEN else stop


def ufer(stop: Optional[str]) -> Optional[str]:
    if stop in NORDUFER:
        return "Nord"
    if stop in SUEDUFER:
        return "Süd"
    return None


def quert_elbe(a: Optional[str], b: Optional[str]) -> bool:
    ua, ub = ufer(a), ufer(b)
    return ua is not None and ub is not None and ua != ub


def anleger_koords(name: str) -> list[tuple[float, float]]:
    """Koordinaten eines kanonischen Anlegers (Landungsbrücken: alle Brücken)."""
    if name == "Landungsbrücken":
        return [STOPS[b] for b in sorted(LANDUNGSBRUECKEN)]
    p = STOPS.get(name) or DEPOTS.get(name)
    return [p] if p else []


# ---------------------------------------------------------------------------
# LINIENNETZ AUS DEM FAHRPLAN
# ---------------------------------------------------------------------------


@dataclass
class Netz:
    # (linie, richtung) -> Menge gerichteter, zulässiger Fahrgastverbindungen
    kanten: dict[tuple[str, str], set[tuple[str, str]]] = field(default_factory=dict)
    # (linie, richtung) -> Menge von Haltestellenfolgen
    muster: dict[tuple[str, str], set[tuple[str, ...]]] = field(default_factory=dict)

    def kandidaten(self, a: str, b: str) -> set[tuple[str, str]]:
        return {k for k, paare in self.kanten.items() if (a, b) in paare}

    def ist_fahrgastverbindung(self, a: str, b: str) -> bool:
        return bool(self.kandidaten(a, b))

    def auslassbar_zwischen(self, a: str, b: str) -> list[str]:
        """Auslassbare Halte, die laut Fahrplan zwischen a und b liegen, wo
        a -> b als direkte Verbindung gilt (nur auslassbare Halte dazwischen)."""
        out: list[str] = []
        for folgen in self.muster.values():
            for folge in folgen:
                if a not in folge or b not in folge:
                    continue
                i, j = folge.index(a), folge.index(b)
                zwischen = folge[i + 1:j]
                if j > i and zwischen and all(z in AUSLASSBAR for z in zwischen):
                    out += [z for z in zwischen if z not in out]
        return out

    def uebersprungen(self, a: str, b: str) -> list[tuple[tuple[str, str], list[str]]]:
        """Linien, auf denen a vor b liegt, mit den dazwischen liegenden
        Halten. Grundlage für die Frage: wurde hier ein Halt ausgelassen
        (echte Leerfahrt) oder nur nicht empfangen (AIS-Lücke)?"""
        out: list[tuple[tuple[str, str], list[str]]] = []
        for key, folgen in self.muster.items():
            bestes: Optional[list[str]] = None
            for folge in folgen:
                if a not in folge or b not in folge:
                    continue
                i, j = folge.index(a), folge.index(b)
                if j <= i:
                    continue
                zwischen = [s for s in folge[i + 1:j] if s and s not in AUSLASSBAR]
                if bestes is None or len(zwischen) < len(bestes):
                    bestes = zwischen
            if bestes:
                out.append((key, bestes))
        out.sort(key=lambda x: len(x[1]))
        return out


def netz_aus_mustern(muster: dict[tuple[str, str], set[tuple[str, ...]]]) -> Netz:
    """Aus Haltestellenfolgen die zulässigen Verbindungen ableiten.

    Zulässig ist jede Verbindung a->b einer Fahrt, bei der zwischen a und b
    nur Halte liegen, die ausgelassen werden dürfen (Bubendey-Ufer) oder im
    AIS-Geofence gar nicht auftauchen (dann ist die Auslassung kein Befund,
    sondern eine Lücke des Messverfahrens).
    """
    netz = Netz()
    for (linie, richtung), folgen in muster.items():
        paare: set[tuple[str, str]] = set()
        for folge in folgen:
            for i in range(len(folge)):
                if folge[i] is None:
                    continue
                for j in range(i + 1, len(folge)):
                    if folge[j] is None:
                        continue
                    zwischen = folge[i + 1:j]
                    if all(s is None or s in AUSLASSBAR for s in zwischen):
                        paare.add((folge[i], folge[j]))
                    else:
                        break
        netz.kanten[(linie, richtung)] = paare
        netz.muster[(linie, richtung)] = {tuple(s for s in f if s) for f in folgen}
    return netz


def lies_fahrplan(pfade: list[str]):
    """Liefert (trips, muster) aus einer oder mehreren Fahrplandateien.

    trips:  trip_id -> dict(linie, service_id, richtung, halte=[(stop, ab)])
    muster: (linie, richtung) -> Menge von Haltestellenfolgen (kanonisiert)
    """
    roh: dict[str, list[dict]] = defaultdict(list)
    meta: dict[str, dict] = {}
    for pfad in pfade:
        with open(pfad, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                linie = (r.get("linie") or "").strip()
                if linie in FREMDLINIEN:
                    continue
                tid = r["trip_id"]
                roh[tid].append(r)
                meta.setdefault(tid, {
                    "linie": linie,
                    "service_id": (r.get("service_id") or "").strip(),
                    "richtung": (r.get("richtung") or "").strip(),
                })

    trips: dict[str, dict] = {}
    muster: dict[tuple[str, str], set[tuple]] = defaultdict(set)
    for tid, rows in roh.items():
        try:
            rows.sort(key=lambda r: int(r.get("stop_sequence") or 0))
        except ValueError:
            rows.sort(key=lambda r: r.get("stop_sequence") or "")
        m = meta[tid]
        halte = [(norm_stop(r.get("haltestelle", "")),
                  (r.get("abfahrt") or r.get("ankunft") or "").strip())
                 for r in rows]
        trips[tid] = {**m, "halte": halte}
        muster[(m["linie"], m["richtung"])].add(tuple(h for h, _ in halte))

    for linie, richtungen in ZUSATZLINIEN.items():
        for richtung, folge in richtungen.items():
            muster[(linie, richtung)].add(tuple(folge))

    return trips, muster


def aktive_services(gtfs_dir: Optional[str], tag: date) -> Optional[set[str]]:
    if not gtfs_dir:
        return None
    cal = os.path.join(gtfs_dir, "calendar.txt")
    cal_d = os.path.join(gtfs_dir, "calendar_dates.txt")
    if not os.path.exists(cal) and not os.path.exists(cal_d):
        return None

    aktiv: set[str] = set()
    wochentag = ["monday", "tuesday", "wednesday", "thursday",
                 "friday", "saturday", "sunday"][tag.weekday()]
    datum_str = tag.strftime("%Y%m%d")

    if os.path.exists(cal):
        with open(cal, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r.get("start_date", "") <= datum_str <= r.get("end_date", "9999"):
                    if (r.get(wochentag) or "0").strip() == "1":
                        aktiv.add(r["service_id"])
    if os.path.exists(cal_d):
        with open(cal_d, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r.get("date") != datum_str:
                    continue
                typ = (r.get("exception_type") or "").strip()
                if typ == "1":
                    aktiv.add(r["service_id"])
                elif typ == "2":
                    aktiv.discard(r["service_id"])
    return aktiv


def parse_tage(spec: str) -> set[date]:
    """'2026-12-21..2027-01-01,2026-10-02' -> Menge von Daten."""
    out: set[date] = set()
    for teil in (spec or "").split(","):
        teil = teil.strip()
        if not teil:
            continue
        if ".." in teil:
            a, b = (date.fromisoformat(x.strip()) for x in teil.split(".."))
            while a <= b:
                out.add(a)
                a += timedelta(days=1)
        else:
            out.add(date.fromisoformat(teil))
    return out


def sonder_service_aktiv(sid: str, tag: date, airbus_frei: set[date]) -> Optional[bool]:
    """Verkehrstage für Fahrpläne außerhalb des GTFS. None = kein Sonderdienst.

    68_MOFR_<YYYYMMDD>_<YYYYMMDD>: Mo–Fr innerhalb der Aushang-Gültigkeit,
    ohne die per --airbus-frei übergebenen Tage.
    """
    if not sid.startswith("68_MOFR"):
        return None
    teile = sid.split("_")
    if len(teile) == 4:
        von, bis = (date(int(x[:4]), int(x[4:6]), int(x[6:])) for x in teile[2:])
        if not von <= tag <= bis:
            return False
    if tag.weekday() >= 5:
        return False
    return tag not in airbus_frei


def gtfs_time(tag: date, hhmmss: str) -> Optional[datetime]:
    try:
        h, m, s = (int(x) for x in hhmmss.strip().split(":"))
    except (ValueError, AttributeError):
        return None
    tage, h = divmod(h, 24)
    return datetime.combine(tag, datetime.min.time(), tzinfo=TZ) + \
        timedelta(days=tage, hours=h, minutes=m, seconds=s)


@dataclass
class SollFahrt:
    linie: str
    richtung: str
    trip_id: str
    von: str
    nach: str
    ab: datetime
    an: datetime
    zeiten: dict[str, datetime]


def soll_fahrten(trips: dict[str, dict], tag: date, linien: set[str],
                 aktiv: Optional[set[str]],
                 airbus_frei: set[date]) -> tuple[list[SollFahrt], int]:
    out: list[SollFahrt] = []
    verworfen = 0
    for tid, t in trips.items():
        if t["linie"] not in linien:
            continue
        sonder = sonder_service_aktiv(t["service_id"], tag, airbus_frei)
        if sonder is False:
            continue
        if sonder is None and aktiv is not None and t["service_id"] \
                and t["service_id"] not in aktiv:
            continue
        zeiten: dict[str, datetime] = {}
        for stop, hhmmss in t["halte"]:
            dt = gtfs_time(tag, hhmmss)
            if stop and dt and stop not in zeiten:
                zeiten[stop] = dt
        sichtbar = [(s, z) for s, z in ((h, gtfs_time(tag, ts)) for h, ts in t["halte"]) if s and z]
        if len(sichtbar) < 2:
            verworfen += 1
            continue
        out.append(SollFahrt(t["linie"], t["richtung"], tid,
                             sichtbar[0][0], sichtbar[-1][0],
                             sichtbar[0][1], sichtbar[-1][1], zeiten))
    out.sort(key=lambda s: (s.ab, s.linie))
    return out, verworfen


# ---------------------------------------------------------------------------
# GEOMETRIE UND AIS
# ---------------------------------------------------------------------------


def hav(lat1, lon1, lat2, lon2) -> float:
    R = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def abstand_strecke(p: tuple[float, float], a: tuple[float, float],
                    b: tuple[float, float]) -> float:
    """Kürzester Abstand eines Punktes zur Strecke a–b in Metern (eben genähert)."""
    k = math.cos(math.radians(p[0]))
    ax, ay = (a[1] - p[1]) * k, a[0] - p[0]
    bx, by = (b[1] - p[1]) * k, b[0] - p[0]
    dx, dy = bx - ax, by - ay
    if dx == 0.0 and dy == 0.0:
        return math.hypot(ax, ay) * 111_320
    t = max(0.0, min(1.0, -(ax * dx + ay * dy) / (dx * dx + dy * dy)))
    return math.hypot(ax + t * dx, ay + t * dy) * 111_320


def locate(lat: float, lon: float, radius: float) -> tuple[Optional[str], bool]:
    best, bd, is_depot = None, radius, False
    for name, (sla, slo) in STOPS.items():
        d = hav(lat, lon, sla, slo)
        if d < bd:
            best, bd, is_depot = name, d, False
    for name, (sla, slo) in DEPOTS.items():
        d = hav(lat, lon, sla, slo)
        if d < bd:
            best, bd, is_depot = name, d, True
    return best, is_depot


def parse_ts_utc(raw: str) -> datetime:
    s = (raw or "").strip()
    for marker in (" +0000", "Z"):
        if marker in s:
            s = s.split(marker)[0]
            break
    s = s.replace("T", " ").strip()
    if "." in s:
        head, frac = s.split(".", 1)
        frac = "".join(ch for ch in frac if ch.isdigit())[:6]
        s = f"{head}.{frac}" if frac else head
    fmt = "%Y-%m-%d %H:%M:%S.%f" if "." in s else "%Y-%m-%d %H:%M:%S"
    return datetime.strptime(s, fmt).replace(tzinfo=UTC)


def lade_flotte(pfad: Optional[str]) -> dict[str, str]:
    """HADAG_FLEET {MMSI: Name} aus dem Tracker-Skript (als Text gelesen).

    Stufe 2, Änderung 6. Leer, wenn das Skript fehlt oder nicht lesbar ist —
    dann bleibt es bei ship_name aus der Datenbank.
    """
    if not pfad:
        return {}
    try:
        with open(pfad, encoding="utf-8") as f:
            baum = ast.parse(f.read())
    except (OSError, SyntaxError):
        return {}
    for knoten in ast.walk(baum):
        if isinstance(knoten, ast.Assign) and any(
                isinstance(z, ast.Name) and z.id == "HADAG_FLEET"
                for z in knoten.targets):
            try:
                return {str(k): str(v) for k, v in ast.literal_eval(knoten.value).items()}
            except ValueError:
                return {}
    return {}


def load_positions(db: str, tag: date, puffer_h: int = 3,
                   flotte: Optional[dict[str, str]] = None,
                   tabelle: str = "positions"):
    """Positionen je Schiff, alle Meldezeiten und alle Punkte (Zeit, lat, lon).

    Mit `flotte` wird der Schiffsname über die MMSI gesetzt (Änderung 6):
    Vor dem 03.09.2026 lief MMSI 218038620 unter „Finkenwerder“ (heute
    Neuland). Meldungen anderer MMSI behalten ihren gespeicherten Namen.
    """
    start_local = datetime.combine(tag, datetime.min.time(), tzinfo=TZ) - timedelta(hours=puffer_h)
    end_local = datetime.combine(tag, datetime.min.time(), tzinfo=TZ) + timedelta(days=1, hours=puffer_h)
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    cur = conn.cursor()
    cur.execute(
        f"SELECT mmsi, ship_name, ts_utc, lat, lon, sog FROM {tabelle} "
        "WHERE lat IS NOT NULL AND ts_utc >= ? AND ts_utc < ?",
        (start_local.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"),
         end_local.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")),
    )
    by_ship: dict[str, list] = defaultdict(list)
    punkte: list[tuple[datetime, float, float]] = []
    for mmsi, name, ts, lat, lon, sog in cur.fetchall():
        try:
            t = parse_ts_utc(ts).astimezone(TZ)
        except ValueError:
            continue
        if flotte:
            name = flotte.get(str(mmsi), name)
        by_ship[name].append((t, lat, lon, sog or 0.0))
        punkte.append((t, lat, lon))
    conn.close()
    for pings in by_ship.values():
        pings.sort(key=lambda p: p[0])
    punkte.sort(key=lambda p: p[0])
    alle_zeiten = [p[0] for p in punkte]
    return by_ship, alle_zeiten, punkte


# Quelle der Fahrten -> Tabelle, aus der die Tracker-Lücken kommen. Der lokale
# Empfänger deckt nur den Westen ab und zählt deshalb nie als Tracker.
TRACKER_TABELLE = {
    "positions": "positions",                         # aisstream
    "positions_kombiniert": "positions",              # aisstream + lokal
    "positions_ow_kombiniert": "positions_openwaters",  # Open Waters + lokal
}


def lade_tracker_zeiten(db: str, tag: date, puffer_h: int = 3,
                        tabelle: str = "positions") -> list[datetime]:
    """Meldezeiten NUR aus der Tracker-Tabelle (aisstream bzw. Open Waters)
    — Grundlage der Tracker-Lücken, auch wenn die Fahrten aus einer
    kombinierten Sicht kommen. Eine Funkstille des Trackers bleibt eine
    Tracker-Lücke, auch wenn der lokale Empfänger im Westen noch sendet."""
    if tabelle not in set(TRACKER_TABELLE.values()):
        raise ValueError(f"unbekannte Tracker-Tabelle {tabelle!r}")
    start_local = datetime.combine(tag, datetime.min.time(), tzinfo=TZ) - timedelta(hours=puffer_h)
    end_local = datetime.combine(tag, datetime.min.time(), tzinfo=TZ) + timedelta(days=1, hours=puffer_h)
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")
    zeiten = []
    for (ts,) in conn.execute(
            f"SELECT ts_utc FROM {tabelle} WHERE lat IS NOT NULL AND ts_utc >= ? AND ts_utc < ?",
            (start_local.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"),
             end_local.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"))):
        try:
            zeiten.append(parse_ts_utc(ts).astimezone(TZ))
        except ValueError:
            continue
    conn.close()
    zeiten.sort()
    return zeiten


def tracker_luecken(alle_zeiten: list[datetime], von: datetime, bis: datetime,
                    min_luecke: float) -> list[tuple[datetime, datetime]]:
    """Flottenweite Funkstillen länger als min_luecke Minuten in [von, bis]."""
    zeiten = [von] + [t for t in alle_zeiten if von <= t <= bis] + [bis]
    return [(a, b) for a, b in zip(zeiten, zeiten[1:])
            if (b - a).total_seconds() / 60 > min_luecke]


def an_luecke(t0: datetime, t1: datetime,
              luecken: list[tuple[datetime, datetime]], puffer_min: float) -> bool:
    """Liegt [t0, t1] höchstens puffer_min Minuten neben einer Lücke?"""
    p = timedelta(minutes=puffer_min)
    return any(a - p <= t1 and t0 <= b + p for a, b in luecken)


def korridor_meldungen(punkte, zeiten: list[datetime], s: "SollFahrt",
                       t0: datetime, t1: datetime, radius: float) -> int:
    """Meldungen (flottenweit) in [t0, t1] im Korridor der Soll-Fahrt.

    Korridor = höchstens `radius` Meter neben der Linie über die Anleger
    der Fahrt, in Fahrplanreihenfolge. Änderung 1: Nur wenn aus diesem
    Korridor etwas ankam, ist das Fehlen der Fahrt ein Befund und nicht
    eine Empfangslücke.
    """
    halte: list[tuple[float, float]] = []
    for name in s.zeiten:
        k = anleger_koords(name)
        if k:
            halte.append(k[len(k) // 2])
    if not halte:
        return 0
    strecken = list(zip(halte, halte[1:])) or [(halte[0], halte[0])]
    lo = bisect.bisect_left(zeiten, t0)
    hi = bisect.bisect_right(zeiten, t1)
    n = 0
    for _t, lat, lon in punkte[lo:hi]:
        if any(abstand_strecke((lat, lon), a, b) <= radius for a, b in strecken):
            n += 1
    return n


@dataclass
class Call:
    ship: str
    stop: str
    is_depot: bool
    enter: datetime
    exit: datetime
    # Stufe 4: nach einer Meldungslücke die spätestmögliche Abfahrt
    # (VMAX_KN), Ende des Zeitfensters für den Fahrplanvergleich. exit bleibt
    # die beobachtete letzte Meldung; Zeitbilanz, Leerfahrten und ist_ab
    # rechnen damit (mit der Obergrenze schiene ein Zwischenhalt unmöglich).
    abfahrt: Optional[datetime] = None
    # Stufe 4: Halt nur aus einer Meldungslücke, ohne langsame Meldung
    unsicher: bool = False
    # Sekunden von der letzten Meldung im Geofence bis zur nächsten Meldung
    # des Schiffs (None: keine danach)
    luecke_danach_s: Optional[float] = None

    @property
    def ab(self) -> datetime:
        return self.abfahrt or self.exit


def calls_for_ship(ship: str, pings, radius: float) -> list[Call]:
    """Aufeinanderfolgende Meldungen am selben Ort = ein Halt.

    Stufe 4 (HALTE_DICHT): Ankunft und Abfahrt sind die erste und letzte
    langsame Meldung im Geofence; ohne langsame Meldung wie bisher die
    erste und letzte Meldung. Eine dicht beobachtete Durchfahrt ohne
    langsame Meldung ist kein Halt (siehe durchfahrt_belegt).
    """
    laeufe: list[tuple[str, bool, int, int]] = []   # Ort, Depot, erste, letzte Meldung
    cur_stop, start_i, depot = None, 0, False
    for k, (_ts, lat, lon, _sog) in enumerate(pings):
        loc, is_dep = locate(lat, lon, radius)
        loc = canon(loc)
        if loc != cur_stop:
            if cur_stop is not None:
                laeufe.append((cur_stop, depot, start_i, k - 1))
            cur_stop, start_i, depot = loc, k, is_dep
    if cur_stop is not None:
        laeufe.append((cur_stop, depot, start_i, len(pings) - 1))

    calls: list[Call] = []
    for stop, depot, i0, i1 in laeufe:
        enter, exit_ = pings[i0][0], pings[i1][0]
        abfahrt = None
        unsicher = False
        if HALTE_DICHT:
            langsam = langsame_zeiten(pings, i0, i1)
            unsicher = not langsam
            if langsam:
                enter, exit_ = langsam[0], langsam[-1]
            elif luecken_klein(pings, i0, i1) or zuegig(pings, i0, i1):
                continue                        # Durchfahrt, kein Halt
            if i1 + 1 < len(pings):
                a, b = pings[i1], pings[i1 + 1]
                strecke = hav(a[1], a[2], b[1], b[2])
                if DICHT_S < (b[0] - a[0]).total_seconds() <= ABFAHRT_LUECKE_MAX_MIN * 60:
                    spaetestens = b[0] - timedelta(seconds=strecke / (VMAX_KN * 0.514444))
                    if spaetestens > exit_:
                        abfahrt = min(spaetestens, b[0])
        luecke = ((pings[i1 + 1][0] - pings[i1][0]).total_seconds()
                  if i1 + 1 < len(pings) else None)
        calls.append(Call(ship, stop, depot, enter, exit_, abfahrt, unsicher, luecke))
    return calls


def langsame_zeiten(pings, i0: int, i1: int) -> list:
    """Zeitpunkte in pings[i0..i1], an denen das Schiff langsam war: eine
    Meldung unter LANGSAM_KN oder ein Meldungspaar, zwischen dem es im
    Mittel langsamer als LANGSAM_KN vorankam (ein kurzer Halt kann zwischen
    zwei Meldungen liegen — Rüschpark 01.11. 19:05: 12 m bei 4,0 kn, 30 s
    später 37 m bei 4,9 kn)."""
    zeiten = {p[0] for p in pings[i0:i1 + 1] if p[3] < LANGSAM_KN}
    for a, b in zip(pings[i0:i1], pings[i0 + 1:i1 + 1]):
        dt = (b[0] - a[0]).total_seconds()
        if dt > 0 and hav(a[1], a[2], b[1], b[2]) / dt < LANGSAM_KN * 0.514444:
            zeiten.update((a[0], b[0]))
    return sorted(zeiten)


def luecken_klein(pings, i0: int, i1: int) -> bool:
    """Ist die Durchfahrt pings[i0..i1] lückenlos beobachtet — von der
    letzten Meldung davor bis zur ersten danach höchstens DICHT_S zwischen
    zwei Meldungen? Ohne Meldung davor oder danach: nein."""
    if i0 == 0 or i1 >= len(pings) - 1:
        return False
    for a, b in zip(pings[i0 - 1:i1 + 1], pings[i0:i1 + 2]):
        if (b[0] - a[0]).total_seconds() > DICHT_S:
            return False
    return True


def zuegig(pings, i0: int, i1: int) -> bool:
    """Ist das Schiff durch pings[i0..i1] zügig hindurchgefahren — jede
    Meldung und jede Strecke von der Meldung davor bis zur ersten danach
    mindestens ZUEGIG_KN? Dann reichte auch eine Meldungslücke nicht für
    einen Halt. Ohne Meldung davor oder danach: nein."""
    if i0 == 0 or i1 >= len(pings) - 1:
        return False
    if any(p[3] is None or p[3] < ZUEGIG_KN for p in pings[i0:i1 + 1]):
        return False
    for a, b in zip(pings[i0 - 1:i1 + 1], pings[i0:i1 + 2]):
        dt = (b[0] - a[0]).total_seconds()
        if dt <= 0 or hav(a[1], a[2], b[1], b[2]) / dt < ZUEGIG_KN * 0.514444:
            return False
    return True


def umkreis(punkte, stop: str, weit_m: float) -> list[int]:
    sla, slo = STOPS[stop]
    return [k for k, p in enumerate(punkte) if hav(p[1], p[2], sla, slo) <= weit_m]


def zuegig_vorbei(punkte, stop: str, weit_m: float = 250.0, dicht: bool = False) -> bool:
    """Stufe 4: Ist das Schiff zügig am Anleger vorbei (zuegig) — ohne
    Anfahrt zum Nachsehen, auch wenn es dabei auf 150 m herankam?
    dicht=True verlangt zusätzlich lückenlose Beobachtung (luecken_klein)."""
    if not HALTE_DICHT or stop not in STOPS or not punkte:
        return False
    nah = umkreis(punkte, stop, weit_m)
    if not nah or not zuegig(punkte, nah[0], nah[-1]):
        return False
    if angefahren(punkte, stop, nah):
        return False
    return not dicht or luecken_klein(punkte, nah[0], nah[-1])


def angefahren(punkte, stop: str, nah: list[int]) -> bool:
    """Bis ANFAHRT_M an den Anleger heran und auf dem Weg dorthin um
    mindestens ANFAHRT_BREMS_KN langsamer geworden: eine Anfahrt zum
    Nachsehen, auch wenn das Schiff nicht unter ZUEGIG_KN kam."""
    sla, slo = STOPS[stop]
    k = min(nah, key=lambda i: hav(punkte[i][1], punkte[i][2], sla, slo))
    if hav(punkte[k][1], punkte[k][2], sla, slo) > ANFAHRT_M:
        return False
    vorher = max(punkte[i][3] for i in nah if i <= k)
    tief = min(punkte[i][3] for i in nah if i >= k)
    return vorher - tief >= ANFAHRT_BREMS_KN


def durchfahrt_belegt(punkte, stop: str, weit_m: float = 250.0) -> bool:
    """Stufe 4: Ist das Schiff nachweislich ohne Halt am Anleger vorbei?

    punkte: (Zeit, lat, lon, sog) zwischen zwei Halten. Ja, wenn es
    Meldungen im weiten Umkreis gibt, keine davon langsam ist und die
    Durchfahrt lückenlos beobachtet wurde (luecken_klein) oder zügig war
    (zuegig). Bei dünnen Daten sonst nie — dann entscheidet wie bisher die
    Zeitbilanz.
    """
    if not HALTE_DICHT or stop not in STOPS or not punkte:
        return False
    nah = umkreis(punkte, stop, weit_m)
    if not nah:
        return False
    if langsame_zeiten(punkte, nah[0], nah[-1]):
        return False
    return luecken_klein(punkte, nah[0], nah[-1]) or zuegig(punkte, nah[0], nah[-1])


def merge_doppelhalte(calls: list[Call], max_luecke_min: float = 12.0) -> list[Call]:
    """In Finkenwerder pendeln Schiffe zwischen Park- und Anlegeposition, so
    dass ein Aufenthalt als zwei Halte erscheint."""
    out: list[Call] = []
    for c in calls:
        if out and out[-1].stop == c.stop and \
           (c.enter - out[-1].exit).total_seconds() / 60 <= max_luecke_min:
            out[-1].exit = c.exit
            out[-1].abfahrt = c.abfahrt
            out[-1].unsicher = out[-1].unsicher and c.unsicher
            out[-1].luecke_danach_s = c.luecke_danach_s
        else:
            out.append(c)
    return out


def scheinhalte_entfernen(calls: list[Call], netz: "Netz") -> list[Call]:
    """Stufe 4, Regel 1 zu SCHEINHALT_ANLEGER: einen unsicheren Halt
    entfernen, wenn vorher -> nachher eine Fahrgastverbindung ist, der Weg
    über den Anleger aber zu keiner Linie passt."""
    if not HALTE_DICHT:
        return calls
    out: list[Call] = []
    for k, c in enumerate(calls):
        if (c.stop in SCHEINHALT_ANLEGER and c.unsicher and not c.is_depot
                and out and k + 1 < len(calls)):
            a, b = out[-1], calls[k + 1]
            # Nicht bei Doppelhalt am selben Anleger (Reiherstieg 15.12.
            # 07:19/07:33: der Halt an den Landungsbrücken fehlt in einer
            # Lücke) und nicht, wenn nach der letzten Meldung am Anleger
            # lange keine kam (Falkenstein 15.12. 08:05: 11 min ohne
            # Meldung) — dann ist unklar, wo das Schiff war, und der Halt
            # bleibt. Gemessen wird die Meldungslücke, nicht die Zeit bis
            # zum nächsten Halt (die enthält die Fahrzeit).
            if (a.stop != c.stop
                    and c.luecke_danach_s is not None
                    and c.luecke_danach_s <= SCHEINHALT_FOLGELUECKE_S
                    and not a.is_depot and not b.is_depot
                    and netz.kandidaten(a.stop, b.stop)
                    and not (netz.kandidaten(a.stop, c.stop)
                             & netz.kandidaten(c.stop, b.stop))):
                continue
        out.append(c)
    return out


# ---------------------------------------------------------------------------
# FAHRTEN UND LEERFAHRTEN AUS DEN HALTEN
# ---------------------------------------------------------------------------


@dataclass
class Leerfahrt:
    ship: str
    von: str
    nach: str
    ab: datetime
    an: datetime
    minuten: float
    grund: str
    einordnung: str = "Leerfahrt"   # oder: unklar (AIS-Lücke)
    belege: str = ""
    # Halte, die laut Zeitbilanz nachweislich nicht angefahren wurden
    ausgelassen: list[str] = field(default_factory=list)


@dataclass
class IstFahrt:
    ship: str
    kandidaten: set[tuple[str, str]]     # (linie, richtung)
    von: str
    nach: str
    ab: datetime
    an: datetime
    zeiten: dict[str, datetime] = field(default_factory=dict)
    # Stufe 4: spätestmögliche Abfahrt je Halt nach einer Meldungslücke
    # (Call.abfahrt); zeiten enthält die beobachtete, also früheste.
    spaet: dict[str, datetime] = field(default_factory=dict)
    # Stufe 4: Halte ohne langsame Meldung (Call.unsicher)
    unsicher: set[str] = field(default_factory=set)

    @property
    def ab_spaet(self) -> datetime:
        """Spätestmögliche Abfahrt am Anfangshalt (Ausgabe ist_ab)."""
        return self.spaet.get(self.von, self.ab)


def track_zwischen(pings, t0: datetime, t1: datetime):
    """Positionen eines Schiffs strikt zwischen zwei Zeitpunkten."""
    zeiten = [p[0] for p in pings]
    lo = bisect.bisect_right(zeiten, t0)
    hi = bisect.bisect_left(zeiten, t1)
    return [(p[1], p[2], p[3]) for p in pings[lo:hi]]


def punkte_zwischen(pings, t0: datetime, t1: datetime):
    """Positionen einschließlich der Meldungen genau zu t0 und t1
    (letzte Meldung am Ableger, erste am Anleger)."""
    zeiten = [p[0] for p in pings]
    lo = bisect.bisect_left(zeiten, t0)
    hi = bisect.bisect_right(zeiten, t1)
    return pings[lo:hi]


def zeitbilanz(punkte, stops: list[str], min_halt_s: float = 45.0,
               v_min_kn: float = 8.0) -> tuple[bool, dict[str, float]]:
    """Reicht die Zeit für einen Halt an jedem der Zwischenhalte?

    Interpolation zwischen den Meldungen: Für jedes Meldungspaar wird
    geprüft, wie viel Zeit übrig bleibt, wenn das Schiff den Umweg über den
    Anleger fährt (mit seiner beobachteten Reisegeschwindigkeit, mindestens
    v_min_kn). Bleibt bei irgendeinem Paar mindestens min_halt_s übrig, ist
    ein Halt zeitlich möglich. Zusätzlich muss die Gesamtzeit für den Weg
    über alle Zwischenhalte plus je einen Halt reichen.

    Beispiel Reeperbahn 21.09., 15:22:00 -> 15:25:47: 219 m vor und 207 m
    hinter Rüschpark, 227 s verstrichen, Weg über den Anleger ~83 s -> 144 s
    Reserve -> Halt möglich (tatsächlich angefahren, nur nicht empfangen).

    Rückgabe: (alle Halte zeitlich möglich, Reserve in s je Halt)
    """
    if len(punkte) < 2:
        return True, {}
    sogs = [p[3] for p in punkte if p[3] and p[3] > 3]
    v_kn = max(v_min_kn, statistics.median(sogs)) if sogs else v_min_kn
    v = v_kn * 0.514444
    reserve: dict[str, float] = {}
    for z in stops:
        if z not in STOPS:
            continue
        zl, zo = STOPS[z]
        best = -1e9
        for p1, p2 in zip(punkte, punkte[1:]):
            dt = (p2[0] - p1[0]).total_seconds()
            umweg = hav(p1[1], p1[2], zl, zo) + hav(zl, zo, p2[1], p2[2])
            best = max(best, dt - umweg / v)
        reserve[z] = best
    einzeln = all(r >= min_halt_s for r in reserve.values())
    # Gesamtbilanz: Weg über alle Halte in Reihenfolge
    weg, (la, lo) = 0.0, (punkte[0][1], punkte[0][2])
    for z in stops:
        if z in STOPS:
            weg += hav(la, lo, *STOPS[z])
            la, lo = STOPS[z]
    weg += hav(la, lo, punkte[-1][1], punkte[-1][2])
    gesamt_dt = (punkte[-1][0] - punkte[0][0]).total_seconds()
    gesamt_ok = len(reserve) <= 1 or gesamt_dt - weg / v >= min_halt_s * len(reserve)
    return einzeln and gesamt_ok, reserve


def min_abstand(track, stop: str) -> Optional[float]:
    if stop not in STOPS or not track:
        return None
    sla, slo = STOPS[stop]
    return min(hav(lat, lon, sla, slo) for lat, lon, _s in track)


def hat_angelegt(track, stop: str, nah_m: float, weit_m: float = 250.0,
                 langsam_kn: float = 5.0, punkte=None) -> Optional[bool]:
    """Deutet die Fahrspur auf einen nicht gemeldeten Halt hin?

    Ein anlegendes Schiff kommt dem Anleger auf wenige Dutzend Meter nahe
    — empirisch 5–12 m in Rüschpark, 10–70 m in Finkenwerder. Wer 200 m
    entfernt mit 9 kn vorbeizieht, hat dort nicht angelegt. Zusätzlich
    zählt eine langsame Meldung im weiteren Umkreis, denn bei lückenhaftem
    Empfang fehlen gerade die langsamen Meldungen am Anleger.

    Stufe 4: Ist die Durchfahrt lückenlos beobachtet und nirgends langsam
    (durchfahrt_belegt, braucht punkte mit Zeiten), hat das Schiff nicht
    angelegt. Die Nähe-Regel (≤ nah_m) geht vor: Halte dürfen ausgelassen
    werden, wenn niemand wartet; die Schiffsführer fahren dann an den
    Anleger heran, um nachzusehen, und legen nicht an (Auskunft GQ;
    Rüschpark spät abends mit 5 kn bis auf 16–45 m). Das gilt als bedient.
    Eine Anfahrt braucht aber Abbremsen: Wer zügig vorbeifährt
    (zuegig_vorbei, alles ≥ ZUEGIG_KN), hat nicht nachgesehen, auch wenn
    das Fahrwasser auf 150 m an den Anleger heranführt.

    None, wenn der Track zu dünn für eine Aussage ist.
    """
    if stop not in STOPS or not track:
        return None
    sla, slo = STOPS[stop]
    dists = [(hav(lat, lon, sla, slo), sog) for lat, lon, sog in track]
    if punkte is not None and zuegig_vorbei(punkte, stop, weit_m):
        return False
    if min(d for d, _ in dists) <= nah_m:
        return True
    if punkte is not None and durchfahrt_belegt(punkte, stop, weit_m):
        return False
    nahe_sog = [s for d, s in dists if d <= weit_m]
    if nahe_sog and min(nahe_sog) < langsam_kn:
        return True
    return False


def auswerten_schiff(calls: list[Call], pings, netz: Netz,
                     max_gap_min: float = 60.0,
                     nah_m: float = 150.0,
                     max_knoten: float = 18.0,
                     min_track: int = 2):
    """Zerlegt die Haltekette eines Schiffs in Fahrgastfahrten und Leerfahrten.

    Entscheidend ist die Unterscheidung zweier Fälle, wenn zwischen zwei
    erfassten Halten laut Fahrplan noch ein Halt läge:

      * Die Zeit zwischen den Meldungen reicht nicht für Umweg + Halt
        (siehe zeitbilanz) und keine Meldung liegt dicht oder langsam am
        Anleger -> der Halt wurde nachweislich ausgelassen. Die zugehörige
        Soll-Fahrt zählt als Ausfall.
      * Die Zeit reicht -> der Halt wurde nur nicht empfangen. Das ist eine
        Empfangslücke und KEIN Befund (Beispiel: Reeperbahn 21.09. 15:17,
        Rüschpark mit 144 s Zeitreserve).
    """
    fahrten: list[IstFahrt] = []
    leer: list[Leerfahrt] = []
    aktuell: Optional[IstFahrt] = None

    def schliessen():
        nonlocal aktuell
        if aktuell:
            fahrten.append(aktuell)
        aktuell = None

    for a, b in zip(calls, calls[1:]):
        gap = (b.enter - a.exit).total_seconds() / 60
        if gap <= 0 or gap > max_gap_min:
            schliessen()
            continue

        # Geschwindigkeitsplausibilität: was zu schnell wäre, ist keine
        # beobachtete Fahrt, sondern eine Datenlücke.
        if a.stop in STOPS or a.stop in DEPOTS:
            pa = STOPS.get(a.stop) or DEPOTS[a.stop]
            pb = STOPS.get(b.stop) or DEPOTS.get(b.stop)
            if pb:
                knoten = (hav(*pa, *pb) / 1852) / (gap / 60) if gap else 999
                if knoten > max_knoten:
                    schliessen()
                    continue

        quert = quert_elbe(a.stop, b.stop)
        track = track_zwischen(pings, a.exit, b.enter)

        if a.is_depot or b.is_depot:
            schliessen()
            if quert:
                leer.append(Leerfahrt(a.ship, a.stop, b.stop, a.exit, b.enter,
                                      gap, "Betriebshof-/Liegeplatzfahrt"))
            continue

        kand = netz.kandidaten(a.stop, b.stop)

        if kand and HALTE_DICHT:
            # Stufe 4: Auslassbare Halte (Bedarfshalte) dürfen nur nach einer
            # Anfahrt ausgelassen werden — die Schiffsführer fahren langsam
            # heran und sehen nach, ob jemand wartet. Zügig vorbei (alles
            # ≥ ZUEGIG_KN) heißt: Wer wartet, kommt nicht mit (Auskunft GQ).
            punkte = punkte_zwischen(pings, a.exit, b.enter)
            # Nur lückenlos beobachtet: Bei einer Meldung je Minute fällt ein
            # kurzes Abbremsen zum Nachsehen durch (Test 4 Tage: dünn 40
            # Schein-Auslassungen an Bubendey-Ufer, dicht 7).
            zuegig_passiert = [z for z in netz.auslassbar_zwischen(a.stop, b.stop)
                               if zuegig_vorbei(punkte, z, dicht=True)
                               and not gesperrt(z, a.exit)]
            if zuegig_passiert:
                schliessen()
                belege = "; ".join(
                    f"{z} in {min_abstand(track, z) or 0:.0f} m zügig ohne Halt passiert"
                    for z in zuegig_passiert)
                l = Leerfahrt(a.ship, a.stop, b.stop, a.exit, b.enter, gap,
                              "Bedarfshalt zügig passiert, ohne Anfahrt",
                              "Leerfahrt", belege, zuegig_passiert)
                if not quert:
                    l.einordnung = "Halt ausgelassen"
                leer.append(l)
                continue

        if not kand:
            optionen = netz.uebersprungen(a.stop, b.stop)
            if not optionen:
                # Zwischen diesen Anlegern gibt es überhaupt keine
                # Fahrgastverbindung — eindeutige Leerfahrt.
                schliessen()
                if quert:
                    leer.append(Leerfahrt(a.ship, a.stop, b.stop, a.exit, b.enter,
                                          gap, "keine Fahrgastverbindung im Fahrplan",
                                          "Leerfahrt", ""))
                continue

            # Laut Fahrplan läge ein Halt dazwischen. Entscheidend ist die
            # Zeitbilanz (Interpolation zwischen den Meldungen): Reicht die
            # Zeit für Umweg + Halt, gilt der Halt als bedient und nur nicht
            # empfangen. Reicht sie nicht, wurde er nachweislich ausgelassen.
            # Eine Meldung dicht am Anleger oder langsam im Umkreis gilt
            # unabhängig davon als Beleg für einen Halt.
            # Drei Zonen je Halt: Reserve >= HALT_MOEGLICH_S -> bedient;
            # Reserve <= HALT_UNMOEGLICH_S -> ausgelassen; dazwischen liegt
            # die Messunsicherheit (Anleger-Koordinate, Geofence-Rand,
            # Tempoannahme) -> grenzwertig, ohne Ausfall gewertet.
            punkte = punkte_zwischen(pings, a.exit, b.enter)
            vorbei, grenzwertig, beleg, ausgelassen = False, False, "", []
            for key, zwischen in optionen:
                direkt = {z: hat_angelegt(track, z, nah_m, punkte=punkte)
                          for z in zwischen}
                durch = {z for z in zwischen
                         if not direkt.get(z) and durchfahrt_belegt(punkte, z)}
                moeglich, reserve = zeitbilanz(punkte, zwischen,
                                               min_halt_s=HALT_MOEGLICH_S)
                moeglich = moeglich and not durch
                teile = []
                for z in zwischen:
                    ma = min_abstand(track, z)
                    lage = f"in {ma:.0f} m passiert" if ma is not None else "ohne Spur"
                    r = reserve.get(z)
                    zeit = f", Zeitreserve {r:+.0f} s" if r is not None else ""
                    dfa = (", zügig ohne Halt durchfahren" if zuegig_vorbei(punkte, z)
                           else ", lückenlos ohne Halt durchfahren") if z in durch else ""
                    teile.append(f"{z} {lage}{zeit}{dfa}")
                belege = "; ".join(teile)
                if any(direkt.values()) or moeglich:
                    vorbei, grenzwertig, beleg = False, False, belege
                    break
                unmoeglich = [z for z in zwischen if not direkt.get(z)
                              and (z in durch
                                   or reserve.get(z, 0) <= HALT_UNMOEGLICH_S)]
                if unmoeglich and all(gesperrt(z, a.exit) for z in unmoeglich):
                    # Nur gesperrte Anleger ausgelassen: gefahren
                    vorbei, grenzwertig = False, False
                    beleg = belege + " (" + ", ".join(unmoeglich) + " gesperrt)"
                    break
                if unmoeglich:
                    vorbei, grenzwertig, beleg = True, False, belege
                    ausgelassen = unmoeglich
                else:
                    vorbei, grenzwertig, beleg = False, True, belege
                    break

            if vorbei:
                schliessen()
                l = Leerfahrt(a.ship, a.stop, b.stop, a.exit, b.enter, gap,
                              "Zwischenhalt nachweislich ausgelassen (Zeit reicht nicht)",
                              "Leerfahrt", beleg, ausgelassen)
                if not quert:
                    l.einordnung = "Halt ausgelassen"
                leer.append(l)
                continue

            # Track führt dicht am Zwischenhalt vorbei (oder fehlt): als
            # gefahrene Linienfahrt mit nicht erfasstem Halt werten, damit
            # daraus kein Scheinausfall wird.
            kand = {k for k, _ in optionen}
            if quert or grenzwertig:
                grund = ("Zeitbilanz grenzwertig — ohne Ausfall als Linienfahrt gewertet"
                         if grenzwertig else
                         "Zwischenhalt nicht empfangen, zeitlich möglich — "
                         "als Linienfahrt gewertet")
                leer.append(Leerfahrt(a.ship, a.stop, b.stop, a.exit, b.enter, gap,
                                      grund, "unklar (AIS-Lücke)", beleg))

        if aktuell and aktuell.nach == a.stop and (aktuell.kandidaten & kand) \
                and (a.exit - aktuell.an).total_seconds() / 60 <= 10:
            if HALTE_DICHT and aktuell.zeiten.get(a.stop) == aktuell.an:
                # a ist jetzt Zwischenhalt: Der Fahrplan nennt je Halt eine
                # Zeit, an Zwischenhalten praktisch die Abfahrt. Mit der
                # Ankunft verglichen, wirkte jede Fahrt um die Liegezeit zu
                # früh (Stufe 4). Endhalt: Ankunft, Anfangshalt: Abfahrt.
                aktuell.zeiten[a.stop] = a.exit
                aktuell.spaet[a.stop] = a.ab
            aktuell.kandidaten &= kand
            aktuell.nach = b.stop
            aktuell.an = b.enter
            aktuell.zeiten.setdefault(b.stop, b.enter)
            if b.unsicher:
                aktuell.unsicher.add(b.stop)
        else:
            schliessen()
            aktuell = IstFahrt(a.ship, set(kand), a.stop, b.stop, a.exit, b.enter,
                               {a.stop: a.exit, b.stop: b.enter}, {a.stop: a.ab},
                               {c.stop for c in (a, b) if c.unsicher})
    schliessen()
    return fahrten, leer


# ---------------------------------------------------------------------------
# ABGLEICH SOLL / IST
# ---------------------------------------------------------------------------


def richtung_airbus(lat: float, lon: float) -> bool:
    """Liegt die Position auf der Airbus-Hälfte des Korridors
    Teufelsbrück–Airbus (Lage ≥ 0,5, höchstens 350 m seitlich)? Rüschpark
    und Finkenwerder liegen nicht darin."""
    t, a = STOPS["Teufelsbrück"], STOPS["Airbus (Schiffsanleger)"]
    k = math.cos(math.radians(t[0]))
    ax, ay = (a[1] - t[1]) * k * 111320.0, (a[0] - t[0]) * 110540.0
    x, y = (lon - t[1]) * k * 111320.0, (lat - t[0]) * 110540.0
    l2 = ax * ax + ay * ay
    f = (x * ax + y * ay) / l2
    quer = abs(x * ay - y * ax) / math.sqrt(l2)
    return f >= 0.5 and quer <= 350.0


def teufelsbrueck_beleg(offen, treffer_68, calls_je, by_ship, frueh_min: float,
                        spaet_min: float, minuten: float = 12.0
                        ) -> dict[str, tuple[str, datetime]]:
    """Linie 68: Soll-Fahrten ohne Treffer, die durch eine Fahrt in
    Teufelsbrück belegt sind — Abfahrt dort mit anschließender Fahrt
    Richtung Airbus (Soll ab Teufelsbrück) bzw. Ankunft dort aus Richtung
    Airbus (Soll ab Airbus), höchstens frueh_min zu früh, spaet_min zu spät
    gegenüber der Fahrplanzeit in Teufelsbrück. Jede beobachtete Fahrt zählt
    einmal; Fahrten, die schon eine Ist-Fahrt belegt, fallen heraus.
    Liefert trip_id -> (Schiff, Zeit in Teufelsbrück)."""
    T = "Teufelsbrück"
    ab, an = [], []                              # (Zeit, Schiff)
    for ship, calls in calls_je.items():
        pings = by_ship[ship]
        zeiten = [p[0] for p in pings]
        for c in calls:
            if c.stop != T:
                continue
            j = bisect.bisect_right(zeiten, c.exit)
            if any(richtung_airbus(p[1], p[2]) for p in pings[j:]
                   if p[0] <= c.exit + timedelta(minutes=minuten)):
                ab.append((c.exit, ship, c.ab, c.enter, c.exit))
            j = bisect.bisect_left(zeiten, c.enter)
            if any(richtung_airbus(p[1], p[2]) for p in pings[:j]
                   if p[0] >= c.enter - timedelta(minutes=minuten)):
                an.append((c.enter, ship, c.enter, c.enter, c.exit))
    belegt = set()
    for s, i in treffer_68:
        if i is None or T not in i.zeiten:
            continue
        # i.zeiten[T]: Ankunft, wenn T Endhalt ist, sonst beobachtete Abfahrt
        for liste, passt in ((ab, T != i.nach), (an, T != i.von)):
            if not passt:
                continue
            for k, (_t, ship, _t2, enter, exit_) in enumerate(liste):
                t = enter if T == i.nach else exit_
                if ship == i.ship and abs((t - i.zeiten[T]).total_seconds()) <= 120:
                    belegt.add((id(liste), k))
    paare = []
    for n, s in enumerate(offen):
        if T not in s.zeiten:
            continue
        liste = ab if s.von == T else an
        for k, (t, ship, t2, _e, _x) in enumerate(liste):
            if (id(liste), k) in belegt:
                continue
            # Zeitfenster wie ab_abweichung(): beobachtet bis spätestmöglich
            frueh = (t - s.zeiten[T]).total_seconds() / 60
            d = min(max(0.0, frueh), max((t2 - s.zeiten[T]).total_seconds() / 60, frueh))
            if -frueh_min <= d <= spaet_min:
                paare.append((abs(d), n, id(liste), k, ship, t))
    out: dict[str, tuple[str, datetime]] = {}
    for _d, n, lid, k, ship, t in sorted(paare, key=lambda x: x[:4]):
        if offen[n].trip_id in out or (lid, k) in belegt:
            continue
        belegt.add((lid, k))
        out[offen[n].trip_id] = (ship, t)
    return out


def ab_abweichung(i: IstFahrt, h: str, soll: datetime) -> float:
    """Abweichung Ist − Soll in Minuten an Halt h. Nach einer Meldungslücke
    liegt die Abfahrt zwischen der letzten Meldung am Anleger und der
    spätestmöglichen Zeit (i.spaet); gewertet wird der Zeitpunkt in diesem
    Fenster, der dem Fahrplan am nächsten liegt. „Zu früh“ heißt dann: auch
    die spätestmögliche Abfahrt lag vor dem Fahrplan (Stufe 4)."""
    frueh = (i.zeiten[h] - soll).total_seconds() / 60
    spaet = (i.spaet.get(h, i.zeiten[h]) - soll).total_seconds() / 60
    return min(max(0.0, frueh), max(spaet, frueh))


def abweichung(s: SollFahrt, i: IstFahrt) -> Optional[float]:
    """Abweichung Ist − Soll in Minuten (positiv = verspätet): Stufe 4 am
    ersten gemeinsamen Halt, mit --halte-alt der Median über alle
    gemeinsamen Halte; None, wenn die Ist-Fahrt nicht zur Soll-Fahrt passt
    (andere Linie/Richtung, fremde Halte, keine gemeinsamen Halte)."""
    if (s.linie, s.richtung) not in i.kandidaten:
        return None
    # Die beobachteten Halte müssen zur Haltefolge der Soll-Fahrt
    # passen. Ohne diese Bedingung könnte ein Lauf einer Linie der
    # Soll-Fahrt einer anderen zugeschlagen werden, sobald beide
    # Linien sich einen Anleger teilen.
    # Stufe 4, Regel 2 zu SCHEINHALT_ANLEGER: ein unsicherer Halt dort
    # schließt eine Soll-Fahrt ohne diesen Halt nicht aus.
    if (set(i.zeiten) - set(s.zeiten)) - AUSLASSBAR - (i.unsicher & SCHEINHALT_ANLEGER):
        return None
    gemeinsam = set(s.zeiten) & set(i.zeiten)
    if not gemeinsam:
        return None
    if HALTE_DICHT:
        # Stufe 4: Maßgeblich ist die Abfahrt am ersten gemeinsamen Halt —
        # in der Regel der Anfangshalt der Soll-Fahrt (Sicht des Fahrgasts
        # am Abfahrtsanleger; Entscheidung GQ 12/2026). Mit dem Median über
        # alle Halte zählte eine Fahrt, die unterwegs Verspätung sammelt,
        # bei dichten Daten als Ausfall (Kehrwieder 21.11., 62 ab
        # Finkenwerder 12:45: ab +6,2 min, an Landungsbrücken +10,3 min).
        h = next(h for h in s.zeiten if h in gemeinsam)
        return ab_abweichung(i, h, s.zeiten[h])
    return statistics.median(
        (i.zeiten[h] - s.zeiten[h]).total_seconds() / 60 for h in gemeinsam)


def abweichung_spaet(s: SollFahrt, i: IstFahrt) -> float:
    """Zweitrangiges Kriterium bei gleicher Abweichung: Abstand der
    spätestmöglichen Abfahrt am ersten gemeinsamen Halt zum Fahrplan.
    Deckt das Zeitfenster einer Ist-Fahrt zwei Fahrplanzeiten ab (Altona
    29.10., Airbus 17:59–18:07 für 18:00 und 18:07), gehört sie zur
    späteren, wenn ein anderes Schiff die frühere gefahren ist."""
    if not HALTE_DICHT:
        return 0.0
    h = next((h for h in s.zeiten if h in i.zeiten), None)
    if h is None:
        return 0.0
    return abs((i.spaet.get(h, i.zeiten[h]) - s.zeiten[h]).total_seconds() / 60)


def zu_frueh_zuordnen(soll: list[SollFahrt], ist: list[IstFahrt],
                      frueh_min: float, max_min: float
                      ) -> dict[str, tuple[IstFahrt, float]]:
    """Soll-Fahrten ohne Treffer, die ein Schiff zu früh gefahren hat.

    Gesucht wird unter den noch nicht zugeordneten Ist-Fahrten eine, die
    mehr als frueh_min, aber höchstens max_min Minuten vor dem Soll liegt.
    Gleiche Zuordnung wie abgleich(): kleinste Abweichung zuerst, jede
    Ist-Fahrt höchstens einmal. Ergebnis: trip_id -> (Ist-Fahrt, Abweichung).
    """
    kandidaten = []
    for si, s in enumerate(soll):
        for ii, i in enumerate(ist):
            d = abweichung(s, i)
            if d is not None and -max_min <= d < -frueh_min:
                kandidaten.append((abs(d), abweichung_spaet(s, i), si, ii, d))
    kandidaten.sort()
    out: dict[str, tuple[IstFahrt, float]] = {}
    belegt: set[int] = set()
    for _, _s, si, ii, d in kandidaten:
        if soll[si].trip_id in out or ii in belegt:
            continue
        out[soll[si].trip_id] = (ist[ii], d)
        belegt.add(ii)
    return out


def abgleich(soll: list[SollFahrt], ist: list[IstFahrt],
             frueh_min: float, spaet_min: float):
    """Ordnet jeder Soll-Fahrt höchstens eine Ist-Fahrt zu.

    Verglichen wird die Abweichung nach abweichung(): Stufe 4 am ersten
    gemeinsamen Halt, sonst der Median über alle gemeinsamen Halte. Beides
    erkennt auch Ist-Fahrten, deren Anfang im AIS fehlt.

    Zulässig ist eine Abweichung von höchstens frueh_min Minuten zu früh
    und spaet_min Minuten zu spät (Stufe 3: −2/+10). Bei mehreren
    Kandidaten gewinnt die kleinste Abweichung.
    """
    kandidaten = []
    for si, s in enumerate(soll):
        for ii, i in enumerate(ist):
            delta = abweichung(s, i)
            if delta is not None and -frueh_min <= delta <= spaet_min:
                n_gemeinsam = len(set(s.zeiten) & set(i.zeiten))
                kandidaten.append((abs(delta), abweichung_spaet(s, i),
                                   -n_gemeinsam, si, ii))

    kandidaten.sort()
    soll_belegt: dict[int, int] = {}
    ist_belegt: set[int] = set()
    for d, _s, _, si, ii in kandidaten:
        if si in soll_belegt or ii in ist_belegt:
            continue
        soll_belegt[si] = ii
        ist_belegt.add(ii)

    treffer = [(soll[si], ist[ii]) for si, ii in soll_belegt.items()]
    ausfaelle = [s for si, s in enumerate(soll) if si not in soll_belegt]
    ist_ohne_soll = [i for ii, i in enumerate(ist) if ii not in ist_belegt]
    return treffer, ausfaelle, ist_ohne_soll


def empfangsdichte(zeiten: list[datetime], t0: datetime, t1: datetime) -> int:
    return bisect.bisect_right(zeiten, t1) - bisect.bisect_left(zeiten, t0)


# ---------------------------------------------------------------------------
# AUSGABE
# ---------------------------------------------------------------------------


def hhmm(t: datetime) -> str:
    return t.astimezone(TZ).strftime("%H:%M")


def schreibe_csv(pfad: str, felder: list[str], zeilen: Iterable[dict]) -> None:
    with open(pfad, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=felder, delimiter=";")
        w.writeheader()
        for z in zeilen:
            w.writerow(z)


def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default="hadag_ais.sqlite")
    ap.add_argument("--fahrplan", nargs="+", default=["faehre_fahrplan.csv"],
                    help="eine oder mehrere Fahrplandateien, z.B. "
                         "faehre_fahrplan.csv fahrplan_68.csv")
    ap.add_argument("--gtfs-dir", default=".")
    ap.add_argument("--datum", required=True, help="Stichtag, z.B. 2026-09-21")
    ap.add_argument("--linien", default="62,64")
    ap.add_argument("--airbus-frei", default="",
                    help="Airbus-Schließtage ohne 68-Betrieb, z.B. "
                         "2026-12-21..2027-01-01,2026-10-02")
    ap.add_argument("--radius", type=float, default=200.0,
                    help="Geofence-Radius je Anleger in Metern")
    ap.add_argument("--sperrungen", default=SPERRUNGEN_DATEI,
                    help="CSV gesperrter Anleger (anleger;von;bis;quelle), Ortszeit")
    ap.add_argument("--nah", type=float, default=150.0,
                    help="Bis zu diesem Abstand (m) gilt ein Zwischenhalt als "
                         "angelaufen, unabhängig vom Tempo; darüber nur mit "
                         "einer Meldung unter 5 kn im 250-m-Umkreis")
    ap.add_argument("--frueh", type=float, default=2.0,
                    help="So viele Minuten darf eine Fahrt vor dem Soll liegen")
    ap.add_argument("--spaet", type=float, default=10.0,
                    help="So viele Minuten Verspätung zählen noch als gefahren")
    ap.add_argument("--zu-frueh-max", type=float, default=10.0,
                    help="Fahrten, die mehr als --frueh, aber höchstens so viele "
                         "Minuten zu früh ablegen, gelten als „zu früh abgelegt“ "
                         "(eigene Kategorie, kein Ausfall); 0 schaltet ab")
    ap.add_argument("--toleranz", type=float, default=25.0,
                    help="nur mit --toleranz-fest: altes Fenster ± Minuten")
    ap.add_argument("--min-meldungen", type=int, default=5,
                    help="Ab wie vielen Flottenmeldungen im Fenster ±15 min ein "
                         "fehlender Lauf als Ausfall gewertet wird")
    ap.add_argument("--out-dir", default=".")
    # --- Stufe 2 ---
    ap.add_argument("--min-korridor", type=int, default=3,
                    help="(1) Mindestzahl Meldungen im Korridor der Linie im "
                         "Fenster [Soll ab − 15 min, Soll an + 15 min]")
    ap.add_argument("--korridor", type=float, default=500.0,
                    help="(1) Breite des Linienkorridors je Seite in Metern")
    ap.add_argument("--tracker-luecke", type=float, default=30.0,
                    help="(1) Flottenweite Stille in Minuten, ab der ein "
                         "Tracker-Ausfall vorliegt; Fahrten bis zu dieser Zeit "
                         "daneben gelten als unklar")
    ap.add_argument("--alt-belastbar", action="store_true",
                    help="(1) abschalten: nur flottenweite Meldungen zählen")
    ap.add_argument("--auslassbar-alt", action="store_true",
                    help="Vergleich: nur Bubendey-Ufer auslassbar (vor Stufe 3)")
    ap.add_argument("--toleranz-fest", action="store_true",
                    help="Vergleich: altes symmetrisches Fenster ±--toleranz statt "
                         "--frueh/--spaet")
    ap.add_argument("--flotte-skript", default="hadag_ais_tracker.py",
                    help="(6) Tracker-Skript mit HADAG_FLEET (MMSI -> Name)")
    ap.add_argument("--namen-roh", action="store_true",
                    help="(6) abschalten: ship_name aus der Datenbank")
    ap.add_argument("--bezugszeit", default=None,
                    help="(7) Bezugszeitpunkt ISO, z.B. 2026-09-22T03:00; "
                         "Standard: Folgetag 03:00 Ortszeit")
    ap.add_argument("--bezug-jetzt", action="store_true",
                    help="(7) abschalten: Uhrzeit des Laufs")
    ap.add_argument("--halte-alt", action="store_true",
                    help="Stufe 4 abschalten: Halte wie bisher (erste/letzte Meldung "
                         "im Geofence, keine Durchfahrt-Erkennung)")
    ap.add_argument("--tabelle", default="positions",
                    choices=list(TRACKER_TABELLE),
                    help="Datenquelle der Fahrten: positions (nur aisstream), "
                         "positions_kombiniert (aisstream + lokaler Empfänger) oder "
                         "positions_ow_kombiniert (Open Waters + lokaler Empfänger). "
                         "Tracker-Lücken aus positions bzw. positions_openwaters.")
    args = ap.parse_args()

    global AUSLASSBAR, HALTE_DICHT, SPERRUNGEN
    SPERRUNGEN = lade_sperrungen(args.sperrungen)
    if args.auslassbar_alt:
        AUSLASSBAR = {"Bubendey-Ufer"}
    if args.halte_alt:
        HALTE_DICHT = False
        STOPS.update(ANLEGER_ALT)

    tag = date.fromisoformat(args.datum)
    linien = {x.strip() for x in args.linien.split(",") if x.strip()}
    airbus_frei = parse_tage(args.airbus_frei)
    os.makedirs(args.out_dir, exist_ok=True)

    # --- Fahrplan und Liniennetz ---
    trips, muster = lies_fahrplan(args.fahrplan)
    netz = netz_aus_mustern(muster)
    aktiv = aktive_services(args.gtfs_dir, tag)
    soll, verworfen = soll_fahrten(trips, tag, linien, aktiv, airbus_frei)

    # --- Stufe 2: Einstellungen ---
    flotte = {} if args.namen_roh else lade_flotte(args.flotte_skript)
    if args.toleranz_fest:
        frueh, spaet = args.toleranz, args.toleranz
    else:
        frueh, spaet = args.frueh, args.spaet
    if args.bezug_jetzt:
        jetzt = datetime.now(TZ)
    elif args.bezugszeit:
        jetzt = datetime.fromisoformat(args.bezugszeit)
        if jetzt.tzinfo is None:
            jetzt = jetzt.replace(tzinfo=TZ)
    else:
        jetzt = min(datetime.now(TZ),
                    datetime.combine(tag + timedelta(days=1), VERKEHRSTAG_ENDE, tzinfo=TZ))

    # --- AIS ---
    by_ship, alle_zeiten, alle_punkte = load_positions(args.db, tag, flotte=flotte,
                                                       tabelle=args.tabelle)
    tracker_tab = TRACKER_TABELLE[args.tabelle]
    zeiten_tracker = (alle_zeiten if args.tabelle == tracker_tab
                      else lade_tracker_zeiten(args.db, tag, tabelle=tracker_tab))
    if not alle_zeiten:
        sys.exit(f"Keine AIS-Positionen für {tag} in {args.db}.")

    alle_ist: list[IstFahrt] = []
    alle_leer: list[Leerfahrt] = []
    calls_je: dict[str, list[Call]] = {}
    for ship, pings in by_ship.items():
        calls = scheinhalte_entfernen(
            merge_doppelhalte(calls_for_ship(ship, pings, args.radius)), netz)
        calls_je[ship] = calls
        f, l = auswerten_schiff(calls, pings, netz, nah_m=args.nah)
        alle_ist.extend(f)
        alle_leer.extend(l)

    tag_start = datetime.combine(tag, datetime.min.time(), tzinfo=TZ)
    tag_ende = tag_start + timedelta(days=1)
    # Für die Beweisführung bleibt der gepufferte Bestand erhalten: eine
    # Fahrt um 24:01 des Verkehrstags liegt kalendarisch schon im Folgetag.
    leer_alle = list(alle_leer)
    alle_ist = [i for i in alle_ist if tag_start <= i.ab < tag_ende]
    alle_leer = [l for l in alle_leer if tag_start <= l.ab < tag_ende]
    for l in leer_alle:   # dieselben Objekte wie in alle_leer
        if l.von in FINKENWERDER_SEITE or l.nach in FINKENWERDER_SEITE:
            continue
        if l.ausgelassen:
            # z.B. 62 Bubendey-Ufer -> Dockland ohne Neumühlen: keine
            # Leerfahrt, sondern eine Linienfahrt mit ausgelassenem Halt
            l.einordnung = "Halt ausgelassen"
        elif l.einordnung in ("Leerfahrt", "unklar (AIS-Lücke)"):
            l.einordnung = "Umsetzfahrt (ohne Finkenwerder-Bezug)"
    tages_meldungen = len([t for t in alle_zeiten if tag_start <= t < tag_ende])

    # Flottenweite Funkstillen über den Verkehrstag (mit Puffer)
    luecken = tracker_luecken(zeiten_tracker, tag_start - timedelta(hours=3),
                              tag_ende + timedelta(hours=3), args.tracker_luecke)

    print("=" * 78)
    print(f"HADAG — Ausfälle Linien {', '.join(sorted(linien))} "
          f"am {tag.strftime('%d.%m.%Y')} ({['Mo','Di','Mi','Do','Fr','Sa','So'][tag.weekday()]})")
    print("=" * 78)
    print(f"AIS-Positionsmeldungen am Stichtag : {tages_meldungen}")
    print(f"Schiffe mit Meldungen              : {len(by_ship)}")
    print(f"Datenquelle                        : {args.tabelle}"
          + ("" if args.tabelle == tracker_tab else
             f" (Tracker-Lücken aus {tracker_tab}, {len(zeiten_tracker)} Meldungen)"))
    print(f"erkannte Fahrgastfahrten (alle Linien): {len(alle_ist)}")
    print("Methode Stufe 2                    : "
          f"(1) {'aus' if args.alt_belastbar else 'an'}, "
          f"Fenster {'±' + format(frueh, 'g') if args.toleranz_fest else f'−{frueh:g}/+{spaet:g}'} min, "
          f"(6) {'aus' if not flotte else f'an ({len(flotte)} MMSI)'}, "
          f"(7) {'aus' if args.bezug_jetzt else 'an'} — Bezug {jetzt.isoformat(timespec='minutes')}")
    print("Halte Stufe 4                      : "
          + ("aus (--halte-alt)" if not HALTE_DICHT else
             f"an — langsam < {LANGSAM_KN:g} kn, dicht ≤ {DICHT_S:g} s"))
    if not args.namen_roh and not flotte:
        print(f"WARNUNG: HADAG_FLEET aus {args.flotte_skript} nicht lesbar — "
              "Schiffsnamen aus der Datenbank.")
    print("Auslassbare Halte                  : " + ", ".join(sorted(AUSLASSBAR)))
    if luecken:
        print("Tracker-Lücken > {:.0f} min          : ".format(args.tracker_luecke) + ", ".join(
            f"{hhmm(a)}–{hhmm(b)}" for a, b in luecken))
    if aktiv is None:
        print("WARNUNG: keine Kalenderdaten gefunden — alle Fahrten des "
              "Fahrplans werden gewertet. Ausfallzahlen nicht belastbar.")
    if not os.path.exists(os.path.join(args.gtfs_dir, "calendar_dates.txt")):
        print("Hinweis: calendar_dates.txt fehlt — Feiertags- und "
              "Sonderregelungen sind nicht berücksichtigt.")
    if "68" in linien and not any(t["linie"] == "68" for t in trips.values()):
        print("WARNUNG: Linie 68 angefragt, aber kein 68-Fahrplan geladen — "
              "fahrplan_68.csv mit --fahrplan übergeben.")
    elif "68" in linien and tag.weekday() < 5 and tag not in airbus_frei \
            and not any(s.linie == "68" for s in soll):
        print("WARNUNG: Stichtag liegt außerhalb der Gültigkeit von "
              "fahrplan_68.csv — für Linie 68 kein Soll. Aktuellen Aushang "
              "in fahrplan_68_erzeugen.py eintragen.")
    print(f"Soll-Fahrten am Stichtag           : {len(soll)}"
          + (f"  ({verworfen} ohne verwertbare Halte übersprungen)" if verworfen else ""))

    ist_rel = [i for i in alle_ist
               if any(l in linien for l, _ in i.kandidaten)]
    treffer, ausfaelle, ist_ohne_soll = abgleich(soll, ist_rel, frueh, spaet)

    # Eine wiedergefundene Fahrt, bei der ein Fahrplanhalt nachweislich
    # ausgelassen wurde (Zeitbilanz reicht nicht), zählt als Ausfall: Die
    # Fahrgäste an diesem Halt wurden nicht befördert.
    def ausgelassener_halt(s: SollFahrt, schiff: Optional[str]) -> str:
        """Halt, den diese Soll-Fahrt nachweislich ausgelassen hat.

        Zugerechnet wird nur, wenn Ableger und Anleger der Fahrt ohne Halt
        beide auf der Strecke der Soll-Fahrt liegen, in dieser Reihenfolge,
        der ausgelassene Halt dazwischen, und die Abfahrt zur Soll-Zeit am
        Ableger passt.
        """
        folge = list(s.zeiten)
        for l in leer_alle:
            if not l.ausgelassen or (schiff and l.ship != schiff):
                continue
            if l.von not in s.zeiten or l.nach not in s.zeiten:
                continue
            i, j = folge.index(l.von), folge.index(l.nach)
            if j <= i:
                continue
            # Ohne Schiffsbezug (Soll-Fahrt gar nicht wiedergefunden) nur
            # eng gekoppelt zuordnen, sonst bekommt der Ausfall die
            # Leerfahrt eines anderen Schiffs als Begründung.
            tol = max(frueh, spaet) if schiff else 10.0
            if abs((l.ab - s.zeiten[l.von]).total_seconds()) / 60 > tol:
                continue
            for z in l.ausgelassen:
                if z in folge[i + 1:j]:
                    return z
        return ""

    halt_fehlt: dict[str, str] = {}
    behalten = []
    for s, i in treffer:
        z = ausgelassener_halt(s, i.ship)
        if z:
            ausfaelle.append(s)
            halt_fehlt[s.trip_id] = z
        else:
            behalten.append((s, i))
    treffer = behalten
    if HALTE_DICHT:
        # Stufe 4: Fällt die zugeordnete Ist-Fahrt wegen eines ausgelassenen
        # Halts heraus, kann ein anderes Schiff die Fahrt erbracht haben.
        # Beispiel 20.11.2026, 62 ab Finkenwerder 11:45: Elbmeile legte
        # 11:44:42 ab und fuhr an Neumühlen vorbei (Überführung), Oortkaten
        # 11:46:17 fuhr die Linienfahrt mit Halt. Zugeordnet war zuerst die
        # zeitlich nähere Elbmeile. Gesucht wird unter den freien
        # Ist-Fahrten im selben Fenster, kleinste Abweichung zuerst.
        for s in [x for x in ausfaelle if x.trip_id in halt_fehlt]:
            beste = None
            for i in ist_ohne_soll:
                d = abweichung(s, i)
                if d is None or not -frueh <= d <= spaet or ausgelassener_halt(s, i.ship):
                    continue
                if beste is None or abs(d) < beste[0]:
                    beste = (abs(d), i)
            if beste:
                treffer.append((s, beste[1]))
                ist_ohne_soll.remove(beste[1])
                ausfaelle.remove(s)
                del halt_fehlt[s.trip_id]
    for s in ausfaelle:
        if s.trip_id not in halt_fehlt:
            z = ausgelassener_halt(s, None)
            if z:
                halt_fehlt[s.trip_id] = z

    # Ist an einem Werktag keine einzige 68-Fahrt zu sehen, ist ein
    # Airbus-Schließtag die naheliegende Erklärung, nicht 145 Ausfälle.
    ist_68 = sum(1 for i in alle_ist if any(l == "68" for l, _ in i.kandidaten))
    kein_68_betrieb = "68" in linien and ist_68 == 0

    def ist_nah(a: str, b: str, meter: float = 1500.0) -> bool:
        pa = STOPS.get(a) or DEPOTS.get(a)
        pb = STOPS.get(b) or DEPOTS.get(b)
        return bool(pa and pb and hav(*pa, *pb) <= meter)

    def am_liegeplatz(s: SollFahrt, minuten: float = 8.0) -> str:
        """Fuhr ein Schiff zur Soll-Zeit dieselbe Relation, beginnend oder
        endend am Liegeplatz statt am Anleger? Typisch für die letzte Fahrt
        (64 um 00:01 -> Liegeplatz Finkenwerder West): Die Fahrt findet
        statt, der kurze Halt am Anleger wird nur nicht erfasst."""
        for l in leer_alle:
            if l.von not in DEPOTS and l.nach not in DEPOTS:
                continue
            if abs((l.ab - s.ab).total_seconds()) / 60 > minuten:
                continue
            if ist_nah(l.von, s.von) and ist_nah(l.nach, s.nach):
                return f"{l.ship} {hhmm(l.ab)} {l.von} → {l.nach}"
        return ""

    def liegeplatz_nah(name: str, meter: float = 1000.0) -> list[tuple[float, float]]:
        return [p for p in DEPOTS.values()
                if any(hav(*p, *q) <= meter for q in anleger_koords(name))]

    letzte_je: dict[tuple[str, str, str], SollFahrt] = {}
    for s in soll:
        k = (s.linie, s.von, s.nach)
        if k not in letzte_je or s.ab > letzte_je[k].ab:
            letzte_je[k] = s
    letzte_fahrten = {s.trip_id for s in letzte_je.values()}

    def erbracht_ueber_liegeplatz(s: SollFahrt, r_m: float = 250.0) -> str:
        """Endet (oder beginnt) die Fahrt an einem Liegeplatz neben dem
        Anleger, statt am Anleger selbst? Beispiel: letzte 64 um 00:01
        Teufelsbrück -> Liegeplatz Finkenwerder West. Die Fahrt gilt dann
        als erbracht. Geprüft wird direkt an der Fahrspur: Abfahrt am
        Ableger (oder Liegeplatz daneben) zur Soll-Zeit, danach Ankunft am
        Anleger oder am Liegeplatz daneben bis Soll-Ankunft + Toleranz."""
        # Nur die letzte Fahrt des Tages je Linie und Richtung, und nur
        # wenn sie tatsächlich am Liegeplatz endet — sonst könnte eine
        # Werkstatt- oder Umsetzfahrt tagsüber einen echten Ausfall decken.
        if s.trip_id not in letzte_fahrten:
            return ""
        start = anleger_koords(s.von)
        ziel = liegeplatz_nah(s.nach)
        if not ziel:
            return ""
        t_ab0 = s.ab - timedelta(minutes=10)
        t_ab1 = s.ab + timedelta(minutes=spaet)
        t_an1 = s.an + timedelta(minutes=spaet)
        for ship, pings in by_ship.items():
            t_start = None
            for t, lat, lon, _sog in pings:
                if t_start is None:
                    if t_ab0 <= t <= t_ab1 and any(hav(lat, lon, *p) <= r_m for p in start):
                        t_start = t
                elif t > t_an1:
                    break
                elif t > t_start + timedelta(minutes=2) and \
                        any(hav(lat, lon, *p) <= r_m for p in ziel) and \
                        not any(hav(lat, lon, *p) <= r_m for p in start):
                    return ship
        return ""

    rest = []
    for s in ausfaelle:
        schiff = erbracht_ueber_liegeplatz(s) if s.ab <= jetzt else ""
        if schiff:
            treffer.append((s, None))
        else:
            rest.append(s)
    ausfaelle = rest

    # Stufe 4, Linie 68: Beleg über Teufelsbrück. Airbus liegt im
    # Empfangsschatten (lokaler Empfänger, 4 Testtage: 26 708 Meldungen im
    # 200-m-Umkreis von Teufelsbrück, 3 375 an Airbus); fehlt der Halt in
    # Airbus, fehlen Hin- und Rückfahrt. Teufelsbrück wird gut empfangen:
    # Eine dort beobachtete Abfahrt Richtung Airbus (bzw. Ankunft von dort)
    # im Fenster belegt die Soll-Fahrt (Vorschlag GQ 12/2026). Test: 413
    # von 430 gefahrenen 68-Fahrten so belegt, 24 von 56 Ausfällen.
    beleg_T: dict[str, tuple[str, datetime]] = {}
    if HALTE_DICHT and "68" in linien:
        beleg_T = teufelsbrueck_beleg(
            [s for s in ausfaelle if s.linie == "68" and s.ab <= jetzt],
            [(s, i) for s, i in treffer if s.linie == "68"],
            calls_je, by_ship, frueh, spaet)
        if beleg_T:
            for s in [x for x in ausfaelle if x.trip_id in beleg_T]:
                treffer.append((s, None))
            ausfaelle = [s for s in ausfaelle if s.trip_id not in beleg_T]

    # Zu früh abgelegt: eigene Kategorie, kein Ausfall. Nur Soll-Fahrten
    # ohne nachweislich ausgelassenen Halt, nur noch freie Ist-Fahrten.
    zu_frueh: dict[str, tuple[IstFahrt, float]] = {}
    if args.zu_frueh_max > frueh and not args.toleranz_fest:
        offen = [s for s in ausfaelle if s.trip_id not in halt_fehlt and s.ab <= jetzt]
        zu_frueh = zu_frueh_zuordnen(offen, ist_ohne_soll, frueh, args.zu_frueh_max)
        ausfaelle = [s for s in ausfaelle if s.trip_id not in zu_frueh]
    zu_frueh_soll = [s for s in soll if s.trip_id in zu_frueh]

    # Stufe 4: Zu früh an einem Zwischenhalt. Die Zuordnung misst an der
    # Abfahrt am Anfangshalt; legt das Schiff an einem späteren Halt (nicht
    # dem Endhalt) mehr als frueh, höchstens zu_frueh_max Minuten vor dem
    # Fahrplan ab, ist die Fahrt ebenfalls „zu früh abgelegt“ — für die
    # Fahrgäste dort fährt sie zu früh (Entscheidung GQ 12/2026). Nur an
    # den Halten in ZU_FRUEH_HALTE (62: Neumühlen, Finkenwerder,
    # Landungsbrücken; 64: alle), nicht an Bedarfshalten der 62. Gemessen
    # wird die letzte langsame Meldung am Anleger; bei dünnen Daten liegt
    # sie eher zu spät, die Markierung greift dann seltener, nie zu Unrecht.
    frueh_unterwegs: dict[str, tuple[str, float]] = {}
    if HALTE_DICHT and args.zu_frueh_max > frueh and not args.toleranz_fest:
        for s_, i_ in treffer:
            if i_ is None or s_.linie not in ZU_FRUEH_HALTE:
                continue
            erlaubt = ZU_FRUEH_HALTE[s_.linie]
            for h in list(s_.zeiten)[:-1]:
                if h not in i_.zeiten or (erlaubt is not None and h not in erlaubt):
                    continue
                d_ = ab_abweichung(i_, h, s_.zeiten[h])
                if -args.zu_frueh_max <= d_ < -frueh and \
                        (s_.trip_id not in frueh_unterwegs or d_ < frueh_unterwegs[s_.trip_id][1]):
                    frueh_unterwegs[s_.trip_id] = (h, d_)

    ausfall_rows = []
    for s in ausfaelle:
        n = empfangsdichte(alle_zeiten, s.ab - timedelta(minutes=15),
                           s.ab + timedelta(minutes=15))
        if args.alt_belastbar:
            n_korr, luecke = None, False
        else:
            n_korr = korridor_meldungen(alle_punkte, alle_zeiten, s,
                                        s.ab - timedelta(minutes=15),
                                        s.an + timedelta(minutes=15), args.korridor)
            luecke = an_luecke(s.ab, s.an, luecken, args.tracker_luecke)
        if s.linie == "68" and kein_68_betrieb:
            bewertung = "unklar (kein 68-Betrieb erkennbar)"
        elif s.ab > jetzt - timedelta(minutes=spaet):
            bewertung = "unklar (Fahrt liegt in der Zukunft)"
        elif am_liegeplatz(s):
            bewertung = "unklar (Fahrt beginnt/endet am Liegeplatz)"
        elif s.trip_id in halt_fehlt:
            bewertung = f"Ausfall (belastbar) — Halt {halt_fehlt[s.trip_id]} ausgelassen"
        elif luecke:
            bewertung = "unklar (Tracker-Lücke)"
        elif n_korr is not None and n_korr < args.min_korridor:
            bewertung = "unklar (kein Empfang im Linienkorridor)"
        elif n >= args.min_meldungen:
            bewertung = "Ausfall (belastbar)"
        else:
            bewertung = "unklar (AIS-Lücke)"
        ausfall_rows.append({
            "linie": s.linie,
            "soll_ab": hhmm(s.ab),
            "soll_an": hhmm(s.an),
            "richtung": f"{s.von} → {s.nach}",
            "fahrtziel": s.richtung,
            "bewertung": bewertung,
            "ais_meldungen_im_fenster": n,
            "meldungen_im_korridor": "" if n_korr is None else n_korr,
            "trip_id": s.trip_id,
            "_ab": s.ab,
            "_stops": list(s.zeiten),
        })
    ausfall_rows.sort(key=lambda r: (r["_ab"], r["linie"]))
    belastbar = [r for r in ausfall_rows if r["bewertung"].startswith("Ausfall")]

    print(f"\nSoll-Fahrten mit AIS-Entsprechung   : {len(treffer)}")
    print(f"Soll-Fahrten ohne AIS-Entsprechung  : {len(ausfall_rows)}"
          f"  (belastbar: {len(belastbar)}, "
          f"unklar: {len(ausfall_rows) - len(belastbar)})")
    print(f"Soll-Fahrten zu früh abgelegt       : {len(zu_frueh)}"
          f"  (mehr als {frueh:g}, höchstens {args.zu_frueh_max:g} min vor Soll)")
    if HALTE_DICHT:
        print(f"  davon gefahren, an einem Halt zu früh: {len(frueh_unterwegs)}"
              f"  (nicht in der Zeile oben, gezählt unter „mit AIS-Entsprechung“)")
    print(f"AIS-Fahrten ohne Soll-Entsprechung  : {len(ist_ohne_soll) - len(zu_frueh)}")
    if kein_68_betrieb:
        print("Hinweis: keine einzige 68-Fahrt beobachtet — vermutlich "
              "Airbus-Schließtag; 68-Ausfälle nicht als belastbar gewertet.")

    print("\nJe Linie:  Soll  erkannt  belastb.Ausfall  unklar  Quote(belastbar)")
    for lin in sorted(linien, key=lambda x: (len(x), x)):
        n_soll = sum(1 for s in soll if s.linie == lin)
        n_tr = sum(1 for s, _ in treffer if s.linie == lin)
        n_b = sum(1 for r in belastbar if r["linie"] == lin)
        n_u = sum(1 for r in ausfall_rows if r["linie"] == lin) - n_b
        quote = f"{n_b / n_soll * 100:5.1f} %" if n_soll else "   –"
        print(f"  {lin:<7}{n_soll:>5}{n_tr:>9}{n_b:>17}{n_u:>8}{quote:>18}")

    print("\n" + "-" * 78)
    print("1) AUSGEFALLENE FAHRTEN (belastbar)")
    print("-" * 78)
    if belastbar:
        print(f"{'Linie':<6}{'Soll ab':<9}{'Soll an':<9}{'Richtung':<44}{'AIS':>5}")
        for r in belastbar:
            print(f"{r['linie']:<6}{r['soll_ab']:<9}{r['soll_an']:<9}"
                  f"{r['richtung'][:43]:<44}{r['ais_meldungen_im_fenster']:>5}")
    else:
        print("keine")

    for r in ausfall_rows:
        r.pop("_ab", None)
        r.pop("_stops", None)

    d = tag.isoformat()
    p1 = os.path.join(args.out_dir, f"ausfaelle_{d}.csv")
    schreibe_csv(p1, ["linie", "soll_ab", "soll_an", "richtung", "fahrtziel",
                      "bewertung", "ais_meldungen_im_fenster", "meldungen_im_korridor",
                      "trip_id"], ausfall_rows)
    # Vollständige Abgleichsliste: jede Soll-Fahrt mit Status. Grundlage
    # für die Website (importiere_auswertung.py).
    bew_je_trip = {r["trip_id"]: r["bewertung"] for r in ausfall_rows}
    abgl_rows = []
    for s_, i_ in treffer:
        fu = frueh_unterwegs.get(s_.trip_id)
        bt = beleg_T.get(s_.trip_id)
        abgl_rows.append({"linie": s_.linie, "trip_id": s_.trip_id,
                          "soll_ab": s_.ab.isoformat(timespec="seconds"),
                          "von": s_.von, "nach": s_.nach, "fahrtziel": s_.richtung,
                          "status": "zu_frueh" if fu else "gefahren",
                          "ist_ab": (i_.ab_spaet.isoformat(timespec="seconds") if i_
                                     else bt[1].isoformat(timespec="seconds") if bt else ""),
                          "schiff": i_.ship if i_ else bt[0] if bt else "",
                          "bewertung": (f"zu früh abgelegt in {fu[0]} ({fu[1]:+.1f} min)"
                                        if fu else "gefahren (Beleg Teufelsbrück)" if bt
                                        else "gefahren")})
    for s_ in zu_frueh_soll:
        i_, d_ = zu_frueh[s_.trip_id]
        abgl_rows.append({"linie": s_.linie, "trip_id": s_.trip_id,
                          "soll_ab": s_.ab.isoformat(timespec="seconds"),
                          "von": s_.von, "nach": s_.nach, "fahrtziel": s_.richtung,
                          "status": "zu_frueh",
                          "ist_ab": i_.ab_spaet.isoformat(timespec="seconds"),
                          "schiff": i_.ship,
                          "bewertung": f"zu früh abgelegt ({d_:+.1f} min)"})
    for s_ in ausfaelle:
        b = bew_je_trip.get(s_.trip_id, "")
        abgl_rows.append({"linie": s_.linie, "trip_id": s_.trip_id,
                          "soll_ab": s_.ab.isoformat(timespec="seconds"),
                          "von": s_.von, "nach": s_.nach, "fahrtziel": s_.richtung,
                          "status": "ausgefallen" if b.startswith("Ausfall") else "unbekannt",
                          "ist_ab": "", "schiff": "", "bewertung": b})
    abgl_rows.sort(key=lambda r: (r["soll_ab"], r["linie"]))
    p4 = os.path.join(args.out_dir, f"abgleich_{d}.csv")
    schreibe_csv(p4, ["linie", "trip_id", "soll_ab", "von", "nach", "fahrtziel",
                      "status", "ist_ab", "schiff", "bewertung"], abgl_rows)
    print(f"\nGeschrieben:\n  {p1}\n  {p4}")


if __name__ == "__main__":
    main()
