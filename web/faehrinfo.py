#!/usr/bin/env python3
"""
faehrinfo — gemeinsame Grundlage für Auswertung und Website
===========================================================
Enthält alles, was Soll-Import, Ist-Auswertung und API gemeinsam
brauchen: Anlegerkoordinaten, Liniennetz, Zeitbehandlung, Geofencing
und die Erkennung tatsächlich gefahrener Abfahrten aus AIS-Meldungen.

Die Anlegerkoordinaten stammen aus linienzuordnung.py (HVV-GTFS
stops.txt, je Anleger gemittelt), inzwischen an mehreren Stellen gegen
das beobachtete Anlegeverhalten korrigiert — siehe STOPS. Das
Liniennetz ebenso, einschließlich der dort dokumentierten Korrekturen:
die 66 wird nicht mehr betrieben, die 62 bedient ebenfalls die Achse
über Bubendey-Ufer, und die 68 fehlt im HVV-GTFS vollständig.

Grundannahmen über den Betrieb (aus der Fahrplan- und Ortskenntnis,
nicht aus den Daten abgeleitet):

  * Eine Linie wird immer vollständig bedient, so wie der Fahrplan sie
    ausweist. Einzige Ausnahme ist Bubendey-Ufer.
  * Wird ein Haltepunkt ausgelassen, war es keine Fahrgastfahrt,
    sondern eine Leerfahrt.
  * Relevant sind elbquerende Leerfahrten. Fahrten, die das Südufer
    nicht verlassen, bleiben außer Betracht.
"""

from __future__ import annotations

import bisect
import math
import os
import sqlite3
import unicodedata
from collections import defaultdict
from dataclasses import dataclass
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")

# --- Parameter, an einer Stelle einstellbar --------------------------------

RADIUS_M = 200.0          # Geofence um einen Anleger
STOPP_KN = 2.0            # darunter gilt ein Schiff als liegend
MAX_FAHRZEIT_MIN = 45.0   # längere Lücke gilt nicht mehr als eine Fahrt

# Ein Soll-Abfahrt gilt als gefahren, wenn eine Ist-Abfahrt derselben
# Linie in diesem Fenster um die Planzeit liegt.
FRUEH_MIN = 2             # so viel darf eine Fahrt vorzeitig starten (Stufe 3)
SPAET_MIN = 10            # so viel Verspätung zählt noch als gefahren (Stufe 3)

# Empfangsprüfung: Ein Ausfall darf nur behauptet werden, wenn der AIS-
# Empfang in dieser Stunde dicht genug war. Eine feste Zahl wäre brüchig
# — Flottengröße und Empfangsqualität ändern sich. Deshalb wird die
# Stunde mit dem Median derselben Tagesstunde über den Auswertungszeitraum
# verglichen: erreicht sie weniger als diesen Anteil, gilt der Empfang als
# zu dünn und die Soll-Abfahrt wird als "unbekannt" geführt.
EMPFANG_ANTEIL = 0.25
EMPFANG_ABSOLUT_MIN = 15      # unabhängig davon nie weniger als das

HEIMAT = "Finkenwerder"   # Anleger, um den sich die Website dreht
LINIEN_WEBSITE = ("62", "64")

# Zusätzlich eingelesen, aber nicht auf Ausfälle ausgewertet: Nur mit
# ihrem Fahrplan lässt sich entscheiden, ob eine Direktfahrt nach
# Landungsbrücken oder Blankenese eine Linienfahrt der 66 bzw. 65 war
# oder eine Leerfahrt.
LINIEN_SOLL = ("62", "64", "65")

# Anleger am Nordufer der Elbe. Eine Fahrt ab Finkenwerder dorthin quert
# den Strom — fährt sie leer, bleibt Beförderungskapazität ungenutzt,
# während die Querung für Fahrgäste nicht zur Verfügung steht.
NORDUFER = {
    "Teufelsbrück", "Neumühlen/Övelgönne", "Dockland",
    "Altona (Fischmarkt)", "Landungsbrücken", "Blankenese",
    "Elbphilharmonie", "Betriebshof Fischmarkt",
}


def ist_elbquerung(ziel: str) -> bool:
    return ziel in NORDUFER

# Welche Anleger dürfen ausgelassen werden? Bei der 62 Bubendey-Ufer,
# Dockland und Altona (Fischmarkt) (Stufe 3, wie AUSLASSBAR in
# ausfaelle_leerfahrten.py). Jeder andere ausgelassene Halt bedeutet:
# keine Fahrgastfahrt.
OPTIONALE_HALTE = {"Bubendey-Ufer", "Dockland", "Altona (Fischmarkt)"}

# Fehlt die Meldung eines Halts, lässt er sich aus der Fahrspur erschließen:
# Zieht das Schiff dicht am Anleger vorbei oder wird es dort langsam, hat es
# mit hoher Wahrscheinlichkeit gehalten — die Meldung unter STOPP_KN wurde
# nur nicht empfangen. Das unterscheidet die Linienfahrt
# Finkenwerder–Rüschpark–Teufelsbrück von der Leerfahrt, die ohne
# Annäherung an Rüschpark direkt nach Teufelsbrück durchfährt.
# Maßgeblich ist der Abstand, nicht die Geschwindigkeit. Ein Schiff, das
# anlegt, kommt dem Anleger auf wenige Dutzend Meter nahe — über alle
# Anlegungen des 21.09.2026 gemessen: Rüschpark im Median 8 m, Airbus 6 m,
# Dockland 11 m, Landungsbrücken 14 m, Finkenwerder 16 m. Ein Schiff im
# Fahrwasser bleibt deutlich weiter weg. Zum Vergleich: Eine schnurgerade
# Fahrt Finkenwerder–Teufelsbrück zieht rechnerisch 434 m an Rüschpark
# vorbei. Die Geschwindigkeit ist nur im Graubereich die Absicherung, denn
# beim Anlegen fehlen bei lückenhaftem Empfang oft gerade die langsamen
# Meldungen.
IMPLIZIT_NAH_M = 150.0      # so nah: Halt, unabhängig vom Tempo
IMPLIZIT_RADIUS_M = 250.0   # bis hierher nur zusammen mit ...
IMPLIZIT_KN = 5.0           # ... einer Meldung unter dieser Geschwindigkeit

