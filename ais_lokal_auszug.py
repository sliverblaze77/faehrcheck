#!/usr/bin/env python3
"""
ais_lokal_auszug.py — HADAG-Positionen aus einer AIS-catcher-Datenbank ziehen
=======================================================================
Läuft auf dem Mac. Liest die ais.db des lokalen Empfängers (nur lesend) und schreibt eine kleine
SQLite-Datei mit der Tabelle `positions_import`, deren Spalten genau denen
von `positions_lokal` auf dem VPS entsprechen (ohne id):

    mmsi, ship_name, ts_utc, lat, lon, sog, cog, heading, nav_status,
    msg_type, raw

Umwandlung wie in ais_lokal_empfang.py:
  * nur MMSIs der Flottenliste, nur Positionstypen 1, 2, 3, 18, 19
  * ts_utc  '2026/11/18 06:12:03'  ->  '2026-11-18 06:12:03.000000'
            (received_at von AIS-catcher ist UTC; ais_lokal_einspielen.py prüft
            das auf dem VPS noch einmal, bevor etwas geschrieben wird)
  * Ungültig-Werte -> NULL: lat 91, lon 181, sog 102.3, cog 360, heading 511
  * Meldungen ohne Position werden verworfen, ebenso offensichtlich falsch
    dekodierte Positionen außerhalb des Raums Hamburg (--box)
  * raw = NMEA-Satz, soweit die Quelldatenbank ihn enthält (bisher leer)

Die Quelle wird nicht verändert.

Aufruf:
    python3 ais_lokal_auszug.py \
        --quelle ~/Statistik/HADAG/ais-data/ais.db \
        --flotte hadag_flotte_mmsi.csv \
        --von 2026-10-28 \
        --ziel ais_lokal_auszug.sqlite
"""

import argparse
import csv
import os
import sqlite3
import sys

POSITIONSTYPEN = (1, 2, 3, 18, 19)

ZIEL_SCHEMA = """
CREATE TABLE positions_import (
    mmsi        TEXT    NOT NULL,
    ship_name   TEXT,
    ts_utc      TEXT    NOT NULL,
    lat         REAL,
    lon         REAL,
    sog         REAL,
    cog         REAL,
    heading     REAL,
    nav_status  INTEGER,
    msg_type    INTEGER,
    raw         TEXT
);
CREATE TABLE auszug_info (schluessel TEXT PRIMARY KEY, wert TEXT);
"""


