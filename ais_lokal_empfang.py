#!/usr/bin/env python3
"""
ais_lokal_empfang.py
--------------------
Empfängt NMEA-AIS-Sätze des lokalen Empfängers in Finkenwerder (AIS-catcher)
per UDP über den WireGuard-Tunnel und schreibt die
HADAG-Meldungen in die Tabelle `positions_lokal` der Tracker-Datenbank.

Außerdem legt das Skript die Sicht `positions_kombiniert` an:
    positions (aisstream)  UNION ALL  positions_lokal
mit denselben Spalten wie `positions` plus `quelle`. Die Auswertungsskripte
lesen diese Sicht, wenn sie mit `--tabelle positions_kombiniert` laufen.

Die Tabelle `positions` und der aisstream-Tracker werden NICHT verändert.

Ausdünnung (seit 14.12.2026): Je Schiff wird höchstens eine Meldung pro
--min-fahrt-sek (in Fahrt) bzw. --min-halt-sek (Halt, sog < 0,5 kn)
gespeichert. Ein Wechsel zwischen Fahrt und Halt wird immer gespeichert,
damit An- und Ablegezeitpunkte nicht verloren gehen. 0 schaltet ab.
Seit 16.12.2026 standardmäßig aus (0/0): die Ausdünnung schadet der
Halteerkennung.

Format wie in `positions`:
  * mmsi       TEXT
  * ship_name  Name aus der Flottenliste (über die MMSI)
  * ts_utc     'YYYY-MM-DD HH:MM:SS.ffffff' in UTC = Empfangszeit am VPS
               (gleiche Schreibweise wie aisstream, damit Textvergleiche
               und parse_ts() in den Auswertungen funktionieren)

Aufruf (Beispiel):
    ./venv/bin/python ais_lokal_empfang.py \
        --db /opt/hadag/hadag_ais.sqlite \
        --host 10.77.0.1 --port 10110 \
        --flotte /opt/hadag/hadag_flotte_mmsi.csv
"""

import argparse
import csv
import logging
import signal
import socket
import sqlite3
import time
from datetime import datetime, timezone

from pyais import decode

SCHEMA = """
CREATE TABLE IF NOT EXISTS positions_lokal (
    id          INTEGER PRIMARY KEY AUTOINCREMENT,
    mmsi        TEXT    NOT NULL,
    ship_name   TEXT,
    ts_utc      TEXT    NOT NULL,          -- Empfangszeit am VPS, UTC
    lat         REAL,
    lon         REAL,
    sog         REAL,                      -- Knoten
    cog         REAL,                      -- Grad
    heading     REAL,
    nav_status  INTEGER,
    msg_type    INTEGER,
    raw         TEXT
);
CREATE INDEX IF NOT EXISTS idx_pl_ts      ON positions_lokal (ts_utc);
CREATE INDEX IF NOT EXISTS idx_pl_mmsi_ts ON positions_lokal (mmsi, ts_utc);

CREATE VIEW IF NOT EXISTS positions_kombiniert AS
    SELECT mmsi, ship_name, ts_utc, lat, lon, sog, cog, heading, nav_status,
           'aisstream' AS quelle
      FROM positions
    UNION ALL
    SELECT mmsi, ship_name, ts_utc, lat, lon, sog, cog, heading, nav_status,
           'lokal' AS quelle
      FROM positions_lokal;
"""

INSERT = """
INSERT INTO positions_lokal
    (mmsi, ship_name, ts_utc, lat, lon, sog, cog, heading, nav_status, msg_type, raw)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
"""

# Nur Positionsmeldungen (Class A 1–3, Class B 18/19). Typ 5 (Stammdaten)
# hat keine Position und wird nicht gespeichert.
POSITIONSTYPEN = {1, 2, 3, 18, 19}

HALT_KN = 0.5   # wie Halteerkennung/Auswertungen: sog < 0,5 kn = Halt

log = logging.getLogger("ais_lokal")


