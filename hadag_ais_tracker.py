#!/usr/bin/env python3
"""
HADAG-Flotten-Tracker via aisstream.io  (Version 3)
---------------------------------------------------
Neu gegenüber Version 2 — Schutz gegen "stille" Totalausfälle:

  * WATCHDOG: Kommt über RECV_TIMEOUT Sekunden keine einzige Nachricht,
    gilt die Verbindung als tot und wird aktiv neu aufgebaut. Genau das
    war die Ursache für den mehrtägigen Ausfall — eine WebSocket-Leitung
    kann serverseitig "einfrieren", ohne dass eine Exception ausgelöst
    wird; das alte Skript wartete dann endlos auf Daten, die nie kamen.
  * HEARTBEAT: Alle HEARTBEAT_S Sekunden eine Statuszeile ins Log, damit
    man im journalctl sieht, dass der Empfang lebt (und wie viele
    Nachrichten ankamen).
  * Sauberes Logging über das logging-Modul (Zeitstempel, Level).

Flottenliste (HADAG_FLEET): maßgeblich für Tracker UND Website. Die Website
(web/app.py) liest sie aus dieser Datei, um im Netzdiagramm alle Schiffe zur
Auswahl anzubieten. Nach einer Änderung Tracker und Website neu starten und
flotte_namen_angleichen.py einmal laufen lassen.

Start unverändert:
    export AISSTREAM_API_KEY="dein-api-key"
    python3 hadag_ais_tracker.py

Zweite Quelle (Open Waters, aisstream-kompatibel unter /v0/stream), parallel
in eigene Tabelle — siehe hadag-ais-openwaters.service:
    AIS_WS_URL=wss://ais.openwaters.io/v0/stream
    AIS_API_KEY=ak1....            (openwaters_schluessel.sh)
    AIS_TABELLE=positions_openwaters
    AIS_USER_AGENT="faehrcheck/1.0 (+https://faehrcheck.de)"
"""

import asyncio
import json
import logging
import os
import sqlite3
import sys
from datetime import datetime, timezone

import websockets

# ---------------------------------------------------------------------------
# KONFIGURATION
# ---------------------------------------------------------------------------

API_KEY = os.environ.get("AIS_API_KEY") or os.environ.get("AISSTREAM_API_KEY", "")

HADAG_FLEET = {
    "211437160": "Altona",
    "211437190": "Neuenfelde",
    "211437240": "Blankenese",
    "211437330": "Wolfgang Borchert",
    "211706910": "St. Nikolaus",
    "211437280": "Falkenstein",
    "211437310": "Rafiki",
    "211437180": "Nala",
    "211643790": "Reiherstieg",
    "211263850": "Altenwerder",
    "211257820": "St. Pauli",
    "211437270": "Hafencity",
    "211316150": "Reeperbahn",
    "211437470": "Harmonie",
    "211437320": "Waltershof",
    "211151080": "Oevelgoenne",
    "211462080": "Oortkaten",
    "211437770": "Wilhelmsburg",
    "211472760": "Harburg",
    "211611680": "Hamburgensie",
    "211261270": "Kehrwieder",
    "211762670": "Elbphilharmonie",
    "218049110": "Finkenwerder",
    "218038620": "Neuland",
    "218055750": "Grasbrook",
    "211437290": "Elbmeile",
    "211437340": "Tollerort",
    "211437250": "Kirchdorf",      # ergänzt Okt. 2026, fährt häufig die 65
}

BOUNDING_BOX = [[[53.42, 9.70], [53.58, 10.10]]]

DB_PATH = os.environ.get("AIS_DB", "hadag_ais.sqlite")
WS_URL = os.environ.get("AIS_WS_URL", "wss://stream.aisstream.io/v0/stream")
# Zieltabelle; Standard positions (aisstream). Zweite Quelle -> eigene Tabelle.
TABELLE = os.environ.get("AIS_TABELLE", "positions")
if not TABELLE.isidentifier():
    sys.exit(f"Fehler: ungültiger Tabellenname {TABELLE!r}")
USER_AGENT = os.environ.get("AIS_USER_AGENT")

# Watchdog: Nach so vielen Sekunden ohne Nachricht gilt die Leitung als tot.
# Tagsüber kommen im Sekundentakt Daten; 120 s Stille ist bereits anormal,
# selbst nachts. Großzügig auf 180 s gesetzt, um Fehlalarme zu vermeiden.
RECV_TIMEOUT = 180

# Statuszeile alle 5 Minuten
HEARTBEAT_S = 300

# ---------------------------------------------------------------------------
# LOGGING
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("hadag")

# ---------------------------------------------------------------------------
# DATENBANK
# ---------------------------------------------------------------------------


def init_db(path: str) -> sqlite3.Connection:
    conn = sqlite3.connect(path)
    conn.execute(
        """
        CREATE TABLE IF NOT EXISTS {TABELLE} (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            mmsi TEXT NOT NULL,
            ship_name TEXT,
            ts_utc TEXT NOT NULL,
            lat REAL, lon REAL, sog REAL, cog REAL,
            heading REAL, nav_status INTEGER, raw_json TEXT
        )
        """.format(TABELLE=TABELLE)
    )
    idx = "idx_mmsi_ts" if TABELLE == "positions" else f"idx_{TABELLE}_mmsi_ts"
    conn.execute(f"CREATE INDEX IF NOT EXISTS {idx} ON {TABELLE} (mmsi, ts_utc)")
    conn.commit()
    return conn


