#!/usr/bin/env python3
"""
Abfahrten ab Finkenwerder — Einzelnachweis mit Uhrzeit
======================================================
Ergänzung zu pruefung_nacht.py. Statt einer Zahl je Nacht listet dieses
Skript JEDE erkannte Abfahrt mit Uhrzeit, Schiff, Ziel und vermuteter
Linie — und stellt die fragliche Nacht den Vergleichsnächten desselben
Wochentags gegenüber.

Methode (bewusst nah an linienzuordnung.py, damit die Ergebnisse zum
Rest des Projekts passen):
  1. Jede Positionsmeldung wird per Geofence (200 m) einem Anleger oder
     Liegeplatz zugeordnet.
  2. Aufeinanderfolgende Meldungen am selben Ort werden zu einem Halt
     zusammengefasst.
  3. Eine ABFAHRT ist ein Halt in Finkenwerder, auf den ein Halt an
     einem ANDEREN Fahrgastanleger folgt — Liegeplätze und der
     Betriebshof zählen nicht, denn dorthin fährt das Schiff leer.
  4. Aus dem Haltestellenpaar wird die Linie erschlossen.

Aufruf:
    cd /opt/hadag
    ./venv/bin/python abfahrten_finkenwerder.py --db hadag_ais.sqlite
    # anderer Anleger / anderes Fenster:
    ./venv/bin/python abfahrten_finkenwerder.py --halt Teufelsbrück --von 20
"""

import argparse
import bisect
import csv
import math
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")

# --- Fahrgastanleger (Koordinaten aus linienzuordnung.py) ------------------
STOPS = {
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
    # Korrigiert: HVV-GTFS-Station 51980 (Stege 519304/519305), die von
    # den Linien 62, 64 und 65 tatsächlich angefahren wird. Der frühere
    # Wert 53.53524/9.87902 stammte aus Station 51014 "Finkenwerder
    # (Fähre)" — das ist die BUSHALTESTELLE am Anleger, 134 m weiter
    # landeinwärts, und sie kommt in keiner Fährfahrt vor.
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
}

# Keine Fahrgastfahrten: Halte hier bedeuten Leerfahrt / Betriebsende
DEPOTS = {
    "Betriebshof Fischmarkt":       (53.54489, 9.95693),
    "Liegeplatz Südost":            (53.44764, 10.09572),
    "Liegeplatz Finkenwerder Süd":  (53.53292, 9.88381),
    "Liegeplatz Finkenwerder West": (53.53657, 9.87079),
}

LANDUNGSBRUECKEN = {"Landungsbrücken Brücke 1", "Landungsbrücken Brücke 2",
                    "Landungsbrücken Brücke 3"}

LINES = {
    "61": ["Landungsbrücken", "Altona (Fischmarkt)", "Dockland",
           "Köhlbrandhöft", "Waltershof", "Neuhof"],
    "62": ["Landungsbrücken", "Altona (Fischmarkt)", "Dockland",
           "Neumühlen/Övelgönne", "Bubendey-Ufer", "Finkenwerder"],
    "64": ["Teufelsbrück", "Rüschpark", "Finkenwerder"],
    "65": ["Blankenese", "Finkenwerder"],
    "66": ["Landungsbrücken", "Finkenwerder"],
    "68": ["Teufelsbrück", "Airbus (Schiffsanleger)"],
    "72": ["Landungsbrücken", "Elbphilharmonie", "Arningstraße"],
    "73": ["Landungsbrücken", "Argentinienbrücke", "Ernst-August-Schleuse"],
    "75": ["Landungsbrücken", "Steinwerder"],
}


def build_edge_index():
    idx = defaultdict(list)
    for line, stops in LINES.items():
        for i, a in enumerate(stops):
            for j, b in enumerate(stops):
                if 0 < abs(i - j) <= 2:
                    key = frozenset((a, b))
                    if line not in idx[key]:
                        idx[key].append(line)
    return idx


EDGE_INDEX = build_edge_index()


def canon(stop):
    return "Landungsbrücken" if stop in LANDUNGSBRUECKEN else stop


