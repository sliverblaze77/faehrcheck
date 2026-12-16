#!/usr/bin/env python3
"""
GTFS auf HADAG-Fähren filtern
=============================
Reduziert die riesige stop_times.txt (alle HVV-Verkehrsmittel) auf die
Fahrten der Fährlinien und erzeugt einen kompakten Soll-Fahrplan als CSV.

Erwartete Dateien im selben Ordner wie dieses Skript:
    routes.txt      (Linien; enthält route_type — Fähre = 4 oder 1000-1999)
    trips.txt       (Fahrten; verbindet route_id und trip_id)
    stop_times.txt  (die große Datei; Haltezeiten je Fahrt)
    stops.txt       (Haltestellen; für die Namen)
    calendar.txt    (optional; welche Fahrt an welchen Wochentagen)

Ergebnis:
    faehre_fahrplan.csv   — je Zeile eine Soll-Ankunft/Abfahrt einer Fähre,
                            mit Linie, Haltestelle, Zeit und Fahrt-ID

Aufruf:
    python3 gtfs_faehre_filter.py [JJJJMMTT]   (Prüftag, Standard: heute)
"""

import csv
import os
import sys

csv.field_size_limit(sys.maxsize)

HERE = os.path.dirname(os.path.abspath(__file__))


def path(name: str) -> str:
    return os.path.join(HERE, name)


# ---------------------------------------------------------------------------
# 1. Fährlinien aus routes.txt bestimmen
# ---------------------------------------------------------------------------
# GTFS route_type: 4 = Fähre (Standard). Der HVV nutzt teils erweiterte
# Codes im Bereich 1000–1999 für Wassertransport. Wir akzeptieren beide und
# fangen zusätzlich über den Liniennamen ab (Fährlinien beginnen mit Ziffern
# wie 61,62,64 … oder tragen "Fähre" im Namen).

FERRY_TYPES = {"4"} | {str(n) for n in range(1000, 2000)}

ferry_route_ids = {}
with open(path("routes.txt"), encoding="utf-8-sig", newline="") as f:
    for r in csv.DictReader(f):
        rtype = (r.get("route_type") or "").strip()
        name = (r.get("route_short_name") or r.get("route_long_name") or "").strip()
        is_ferry = rtype in FERRY_TYPES or "fähre" in name.lower() or "faehre" in name.lower()
        if is_ferry:
            ferry_route_ids[r["route_id"]] = name

print(f"{len(ferry_route_ids)} Fährlinien gefunden:")
for rid, name in sorted(ferry_route_ids.items(), key=lambda kv: kv[1]):
    print(f"    {name:<8} (route_id={rid})")

if not ferry_route_ids:
    sys.exit("Keine Fährlinien erkannt — bitte route_type in routes.txt prüfen.")

# ---------------------------------------------------------------------------
# 2. trip_ids dieser Linien sammeln
# ---------------------------------------------------------------------------
trip_to_route = {}
trip_to_service = {}
trip_to_head = {}
with open(path("trips.txt"), encoding="utf-8-sig", newline="") as f:
    for r in csv.DictReader(f):
        if r["route_id"] in ferry_route_ids:
            trip_to_route[r["trip_id"]] = r["route_id"]
            trip_to_service[r["trip_id"]] = r.get("service_id", "")
            trip_to_head[r["trip_id"]] = r.get("trip_headsign", "")

print(f"\n{len(trip_to_route)} Fähr-Fahrten (trips) über alle Linien.")

# ---------------------------------------------------------------------------
# 3. Haltestellennamen aus stops.txt
# ---------------------------------------------------------------------------
stop_name = {}
with open(path("stops.txt"), encoding="utf-8-sig", newline="") as f:
    for r in csv.DictReader(f):
        stop_name[r["stop_id"]] = r["stop_name"]

# ---------------------------------------------------------------------------
# 4. stop_times.txt streamen und nur Fähr-Fahrten behalten
# ---------------------------------------------------------------------------
# Wir lesen zeilenweise (streamend), damit die 170-MB-Datei nie komplett im
# Speicher landet.

