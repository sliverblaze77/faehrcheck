#!/usr/bin/env python3
"""
Prüfung: Fuhr in einer bestimmten Nacht ab Finkenwerder ein HADAG-Schiff?
=========================================================================
Standardfall: Samstag 12.09.2026, 22:00 bis 03:00 Uhr Ortszeit (MESZ).

Das Skript beantwortet drei Fragen:
  A) Lief der Empfang überhaupt?  -> Meldungen je Stunde, größte Funkpause
  B) Wie sieht eine normale Samstagnacht aus? -> Vergleich mit allen
     anderen Samstagen in der Datenbank (gleiches Zeitfenster)
  C) Was genau taten die Schiffe in der fraglichen Nacht? -> Detail-CSV
  D) (optional) Was hätte laut Fahrplan fahren sollen? -> GTFS-Soll

Alle Zeiten in der Ausgabe sind Ortszeit (Europe/Berlin).

Aufruf auf dem Server:
    cd /opt/hadag
    ./venv/bin/python pruefung_nacht.py --db hadag_ais.sqlite
    # mit Fahrplan-Soll (GTFS-Ordner, der am 12.9. gültig war):
    ./venv/bin/python pruefung_nacht.py --gtfs-dir /opt/hadag/gtfs
"""

import argparse
import bisect
import csv
import math
import os
import sqlite3
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

BERLIN = ZoneInfo("Europe/Berlin")
RADIUS_M = 200

# Koordinaten wie in linienzuordnung.py (HVV-GTFS-geprüft)
ORTE = {
    "Finkenwerder":                (53.53524, 9.87902),
    "Rüschpark":                   (53.54161, 9.86336),
    "Teufelsbrück":                (53.54756, 9.86366),
    "Bubendey-Ufer":               (53.53963, 9.88489),
    "Neumühlen/Övelgönne":         (53.54430, 9.91496),
    "Dockland":                    (53.54303, 9.93549),
    "Altona (Fischmarkt)":         (53.54409, 9.95244),
    "Landungsbrücken":             (53.54503, 9.97062),
    "Blankenese":                  (53.55704, 9.80383),
    "Airbus (Schiffsanleger)":     (53.54480, 9.84095),
    "Liegeplatz Finkenwerder Süd": (53.53292, 9.88381),
    "Liegeplatz Finkenwerder West": (53.53657, 9.87079),
    "Betriebshof Fischmarkt":      (53.54489, 9.95693),
}
LIEGEPLAETZE = {"Liegeplatz Finkenwerder Süd", "Liegeplatz Finkenwerder West",
                "Betriebshof Fischmarkt"}

# Fahrwasser rund um Finkenwerder (Teufelsbrück/Rüschpark bis Neumühlen):
# hier fahren 62 und 64. "In Fahrt" = SOG >= 3 kn.
KORRIDOR = (53.528, 53.552, 9.855, 9.925)   # lat_min, lat_max, lon_min, lon_max
FAHRT_KN = 3.0


# ---------------------------------------------------------------------------
def hav(lat1, lon1, lat2, lon2):
    R = 6_371_000
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def ort(lat, lon):
    best, bd = "", RADIUS_M
    for name, (a, b) in ORTE.items():
        # billige Vorprüfung: 200 m sind rund 0.002° Breite / 0.004° Länge
        if abs(lat - a) > 0.003 or abs(lon - b) > 0.005:
            continue
        d = hav(lat, lon, a, b)
        if d < bd:
            best, bd = name, d
    return best


_ZEITEN: list = []   # wird in lade() einmal gefüllt (für schnelles Slicing)


def schnitt(pings, start, ende):
    """Alle Meldungen im Zeitfenster [start, ende) — pings ist zeitsortiert."""
    i = bisect.bisect_left(_ZEITEN, start)
    j = bisect.bisect_left(_ZEITEN, ende)
    return pings[i:j]


