#!/usr/bin/env python3
"""Erzeugt eine Test-Tracker-Datenbank und ein Test-GTFS mit bekannten
Ausfällen, damit die Auswertung gegen eine bekannte Wahrheit geprüft
werden kann. Nicht für den Produktivbetrieb."""

import csv
import os
import random
import sqlite3
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

random.seed(42)
B = ZoneInfo("Europe/Berlin")

FI = (53.53524, 9.87902)
RP = (53.54161, 9.86336)
TB = (53.54756, 9.86366)
BU = (53.53963, 9.88489)
NM = (53.54430, 9.91496)
BH = (53.54489, 9.95693)

HEUTE = date.today()
TAGE = 32                      # so weit zurück erzeugen wir Daten

# Bekannte Wahrheit, die der Test nachher prüft:
AUSFALL_TAG = HEUTE - timedelta(days=3)     # an diesem Tag fällt etwas aus
AUSGEFALLEN_64 = {"22:15", "22:45"}          # diese beiden Fahrten fehlen
STILLE_TAG = HEUTE - timedelta(days=5)       # an diesem Tag Empfangsausfall
STILLE_STUNDE = 22                           # in dieser Stunde

SOLL_64 = ["18:15", "18:45", "19:15", "19:45", "20:15", "20:45",
           "21:15", "21:45", "22:15", "22:45"]
SOLL_62 = ["18:20", "19:20", "20:20", "21:20", "22:20"]


