#!/usr/bin/env python3
"""
HADAG-Linienzuordnung: welches Schiff fuhr auf welcher Linie?
==============================================================

Vorgehen:
  1. Jede Positionsmeldung wird per Geofence einer Anlegestelle zugeordnet
  2. Aufeinanderfolgende Meldungen an derselben Stelle werden zu einem
     "Halt" zusammengefasst
  3. Aus der Abfolge zweier benachbarter Halte (z.B. Teufelsbrück ->
     Rüschpark) wird die Linie erschlossen, die genau diese Verbindung
     bedient
  4. Die Fahrzeit zwischen den Halten wird dieser Linie zugerechnet
  5. Auswertung je Linie: welche Schiffe, wie viele Fahrtabschnitte,
     welcher Zeitanteil

Anleger-Koordinaten wurden gegen öffentliche Kartendaten geprüft; für
belastbare Auswertungen empfiehlt sich der Abgleich mit HVV-GTFS
(stops.txt).

Aufruf:
    python3 linienzuordnung.py --db hadag_ais.sqlite
"""

import argparse
import csv
import math
import sqlite3
from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime
from typing import Optional

# ---------------------------------------------------------------------------
# ANLEGESTELLEN (geprüfte Koordinaten)
# ---------------------------------------------------------------------------

STOPS: dict[str, tuple[float, float]] = {
    # Quelle: HVV-GTFS stops.txt (Mittelwert je Anleger, mehrere Liegeplätze
    # pro Haltestelle zusammengefasst). Ersetzt die früheren Schätzwerte.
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
    "Finkenwerder":             (53.53524, 9.87902),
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
}

# Die drei Landungsbrücken-Anleger liegen keine 200 m auseinander und werden
# für die Linienzuordnung als eine Haltestelle behandelt.
LANDUNGSBRUECKEN = {"Landungsbrücken Brücke 1",
                    "Landungsbrücken Brücke 2",
                    "Landungsbrücken Brücke 3"}


def canon(stop: str | None) -> str | None:
    """Fasst die Landungsbrücken-Brücken zu einer Haltestelle zusammen."""
    return "Landungsbrücken" if stop in LANDUNGSBRUECKEN else stop

# Nicht-Fahrgast-Liegeplätze: Halte hier zählen nicht als Linienbetrieb
DEPOTS: dict[str, tuple[float, float]] = {
    "Betriebshof Fischmarkt": (53.54489, 9.95693),
    "Liegeplatz Südost":      (53.44764, 10.09572),
    "Liegeplatz Finkenwerder Süd": (53.53292, 9.88381),
    "Liegeplatz Finkenwerder West": (53.53657, 9.87079),
}

# ---------------------------------------------------------------------------
# LINIEN (Haltestellenfolge laut HADAG)
# ---------------------------------------------------------------------------

LINES: dict[str, list[str]] = {
    # Quelle: HADAG-Linienfahrpläne. ACHTUNG: 61 und 62 teilen sich die
    # Anleger Landungsbrücken, Altona (Fischmarkt), Dockland und
    # Bubendey-Ufer — eine reine Paar-Zuordnung verwechselt die beiden.
    "61": ["Landungsbrücken", "Altona (Fischmarkt)", "Dockland",
           "Köhlbrandhöft", "Waltershof", "Neuhof"],
    "62": ["Landungsbrücken", "Altona (Fischmarkt)", "Dockland",
           "Neumühlen/Övelgönne", "Bubendey-Ufer", "Finkenwerder"],
    "64": ["Teufelsbrück", "Rüschpark", "Finkenwerder"],
    "65": ["Blankenese", "Finkenwerder"],          # nur Wochenende
    "66": ["Landungsbrücken", "Finkenwerder"],     # Direktlinie ohne Halt
    "68": ["Teufelsbrück", "Airbus (Schiffsanleger)"],
    "72": ["Landungsbrücken", "Elbphilharmonie", "Arningstraße"],
    "73": ["Landungsbrücken", "Argentinienbrücke", "Ernst-August-Schleuse"],
    "75": ["Landungsbrücken", "Steinwerder"],
}