def im_korridor(lat, lon):
    a, b, c, d = KORRIDOR
    return a <= lat <= b and c <= lon <= d


def parse_ts(raw: str) -> datetime:
    """'2026-09-12 20:03:11.123456789 +0000 UTC' -> aware datetime (Berlin)."""
    raw = raw.split(" +0000")[0].replace("T", " ")
    if "." in raw:
        d, f = raw.split(".")
        raw = f"{d}.{f[:6]}"
        dt = datetime.strptime(raw, "%Y-%m-%d %H:%M:%S.%f")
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
    pings = []
    for name, ts, lat, lon, sog in rows:
        try:
            t = parse_ts(ts)
        except ValueError:
            continue
        pings.append((t, name, lat, lon, sog or 0.0))
    pings.sort(key=lambda p: p[0])
    _ZEITEN.clear()
    _ZEITEN.extend(p[0] for p in pings)
    return pings


def fenster(tag: date, von_h: int, bis_h: int):
    start = datetime(tag.year, tag.month, tag.day, von_h, tzinfo=BERLIN)
    ende_tag = tag + timedelta(days=1) if bis_h <= von_h else tag
    ende = datetime(ende_tag.year, ende_tag.month, ende_tag.day, bis_h, tzinfo=BERLIN)
    return start, ende


def kennzahlen(pings, start, ende):
    sel = schnitt(pings, start, ende)
    schiffe = {p[1] for p in sel}
    fahrt = [p for p in sel if p[4] >= FAHRT_KN and im_korridor(p[2], p[3])]
    # Abfahrten ab Finkenwerder: Schiff war am Anleger, nächste Meldung
    # (<= 30 min später) ist woanders und nicht an einem Liegeplatz
    je_schiff = defaultdict(list)
    for p in sel:
        je_schiff[p[1]].append(p)
    abfahrten = 0
    for lst in je_schiff.values():
        for a, b in zip(lst, lst[1:]):
            if (ort(a[2], a[3]) == "Finkenwerder"
                    and ort(b[2], b[3]) not in ("Finkenwerder", *LIEGEPLAETZE)
                    and (b[0] - a[0]) <= timedelta(minutes=30)):
                abfahrten += 1
    luecke = timedelta(0)
    zeiten = [start] + [p[0] for p in sel] + [ende]
    for a, b in zip(zeiten, zeiten[1:]):
        luecke = max(luecke, b - a)
    return {
        "meldungen": len(sel),
        "schiffe_gesehen": len(schiffe),
        "fahrt_meldungen_korridor": len(fahrt),
        "schiffe_in_fahrt_korridor": len({p[1] for p in fahrt}),
        "abfahrten_finkenwerder_erkannt": abfahrten,
        "groesste_funkpause_min": round(luecke.total_seconds() / 60),
    }


# ---------------------------------------------------------------------------
# Optional: Fahrplan-Soll aus GTFS
# ---------------------------------------------------------------------------
def gtfs_min(t: str) -> int:
    h, m, *_ = t.split(":")
    return int(h) * 60 + int(m)