# --- Empfangslücken über einem Anleger -------------------------------------
# Der Empfang ist lückenhaft. Fällt eine Lücke genau über einen Anleger,
# sieht die Spur aus wie eine Vorbeifahrt, obwohl das Schiff angelegt hat.
# Beispiel Harburg am 21.09.2026, 62 ab Finkenwerder 17:50: zwischen
# 18:00:31 und 18:06:02 kam keine Meldung. Der kleinste GEMESSENE Abstand
# zu Neumühlen/Övelgönne war 381 m — die Verbindungsgerade der beiden
# Meldungen führt aber 87 m am Anleger vorbei, und in den 331 Sekunden
# legte das Schiff nur 1047 m zurück, obwohl es vorher und nachher 10 kn
# meldete. Rund 127 Sekunden fehlen: genau die Dauer eines Anlegemanövers
# mit kurzem Aufenthalt.
#
# Deshalb wird zwischen zwei Meldungen interpoliert. Führt die Gerade nah
# genug am Anleger vorbei UND fehlt Zeit gegenüber dem gemeldeten
# Reisetempo, ist der Halt nicht widerlegt. Solche Fahrten gelten als
# unklar — weder als Leerfahrt noch als belegte Fahrgastfahrt.
# Die Schwellen sind an der beobachteten Verteilung ausgerichtet, nicht
# geschätzt. Über alle Zwischenhalt-Prüfungen des 21.09.2026, bei denen
# weder Nähe noch langsames Tempo gemeldet wurde, ergaben sich genau zwei
# Gruppen: Fehlzeiten von 127 bis 160 Sekunden (fünf Fälle, Fahrtlinie
# 87–199 m am Anleger) und Fehlzeiten um null oder gar kein Meldungspaar
# nah genug an der Fahrtlinie (vier Fälle). Dazwischen liegt nichts.
LUECKE_NAH_M = 250.0       # so nah muss die Fahrtlinie dem Anleger kommen
LUECKE_BELEG_S = 90.0      # ab hier gilt der Halt als belegt
LUECKE_UNKLAR_S = 45.0     # darunter, aber hierüber: unklar
REISE_MIN_KN = 4.0         # darunter ist eine Meldung kein Reisetempo

# Aufenthalt je Zwischenhalt, der bei der Fahrzeitprüfung zugestanden wird.
HALTEZEIT_MIN = 2.0


# --- Anleger ---------------------------------------------------------------
#
# Mehrere Werte wurden gegen das beobachtete Anlegeverhalten geprüft: je
# erkanntem Halt der kleinste Abstand der Meldungen zur hinterlegten
# Koordinate. Liegt dieser Wert über alle Halte hinweg eng um einen Betrag
# deutlich über null, sitzt die Koordinate versetzt — meist, weil der
# GTFS-Mittelwert eine Bushaltestelle am Anleger trifft statt den Steg.

STOPS: dict[str, tuple[float, float]] = {
    "Landungsbrücken Brücke 1": (53.54462, 9.97219),
    "Landungsbrücken Brücke 2": (53.54503, 9.97062),
    "Landungsbrücken Brücke 3": (53.54510, 9.96985),
    "Altona (Fischmarkt)":      (53.54409, 9.95244),
    "Dockland":                 (53.54303, 9.93549),
    "Waltershof":               (53.52565, 9.93720),
    "Köhlbrandhöft":            (53.53989, 9.93812),
    # Korrigiert: Anlegungen lagen im Median 120 m vom alten Wert
    # 53.52490/9.94199 entfernt, Spanne 112–126 m (n=12, Linie 61).
    "Neuhof":                   (53.524185, 9.940651),
    # Korrigiert: Anlegungen lagen im Median 114 m vom alten Wert
    # 53.54430/9.91496 entfernt, mit einer sehr engen Spanne (102–137 m).
    # Kritisch, weil IMPLIZIT_NAH_M bei 150 m liegt — echte Anlegungen
    # landeten damit knapp unter der Schwelle und einzelne Fälle wurden
    # auf den Meter entschieden.
    "Neumühlen/Övelgönne":      (53.543468, 9.914235),
    # Korrigiert: Anlegungen lagen im Median 69 m vom alten Wert
    # 53.53963/9.88489 entfernt (n=75). Ohne Folge für die Ausfall-
    # auswertung, weil Bubendey-Ufer ausgelassen werden darf — aber der
    # Geofence sitzt damit wieder mittig.
    "Bubendey-Ufer":            (53.540187, 9.885317),
    # Korrigiert: HVV-GTFS-Station 51980 (Stege 519304/519305), die von
    # den Linien 62, 64 und 65 tatsächlich angefahren wird. Der frühere
    # Wert 53.53524/9.87902 stammte aus Station 51014 "Finkenwerder
    # (Fähre)" — das ist die BUSHALTESTELLE am Anleger, 134 m weiter
    # landeinwärts, und sie kommt in keiner Fährfahrt vor.
    "Finkenwerder":             (53.536444, 9.878914),
    "Rüschpark":                (53.54161, 9.86336),
    # Korrigiert: Anlegungen lagen im Median 141 m vom alten Wert
    # 53.54756/9.86366 entfernt, Spanne 135–155 m. Vom 200-m-Geofence
    # blieben damit nur rund 45 m Luft.
    "Teufelsbrück":             (53.546427, 9.862697),
    "Airbus (Schiffsanleger)":  (53.54480, 9.84095),
    # NICHT geprüft: Blankenese sieht nach demselben Versatz aus (139 m an
    # der einzigen beobachteten Anlegung), Cranz hatte gar keine. Beide
    # gehören zur 65, die nur am Wochenende fährt — nachmessen, sobald
    # genug Wochenenddaten vorliegen.
    "Blankenese":               (53.55704, 9.80383),
    "Cranz":                    (53.53597, 9.77969),
    "Elbphilharmonie":          (53.54034, 9.98661),
    # Korrigiert: Median 71 m versetzt, Spanne 58–78 m (n=37, Linie 72).
    "Arningstraße":             (53.536983, 9.985360),
    "Steinwerder":              (53.54007, 9.96605),
    # Korrigiert: Median 148 m versetzt, Spanne 136–161 m (n=37, Linie 73).
    "Argentinienbrücke":        (53.528235, 9.976050),
    # Korrigiert: Median 116 m versetzt, Spanne 90–119 m (n=30, Linie 73).
    "Ernst-August-Schleuse":    (53.524259, 9.981883),
}

# Keine Fahrgastfahrten: Halte hier bedeuten Leerfahrt oder Betriebsende
DEPOTS: dict[str, tuple[float, float]] = {
    "Betriebshof Fischmarkt":       (53.54489, 9.95693),
    "Liegeplatz Südost":            (53.44764, 10.09572),
    "Liegeplatz Finkenwerder Süd":  (53.53292, 9.88381),
    "Liegeplatz Finkenwerder West": (53.53657, 9.87079),
}

LANDUNGSBRUECKEN = {"Landungsbrücken Brücke 1", "Landungsbrücken Brücke 2",
                    "Landungsbrücken Brücke 3"}