def main(db_pfad="test_tracker.sqlite", gtfs_dir="test_gtfs"):
    for p in (db_pfad,):
        if os.path.exists(p):
            os.remove(p)
    conn = sqlite3.connect(db_pfad)
    conn.execute("""CREATE TABLE positions (
        id INTEGER PRIMARY KEY AUTOINCREMENT, mmsi TEXT, ship_name TEXT,
        ts_utc TEXT, lat REAL, lon REAL, sog REAL, cog REAL, heading REAL,
        nav_status INTEGER, raw_json TEXT)""")

    def ins(schiff, t, p, sog):
        conn.execute(
            "INSERT INTO positions (mmsi, ship_name, ts_utc, lat, lon, sog) "
            "VALUES (?,?,?,?,?,?)",
            ("1", schiff,
             t.astimezone(timezone.utc).strftime(
                 "%Y-%m-%d %H:%M:%S.%f000 +0000 UTC"),
             p[0], p[1], sog))

    def liegen(schiff, t, p, minuten, stumm=None):
        k = 0
        while k * 70 < minuten * 60:
            zeit = t + timedelta(seconds=k * 70)
            if not (stumm and stumm(zeit)):
                ins(schiff, zeit,
                    (p[0] + random.uniform(-3e-5, 3e-5),
                     p[1] + random.uniform(-3e-5, 3e-5)), 0.0)
            k += 1

    def fahrt(schiff, t, a, b, minuten, stumm=None):
        n = max(int(minuten * 60 / 70), 2)
        for k in range(1, n):
            f = k / n
            zeit = t + timedelta(seconds=k * 70)
            if not (stumm and stumm(zeit)):
                ins(schiff, zeit,
                    (a[0] + (b[0] - a[0]) * f, a[1] + (b[1] - a[1]) * f), 9.0)
        return t + timedelta(minutes=minuten)

    def hhmm(tag, s):
        h, m = map(int, s.split(":"))
        return datetime(tag.year, tag.month, tag.day, h, m, tzinfo=B)

    for i in range(TAGE, 0, -1):
        tag = HEUTE - timedelta(days=i)
        stumm = None
        if tag == STILLE_TAG:
            def stumm(z, _h=STILLE_STUNDE, _t=STILLE_TAG):
                return z.date() == _t and z.hour == _h

        # Linie 64: Finkenwerder -> Rüschpark -> Teufelsbrück -> zurück
        liegen("Reeperbahn", hhmm(tag, "17:30"), FI, 40, stumm)
        for s in SOLL_64:
            if tag == AUSFALL_TAG and s in AUSGEFALLEN_64:
                continue
            t0 = hhmm(tag, s)
            liegen("Reeperbahn", t0 - timedelta(minutes=5), FI, 5, stumm)
            t1 = fahrt("Reeperbahn", t0, FI, RP, 4, stumm)
            liegen("Reeperbahn", t1, RP, 2, stumm)
            t2 = fahrt("Reeperbahn", t1 + timedelta(minutes=2), RP, TB, 5, stumm)
            liegen("Reeperbahn", t2, TB, 3, stumm)
            t3 = fahrt("Reeperbahn", t2 + timedelta(minutes=3), TB, FI, 9, stumm)
            liegen("Reeperbahn", t3, FI, 2, stumm)

        # Linie 62: Finkenwerder -> Bubendey-Ufer -> Neumühlen
        for s in SOLL_62:
            t0 = hhmm(tag, s)
            liegen("Harmonie", t0 - timedelta(minutes=6), FI, 6, stumm)
            t1 = fahrt("Harmonie", t0, FI, BU, 4, stumm)
            liegen("Harmonie", t1, BU, 2, stumm)
            t2 = fahrt("Harmonie", t1 + timedelta(minutes=2), BU, NM, 7, stumm)
            liegen("Harmonie", t2, NM, 3, stumm)
            t3 = fahrt("Harmonie", t2 + timedelta(minutes=3), NM, FI, 11, stumm)
            liegen("Harmonie", t3, FI, 3, stumm)

        # Leerfahrt zum Betriebshof — darf NICHT als Abfahrt zählen
        tE = hhmm(tag, "23:20")
        liegen("Reeperbahn", tE - timedelta(minutes=8), FI, 8, stumm)
        t = fahrt("Reeperbahn", tE, FI, BH, 25, stumm)
        liegen("Reeperbahn", t, BH, 90, stumm)

    conn.commit()
    anzahl = conn.execute("SELECT COUNT(*) FROM positions").fetchone()[0]
    conn.close()

    # --- Test-GTFS ---------------------------------------------------------
    os.makedirs(gtfs_dir, exist_ok=True)
    with open(f"{gtfs_dir}/calendar.txt", "w", newline="",
              encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["service_id", "monday", "tuesday", "wednesday",
                    "thursday", "friday", "saturday", "sunday",
                    "start_date", "end_date"])
        w.writerow(["TAEGLICH", "1", "1", "1", "1", "1", "1", "1",
                    (HEUTE - timedelta(days=400)).strftime("%Y%m%d"),
                    (HEUTE + timedelta(days=400)).strftime("%Y%m%d")])
    with open(f"{gtfs_dir}/calendar_dates.txt", "w", newline="",
              encoding="utf-8") as f:
        csv.writer(f).writerow(["service_id", "date", "exception_type"])

    with open(f"{gtfs_dir}/faehre_fahrplan.csv", "w", newline="",
              encoding="utf-8") as f:
        w = csv.writer(f)
        w.writerow(["linie", "trip_id", "service_id", "richtung",
                    "stop_sequence", "haltestelle", "stop_id",
                    "ankunft", "abfahrt"])
        for i, s in enumerate(SOLL_64):
            tid = f"t64_{i}"
            w.writerow(["64", tid, "TAEGLICH", "Teufelsbrück", "1",
                        "Finkenwerder (Fähre)", "FI1", s + ":00", s + ":00"])
            w.writerow(["64", tid, "TAEGLICH", "Teufelsbrück", "2",
                        "Teufelsbrück", "TB1", s + ":00", s + ":00"])
        for i, s in enumerate(SOLL_62):
            tid = f"t62_{i}"
            w.writerow(["62", tid, "TAEGLICH", "Landungsbrücken", "1",
                        "Finkenwerder", "FI1", s + ":00", s + ":00"])
            w.writerow(["62", tid, "TAEGLICH", "Landungsbrücken", "2",
                        "Landungsbrücken", "LB1", s + ":00", s + ":00"])
        # Gegenrichtung: Finkenwerder als ENDHALT — darf nicht als Abfahrt zählen
        w.writerow(["64", "t64_rueck", "TAEGLICH", "Finkenwerder", "1",
                    "Teufelsbrück", "TB1", "18:00:00", "18:00:00"])
        w.writerow(["64", "t64_rueck", "TAEGLICH", "Finkenwerder", "2",
                    "Finkenwerder (Fähre)", "FI1", "18:10:00", "18:10:00"])

    print(f"Tracker-Testdatenbank: {db_pfad} ({anzahl} Meldungen)")
    print(f"Test-GTFS:             {gtfs_dir}/")
    print(f"Erwartete Ausfälle:    {sorted(AUSGEFALLEN_64)} auf Linie 64 "
          f"am {AUSFALL_TAG}")
    print(f"Erwartet 'unbekannt':  Stunde {STILLE_STUNDE} am {STILLE_TAG}")


if __name__ == "__main__":
    main()