def flotte_laden(pfad):
    """{mmsi: schiffsname} aus hadag_flotte_mmsi.csv (Spalten mmsi,schiffsname)."""
    flotte = {}
    with open(pfad, encoding="utf-8-sig", newline="") as f:
        for r in csv.DictReader(f):
            m = (r.get("mmsi") or "").strip()
            if m:
                flotte[m] = (r.get("schiffsname") or "").strip()
    if not flotte:
        raise SystemExit(f"Flottenliste {pfad} ist leer.")
    return flotte


def _wert(v, ungueltig):
    if v is None:
        return None
    try:
        return None if float(v) in ungueltig else float(v)
    except (TypeError, ValueError):
        return None


class Zusammensetzer:
    """Setzt mehrteilige NMEA-Sätze (z. B. Typ 5) wieder zusammen."""

    def __init__(self, max_alter_s=10.0):
        self.offen = {}
        self.max_alter_s = max_alter_s

    def add(self, zeile):
        """Gibt eine Liste vollständiger Teile zurück oder None."""
        f = zeile.split(",")
        if len(f) < 7 or not f[0].endswith(("VDM", "VDO")):
            return None
        try:
            anzahl, nummer = int(f[1]), int(f[2])
        except ValueError:
            return None
        if anzahl == 1:
            return [zeile]
        jetzt = time.monotonic()
        for k in [k for k, (t, _) in self.offen.items() if jetzt - t > self.max_alter_s]:
            del self.offen[k]
        key = (f[3], f[4])
        t, teile = self.offen.get(key, (jetzt, {}))
        teile[nummer] = zeile
        self.offen[key] = (t, teile)
        if len(teile) == anzahl:
            del self.offen[key]
            return [teile[i] for i in sorted(teile)]
        return None


def zeilen_aus_datagramm(daten):
    for roh in daten.decode("ascii", errors="replace").splitlines():
        z = roh.strip()
        if z.startswith("\\"):            # NMEA-Tag-Block abschneiden
            teile = z.split("\\")
            z = teile[2].strip() if len(teile) >= 3 else ""
        if z.startswith("!"):
            yield z


def zeile_bauen(teile, flotte):
    msg = decode(*teile)
    d = msg.asdict()
    if d.get("msg_type") not in POSITIONSTYPEN:
        return None
    mmsi = str(d.get("mmsi") or "")
    if mmsi not in flotte:
        return "gefiltert"
    lat = _wert(d.get("lat"), {91.0})
    lon = _wert(d.get("lon"), {181.0})
    if lat is None or lon is None:
        return None
    status = d.get("status")
    return (
        mmsi,
        flotte[mmsi],
        datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S.%f"),
        lat,
        lon,
        _wert(d.get("speed"), {102.3}),
        _wert(d.get("course"), {360.0}),
        _wert(d.get("heading"), {511.0}),
        int(status) if status is not None else None,
        d.get("msg_type"),
        " ".join(teile),
    )


class Ausduenner:
    """Lässt je MMSI höchstens eine Meldung pro Intervall durch; ein Wechsel
    zwischen Fahrt und Halt (oder unbekannter Geschwindigkeit) geht immer durch."""

    def __init__(self, fahrt_s, halt_s):
        self.fahrt_s = fahrt_s
        self.halt_s = halt_s
        self.letzte = {}            # mmsi -> (monotonic, zustand)

    def behalten(self, mmsi, sog, jetzt):
        zustand = None if sog is None else (sog < HALT_KN)
        alt = self.letzte.get(mmsi)
        if alt is not None and alt[1] == zustand:
            abstand = self.halt_s if zustand else self.fahrt_s
            if jetzt - alt[0] < abstand:
                return False
        self.letzte[mmsi] = (jetzt, zustand)
        return True