LINES: dict[str, list[str]] = {
    "61": ["Landungsbrücken", "Altona (Fischmarkt)", "Dockland",
           "Köhlbrandhöft", "Waltershof", "Neuhof"],
    "62": ["Landungsbrücken", "Altona (Fischmarkt)", "Dockland",
           "Neumühlen/Övelgönne", "Bubendey-Ufer", "Finkenwerder"],
    "64": ["Teufelsbrück", "Rüschpark", "Finkenwerder"],
    "65": ["Blankenese", "Finkenwerder"],
    # Die 66 (Direktverbindung Landungsbrücken–Finkenwerder) wird nicht
    # mehr betrieben und ist deshalb aus dem Modell genommen. Eine
    # Direktfahrt Finkenwerder–Landungsbrücken gilt damit als Fahrt der
    # 62, die sämtliche Zwischenanleger ausgelassen hat — also als
    # elbquerende Leerfahrt, was sie dann auch ist.
    "68": ["Teufelsbrück", "Airbus (Schiffsanleger)"],
    "72": ["Landungsbrücken", "Elbphilharmonie", "Arningstraße"],
    "73": ["Landungsbrücken", "Argentinienbrücke", "Ernst-August-Schleuse"],
    "75": ["Landungsbrücken", "Steinwerder"],
}

# Haltefolgen ab HEIMAT, aus dem Fahrplan übernommen. Solange leer, gilt
# allein LINES. auswertung.py füllt sie über setze_routen() aus dem GTFS,
# damit auch Fahrplanvarianten erkannt werden — etwa die 62 ab
# Finkenwerder über Rüschpark, Airbus und Teufelsbrück, die es an
# Werktagen einmal am späten Abend gibt und die in LINES nicht abbildbar
# ist, ohne die gewöhnliche 62 zu verfälschen.
# Je Linie eine Liste aus (Haltefolge, Zahl der Fahrten im Fahrplan). Die
# Häufigkeit entscheidet Gleichstände: Rüschpark ist auf der 64 der erste
# Halt ab Finkenwerder (49 Fahrten am Werktag) und auf der 62-Variante
# ebenfalls (eine Fahrt). Ohne Gewichtung würde die Ausnahme die Regel
# verdrängen und sämtliche 64-Abfahrten als 62 gelten.
ROUTEN: dict[str, list[tuple[list[str], int]]] = {}


def setze_routen(routen: dict[str, list]) -> None:
    """Haltefolgen ab HEIMAT aus dem Fahrplan übernehmen.

    Akzeptiert je Linie entweder eine Liste von Haltefolgen oder eine
    Liste von (Haltefolge, Anzahl Fahrten).
    """
    ROUTEN.clear()
    for linie, folgen in routen.items():
        sauber: list[tuple[list[str], int]] = []
        for eintrag in folgen:
            if isinstance(eintrag, tuple):
                folge, anzahl = eintrag
            else:
                folge, anzahl = eintrag, 1
            if folge:
                sauber.append((list(folge), int(anzahl)))
        if sauber:
            ROUTEN[linie] = sauber


