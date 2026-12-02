#!/usr/bin/env python3
"""
ausfall_export — Rohdaten zu jedem Ausfall zum Nachprüfen von Hand
===================================================================
Zieht aus der Tracker-Datenbank für jede als ausgefallen bewertete
Abfahrt das Zeitfenster um die Planzeit heraus und schreibt es in eine
eigene SQLite-Datei. Dort steht je Positionsmeldung zusätzlich die
Ortszeit im Klartext, der Abstand zum Anleger Finkenwerder und der
nächstgelegene Anleger — damit sich ohne weitere Werkzeuge beurteilen
lässt, ob dort wirklich nichts gefahren ist.

Der Radius ist bewusst weiter gefasst als der Geofence der Auswertung:
Es geht gerade darum zu sehen, was sich im Umfeld bewegt hat, auch wenn
es den Anleger nicht erreichte.

Aufruf:
    cd /opt/hadag/web
    ./venv/bin/python ausfall_export.py
    # ein einzelner Tag, nur Linie 64, größerer Umkreis:
    ./venv/bin/python ausfall_export.py --datum 2026-09-12 --linie 64 \
        --radius 3000

Ergebnis: ausfaelle_pruefung.sqlite mit den Tabellen `ausfaelle` und
`meldungen` sowie der fertigen Sicht `pruefung`.
"""

from __future__ import annotations

import argparse
import os
import sqlite3
from datetime import date, datetime, timedelta

import faehrinfo as fi

SCHEMA = """
DROP TABLE IF EXISTS ausfaelle;
DROP TABLE IF EXISTS meldungen;
DROP VIEW  IF EXISTS pruefung;

CREATE TABLE ausfaelle (
    id           INTEGER PRIMARY KEY,
    datum        TEXT NOT NULL,
    linie        TEXT NOT NULL,
    soll_ortszeit TEXT NOT NULL,     -- JJJJ-MM-TT HH:MM
    richtung     TEXT,
    trip_id      TEXT,
    status       TEXT NOT NULL,
    fenster_von  TEXT NOT NULL,
    fenster_bis  TEXT NOT NULL,
    meldungen    INTEGER NOT NULL,   -- wie viele Meldungen im Fenster
    schiffe      INTEGER NOT NULL,   -- wie viele verschiedene Schiffe
    in_fahrt     INTEGER NOT NULL    -- davon mit mehr als 3 Knoten
);

CREATE TABLE meldungen (
    ausfall_id   INTEGER NOT NULL,
    -- abgeleitet, zur leichteren Durchsicht
    ortszeit     TEXT NOT NULL,      -- JJJJ-MM-TT HH:MM:SS, Europe/Berlin
    abstand_m    INTEGER,            -- Luftlinie zum Anleger Finkenwerder
    naechster_anleger TEXT,          -- oder leer auf freier Strecke
    -- ab hier unverändert aus der Tracker-Datenbank übernommen
    id           INTEGER,            -- Originalschlüssel in positions
    mmsi         TEXT,
    ship_name    TEXT,
    ts_utc       TEXT,
    lat          REAL,
    lon          REAL,
    sog          REAL,
    cog          REAL,
    heading      REAL,
    nav_status   INTEGER,
    raw_json     TEXT,               -- die vollständige AIS-Rohmeldung
    FOREIGN KEY (ausfall_id) REFERENCES ausfaelle (id)
);
CREATE INDEX idx_meldungen_ausfall ON meldungen (ausfall_id, ortszeit);

CREATE VIEW pruefung AS
SELECT a.datum, a.linie, a.soll_ortszeit, a.richtung,
       m.ortszeit, m.ship_name AS schiff, m.sog, m.cog, m.heading,
       m.nav_status, m.abstand_m, m.naechster_anleger, m.lat, m.lon,
       m.mmsi, m.ts_utc, m.raw_json
FROM ausfaelle a JOIN meldungen m ON m.ausfall_id = a.id
ORDER BY a.soll_ortszeit, m.ortszeit, m.ship_name;
"""