def hav(lat1, lon1, lat2, lon2):
    R = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def locate(lat, lon, radius):
    """(Name, ist_depot) oder (None, False) auf freier Strecke."""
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


def parse_ts(raw):
    raw = raw.split(" +0000")[0].replace("T", " ")
    if "." in raw:
        d, f = raw.split(".")
        dt = datetime.strptime(f"{d}.{f[:6]}", "%Y-%m-%d %H:%M:%S.%f")
    else:
        dt = datetime.strptime(raw[:19], "%Y-%m-%d %H:%M:%S")
    return dt.replace(tzinfo=timezone.utc).astimezone(BERLIN)


def lade(db):
    conn = sqlite3.connect(db)
    rows = conn.execute(
        "SELECT ship_name, ts_utc, lat, lon, sog FROM positions "
        "WHERE lat IS NOT NULL AND lon IS NOT NULL"
    ).fetchall()
    conn.close()
    je_schiff = defaultdict(list)
    for name, ts, lat, lon, sog in rows:
        try:
            t = parse_ts(ts)
        except ValueError:
            continue
        je_schiff[name].append((t, lat, lon, sog or 0.0))
    for lst in je_schiff.values():
        lst.sort(key=lambda p: p[0])
    return je_schiff


def halte(pings, radius, stopp_kn=2.0):
    """[(ort, ist_depot, ankunft, abfahrt)] — echte Aufenthalte am selben Ort.

    Ein Geofence-Treffer allein genügt NICHT: ein Schiff, das mit Fahrt
    voraus innerhalb von 200 m an einem Anleger vorbeifährt, hält dort
    nicht. Als Halt zählt nur, wer im Geofence mindestens einmal unter
    `stopp_kn` Knoten gemeldet hat.
    """
    out, cur, start, last, dep, vmin = [], None, None, None, False, 99.0
    for t, lat, lon, sog in pings:
        loc, is_dep = locate(lat, lon, radius)
        loc = canon(loc)
        if loc != cur:
            if cur is not None and vmin < stopp_kn:
                out.append((cur, dep, start, last))
            cur, start, dep, vmin = loc, t, is_dep, sog
        else:
            vmin = min(vmin, sog)
        last = t
    if cur is not None and vmin < stopp_kn:
        out.append((cur, dep, start, last))
    return [h for h in out if h[0] is not None]


def abfahrten(je_schiff, halt, start, ende, radius, max_min, stopp_kn=2.0):
    """Jede Abfahrt ab `halt` mit Abfahrtszeit im Fenster [start, ende)."""
    treffer = []
    vor, nach = start - timedelta(hours=3), ende + timedelta(hours=3)
    for schiff, pings in je_schiff.items():
        zeiten = [p[0] for p in pings]
        i = bisect.bisect_left(zeiten, vor)
        j = bisect.bisect_left(zeiten, nach)
        hs = halte(pings[i:j], radius, stopp_kn)
        for a, b in zip(hs, hs[1:]):
            if a[0] != halt or a[1]:          # Start muss der Anleger sein
                continue
            if b[1] or b[0] == halt:          # Ziel: kein Depot, nicht derselbe
                continue
            ab, an = a[3], b[2]               # letzte Meldung hier / erste dort
            if not (start <= ab < ende):
                continue
            fahrzeit = (an - ab).total_seconds() / 60
            if fahrzeit <= 0 or fahrzeit > max_min:
                continue
            linien = EDGE_INDEX.get(frozenset((a[0], b[0])), [])
            treffer.append((ab, schiff, b[0], round(fahrzeit, 1),
                            "/".join(linien) if linien else "?"))
    treffer.sort(key=lambda x: x[0])
    return treffer