def main():
    ap = argparse.ArgumentParser(description="Lokaler AIS-Empfang per UDP -> SQLite")
    ap.add_argument("--db", default="/opt/hadag/hadag_ais.sqlite")
    ap.add_argument("--host", default="10.77.0.1",
                    help="Adresse, auf der gelauscht wird (WireGuard-Adresse des VPS)")
    ap.add_argument("--port", type=int, default=10110)
    ap.add_argument("--flotte", default="/opt/hadag/hadag_flotte_mmsi.csv")
    ap.add_argument("--commit-sek", type=float, default=10.0)
    ap.add_argument("--min-fahrt-sek", type=float, default=0.0,
                    help="Mindestabstand je Schiff in Fahrt (0 = alles speichern)")
    ap.add_argument("--min-halt-sek", type=float, default=0.0,
                    help="Mindestabstand je Schiff im Halt (0 = alles speichern)")
    ap.add_argument("--stille-min", type=float, default=10.0,
                    help="Warnung im Log, wenn so lange kein Datagramm ankam")
    ap.add_argument("--statistik-min", type=float, default=10.0)
    args = ap.parse_args()

    logging.basicConfig(level=logging.INFO,
                        format="%(asctime)s %(levelname)s %(message)s",
                        datefmt="%Y-%m-%d %H:%M:%S")

    flotte = flotte_laden(args.flotte)
    log.info("Flottenliste: %d Schiffe", len(flotte))

    con = sqlite3.connect(args.db, timeout=30)      # Tracker schreibt parallel
    con.execute("PRAGMA busy_timeout = 30000")
    con.executescript(SCHEMA)
    con.commit()

    sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
    sock.bind((args.host, args.port))
    sock.settimeout(5.0)
    log.info("Lausche auf UDP %s:%d, schreibe nach %s", args.host, args.port, args.db)

    def _stop(signum, frame):
        raise SystemExit(0)
    signal.signal(signal.SIGTERM, _stop)

    log.info("Ausdünnung: Fahrt %.0f s, Halt %.0f s", args.min_fahrt_sek, args.min_halt_sek)

    stat = {"saetze": 0, "gespeichert": 0, "fremde_mmsi": 0, "ausgeduennt": 0,
            "fehler": 0}
    puffer = []
    zs = Zusammensetzer()
    duenner = Ausduenner(args.min_fahrt_sek, args.min_halt_sek)
    letzter_empfang = time.monotonic()
    letzter_commit = time.monotonic()
    letzte_statistik = time.monotonic()
    stille_gemeldet = False

    def commit():
        nonlocal letzter_commit
        if puffer:
            con.executemany(INSERT, puffer)
            con.commit()
            stat["gespeichert"] += len(puffer)
            puffer.clear()
        letzter_commit = time.monotonic()

    try:
        while True:
            try:
                daten, _absender = sock.recvfrom(65535)
            except socket.timeout:
                daten = None
            jetzt = time.monotonic()

            if daten:
                letzter_empfang = jetzt
                if stille_gemeldet:
                    log.info("Empfang läuft wieder.")
                    stille_gemeldet = False
                for z in zeilen_aus_datagramm(daten):
                    stat["saetze"] += 1
                    try:
                        teile = zs.add(z)
                        if not teile:
                            continue
                        zeile = zeile_bauen(teile, flotte)
                    except Exception as e:          # kaputter Satz: überspringen
                        stat["fehler"] += 1
                        log.debug("Nicht dekodierbar: %s (%s)", z, e)
                        continue
                    if zeile == "gefiltert":
                        stat["fremde_mmsi"] += 1
                    elif zeile:
                        if duenner.behalten(zeile[0], zeile[5], jetzt):
                            puffer.append(zeile)
                        else:
                            stat["ausgeduennt"] += 1
            elif not stille_gemeldet and jetzt - letzter_empfang >= args.stille_min * 60:
                log.warning("Seit %.0f min kein Datagramm vom lokalen Empfänger.",
                            args.stille_min)
                stille_gemeldet = True

            if puffer and jetzt - letzter_commit >= args.commit_sek:
                commit()
            if jetzt - letzte_statistik >= args.statistik_min * 60:
                log.info("Statistik: %s", stat)
                letzte_statistik = jetzt
    except (KeyboardInterrupt, SystemExit):
        pass
    finally:
        commit()
        con.close()
        sock.close()
        log.info("Beendet. %s", stat)


if __name__ == "__main__":
    main()