def aktive_services(gtfs_dir, tag: date):
    ymd = tag.strftime("%Y%m%d")
    wt = ["monday", "tuesday", "wednesday", "thursday",
          "friday", "saturday", "sunday"][tag.weekday()]
    aktiv = set()
    cal = os.path.join(gtfs_dir, "calendar.txt")
    if os.path.exists(cal):
        with open(cal, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r["start_date"] <= ymd <= r["end_date"] and r.get(wt) == "1":
                    aktiv.add(r["service_id"])
    cd = os.path.join(gtfs_dir, "calendar_dates.txt")
    if os.path.exists(cd):
        with open(cd, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                if r["date"] == ymd:
                    if r["exception_type"] == "1":
                        aktiv.add(r["service_id"])
                    elif r["exception_type"] == "2":
                        aktiv.discard(r["service_id"])
    return aktiv


def soll_abfahrten(gtfs_dir, fahrplan_csv, tag, von_h, linien, stop_ids=None):
    aktiv = aktive_services(gtfs_dir, tag)
    out = []
    with open(fahrplan_csv, encoding="utf-8", newline="") as f:
        for r in csv.DictReader(f):
            if r["service_id"] not in aktiv:
                continue
            if r["linie"].strip() not in linien:
                continue
            if stop_ids:
                if r["stop_id"] not in stop_ids:
                    continue
            elif "finkenwerder" not in r["haltestelle"].lower():
                continue
            if not r["abfahrt"]:
                continue
            if gtfs_min(r["abfahrt"]) >= von_h * 60:
                out.append((r["abfahrt"], r["linie"], r["richtung"], r["trip_id"],
                            r["haltestelle"], r["stop_id"]))
    return sorted(set(out), key=lambda x: gtfs_min(x[0]))


# ---------------------------------------------------------------------------
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="hadag_ais.sqlite")
    ap.add_argument("--tag", default="2026-09-12", help="Datum der Nacht (Beginn)")
    ap.add_argument("--von", type=int, default=22, help="Beginn Ortszeit (Stunde)")
    ap.add_argument("--bis", type=int, default=3, help="Ende Ortszeit (Stunde, Folgetag)")
    ap.add_argument("--gtfs-dir", default=None)
    ap.add_argument("--fahrplan", default=None,
                    help="faehre_fahrplan.csv (Standard: im GTFS-Ordner)")
    ap.add_argument("--linien", default="62,64")
    ap.add_argument("--stop-id", default=None,
                    help="Kommaliste von stop_ids des Fähranlegers Finkenwerder; "
                         "ohne Angabe wird über den Haltestellennamen gefiltert")
    ap.add_argument("--out", default="pruefung_detail.csv")
    args = ap.parse_args()

    tag = date.fromisoformat(args.tag)
    linien = {x.strip() for x in args.linien.split(",")}

    print(f"Lade {args.db} …")
    pings = lade(args.db)
    print(f"{len(pings)} Meldungen, {pings[0][0]:%d.%m.%Y} bis {pings[-1][0]:%d.%m.%Y}\n")

    # --- A) Empfang: Meldungen je Stunde rund um die Nacht ----------------
    print("=" * 72)
    print(f"A) EMPFANG — Meldungen je Stunde (Ortszeit), {tag:%d.%m.} 12 Uhr bis +18 h")
    print("=" * 72)
    s0 = datetime(tag.year, tag.month, tag.day, 12, tzinfo=BERLIN)
    for h in range(18):
        a, b = s0 + timedelta(hours=h), s0 + timedelta(hours=h + 1)
        sel = schnitt(pings, a, b)
        fahrt = sum(1 for p in sel if p[4] >= FAHRT_KN and im_korridor(p[2], p[3]))
        print(f"  {a:%a %d.%m. %H:00}  {len(sel):>5} Meldungen  "
              f"{len({p[1] for p in sel}):>2} Schiffe  "
              f"{fahrt:>4} in Fahrt bei Finkenwerder")

    # --- B) Vergleich mit anderen Nächten desselben Wochentags -----------
    print("\n" + "=" * 72)
    print(f"B) VERGLEICH — gleicher Wochentag, {args.von:02d}:00–{args.bis:02d}:00 Uhr")
    print("=" * 72)
    tage = sorted({p[0].date() for p in pings})
    kopf = ["nacht", "meldungen", "schiffe_gesehen", "fahrt_meldungen_korridor",
            "schiffe_in_fahrt_korridor", "abfahrten_finkenwerder_erkannt",
            "groesste_funkpause_min"]
    print(f"  {'Nacht':<12}{'Meld.':>7}{'Schiffe':>9}{'Fahrt-M.':>10}"
          f"{'Schiffe i.F.':>13}{'Abf. FI':>9}{'Pause min':>11}")
    vergleich = []
    for d in tage:
        if d.weekday() != tag.weekday():
            continue
        st, en = fenster(d, args.von, args.bis)
        k = kennzahlen(pings, st, en)
        vergleich.append({"nacht": d.isoformat(), **k})
        mark = "  <== fragliche Nacht" if d == tag else ""
        print(f"  {d:%d.%m.%Y}  {k['meldungen']:>7}{k['schiffe_gesehen']:>9}"
              f"{k['fahrt_meldungen_korridor']:>10}{k['schiffe_in_fahrt_korridor']:>13}"
              f"{k['abfahrten_finkenwerder_erkannt']:>9}"
              f"{k['groesste_funkpause_min']:>11}{mark}")
    with open("pruefung_vergleich.csv", "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=kopf)
        w.writeheader()
        w.writerows(vergleich)

    # --- C) Detail der fraglichen Nacht ----------------------------------
    st, en = fenster(tag, args.von, args.bis)
    vor, nach = st - timedelta(hours=2), en + timedelta(hours=1)
    detail = schnitt(pings, vor, nach)
    with open(args.out, "w", newline="", encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["ortszeit", "schiff", "ort", "sog_kn", "in_fahrt_korridor",
                    "lat", "lon"])
        for t, name, lat, lon, sog in detail:
            w.writerow([f"{t:%Y-%m-%d %H:%M:%S}", name, ort(lat, lon), sog,
                        int(sog >= FAHRT_KN and im_korridor(lat, lon)), lat, lon])

    print("\n" + "=" * 72)
    print(f"C) SCHIFFE IN DER FRAGLICHEN NACHT (letzte Meldung vor / erste nach {args.von}:00)")
    print("=" * 72)
    je = defaultdict(list)
    for p in detail:
        je[p[1]].append(p)
    for name in sorted(je):
        lst = je[name]
        davor = [p for p in lst if p[0] < st]
        drin = [p for p in lst if st <= p[0] < en]
        def kurz(p):
            return f"{p[0]:%H:%M} {ort(p[2], p[3]) or 'Strecke'} ({p[4]:.1f} kn)"
        print(f"  {name:<18} vorher: {kurz(davor[-1]) if davor else '—':<38} "
              f"im Fenster: {len(drin):>3} Meld."
              + (f", zuletzt {kurz(drin[-1])}" if drin else ""))
    print(f"\n  Alle Einzelmeldungen: {args.out}")

    # --- D) Soll laut Fahrplan -------------------------------------------
    if args.gtfs_dir:
        fp = args.fahrplan or os.path.join(args.gtfs_dir, "faehre_fahrplan.csv")
        print("\n" + "=" * 72)
        print(f"D) SOLL — Abfahrten ab Finkenwerder ab {args.von}:00, Linien "
              f"{', '.join(sorted(linien))}")
        print("=" * 72)
        sids = {x.strip() for x in args.stop_id.split(",")} if args.stop_id else None
        soll = soll_abfahrten(args.gtfs_dir, fp, tag, args.von, linien, sids)
        if not soll:
            print("  Keine Soll-Abfahrten gefunden — Linienbezeichnung, "
                  "Kalender oder Gültigkeit des GTFS-Stands prüfen.")
        for ab, lin, ri, trip, hst, sid in soll:
            print(f"  {ab[:5]}  Linie {lin:<4} Richtung {ri:<25} "
                  f"{hst} [{sid}] ({trip})")
        print(f"\n  Summe: {len(soll)} Soll-Abfahrten")
        print("  ACHTUNG: Haltestellennamen mit dem Zusatz (Fähre) bezeichnen "
              "im HVV-GTFS\n  häufig BUSHALTESTELLEN. Obige Liste anhand der "
              "stop_id gegenprüfen und\n  bei Bedarf mit --stop-id auf den "
              "echten Fähranleger einschränken.")


if __name__ == "__main__":
    main()