def fenster(tag, von_h, bis_h):
    s = datetime(tag.year, tag.month, tag.day, von_h, tzinfo=BERLIN)
    e_tag = tag + timedelta(days=1) if bis_h <= von_h else tag
    e = datetime(e_tag.year, e_tag.month, e_tag.day, bis_h, tzinfo=BERLIN)
    return s, e


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="hadag_ais.sqlite")
    ap.add_argument("--tag", default="2026-09-12")
    ap.add_argument("--halt", default="Finkenwerder")
    ap.add_argument("--von", type=int, default=18)
    ap.add_argument("--bis", type=int, default=6)
    ap.add_argument("--radius", type=float, default=200.0)
    ap.add_argument("--max-fahrzeit", type=float, default=45.0,
                    help="Minuten; längere Lücken gelten nicht als Fahrt")
    ap.add_argument("--out", default="abfahrten_finkenwerder.csv")
    args = ap.parse_args()

    tag = date.fromisoformat(args.tag)
    print(f"Lade {args.db} …")
    je_schiff = lade(args.db)
    n = sum(len(v) for v in je_schiff.values())
    print(f"{n} Meldungen, {len(je_schiff)} Schiffe\n")

    alle_tage = sorted({p[0].date() for v in je_schiff.values() for p in v})
    vergleichstage = [d for d in alle_tage if d.weekday() == tag.weekday()]

    zeilen = []
    for d in vergleichstage:
        st, en = fenster(d, args.von, args.bis)
        tr = abfahrten(je_schiff, args.halt, st, en, args.radius,
                       args.max_fahrzeit)
        markierung = "   <== fragliche Nacht" if d == tag else ""
        print("=" * 74)
        print(f"{d:%A, %d.%m.%Y} — Abfahrten ab {args.halt}, "
              f"{args.von:02d}:00–{args.bis:02d}:00 Uhr{markierung}")
        print("=" * 74)
        if not tr:
            print("  KEINE Abfahrt erkannt.")
        for ab, schiff, ziel, dauer, linie in tr:
            print(f"  {ab:%H:%M}  Linie {linie:<6} nach {ziel:<22} "
                  f"{schiff:<18} {dauer:>5.1f} min")
            zeilen.append({"nacht": d.isoformat(), "abfahrt": f"{ab:%H:%M}",
                           "linie": linie, "ziel": ziel, "schiff": schiff,
                           "fahrzeit_min": dauer})
        # größte Lücke zwischen zwei Abfahrten
        if len(tr) >= 2:
            luecken = [(b[0] - a[0]).total_seconds() / 60
                       for a, b in zip(tr, tr[1:])]
            i = luecken.index(max(luecken))
            print(f"\n  {len(tr)} Abfahrten. Größte Lücke: "
                  f"{max(luecken):.0f} min zwischen {tr[i][0]:%H:%M} "
                  f"und {tr[i + 1][0]:%H:%M}.")
        elif tr:
            print(f"\n  {len(tr)} Abfahrt.")
        print()

    if zeilen:
        with open(args.out, "w", newline="", encoding="utf-8") as f:
            w = csv.DictWriter(f, fieldnames=list(zeilen[0].keys()))
            w.writeheader()
            w.writerows(zeilen)
        print(f"CSV geschrieben: {args.out}")

    # --- Übersicht: Abfahrten je Stunde, alle Vergleichsnächte ------------
    print("\n" + "=" * 74)
    print(f"ÜBERSICHT — Abfahrten ab {args.halt} je Stunde (Ortszeit)")
    print("=" * 74)
    stunden = [(args.von + k) % 24 for k in
               range((args.bis - args.von) % 24 or 24)]
    print("  Nacht        " + "".join(f"{h:>4}" for h in stunden) + "   Summe")
    for d in vergleichstage:
        st, en = fenster(d, args.von, args.bis)
        tr = abfahrten(je_schiff, args.halt, st, en, args.radius,
                       args.max_fahrzeit)
        je_std = defaultdict(int)
        for ab, *_ in tr:
            je_std[ab.hour] += 1
        mark = "  <==" if d == tag else ""
        print(f"  {d:%d.%m.%Y}  "
              + "".join(f"{je_std.get(h, 0):>4}" for h in stunden)
              + f"{len(tr):>8}{mark}")


if __name__ == "__main__":
    main()