FAHRT_KN = 3.0


def naechster_anleger(lat: float, lon: float, radius: float = 300.0) -> str:
    """Namen des nächstgelegenen Anlegers oder Liegeplatzes, sonst leer."""
    best, bd = "", radius
    for name, (a, b) in list(fi.STOPS.items()) + list(fi.DEPOTS.items()):
        d = fi.hav(lat, lon, a, b)
        if d < bd:
            best, bd = name, d
    return fi.canon(best) or ""


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--app-db", default="/opt/hadag/web/faehrinfo.sqlite")
    ap.add_argument("--tracker-db", default="/opt/hadag/hadag_ais.sqlite")
    ap.add_argument("--out", default="ausfaelle_pruefung.sqlite")
    ap.add_argument("--datum", default=None,
                    help="nur dieser Tag (JJJJ-MM-TT); ohne Angabe alle")
    ap.add_argument("--von", default=None, help="Zeitraum ab (JJJJ-MM-TT)")
    ap.add_argument("--bis", default=None, help="Zeitraum bis (JJJJ-MM-TT)")
    ap.add_argument("--linie", default=None, help="nur diese Linie")
    ap.add_argument("--status", default="ausgefallen",
                    help="ausgefallen (Standard), unbekannt oder beides")
    ap.add_argument("--vor", type=float, default=2.0,
                    help="Minuten vor der Planzeit (Standard 2)")
    ap.add_argument("--nach", type=float, default=9.0,
                    help="Minuten nach der Planzeit (Standard 9)")
    ap.add_argument("--radius", type=float, default=2000.0,
                    help="Umkreis um Finkenwerder in Metern (Standard 2000)")
    ap.add_argument("--ohne-rohdaten", action="store_true",
                    help="raw_json weglassen — deutlich kleinere Datei, "
                         "aber ohne die AIS-Originalmeldungen")
    args = ap.parse_args()

    if not os.path.exists(args.app_db):
        raise SystemExit(f"Keine Auswertung gefunden: {args.app_db}")

    # --- betroffene Soll-Abfahrten holen ----------------------------------
    bedingungen, werte = [], []
    stati = [s.strip() for s in args.status.split(",")] \
        if args.status != "beides" else ["ausgefallen", "unbekannt"]
    bedingungen.append(f"status IN ({','.join('?' * len(stati))})")
    werte += stati
    if args.datum:
        bedingungen.append("datum = ?")
        werte.append(args.datum)
    if args.von:
        bedingungen.append("datum >= ?")
        werte.append(args.von)
    if args.bis:
        bedingungen.append("datum <= ?")
        werte.append(args.bis)
    if args.linie:
        bedingungen.append("linie = ?")
        werte.append(args.linie)

    app = sqlite3.connect(f"file:{args.app_db}?mode=ro", uri=True)
    faelle = app.execute(
        "SELECT datum, linie, soll_zeit, richtung, trip_id, status "
        f"FROM abgleich WHERE {' AND '.join(bedingungen)} ORDER BY soll_zeit",
        werte).fetchall()
    app.close()

    if not faelle:
        raise SystemExit("Keine passenden Einträge gefunden.")

    ziel = sqlite3.connect(args.out)
    ziel.executescript(SCHEMA)
    tracker = fi.oeffne_tracker(args.tracker_db)
    anker = fi.STOPS[fi.HEIMAT]

    print(f"{len(faelle)} Fälle, Fenster −{args.vor:g}/+{args.nach:g} min, "
          f"Umkreis {args.radius:g} m um {fi.HEIMAT}\n")

    for nr, (datum, linie, soll_iso, richtung, trip_id, status) in \
            enumerate(faelle, start=1):
        sz = datetime.fromisoformat(soll_iso)
        von = sz - timedelta(minutes=args.vor)
        bis = sz + timedelta(minutes=args.nach)

        rows = tracker.execute(
            "SELECT id, mmsi, ship_name, ts_utc, lat, lon, sog, cog, heading, "
            "nav_status, raw_json FROM positions "
            "WHERE ts_utc >= ? AND ts_utc < ? AND lat IS NOT NULL",
            (fi.utc_praefix(von), fi.utc_praefix(bis))).fetchall()

        meldungen = []
        for (pid, mmsi, name, ts, lat, lon, sog, cog, heading,
             nav_status, raw_json) in rows:
            abstand = fi.hav(lat, lon, *anker)
            if abstand > args.radius:
                continue
            try:
                t = fi.parse_ts(ts)
            except ValueError:
                continue
            meldungen.append((
                nr, t.strftime("%Y-%m-%d %H:%M:%S"), round(abstand),
                naechster_anleger(lat, lon),
                pid, mmsi, name, ts, lat, lon, sog or 0.0, cog, heading,
                nav_status, None if args.ohne_rohdaten else raw_json))

        meldungen.sort(key=lambda m: (m[1], m[6] or ""))
        schiffe = {m[6] for m in meldungen}
        in_fahrt = sum(1 for m in meldungen if (m[10] or 0.0) >= FAHRT_KN)

        ziel.execute(
            "INSERT INTO ausfaelle (id, datum, linie, soll_ortszeit, richtung,"
            " trip_id, status, fenster_von, fenster_bis, meldungen, schiffe,"
            " in_fahrt) VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
            (nr, datum, linie, sz.strftime("%Y-%m-%d %H:%M"), richtung,
             trip_id, status, von.strftime("%Y-%m-%d %H:%M:%S"),
             bis.strftime("%Y-%m-%d %H:%M:%S"),
             len(meldungen), len(schiffe), in_fahrt))
        ziel.executemany(
            "INSERT INTO meldungen (ausfall_id, ortszeit, abstand_m,"
            " naechster_anleger, id, mmsi, ship_name, ts_utc, lat, lon,"
            " sog, cog, heading, nav_status, raw_json) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)", meldungen)

        if nr <= 20 or nr % 25 == 0:
            print(f"  {nr:>4}. {datum} {sz:%H:%M} Linie {linie:<3} "
                  f"{len(meldungen):>4} Meldungen, {len(schiffe):>2} Schiffe, "
                  f"{in_fahrt:>3} in Fahrt")

    ziel.commit()
    tracker.close()

    leer = ziel.execute(
        "SELECT COUNT(*) FROM ausfaelle WHERE meldungen = 0").fetchone()[0]
    ohne_fahrt = ziel.execute(
        "SELECT COUNT(*) FROM ausfaelle WHERE in_fahrt = 0").fetchone()[0]
    ziel.close()

    print(f"\nGeschrieben: {os.path.abspath(args.out)}")
    print(f"  {len(faelle)} Fälle, davon {ohne_fahrt} ohne jede Bewegung "
          f"im Umkreis")
    if leer:
        print(f"  {leer} Fälle ganz ohne Meldungen — dort war der Empfang "
              "still, nicht der Betrieb")
    print("""
Zum Durchsehen:
  sqlite3 -column -header ausfaelle_pruefung.sqlite \\
    "SELECT * FROM ausfaelle ORDER BY in_fahrt, soll_ortszeit LIMIT 30;"

  sqlite3 -column -header ausfaelle_pruefung.sqlite \\
    "SELECT * FROM pruefung WHERE soll_ortszeit LIKE '2026-09-12 22%';"

Die Fälle mit in_fahrt = 0 sind die eindeutigen: Im Umkreis bewegte sich
nichts. Fälle mit hohen Werten lohnen den zweiten Blick — dort war
Verkehr, nur nicht der erwartete.""")


if __name__ == "__main__":
    main()