# --- GTFS-Haltestellennamen auf Anleger abbilden ---------------------------
# Reihenfolge ist wichtig: spezifischere Schlüssel zuerst. "Finkenwerder"
# steht zuletzt, weil andere Anleger den Ortsnamen im Namen führen können.
_NAME_KEYS: list[tuple[str, str]] = [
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


def _falte(s: str) -> str:
    s = (s or "").lower().replace("ß", "ss")
    s = unicodedata.normalize("NFKD", s)
    return "".join(c for c in s if not unicodedata.combining(c))


def anleger_aus_gtfs(name: str) -> str | None:
    """GTFS-Haltestellenname -> Anleger, oder None.

    None heißt: dieser Halt ist im Geofence gar nicht abgebildet (etwa
    "Theater im Hafen"). Er kann dann weder erkannt noch vermisst werden
    und wird bei der Prüfung übersprungen.
    """
    f = _falte(name)
    for schluessel, anleger in _NAME_KEYS:
        if schluessel in f:
            return anleger
    return None


def _edge_index() -> dict[frozenset, list[str]]:
    """Haltestellenpaar -> mögliche Linien (auch bei einem übersprungenen
    Halt, da Fähren Anleger bedarfsweise auslassen).

    Nur für die Live-Auskunft gedacht, wo es genügt, die Linie eines
    fahrenden Schiffs grob zu erschließen. Für die Ausfallauswertung ist
    linie_fuer_ziel() zuständig, die den Fahrplan heranzieht.
    """
    idx: dict[frozenset, list[str]] = defaultdict(list)
    for linie, stops in LINES.items():
        for i, a in enumerate(stops):
            for j, b in enumerate(stops):
                if 0 < abs(i - j) <= 2:
                    key = frozenset((a, b))
                    if linie not in idx[key]:
                        idx[key].append(linie)
    return idx


EDGE_INDEX = _edge_index()


def canon(stop: str | None) -> str | None:
    return "Landungsbrücken" if stop in LANDUNGSBRUECKEN else stop


def routen_ab(linie: str, halt: str) -> list[tuple[list[str], int]]:
    """Haltefolgen einer Linie in Fahrtrichtung weg von `halt`, mit Gewicht.

    Aus dem Fahrplan, sofern setze_routen() aufgerufen wurde; sonst die
    eine Folge aus LINES. Mehrere Folgen sind der Normalfall, sobald der
    Fahrplan Varianten kennt.
    """
    aus_fahrplan = [(f, n) for f, n in ROUTEN.get(linie, []) if f]
    if aus_fahrplan:
        return aus_fahrplan
    stops = LINES.get(linie, [])
    if halt not in stops:
        return []
    k = stops.index(halt)
    if k == len(stops) - 1:
        return [(list(reversed(stops[:k])), 1)]
    if k == 0:
        return [(stops[1:], 1)]
    return []


def route_ab(linie: str, halt: str) -> list[str]:
    """Die Halte einer Linie in Fahrtrichtung weg von `halt`.

    Finkenwerder ist bei allen hier betrachteten Linien ein Endpunkt,
    deshalb gibt es genau eine Richtung. Für die 64 ergibt das
    [Rüschpark, Teufelsbrück], für die 62 [Bubendey-Ufer, Neumühlen,
    Dockland, Altona, Landungsbrücken]. Kennt der Fahrplan mehrere
    Varianten, liefert diese Funktion die längste — für alles, was die
    Varianten unterscheiden muss, ist beste_route() zuständig.
    """
    folgen = routen_ab(linie, halt)
    return max(folgen, key=lambda fn: len(fn[0]))[0] if folgen else []


def beste_route(linie: str, halt: str, ziel: str) -> list[str] | None:
    """Die Haltefolge, auf der `ziel` am frühesten nach `halt` kommt."""
    treffer = [(f, n) for f, n in routen_ab(linie, halt) if ziel in f]
    if not treffer:
        return None
    return min(treffer, key=lambda fn: (fn[0].index(ziel), -fn[1]))[0]


def _passt_folge(beobachtet: list[str], route: list[str]) -> int:
    """Wie viele der beobachteten Halte liegen der Reihe nach auf `route`?

    Gezählt wird ab dem ersten beobachteten Halt, solange die Reihenfolge
    stimmt. Ausgelassene oder nicht empfangene Halte der Route schaden
    nicht — ein Halt, der auf der Route gar nicht vorkommt oder in der
    falschen Reihenfolge auftaucht, beendet die Zählung.
    """
    i, treffer = -1, 0
    for halt in beobachtet:
        if halt not in route:
            break
        k = route.index(halt)
        if k <= i:
            break
        i, treffer = k, treffer + 1
    return treffer


def linie_fuer_folge(beobachtet: list[str],
                     halt: str = HEIMAT) -> str | None:
    """Welche Linie erklärt diese Folge angelaufener Anleger am besten?

    Der erste Folgehalt allein genügt nicht: Rüschpark ist der erste Halt
    der 64 ab Finkenwerder und zugleich der erste Halt der seltenen
    62-Variante über Airbus und Teufelsbrück. Erst der weitere Verlauf
    trennt die beiden. Gewertet wird deshalb, wie viele der beobachteten
    Anleger der Reihe nach auf eine Haltefolge passen; bei Gleichstand
    entscheidet, wie früh der erste Halt auf der Route liegt, und danach,
    wie viele Fahrten diese Route im Fahrplan hat.
    """
    if not beobachtet:
        return None
    bester, bewertung = None, None
    for linie in set(LINES) | set(ROUTEN):
        for route, anzahl in routen_ab(linie, halt):
            if beobachtet[0] not in route:
                continue
            kennzahl = (_passt_folge(beobachtet, route),
                        -route.index(beobachtet[0]),
                        anzahl)
            if bewertung is None or kennzahl > bewertung:
                bester, bewertung = linie, kennzahl
    return bester


def linie_fuer_ziel(ziel: str, halt: str = HEIMAT) -> str | None:
    """Welche Linie verbindet `halt` mit diesem ersten Folgehalt?

    Kurzform von linie_fuer_folge() für Aufrufer, die nur einen Halt
    kennen. Die Auswertung sollte linie_fuer_folge() benutzen.
    """
    return linie_fuer_folge([ziel], halt)


def verschmelze(hs: list["Halt"]) -> list["Halt"]:
    """Aufeinanderfolgende Halte am selben Ort zu einem zusammenziehen.

    Ein Schiff kann den Geofence kurz verlassen und wieder betreten —
    durch Ungenauigkeit der Position oder weil es am Anleger verholt.
    Ohne dieses Zusammenziehen zerfällt ein Aufenthalt in zwei, und die
    Auswertung sieht eine Abfahrt von Finkenwerder nach Finkenwerder.
    """
    out: list[Halt] = []
    for h in hs:
        if out and out[-1].ort == h.ort and out[-1].ist_depot == h.ist_depot:
            out[-1] = Halt(h.ort, h.ist_depot, out[-1].ankunft, h.abfahrt)
        else:
            out.append(h)
    return out


def linien_fuer(a: str, b: str) -> list[str]:
    return EDGE_INDEX.get(frozenset((a, b)), [])


# --- Geometrie -------------------------------------------------------------

def hav(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Entfernung in Metern."""
    R = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def abstand_zur_strecke(punkt: tuple[float, float],
                        a: tuple[float, float],
                        b: tuple[float, float]) -> float:
    """Kürzester Abstand eines Punktes zur Strecke a–b, in Metern.

    Damit lässt sich beurteilen, wie nah ein Schiff einem Anleger gekommen
    SEIN MUSS, während zwischen zwei Meldungen keine Position vorlag. Auf
    Elbe-Distanzen genügt die Näherung über eine ebene Projektion; der
    Längengrad wird mit dem Kosinus der Breite gestaucht.
    """
    k = math.cos(math.radians(punkt[0]))
    ax, ay = (a[1] - punkt[1]) * k, a[0] - punkt[0]
    bx, by = (b[1] - punkt[1]) * k, b[0] - punkt[0]
    dx, dy = bx - ax, by - ay
    if dx == 0.0 and dy == 0.0:
        return math.hypot(ax, ay) * 111_320
    t = -(ax * dx + ay * dy) / (dx * dx + dy * dy)
    t = max(0.0, min(1.0, t))
    return math.hypot(ax + t * dx, ay + t * dy) * 111_320


def locate(lat: float, lon: float,
           radius: float = RADIUS_M) -> tuple[str | None, bool]:
    """(Name, ist_depot) — oder (None, False) auf freier Strecke."""
    best, bd, dep = None, radius, False
    for name, (a, b) in STOPS.items():
        if abs(lat - a) > 0.004 or abs(lon - b) > 0.007:
            continue
        d = hav(lat, lon, a, b)
        if d < bd:
            best, bd, dep = name, d, False
    for name, (a, b) in DEPOTS.items():
        if abs(lat - a) > 0.004 or abs(lon - b) > 0.007:
            continue
        d = hav(lat, lon, a, b)
        if d < bd:
            best, bd, dep = name, d, True
    return best, dep


# --- Zeit ------------------------------------------------------------------

def parse_ts(raw: str) -> datetime:
    """aisstream-Zeitstempel -> Ortszeit.

    Format in der Datenbank: '2026-09-12 20:03:11.123456789 +0000 UTC'.
    """
    raw = raw.split(" +0000")[0].replace("T", " ")
    # ISO-Schreibweisen anderer Quellen: '...Z' bzw. '...+00:00'
    raw = raw.removesuffix("Z").removesuffix("+00:00").strip()
    if "." in raw:
        d, f = raw.split(".")
        dt = datetime.strptime(f"{d}.{f[:6]}", "%Y-%m-%d %H:%M:%S.%f")
    else:
        dt = datetime.strptime(raw[:19], "%Y-%m-%d %H:%M:%S")
    return dt.replace(tzinfo=timezone.utc).astimezone(BERLIN)


def utc_praefix(dt: datetime) -> str:
    """Vergleichspräfix für ts_utc — die Spalte ist TEXT und lexikografisch
    sortierbar, deshalb reicht ein String-Vergleich für Zeitfenster."""
    return dt.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S")


def gtfs_zeit(hhmmss: str, tag: date) -> datetime:
    """GTFS-Zeit -> Ortszeit. Stunden ab 24 gehören zum Folgetag."""
    teile = hhmmss.split(":")
    h, m = int(teile[0]), int(teile[1])
    s = int(teile[2]) if len(teile) > 2 else 0
    zusatz, h = divmod(h, 24)
    basis = datetime.combine(tag, time(h, m, s), tzinfo=BERLIN)
    return basis + timedelta(days=zusatz)


# --- Datenzugriff ----------------------------------------------------------

def oeffne_tracker(pfad: str) -> sqlite3.Connection:
    """Nur-Lese-Verbindung zur Tracker-Datenbank.

    Der Tracker schreibt laufend in dieselbe Datei. Nur-Lese-Zugriff plus
    busy_timeout verhindert, dass die Auswertung den Schreibvorgang stört
    oder an einer kurzen Sperre scheitert.
    """
    conn = sqlite3.connect(f"file:{pfad}?mode=ro", uri=True, timeout=10)
    conn.execute("PRAGMA busy_timeout = 10000")
    return conn


@dataclass
class Ping:
    zeit: datetime
    lat: float
    lon: float
    sog: float


# Quellen der Live-Auskunft (/api/live, /api/flotte). Fehlt eine Tabelle,
# wird sie übersprungen; so fällt die Seite nicht aus, wenn eine Quelle
# (z. B. aisstream, abgeschaltet 31.12.2026) nichts mehr liefert.
# Die nächtliche Auswertung ist davon nicht berührt (TABELLE in
# web/nacht_auswertung.sh).
LIVE_TABELLEN = tuple(
    t.strip() for t in os.environ.get(
        "HADAG_LIVE_TABELLEN",
        "positions,positions_lokal,positions_openwaters").split(",")
    if t.strip().isidentifier())


def live_quellen(conn: sqlite3.Connection) -> list[tuple[str, str]]:
    """Vorhandene Live-Tabellen mit ihrem Datums-Trennzeichen (' ' oder 'T').

    ts_utc ist TEXT und wird per String-Vergleich gefiltert. aisstream und
    der lokale Empfänger schreiben 'YYYY-MM-DD HH:MM:SS…'; schreibt eine
    Quelle ISO mit 'T', muss das Vergleichspräfix dazu passen.
    """
    quellen = []
    for t in LIVE_TABELLEN:
        if not conn.execute("SELECT 1 FROM sqlite_master WHERE type IN "
                            "('table','view') AND name = ?", (t,)).fetchone():
            continue
        z = conn.execute(f"SELECT ts_utc FROM {t} ORDER BY rowid DESC "
                         "LIMIT 1").fetchone()
        trenner = "T" if z and len(z[0]) > 10 and z[0][10] == "T" else " "
        quellen.append((t, trenner))
    return quellen


def praefix_fuer(dt: datetime, trenner: str) -> str:
    """utc_praefix() im Format der jeweiligen Tabelle."""
    return utc_praefix(dt).replace(" ", trenner, 1)


def lade_pings(conn: sqlite3.Connection, von: datetime,
               bis: datetime) -> dict[str, list[Ping]]:
    """Meldungen im Zeitfenster aus allen Live-Quellen, je Schiff sortiert."""
    rows = []
    for tabelle, tr in live_quellen(conn):
        rows += conn.execute(
            f"SELECT ship_name, ts_utc, lat, lon, sog FROM {tabelle} "
            "WHERE ts_utc >= ? AND ts_utc < ? AND lat IS NOT NULL "
            "AND lon IS NOT NULL",
            (praefix_fuer(von, tr), praefix_fuer(bis, tr)),
        ).fetchall()
    je_schiff: dict[str, list[Ping]] = defaultdict(list)
    for name, ts, lat, lon, sog in rows:
        try:
            t = parse_ts(ts)
        except ValueError:
            continue
        je_schiff[name].append(Ping(t, lat, lon, sog or 0.0))
    for lst in je_schiff.values():
        lst.sort(key=lambda p: p.zeit)
    return dict(je_schiff)


def meldungen_je_stunde(conn: sqlite3.Connection, von: datetime,
                        bis: datetime) -> dict[datetime, int]:
    """Empfangsdichte: Meldungen je voller Ortszeit-Stunde."""
    rows = conn.execute(
        "SELECT ts_utc FROM positions WHERE ts_utc >= ? AND ts_utc < ?",
        (utc_praefix(von), utc_praefix(bis)),
    ).fetchall()
    je_stunde: dict[datetime, int] = defaultdict(int)
    for (ts,) in rows:
        try:
            t = parse_ts(ts)
        except ValueError:
            continue
        je_stunde[t.replace(minute=0, second=0, microsecond=0)] += 1
    return dict(je_stunde)


def _median(werte: list[int]) -> float:
    if not werte:
        return 0.0
    s = sorted(werte)
    m = len(s) // 2
    return float(s[m]) if len(s) % 2 else (s[m - 1] + s[m]) / 2


def empfangsschwellen(dichte: dict[datetime, int]) -> dict[int, float]:
    """Je Tagesstunde die Mindestzahl an Meldungen für eine Ausfallaussage.

    Maßstab ist der Median derselben Tagesstunde über den gesamten
    Zeitraum. Nachts werden naturgemäß weniger Meldungen empfangen als
    mittags; ein stunden-spezifischer Vergleich verhindert, dass ruhige
    Nachtstunden pauschal als Empfangsausfall gelten. Stunden ganz ohne
    Meldung stehen nicht in `dichte` und gehen deshalb auch nicht in den
    Median ein — ein Totalausfall des Trackers senkt die Schwelle also
    nicht.
    """
    je_tagesstunde: dict[int, list[int]] = defaultdict(list)
    for stunde, anzahl in dichte.items():
        je_tagesstunde[stunde.hour].append(anzahl)
    return {h: max(EMPFANG_ABSOLUT_MIN, EMPFANG_ANTEIL * _median(werte))
            for h, werte in je_tagesstunde.items()}


def empfang_ausreichend(dichte: dict[datetime, int],
                        schwellen: dict[int, float],
                        zeitpunkt: datetime) -> bool:
    stunde = zeitpunkt.replace(minute=0, second=0, microsecond=0)
    schwelle = schwellen.get(zeitpunkt.hour, EMPFANG_ABSOLUT_MIN)
    return dichte.get(stunde, 0) >= schwelle


# --- Halte und Abfahrten ---------------------------------------------------

@dataclass
class Halt:
    ort: str
    ist_depot: bool
    ankunft: datetime
    abfahrt: datetime


def halte(pings: list[Ping], radius: float = RADIUS_M,
          stopp_kn: float = STOPP_KN) -> list[Halt]:
    """Aufenthalte am selben Ort.

    Ein Geofence-Treffer allein genügt nicht: ein Schiff, das mit Fahrt
    voraus innerhalb des Radius an einem Anleger vorbeifährt, hält dort
    nicht. Als Halt zählt nur, wer im Geofence mindestens einmal unter
    `stopp_kn` Knoten gemeldet hat.
    """
    out: list[Halt] = []
    cur: str | None = None
    start = last = None
    dep, vmin = False, 99.0
    for p in pings:
        loc, is_dep = locate(p.lat, p.lon, radius)
        loc = canon(loc)
        if loc != cur:
            if cur is not None and vmin < stopp_kn:
                out.append(Halt(cur, dep, start, last))
            cur, start, dep, vmin = loc, p.zeit, is_dep, p.sog
        else:
            vmin = min(vmin, p.sog)
        last = p.zeit
    if cur is not None and vmin < stopp_kn:
        out.append(Halt(cur, dep, start, last))
    return [h for h in out if h.ort is not None]


def annaeherung(spur: list[Ping], anleger: str) -> tuple[float, float | None]:
    """Wie nah kam das Schiff dem Anleger, und wie langsam war es dabei?

    Rückgabe: (kleinster Abstand in Metern, kleinste Geschwindigkeit
    innerhalb des Umkreises — None, wenn der Umkreis nie erreicht wurde).
    Diese Rohwerte stehen in der Diagnose, damit sich die Schwellen an
    beobachtetem Verhalten ausrichten lassen statt an einer Schätzung.
    """
    if anleger not in STOPS or not spur:
        return (float("inf"), None)
    a, b = STOPS[anleger]
    abstaende = [(hav(p.lat, p.lon, a, b), p.sog) for p in spur]
    nah = [sog for d, sog in abstaende if d <= IMPLIZIT_RADIUS_M]
    return (min(d for d, _ in abstaende), min(nah) if nah else None)


def fehlzeit(p1: Ping, p2: Ping) -> float:
    """Sekunden, die zwischen zwei Meldungen fehlen.

    Beide Meldungen nennen ein Reisetempo. Wäre das Schiff durchgehend so
    gefahren, hätte es die Luftlinie in `soll` Sekunden zurückgelegt. Was
    darüber hinaus vergangen ist, war Zeit ohne Fahrt: ein Anlegemanöver,
    ein Aufenthalt, ein Umweg. Gerechnet wird mit dem KLEINEREN der beiden
    gemeldeten Tempi, damit die Fehlzeit eher unter- als überschätzt wird.

    Null, wenn eine der Meldungen kein Reisetempo zeigt — dann ist die
    Aussage nicht belastbar.
    """
    dt = (p2.zeit - p1.zeit).total_seconds()
    tempo = min(p1.sog, p2.sog)
    if dt <= 0 or tempo < REISE_MIN_KN:
        return 0.0
    strecke = hav(p1.lat, p1.lon, p2.lat, p2.lon)
    soll = strecke / (tempo * 1852 / 3600)
    return dt - soll


def luecke_ueber_anleger(spur: list[Ping],
                         anleger: str) -> tuple[float, float] | None:
    """Gibt es eine Empfangslücke, die einen Halt verdecken könnte?

    Gesucht wird das Meldungspaar, dessen Verbindungsgerade nah am
    Anleger vorbeiführt und in dem am meisten Zeit fehlt. Rückgabe:
    (Abstand der Geraden, fehlende Sekunden), oder None, wenn keine
    Meldung nah genug an der Fahrtlinie liegt.

    Nicht die Länge der Lücke entscheidet, sondern die fehlende Zeit.
    Eine Durchfahrt mit gleichbleibendem Tempo hat auch über zwei Minuten
    Stille keine Fehlzeit — die Luftlinie passt dann zur verstrichenen
    Zeit. Ein Anlegemanöver hinterlässt dagegen rund zwei Minuten, die
    sich mit dem gemeldeten Reisetempo nicht erklären lassen.
    """
    if anleger not in STOPS or len(spur) < 2:
        return None
    ziel = STOPS[anleger]
    bester: tuple[float, float] | None = None
    for p1, p2 in zip(spur, spur[1:]):
        d = abstand_zur_strecke(ziel, (p1.lat, p1.lon), (p2.lat, p2.lon))
        if d > LUECKE_NAH_M:
            continue
        fehlt = fehlzeit(p1, p2)
        if bester is None or fehlt > bester[1]:
            bester = (d, fehlt)
    return bester


def beurteile_anleger(spur: list[Ping], anleger: str) -> bool | None:
    """Wurde der Anleger bedient?

    True  — ja: das Schiff kam ihm so nahe oder wurde dort so langsam,
            dass nur ein Anlegemanöver das erklärt; oder es fehlt in
            einer Empfangslücke über dem Anleger so viel Zeit, dass nur
            ein Aufenthalt sie erklärt.
    False — nein: es ist vorbeigefahren. Damit war die Fahrt keine
            Fahrgastfahrt, denn eine Linie wird vollständig bedient.
    None  — unklar: es fehlt Zeit, aber zu wenig für ein sicheres Urteil.

    Der Zeitvergleich ist der Grund für diese Funktion. Ohne ihn wird
    jede Empfangslücke über einem Anleger zum Beweis des Gegenteils —
    genau das passierte der Harburg am 21.09.2026 auf der 62 ab
    Finkenwerder 17:50.
    """
    if anleger not in STOPS or not spur:
        return None
    dist, sog = annaeherung(spur, anleger)
    if dist <= IMPLIZIT_NAH_M:
        return True
    if sog is not None and sog < IMPLIZIT_KN:
        return True
    luecke = luecke_ueber_anleger(spur, anleger)
    if luecke is None:
        return False
    _abstand, fehlt = luecke
    if fehlt >= LUECKE_BELEG_S:
        return True
    if fehlt >= LUECKE_UNKLAR_S:
        return None
    return False


def passiert_anleger(spur: list[Ping], anleger: str) -> bool:
    """Deutet die Fahrspur auf einen Halt hin? (unklar zählt als ja)

    Nur noch für Aufrufer da, die keine drei Werte verarbeiten können.
    Die Auswertung benutzt beurteile_anleger().
    """
    return beurteile_anleger(spur, anleger) is not False


def beschreibe(spur: list[Ping], anleger: str) -> str:
    """Anleger mit den gemessenen Werten, für die Diagnose."""
    dist, sog = annaeherung(spur, anleger)
    tempo = f"{sog:.1f} kn" if sog is not None else "nie im Umkreis"
    text = f"{anleger} ({dist:.0f} m, {tempo}"
    luecke = luecke_ueber_anleger(spur, anleger)
    if luecke and luecke[1] >= LUECKE_UNKLAR_S:
        text += f"; Empfangslücke: Fahrtlinie {luecke[0]:.0f} m, " \
                f"{luecke[1]:.0f} s fehlen"
    return text + ")"


def zwischenhalte(linie: str, halt: str, ziel: str) -> list[str]:
    """Die Anleger, die zwischen `halt` und `ziel` auf der Linie liegen."""
    route = beste_route(linie, halt, ziel)
    if route is None:
        return []
    return route[:route.index(ziel)]


@dataclass
class Fahrt:
    zeit: datetime      # Abfahrt ab bzw. Ankunft an `halt`
    schiff: str
    von: str
    nach: str
    linie: str          # erschlossen; "?" wenn das Paar unbekannt ist
    fahrzeit_min: float
    # "abfahrt" — verlässt `halt`; "ankunft" — erreicht `halt`
    art: str = "abfahrt"
    # "gefahren"  — alle planmäßigen Zwischenhalte belegt
    # "unklar"    — mindestens einer nur wegen einer Empfangslücke offen
    status: str = "gefahren"
    hinweis: str = ""


# Alter Name, damit vorhandener Code weiterläuft.
Abfahrt = Fahrt


def _erkenne(je_schiff: dict[str, list[Ping]], halt: str,
             von: datetime, bis: datetime, art: str,
             max_fahrzeit: float, linien: tuple[str, ...],
             protokoll: list | None) -> list[Fahrt]:
    """Fahrgastfahrten, die `halt` verlassen oder erreichen.

    Beide Richtungen laufen durch dieselbe Prüfung, nur die Blickrichtung
    dreht sich: bei "abfahrt" ist `halt` der erste Anleger und die Kette
    der folgenden bestimmt die Linie, bei "ankunft" ist `halt` der letzte
    und die Kette der vorangegangenen Anleger bestimmt sie. Weil
    routen_ab() die Halte in Fahrtrichtung WEG von `halt` führt, passt die
    rückwärts gelesene Kette einer Ankunft ohne Umrechnung darauf.

    Eine Fahrt zählt nur, wenn das Schiff an `halt` gelegen hat und der
    Gegenanleger auf einer Linie ab `halt` liegt. Halte am Betriebshof
    oder an einem Liegeplatz brechen das Muster.

    Liegen laut Fahrplan Anleger dazwischen, müssen sie bedient worden
    sein — eine Linie wird vollständig bedient, einzige Ausnahme sind die
    Anleger in OPTIONALE_HALTE. Ob ein Zwischenhalt bedient wurde,
    entscheidet die Fahrspur über beurteile_anleger(); das Ergebnis kann
    auch "unklar" sein, dann bekommt die Fahrt diesen Status und die
    Auswertung führt sie weder als gefahren noch als ausgefallen.

    Im `protokoll` landet jede verworfene Fahrt mit Begründung, sowie
    jede gezählte, bei der ein Halt erst aus der Fahrspur erschlossen
    wurde. Die Einträge tragen die Richtung als letztes Feld.
    """
    treffer: list[Fahrt] = []
    hin = art == "abfahrt"

    def verwirf(zeit, schiff, gegenstelle, grund, kategorie):
        if protokoll is not None:
            protokoll.append((zeit, schiff, gegenstelle or "—", grund,
                              kategorie, art))

    for schiff, pings in je_schiff.items():
        hs = verschmelze(halte(pings))
        for k in range(len(hs) - 1):
            a, b = hs[k], hs[k + 1]
            anker, gegen = (a, b) if hin else (b, a)
            zeit = a.abfahrt if hin else b.ankunft

            if anker.ort != halt or anker.ist_depot:
                continue
            if not (von <= zeit < bis):
                continue
            if gegen.ist_depot:
                verwirf(zeit, schiff, gegen.ort,
                        "Leerfahrt zum Depot oder Liegeplatz" if hin else
                        "Leerfahrt von Depot oder Liegeplatz", "depot")
                continue

            # Die Anleger, die das Schiff der Reihe nach anläuft — bis es
            # an einem Liegeplatz festmacht, nach Finkenwerder
            # zurückkehrt oder zu lange verschwindet. Diese Folge, nicht
            # der Gegenanleger allein, bestimmt die Linie.
            folge: list[str] = []
            if hin:
                vorher = a
                for c in hs[k + 1:]:
                    if c.ist_depot or c.ort == halt:
                        break
                    if (c.ankunft - vorher.abfahrt).total_seconds() / 60 > max_fahrzeit:
                        break
                    folge.append(c.ort)
                    vorher = c
            else:
                spaeter = b
                for c in reversed(hs[:k + 1]):
                    if c.ist_depot or c.ort == halt:
                        break
                    if (spaeter.ankunft - c.abfahrt).total_seconds() / 60 > max_fahrzeit:
                        break
                    folge.append(c.ort)
                    spaeter = c

            linie = linie_fuer_folge(folge, halt)
            if linie is None:
                verwirf(zeit, schiff, gegen.ort,
                        f"{'Ziel' if hin else 'Herkunft'} liegt auf keiner "
                        f"Linie ab {halt}", "fremd")
                continue
            if linie not in linien:
                verwirf(zeit, schiff, gegen.ort,
                        f"Direktfahrt — wäre Linie {linie}", f"direkt:{linie}")
                continue

            # Übersprungene Anleger: wurden sie bedient?
            zwischen = [z for z in zwischenhalte(linie, halt, gegen.ort)
                        if z not in OPTIONALE_HALTE]
            # Die Ankunftsmeldung gehört mit in die Spur, sonst fehlt
            # genau das Meldungspaar, das die letzte Lücke aufspannt.
            spur = fenster_slice(pings, a.abfahrt,
                                 b.ankunft + timedelta(seconds=1))
            urteile = {z: beurteile_anleger(spur, z) for z in zwischen}
            ausgelassen = [z for z, u in urteile.items() if u is False]
            offen = [z for z, u in urteile.items() if u is None]

            if ausgelassen:
                werte = "; ".join(beschreibe(spur, z) for z in ausgelassen)
                verwirf(zeit, schiff, gegen.ort,
                        f"Leerfahrt — nicht angefahren: {werte}",
                        "ausgelassen")
                continue

            dauer = (b.ankunft - a.abfahrt).total_seconds() / 60
            erlaubt = max_fahrzeit + HALTEZEIT_MIN * len(zwischen)
            if dauer <= 0 or dauer > erlaubt:
                verwirf(zeit, schiff, gegen.ort,
                        f"Fahrzeit unplausibel ({dauer:.0f} min)", "unplausibel")
                continue

            if offen:
                werte = "; ".join(beschreibe(spur, z) for z in offen)
                verwirf(zeit, schiff, gegen.ort,
                        f"unklar — Empfangslücke über: {werte}", "unklar")
                treffer.append(Fahrt(zeit, schiff, a.ort, b.ort, linie,
                                     round(dauer, 1), art, "unklar", werte))
                continue

            if zwischen and protokoll is not None:
                werte = "; ".join(beschreibe(spur, z) for z in zwischen)
                protokoll.append((zeit, schiff, gegen.ort,
                                  f"gezählt — aus der Fahrspur erschlossen: "
                                  f"{werte}", "gezaehlt", art))
            treffer.append(Fahrt(zeit, schiff, a.ort, b.ort,
                                 linie, round(dauer, 1), art))

    treffer.sort(key=lambda x: x.zeit)
    return treffer


def erkenne_abfahrten(je_schiff: dict[str, list[Ping]], halt: str,
                      von: datetime, bis: datetime,
                      max_fahrzeit: float = MAX_FAHRZEIT_MIN,
                      linien: tuple[str, ...] = LINIEN_WEBSITE,
                      protokoll: list | None = None) -> list[Fahrt]:
    """Fahrgastfahrten, die `halt` im Zeitfenster verlassen."""
    return _erkenne(je_schiff, halt, von, bis, "abfahrt",
                    max_fahrzeit, linien, protokoll)


def erkenne_ankuenfte(je_schiff: dict[str, list[Ping]], halt: str,
                      von: datetime, bis: datetime,
                      max_fahrzeit: float = MAX_FAHRZEIT_MIN,
                      linien: tuple[str, ...] = LINIEN_WEBSITE,
                      protokoll: list | None = None) -> list[Fahrt]:
    """Fahrgastfahrten, die `halt` im Zeitfenster erreichen.

    Eine ausgefallene Ankunft ist für Wartende in Finkenwerder genauso
    ein Ausfall wie eine ausgefallene Abfahrt, und ein Schiff, das leer
    ans Südufer zurückquert, lässt dieselbe Kapazität ungenutzt wie eines,
    das leer hinüberfährt. Keine Fahrt der 62 oder 64 beginnt UND endet in
    Finkenwerder, deshalb zählt keine doppelt.
    """
    return _erkenne(je_schiff, halt, von, bis, "ankunft",
                    max_fahrzeit, linien, protokoll)


def erkenne_fahrten(je_schiff: dict[str, list[Ping]], halt: str,
                    von: datetime, bis: datetime,
                    max_fahrzeit: float = MAX_FAHRZEIT_MIN,
                    linien: tuple[str, ...] = LINIEN_WEBSITE,
                    protokoll: list | None = None) -> list[Fahrt]:
    """Abfahrten und Ankünfte zusammen, chronologisch."""
    beide = (_erkenne(je_schiff, halt, von, bis, "abfahrt",
                      max_fahrzeit, linien, protokoll)
             + _erkenne(je_schiff, halt, von, bis, "ankunft",
                        max_fahrzeit, linien, protokoll))
    beide.sort(key=lambda x: x.zeit)
    return beide


# --- Live: welches Schiff kommt als nächstes? ------------------------------

@dataclass
class LiveSchiff:
    schiff: str
    linie: str
    zustand: str           # "am Anleger" | "unterwegs"
    herkunft: str | None
    entfernung_m: float
    minuten: float | None  # grobe Schätzung bis Ankunft
    stand: datetime


def _passende_halte(folge: list[str], stops: list[str]) -> int:
    """Wie viele der letzten Anleger liegen der Reihe nach auf der Linie?

    Gezählt wird vom jüngsten Anleger rückwärts, solange die Anleger in
    einer Richtung auf der Linie aufeinander folgen. Nicht empfangene
    Zwischenhalte stören nicht (Dockland → Finkenwerder passt auf die 62,
    obwohl Neumühlen dazwischen liegt). Eine Wende am Endanleger beendet
    die Zählung, ebenso ein Anleger, der nicht zur Linie gehört.
    """
    zaehler, letzter, richtung = 0, None, 0
    for ort in reversed(folge):
        if ort not in stops:
            break
        k = stops.index(ort)
        if letzter is not None:
            schritt = 1 if k < letzter else -1
            if k == letzter or (richtung and schritt != richtung):
                break
            richtung = schritt
        letzter, zaehler = k, zaehler + 1
    return zaehler


def _letzte_linie(hs: list[Halt]) -> str:
    """Linie aus den zuletzt angelaufenen Anlegern erschließen.

    Maßgeblich ist die längste Kette der jüngsten Anleger, die der Reihe
    nach auf eine Linie passt — nicht nur das letzte Anlegerpaar. Früher
    entschied das letzte bekannte Paar: Fehlten Neumühlen und Bubendey im
    Empfang, war das letzte Paar Dockland–Finkenwerder unbekannt, und
    Altona–Dockland passte zu 61 und 62. Genommen wurde die erste, also
    die 61 — so am 08.10.2026 bei der Altenwerder, die eine 62 gefahren
    war und am Steg lag.

    Passt die Kette gleich gut zu mehreren Linien (z. B. nur Altona und
    Dockland), bleibt die Linie offen ("?"): lieber kein Schiff anzeigen
    als das einer falschen Linie.
    """
    folge: list[str] = []
    for h in hs:
        if h.ist_depot:
            continue
        if not folge or folge[-1] != h.ort:   # Verholen am Steg zählt einmal
            folge.append(h.ort)
    if not folge:
        return "?"
    wertung = {linie: _passende_halte(folge, stops)
               for linie, stops in LINES.items()}
    beste = max(wertung.values(), default=0)
    if beste < 2:
        return "?"
    sieger = [l for l, w in wertung.items() if w == beste]
    return sieger[0] if len(sieger) == 1 else "?"


def naechste_schiffe(je_schiff: dict[str, list[Ping]], halt: str = HEIMAT,
                     linien: tuple[str, ...] = LINIEN_WEBSITE
                     ) -> dict[str, LiveSchiff]:
    """Je Linie das Schiff, das als nächstes ab `halt` fahren dürfte.

    Zwei Fälle: ein Schiff liegt bereits am Anleger — dann ist es das
    nächste. Sonst das Schiff, das sich dem Anleger nähert und ihm am
    nächsten ist. Die Minutenangabe ist eine grobe Schätzung aus
    Entfernung und gemeldeter Geschwindigkeit, kein Fahrplanwert.
    """
    ziel = STOPS[halt]
    ergebnis: dict[str, LiveSchiff] = {}

    for schiff, pings in je_schiff.items():
        if len(pings) < 2:
            continue
        letzte = pings[-1]
        hs = halte(pings)
        linie = _letzte_linie(hs)
        if linie not in linien:
            continue

        dist = hav(letzte.lat, letzte.lon, *ziel)
        # liegt das Schiff an einem Depot? Dann ist es außer Dienst.
        ort, ist_depot = locate(letzte.lat, letzte.lon)
        if ist_depot and letzte.sog < STOPP_KN:
            continue

        if dist <= RADIUS_M and letzte.sog < STOPP_KN:
            kandidat = LiveSchiff(schiff, linie, "am Anleger", None,
                                  dist, 0.0, letzte.zeit)
        else:
            # nähert es sich? Vergleich mit der Lage vor einigen Meldungen
            frueher = pings[max(0, len(pings) - 6)]
            dist_vorher = hav(frueher.lat, frueher.lon, *ziel)
            if dist >= dist_vorher:
                continue                      # entfernt sich
            tempo = max(letzte.sog, 1.0) * 1852 / 60   # Meter je Minute
            letzter_halt = next((h.ort for h in reversed(hs)
                                 if not h.ist_depot), None)
            kandidat = LiveSchiff(schiff, linie, "unterwegs", letzter_halt,
                                  dist, round(dist / tempo, 1), letzte.zeit)

        vorhanden = ergebnis.get(linie)
        if vorhanden is None or _rang(kandidat) < _rang(vorhanden):
            ergebnis[linie] = kandidat
    return ergebnis


def _rang(s: LiveSchiff) -> tuple[int, float]:
    """Am Anleger schlägt unterwegs; sonst entscheidet die Entfernung."""
    return (0 if s.zustand == "am Anleger" else 1, s.entfernung_m)


def fenster_slice(pings: list[Ping], von: datetime,
                  bis: datetime) -> list[Ping]:
    zeiten = [p.zeit for p in pings]
    i = bisect.bisect_left(zeiten, von)
    j = bisect.bisect_left(zeiten, bis)
    return pings[i:j]