def ship_name_for(meta: dict) -> str:
    mmsi = str(meta.get("MMSI", ""))
    if mmsi in HADAG_FLEET:
        return HADAG_FLEET[mmsi]
    return (meta.get("ShipName") or "?").strip()


def save_position(conn: sqlite3.Connection, msg: dict) -> None:
    meta = msg.get("MetaData", {})
    rep = msg.get("Message", {}).get("PositionReport", {})
    conn.execute(
        f"INSERT INTO {TABELLE} (mmsi, ship_name, ts_utc, lat, lon, sog, cog, "
        "heading, nav_status, raw_json) VALUES (?,?,?,?,?,?,?,?,?,?)",
        (
            str(meta.get("MMSI", "")),
            ship_name_for(meta),
            meta.get("time_utc") or datetime.now(timezone.utc).isoformat(),
            rep.get("Latitude"), rep.get("Longitude"), rep.get("Sog"),
            rep.get("Cog"), rep.get("TrueHeading"),
            rep.get("NavigationalStatus"),
            json.dumps(msg, ensure_ascii=False),
        ),
    )
    conn.commit()


# ---------------------------------------------------------------------------
# WEBSOCKET-LOOP mit WATCHDOG
# ---------------------------------------------------------------------------


def verbinde():
    """websockets.connect mit eigenem User-Agent (Open Waters verlangt einen).

    user_agent_header gibt es ab websockets 10.x; ältere Versionen nehmen
    den Header über extra_headers.
    """
    kw = dict(ping_interval=20, ping_timeout=20, close_timeout=10)
    if not USER_AGENT:
        return websockets.connect(WS_URL, **kw)
    try:
        return websockets.connect(WS_URL, user_agent_header=USER_AGENT, **kw)
    except TypeError:
        return websockets.connect(WS_URL, extra_headers={"User-Agent": USER_AGENT}, **kw)


async def track_once(conn: sqlite3.Connection) -> None:
    """Eine Verbindung. Kehrt zurück (oder wirft), damit main() neu verbindet.

    Der Watchdog nutzt asyncio.wait_for um den einzelnen recv(): kommt
    RECV_TIMEOUT Sekunden nichts, fliegt TimeoutError -> Reconnect.
    """
    subscription = {
        "APIKey": API_KEY,
        "BoundingBoxes": BOUNDING_BOX,
        "FilterMessageTypes": ["PositionReport"],
    }
    if HADAG_FLEET:
        subscription["FiltersShipMMSI"] = list(HADAG_FLEET.keys())

    async with verbinde() as ws:
        await ws.send(json.dumps(subscription))
        log.info("Verbunden. Abonniert: %s Schiffe.", len(HADAG_FLEET) or "alle")

        count = 0
        last_beat = asyncio.get_event_loop().time()

        while True:
            try:
                raw = await asyncio.wait_for(ws.recv(), timeout=RECV_TIMEOUT)
            except asyncio.TimeoutError:
                log.warning(
                    "Seit %s s keine Nachricht — Leitung gilt als tot, reconnect.",
                    RECV_TIMEOUT,
                )
                return  # raus -> main() verbindet neu

            try:
                msg = json.loads(raw)
            except (json.JSONDecodeError, TypeError):
                continue

            if "error" in msg:
                log.error("Server-Fehler: %s", msg["error"])
                continue
            if msg.get("MessageType") != "PositionReport":
                continue

            try:
                save_position(conn, msg)
                count += 1
            except sqlite3.Error as exc:
                log.error("DB-Fehler: %s", exc)

            now = asyncio.get_event_loop().time()
            if now - last_beat >= HEARTBEAT_S:
                log.info("Heartbeat: %s Meldungen in den letzten %s min "
                         "gespeichert.", count, HEARTBEAT_S // 60)
                count = 0
                last_beat = now


async def main() -> None:
    if not API_KEY:
        sys.exit("Fehler: AIS_API_KEY bzw. AISSTREAM_API_KEY nicht gesetzt.")

    conn = init_db(DB_PATH)
    log.info("Datenbank: %s, Tabelle %s, Quelle %s",
             os.path.abspath(DB_PATH), TABELLE, WS_URL)

    backoff = 5
    while True:
        try:
            await track_once(conn)
            backoff = 5  # nach sauberer Rückkehr Backoff zurücksetzen
        except asyncio.CancelledError:
            raise
        except Exception as exc:  # noqa: BLE001
            log.warning("Verbindung verloren (%s: %s).",
                        type(exc).__name__, exc)
        log.info("Reconnect in %s s …", backoff)
        await asyncio.sleep(backoff)
        backoff = min(backoff * 2, 120)  # exponentiell bis max. 2 min


if __name__ == "__main__":
    try:
        asyncio.run(main())
    except KeyboardInterrupt:
        log.info("Beendet.")