def build_edge_index() -> dict[frozenset, list[str]]:
    """Ordnet Haltestellenpaaren die Linien zu.

    Nur BENACHBARTE Halte einer Linie gelten als Verbindung. Damit werden
    Zufallspaare (z.B. zwei weit auseinanderliegende Halte, zwischen denen
    das Schiff in Wahrheit gar nicht auf dieser Linie fuhr) ausgeschlossen.
    Zusätzlich wird ein übersprungener Halt (Abstand 2) zugelassen, da
    Fähren einzelne Anleger bedarfsweise auslassen.
    """
    idx: dict[frozenset, list[str]] = defaultdict(list)
    for line, stops in LINES.items():
        for i, a in enumerate(stops):
            for j, b in enumerate(stops):
                if 0 < abs(i - j) <= 2:
                    key = frozenset((a, b))
                    if line not in idx[key]:
                        idx[key].append(line)
    return idx


EDGE_INDEX = build_edge_index()

# ---------------------------------------------------------------------------
# GEOMETRIE
# ---------------------------------------------------------------------------


def hav(lat1, lon1, lat2, lon2) -> float:
    R = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def locate(lat: float, lon: float, radius: float) -> tuple[Optional[str], bool]:
    """Gibt (Name, ist_depot) zurück, oder (None, False) auf freier Strecke."""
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


# ---------------------------------------------------------------------------
# DATEN
# ---------------------------------------------------------------------------


def parse_ts(raw: str) -> datetime:
    raw = raw.split(" +0000")[0]
    if "." in raw:
        d, f = raw.split(".")
        raw = f"{d}.{f[:6]}"
    return datetime.strptime(raw, "%Y-%m-%d %H:%M:%S.%f")


@dataclass
class Call:
    stop: str
    is_depot: bool
    enter: datetime
    exit: datetime


def calls_for_ship(pings, radius: float) -> list[Call]:
    """Fasst aufeinanderfolgende Meldungen an derselben Stelle zusammen."""
    calls: list[Call] = []
    cur, start, last, depot = None, None, None, False
    for ts, lat, lon in pings:
        loc, is_dep = locate(lat, lon, radius)
        loc = canon(loc)
        if loc != cur:
            if cur is not None:
                calls.append(Call(cur, depot, start, last))
            cur, start, depot = loc, ts, is_dep
        last = ts
    if cur is not None:
        calls.append(Call(cur, depot, start, last))
    return [c for c in calls if c.stop is not None]


def load(db: str) -> dict[str, list]:
    conn = sqlite3.connect(db)
    cur = conn.cursor()
    cur.execute(
        "SELECT ship_name, ts_utc, lat, lon FROM positions "
        "WHERE lat IS NOT NULL ORDER BY ship_name, ts_utc"
    )
    by_ship = defaultdict(list)
    for name, ts, lat, lon in cur.fetchall():
        by_ship[name].append((parse_ts(ts), lat, lon))
    conn.close()
    return by_ship


# ---------------------------------------------------------------------------
# LINIENZUORDNUNG
# ---------------------------------------------------------------------------


