#!/usr/bin/env python3
"""
ais_lokal_einspielen.py — ältere Daten des lokalen Empfängers in positions_lokal nachtragen
==========================================================================
Läuft auf dem VPS (in /opt/hadag). Liest den Auszug von ais_lokal_auszug.py
(Tabelle positions_import) und hängt ihn an positions_lokal in
hadag_ais.sqlite an. Danach liefert die Sicht positions_kombiniert die
angereicherten Tage ohne weitere Änderung.

Ohne --einspielen wird nur geprüft, nichts geschrieben.

Prüfungen vor dem Schreiben
  1. Zeitzone: Für Stichproben fahrender Schiffe (sog >= 6 kn) wird die
     aisstream-Position (Tabelle positions) zur selben Zeit gesucht, und
     zwar für die Versätze -2 h, -1 h, 0, +1 h, +2 h. Beim richtigen Versatz
     liegen beide Quellen dicht beieinander. Erwartet: 0 (beides UTC).
     Ist ein anderer Versatz eindeutig besser, bricht das Skript ab;
     mit --versatz-sek lässt sich die Zeit dann bewusst verschieben.
  2. Keine Doppelungen: Übernommen werden nur Zeilen VOR der ersten Zeile,
     die der Live-Empfang (ais_lokal_empfang.py) geschrieben hat (Grenze).
  3. Kein zweiter Import: Die Tabelle import_protokoll hält jeden Import
     fest; ein schon eingespielter Auszug wird abgelehnt.

Schreiben
  In kleinen Blöcken (Standard 20 000 Zeilen je Transaktion), damit der
  aisstream-Tracker und der Live-Empfang nie lange auf die Datenbank warten.

Rückgängig machen
  Alle importierten Zeilen liegen vor der Grenze, alle Live-Zeilen danach:
      ./venv/bin/python ais_lokal_einspielen.py --rueckgaengig
  löscht die Zeilen des letzten Imports (ts_utc < Grenze bzw. bis zum
  letzten importierten Zeitpunkt) und den Protokolleintrag.

Aufruf
    ./venv/bin/python ais_lokal_einspielen.py --auszug /tmp/ais_lokal_auszug.sqlite
    ./venv/bin/python ais_lokal_einspielen.py --auszug /tmp/ais_lokal_auszug.sqlite --einspielen
"""

import argparse
import math
import os
import sqlite3
import statistics
import sys
import time
from datetime import datetime, timedelta

FORMAT = "%Y-%m-%d %H:%M:%S.%f"
SPALTEN = "mmsi, ship_name, ts_utc, lat, lon, sog, cog, heading, nav_status, msg_type, raw"
QUELLE = "ais_lokal_nachtrag"

PROTOKOLL = """
CREATE TABLE IF NOT EXISTS import_protokoll (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    quelle      TEXT NOT NULL,
    auszug      TEXT,
    erste_ts    TEXT,
    letzte_ts   TEXT,
    grenze_ts   TEXT,
    versatz_s   INTEGER,
    zeilen      INTEGER,
    zeitpunkt   TEXT
);
"""


def abstand_m(lat1, lon1, lat2, lon2):
    r = 6371000.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = p2 - p1, math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))


def ts_ausdruck(versatz):
    """SQL-Ausdruck für ts_utc + versatz Sekunden, gleiche Schreibweise."""
    if not versatz:
        return "ts_utc"
    return (f"strftime('%Y-%m-%d %H:%M:%S', ts_utc, '{int(versatz):+d} seconds')"
            " || substr(ts_utc, 20)")