def flotte_laden(pfad):
    flotte = {}
    with open(pfad, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            m = (r.get("mmsi") or "").strip()
            if m:
                flotte[m] = (r.get("schiffsname") or "").strip()
    if not flotte:
        sys.exit(f"Flottenliste {pfad} ist leer.")
    return flotte


def wert(v, ungueltig_ab=None, ungueltig=()):
    if v is None:
        return None
    try:
        x = float(v)
    except (TypeError, ValueError):
        return None
    if x in ungueltig or (ungueltig_ab is not None and x >= ungueltig_ab):
        return None
    return x


def zeit_umwandeln(t):
    """'2026/11/18 06:12:03' -> '2026-11-18 06:12:03.000000'"""
    t = t.strip().replace("/", "-").replace("T", " ")
    if "." not in t:
        t += ".000000"
    else:
        kopf, bruch = t.split(".", 1)
        t = f"{kopf}.{(bruch + '000000')[:6]}"
    if len(t) != 26:
        raise ValueError(f"unerwartete Zeit: {t!r}")
    return t


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--quelle", required=True, help="ais.db des lokalen Empfängers (AIS-catcher)")
    ap.add_argument("--flotte", required=True, help="hadag_flotte_mmsi.csv")
    ap.add_argument("--von", default="2026-10-28", help="erster Tag (UTC), JJJJ-MM-TT")
    ap.add_argument("--bis", help="letzter Tag (UTC) einschließlich; Standard: alles")
    ap.add_argument("--ziel", required=True)
    ap.add_argument("--box", default="53.3,9.4,53.8,10.4",
                    help="lat_min,lon_min,lat_max,lon_max; Positionen außerhalb werden verworfen")
    args = ap.parse_args()

    if os.path.exists(args.ziel):
        sys.exit(f"{args.ziel} gibt es schon. Bitte löschen oder anderen Namen wählen.")

    flotte = flotte_laden(args.flotte)
    lat_min, lon_min, lat_max, lon_max = map(float, args.box.split(","))
    mmsis = ",".join(str(int(m)) for m in flotte)
    typen = ",".join(map(str, POSITIONSTYPEN))

    von = args.von.replace("-", "/")
    bedingung = f"m.received_at >= '{von}'"
    if args.bis:
        bedingung += f" AND m.received_at < '{args.bis.replace('-', '/')} 99'"

    quelle = sqlite3.connect(f"file:{os.path.expanduser(args.quelle)}?mode=ro", uri=True)
    sql = f"""
        SELECT m.mmsi, m.received_at, m.type, m.nmea,
               p.lat, p.lon, p.speed, p.course, p.heading, p.status
          FROM ais_message m
          JOIN ais_position p ON p.msg_id = m.id
         WHERE m.mmsi IN ({mmsis})
           AND m.type IN ({typen})
           AND {bedingung}
         ORDER BY m.received_at, m.id
    """

    ziel = sqlite3.connect(args.ziel)
    ziel.executescript(ZIEL_SCHEMA)

    stat = {"gelesen": 0, "ohne_position": 0, "ausserhalb": 0, "geschrieben": 0}
    puffer = []
    for (mmsi, t, typ, nmea, lat, lon, sog, cog, hdg, status) in quelle.execute(sql):
        stat["gelesen"] += 1
        lat = wert(lat, ungueltig=(91.0,), ungueltig_ab=91.0)
        lon = wert(lon, ungueltig=(181.0,), ungueltig_ab=181.0)
        if lat is None or lon is None or (lat == 0 and lon == 0):
            stat["ohne_position"] += 1
            continue
        if not (lat_min <= lat <= lat_max and lon_min <= lon <= lon_max):
            stat["ausserhalb"] += 1
            continue
        m = str(mmsi)
        puffer.append((
            m, flotte.get(m, ""), zeit_umwandeln(t), lat, lon,
            wert(sog, ungueltig_ab=102.2),
            wert(cog, ungueltig_ab=360.0),
            wert(hdg, ungueltig_ab=360.0),        # 511 = nicht verfügbar
            int(status) if status is not None else None,
            int(typ), nmea or None,
        ))
        if len(puffer) >= 50000:
            ziel.executemany("INSERT INTO positions_import VALUES (?,?,?,?,?,?,?,?,?,?,?)", puffer)
            stat["geschrieben"] += len(puffer)
            puffer.clear()
    if puffer:
        ziel.executemany("INSERT INTO positions_import VALUES (?,?,?,?,?,?,?,?,?,?,?)", puffer)
        stat["geschrieben"] += len(puffer)

    ziel.execute("CREATE INDEX idx_pi_ts ON positions_import (ts_utc)")
    erste, letzte = ziel.execute("SELECT min(ts_utc), max(ts_utc) FROM positions_import").fetchone()
    ziel.executemany("INSERT INTO auszug_info VALUES (?, ?)", [
        ("quelle", os.path.abspath(os.path.expanduser(args.quelle))),
        ("von", args.von), ("bis", args.bis or ""),
        ("erste", erste or ""), ("letzte", letzte or ""),
        ("zeilen", str(stat["geschrieben"])),
    ])
    ziel.commit()

    print(f"Gelesen {stat['gelesen']}, ohne Position {stat['ohne_position']}, "
          f"außerhalb Hamburg {stat['ausserhalb']}, "
          f"geschrieben {stat['geschrieben']}")
    print(f"Zeitraum (UTC): {erste} bis {letzte}")
    print("\nZeilen je Tag (UTC):")
    for tag, n, schiffe in ziel.execute(
            "SELECT substr(ts_utc,1,10), count(*), count(DISTINCT mmsi) "
            "FROM positions_import GROUP BY 1 ORDER BY 1"):
        print(f"  {tag}  {n:7d}  {schiffe:2d} Schiffe")
    ziel.execute("VACUUM")
    ziel.close()


if __name__ == "__main__":
    main()