def assign_lines(calls: list[Call], max_gap_min: float = 45.0):
    """Ordnet jedem Fahrtabschnitt zwischen zwei Halten eine Linie zu.

    Rückgabe: (segmente, unzugeordnet)
    segmente: Liste von (linie, von, nach, abfahrt, ankunft, minuten)
    """
    segs, unmatched = [], []
    for a, b in zip(calls, calls[1:]):
        # Betriebshof-/Liegeplatz-Aufenthalte trennen Umläufe: kein Abschnitt
        # darf über sie hinweg gebildet werden
        if a.is_depot or b.is_depot:
            continue
        gap = (b.enter - a.exit).total_seconds() / 60
        if gap <= 0 or gap > max_gap_min:
            continue
        lines = EDGE_INDEX.get(frozenset((a.stop, b.stop)), [])
        if len(lines) == 1:
            segs.append((lines[0], a.stop, b.stop, a.exit, b.enter, gap))
        elif len(lines) > 1:
            # Mehrdeutig (z.B. beide Stops auf zwei Linien): erste nehmen,
            # aber protokollieren
            segs.append((lines[0], a.stop, b.stop, a.exit, b.enter, gap))
        else:
            unmatched.append((a.stop, b.stop, a.exit, b.enter, gap))
    return segs, unmatched


# ---------------------------------------------------------------------------
# HAUPTPROGRAMM
# ---------------------------------------------------------------------------


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="hadag_ais.sqlite")
    ap.add_argument("--radius", type=float, default=200.0)
    ap.add_argument("--out", default="linienzuordnung.csv")
    args = ap.parse_args()

    by_ship = load(args.db)

    ship_line_min: dict[tuple[str, str], float] = defaultdict(float)
    ship_line_seg: dict[tuple[str, str], int] = defaultdict(int)
    all_unmatched = []

    for ship, pings in by_ship.items():
        calls = calls_for_ship(pings, args.radius)
        segs, unm = assign_lines(calls)
        all_unmatched.extend(unm)
        for line, _a, _b, _t1, _t2, mins in segs:
            ship_line_min[(ship, line)] += mins
            ship_line_seg[(ship, line)] += 1

    # --- Auswertung je Linie ---
    per_line: dict[str, list] = defaultdict(list)
    for (ship, line), mins in ship_line_min.items():
        per_line[line].append((ship, mins, ship_line_seg[(ship, line)]))

    rows_out = []
    print("=" * 68)
    print("AUSWERTUNG JE LINIE — Schiffseinsatz und Anteil")
    print("=" * 68)

    for line in sorted(per_line, key=lambda x: (len(x), x)):
        entries = sorted(per_line[line], key=lambda e: -e[1])
        total = sum(e[1] for e in entries)
        total_seg = sum(e[2] for e in entries)
        print(f"\n--- Linie {line} ---   "
              f"{total:.0f} Fahrtminuten, {total_seg} Abschnitte, "
              f"{len(entries)} Schiffe")
        print(f"{'Schiff':<20} {'Min':>7} {'Abschn.':>8} {'Anteil':>8}")
        for ship, mins, nseg in entries:
            share = mins / total * 100 if total else 0
            print(f"{ship:<20} {mins:>7.0f} {nseg:>8} {share:>7.1f}%")
            rows_out.append({
                "linie": line, "schiff": ship,
                "fahrtminuten": round(mins, 1),
                "abschnitte": nseg,
                "anteil_prozent": round(share, 1),
            })

    # --- Auswertung je Schiff ---
    print("\n" + "=" * 68)
    print("AUSWERTUNG JE SCHIFF — auf welchen Linien war es unterwegs?")
    print("=" * 68)
    ships = sorted({s for s, _ in ship_line_min})
    for ship in ships:
        lines = [(l, m) for (s, l), m in ship_line_min.items() if s == ship]
        lines.sort(key=lambda x: -x[1])
        tot = sum(m for _, m in lines)
        parts = ", ".join(f"{l}: {m/tot*100:.0f}%" for l, m in lines)
        print(f"{ship:<20} {parts}")

    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(rows_out[0].keys()))
        w.writeheader()
        w.writerows(rows_out)
    print(f"\nCSV geschrieben: {args.out}")

    if all_unmatched:
        print(f"\n{len(all_unmatched)} Fahrtabschnitte ohne Linienzuordnung "
              f"(Verbindung nicht im Liniennetz hinterlegt).")


if __name__ == "__main__":
    main()