out_path = path("faehre_fahrplan.csv")
kept = 0
total = 0
with open(path("stop_times.txt"), encoding="utf-8-sig", newline="") as fin, \
     open(out_path, "w", encoding="utf-8", newline="") as fout:
    reader = csv.DictReader(fin)
    writer = csv.writer(fout)
    writer.writerow(["linie", "trip_id", "service_id", "richtung",
                     "stop_sequence", "haltestelle", "stop_id",
                     "ankunft", "abfahrt"])
    for r in reader:
        total += 1
        tid = r["trip_id"]
        if tid not in trip_to_route:
            continue
        rid = trip_to_route[tid]
        writer.writerow([
            ferry_route_ids[rid],
            tid,
            trip_to_service.get(tid, ""),
            trip_to_head.get(tid, ""),
            r.get("stop_sequence", ""),
            stop_name.get(r.get("stop_id", ""), r.get("stop_id", "")),
            r.get("stop_id", ""),
            r.get("arrival_time", ""),
            r.get("departure_time", ""),
        ])
        kept += 1

print(f"\nstop_times.txt: {total} Zeilen gelesen, {kept} Fähr-Halte behalten.")
print(f"Ergebnis: {out_path}")

# ---------------------------------------------------------------------------
# 5. Kurzstatistik je Linie
# ---------------------------------------------------------------------------
from collections import defaultdict  # noqa: E402

per_line_trips = defaultdict(set)
with open(out_path, encoding="utf-8", newline="") as f:
    for r in csv.DictReader(f):
        per_line_trips[r["linie"]].add(r["trip_id"])

print("\nFahrten je Linie (über alle Verkehrstage):")
for line, trips in sorted(per_line_trips.items()):
    print(f"    Linie {line:<6} {len(trips):>5} Fahrten")

# ---------------------------------------------------------------------------
# 6. Gültigkeit prüfen: deckt der Datensatz den Prüftag ab?
# ---------------------------------------------------------------------------
# Prüftag = erstes Argument (JJJJMMTT), sonst heute. Gezählt werden die
# Soll-Fahrten je Linie an diesem Tag laut calendar.txt/calendar_dates.txt.
# 0 Fahrten bei 62/64 heißt: Datensatz veraltet oder Fahrplanwechsel fehlt.
from datetime import date, datetime  # noqa: E402

pruef = sys.argv[1] if len(sys.argv) > 1 else date.today().strftime("%Y%m%d")
pruef_d = datetime.strptime(pruef, "%Y%m%d").date()
wtag = ["monday", "tuesday", "wednesday", "thursday", "friday",
        "saturday", "sunday"][pruef_d.weekday()]

aktiv = set()
spanne_von, spanne_bis = None, None
faehr_services = set(trip_to_service.values())
if os.path.exists(path("calendar.txt")):
    with open(path("calendar.txt"), encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["service_id"] not in faehr_services:
                continue
            von, bis = r["start_date"], r["end_date"]
            spanne_von = min(spanne_von or von, von)
            spanne_bis = max(spanne_bis or bis, bis)
            if von <= pruef <= bis and r.get(wtag) == "1":
                aktiv.add(r["service_id"])
if os.path.exists(path("calendar_dates.txt")):
    with open(path("calendar_dates.txt"), encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            if r["service_id"] not in faehr_services:
                continue
            d = r["date"]
            spanne_von = min(spanne_von or d, d)
            spanne_bis = max(spanne_bis or d, d)
            if d == pruef:
                (aktiv.add if r["exception_type"] == "1" else aktiv.discard)(r["service_id"])

print(f"\nGültigkeit der Fähr-Services: {spanne_von} bis {spanne_bis}")
print(f"Soll-Fahrten am {pruef_d:%d.%m.%Y} ({wtag}):")
je_linie = defaultdict(int)
for tid, sid in trip_to_service.items():
    if sid in aktiv:
        je_linie[ferry_route_ids[trip_to_route[tid]]] += 1
for line in sorted(set(ferry_route_ids.values())):
    print(f"    Linie {line:<6} {je_linie.get(line, 0):>5} Fahrten")
if spanne_bis and spanne_bis < pruef:
    print("WARNUNG: Datensatz endet vor dem Prüftag — neuen GTFS-Datensatz holen.")