def zeitzone_pruefen(con, stichproben, fenster_s):
    """Gibt {versatz: (treffer, median_m, anteil_unter_150m)} zurück."""
    n = con.execute("SELECT count(*) FROM a.positions_import WHERE sog >= 6").fetchone()[0]
    if n == 0:
        sys.exit("Im Auszug gibt es keine fahrenden Schiffe — Zeitzone nicht prüfbar.")
    schritt = max(1, n // stichproben)
    probe = con.execute(f"""
        SELECT mmsi, ts_utc, lat, lon FROM (
            SELECT mmsi, ts_utc, lat, lon, row_number() OVER (ORDER BY rowid) AS nr
              FROM a.positions_import WHERE sog >= 6)
         WHERE nr % {schritt} = 0 LIMIT {stichproben}""").fetchall()

    ergebnis = {}
    for versatz in (-7200, -3600, 0, 3600, 7200):
        abstaende = []
        for mmsi, ts, lat, lon in probe:
            t = datetime.strptime(ts, FORMAT) + timedelta(seconds=versatz)
            von = (t - timedelta(seconds=fenster_s)).strftime(FORMAT)
            bis = (t + timedelta(seconds=fenster_s)).strftime(FORMAT)
            bester = None
            for ts2, lat2, lon2 in con.execute(
                    "SELECT ts_utc, lat, lon FROM main.positions "
                    "WHERE mmsi = ? AND ts_utc BETWEEN ? AND ?", (mmsi, von, bis)):
                if lat2 is None or lon2 is None:
                    continue
                dt = abs((datetime.fromisoformat(ts2[:26]) - t).total_seconds())
                if bester is None or dt < bester[0]:
                    bester = (dt, lat2, lon2)
            if bester:
                abstaende.append(abstand_m(lat, lon, bester[1], bester[2]))
        if abstaende:
            ergebnis[versatz] = (len(abstaende), statistics.median(abstaende),
                                 sum(d < 150 for d in abstaende) / len(abstaende))
        else:
            ergebnis[versatz] = (0, None, 0.0)
    return len(probe), ergebnis


def main():
    ap = argparse.ArgumentParser(description="Auszug in positions_lokal nachtragen")
    ap.add_argument("--db", default="/opt/hadag/hadag_ais.sqlite")
    ap.add_argument("--auszug", help="ais_lokal_auszug.sqlite (von ais_lokal_auszug.py)")
    ap.add_argument("--einspielen", action="store_true", help="wirklich schreiben")
    ap.add_argument("--rueckgaengig", action="store_true", help="letzten Import entfernen")
    ap.add_argument("--versatz-sek", type=int, default=None,
                    help="Zeitversatz bewusst setzen (nur wenn die Prüfung ihn nahelegt)")
    ap.add_argument("--stichproben", type=int, default=600)
    ap.add_argument("--fenster-sek", type=int, default=30)
    ap.add_argument("--block", type=int, default=20000)
    args = ap.parse_args()

    con = sqlite3.connect(f"file:{args.db}?mode=rw", uri=True, timeout=60)
    con.execute("PRAGMA busy_timeout = 60000")
    tabellen = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    if "positions_lokal" not in tabellen or "positions" not in tabellen:
        sys.exit("positions / positions_lokal fehlen — läuft ais_lokal_empfang.py schon?")

    # ---------------------------------------------------------------- zurück
    if args.rueckgaengig:
        if "import_protokoll" not in tabellen:
            sys.exit("Kein import_protokoll — es gibt nichts rückgängig zu machen.")
        z = con.execute("SELECT id, grenze_ts, letzte_ts, zeilen FROM import_protokoll "
                        "WHERE quelle = ? ORDER BY id DESC LIMIT 1", (QUELLE,)).fetchone()
        if not z:
            sys.exit("Kein Nachtrag im Protokoll.")
        pid, grenze, letzte, zeilen = z
        bedingung, wert = ("ts_utc < ?", grenze) if grenze else ("ts_utc <= ?", letzte)
        n = con.execute(f"SELECT count(*) FROM positions_lokal WHERE {bedingung}", (wert,)).fetchone()[0]
        print(f"Lösche {n} Zeilen ({bedingung.replace('?', repr(wert))}); protokolliert waren {zeilen}.")
        geloescht = 0
        while True:
            cur = con.execute(f"DELETE FROM positions_lokal WHERE id IN (SELECT id FROM "
                              f"positions_lokal WHERE {bedingung} LIMIT ?)", (wert, args.block))
            con.commit()
            geloescht += cur.rowcount
            if cur.rowcount == 0:
                break
            time.sleep(0.2)
        con.execute("DELETE FROM import_protokoll WHERE id = ?", (pid,))
        con.commit()
        print(f"Gelöscht: {geloescht}. Protokolleintrag {pid} entfernt.")
        return

    if not args.auszug:
        sys.exit("--auszug fehlt.")
    con.execute(f"ATTACH DATABASE 'file:{os.path.abspath(args.auszug)}?mode=ro' AS a")

    # ------------------------------------------------------------- Überblick
    erste, letzte, gesamt = con.execute(
        "SELECT min(ts_utc), max(ts_utc), count(*) FROM a.positions_import").fetchone()
    print(f"Auszug: {gesamt} Zeilen, {erste} bis {letzte} (UTC laut Auszug)")

    if "import_protokoll" in tabellen:
        alt = con.execute("SELECT id, zeitpunkt, zeilen FROM import_protokoll WHERE quelle = ?",
                          (QUELLE,)).fetchall()
        if alt:
            sys.exit(f"Der Nachtrag wurde schon eingespielt: {alt}. "
                     "Erst --rueckgaengig, dann neu einspielen.")

    live_erste, live_n = con.execute(
        "SELECT min(ts_utc), count(*) FROM positions_lokal").fetchone()
    print(f"positions_lokal (Live-Empfang): {live_n} Zeilen, erste {live_erste}")

    # ----------------------------------------------------------- Zeitzone
    print(f"\nZeitzonen-Prüfung gegen aisstream ({args.stichproben} Stichproben, "
          f"±{args.fenster_sek} s) …")
    n_probe, erg = zeitzone_pruefen(con, args.stichproben, args.fenster_sek)
    print(f"  {'Versatz':>8}  {'Treffer':>7}  {'Median':>8}  {'< 150 m':>7}")
    for v, (treffer, median, anteil) in erg.items():
        m = f"{median:6.0f} m" if median is not None else "      –"
        print(f"  {v / 3600:+6.0f} h  {treffer:7d}  {m:>8}  {anteil:6.0%}")

    bewertbar = {v: e for v, e in erg.items() if e[0] >= 30}
    if not bewertbar:
        sys.exit("Zu wenige aisstream-Treffer für eine Zeitzonen-Prüfung. Abbruch.")
    bester = max(bewertbar, key=lambda v: bewertbar[v][2])
    print(f"  Bester Versatz: {bester / 3600:+.0f} h")

    if args.versatz_sek is not None:
        versatz = args.versatz_sek
        print(f"  Versatz bewusst gesetzt: {versatz} s")
    else:
        versatz = 0
        if bester != 0 or bewertbar.get(0, (0, None, 0))[2] < 0.5:
            sys.exit("Die Zeiten passen bei Versatz 0 nicht eindeutig. Nichts geschrieben.\n"
                     "Ergebnis prüfen und ggf. mit --versatz-sek neu aufrufen.")
        print("  Zeitzone passt: Auszug ist UTC.")

    # ------------------------------------------------------------- Grenze
    ts = ts_ausdruck(versatz)
    if live_erste:
        grenze = live_erste
        bedingung = f"{ts} < '{grenze}'"
    else:
        grenze = None
        bedingung = "1"
    n_neu, n_von, n_bis = con.execute(
        f"SELECT count(*), min({ts}), max({ts}) FROM a.positions_import WHERE {bedingung}").fetchone()
    print(f"\nGrenze: {grenze or '(noch kein Live-Empfang – alles)'}")
    print(f"Zu übernehmen: {n_neu} Zeilen, {n_von} bis {n_bis}; "
          f"verworfen wegen Überschneidung: {gesamt - n_neu}")

    if not args.einspielen:
        print("\nNur geprüft, nichts geschrieben. Zum Schreiben --einspielen anhängen.")
        return

    # ---------------------------------------------------------- Schreiben
    con.executescript(PROTOKOLL)
    con.commit()
    max_rowid = con.execute("SELECT max(rowid) FROM a.positions_import").fetchone()[0] or 0
    geschrieben, start, t0 = 0, 0, time.time()
    while start < max_rowid:
        ende = start + args.block
        cur = con.execute(
            f"INSERT INTO positions_lokal ({SPALTEN}) "
            f"SELECT mmsi, ship_name, {ts}, lat, lon, sog, cog, heading, nav_status, msg_type, raw "
            f"FROM a.positions_import WHERE rowid > ? AND rowid <= ? AND {bedingung} "
            f"ORDER BY rowid", (start, ende))
        con.commit()
        geschrieben += cur.rowcount
        start = ende
        print(f"\r  {geschrieben:>9} / {n_neu}", end="", flush=True)
        time.sleep(0.05)
    print(f"\n  fertig in {time.time() - t0:.0f} s")

    con.execute("INSERT INTO import_protokoll (quelle, auszug, erste_ts, letzte_ts, grenze_ts, "
                "versatz_s, zeilen, zeitpunkt) VALUES (?,?,?,?,?,?,?,datetime('now'))",
                (QUELLE, os.path.abspath(args.auszug), n_von, n_bis, grenze, versatz, geschrieben))
    con.commit()

    print("\nZeilen je Tag in positions_lokal (UTC):")
    for tag, n in con.execute("SELECT substr(ts_utc,1,10), count(*) FROM positions_lokal "
                              "GROUP BY 1 ORDER BY 1"):
        print(f"  {tag}  {n:7d}")


if __name__ == "__main__":
    main()
