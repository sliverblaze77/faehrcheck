#!/usr/bin/env python3
"""
flotte — Wo liegen die Schiffe, die gerade nicht fahren?
=========================================================
Für jedes Schiff der Flottenliste die letzte bekannte Position aus der
Tracker-Datenbank. Liegt es still an einem bekannten Liegeort, wird es
dem Betriebshof, einem Liegeplatz oder einer Werft zugeordnet.

Die Liegeorte stehen hier und nicht in faehrinfo.DEPOTS: DEPOTS steuert
die Auswertung (ein Halt dort heißt Leerfahrt oder Betriebsende). Neue
Orte dort einzutragen, würde die Ausfall- und Leerfahrtenauswertung
verändern. Die Liegeorte aus DEPOTS werden übernommen.

Abfrage je MMSI über den Index idx_mmsi_ts (mmsi, ts_utc) des Trackers,
also eine kurze Indexsuche je Schiff statt eines Tabellenscans.
"""

from __future__ import annotations

import sqlite3
from datetime import datetime, timedelta

import faehrinfo as fi

# Typ je Liegeort: "betriebshof" | "liegeplatz" | "werft" | "unbekannt".
# "unbekannt" sind Orte, an denen die AIS-Daten Schiffe über viele Tage
# stillliegend zeigen, die aber noch keinem Zweck zugeordnet sind. Die
# Seite zeigt sie als „abgestellt“ ohne Typ. Nach Zuordnung hier den Typ
# und einen Namen eintragen.
LIEGEORTE: dict[str, dict] = {
    name: {"typ": "betriebshof" if name.startswith("Betriebshof") else "liegeplatz",
           "pos": pos, "radius_m": fi.RADIUS_M}
    for name, pos in fi.DEPOTS.items()
}
LIEGEORTE.update({
    # Kandidaten aus den AIS-Daten 29.07.–24.11.2026 (Stillstand < 0,3 kn
    # außerhalb aller Anleger, nach Zahl der Tage). Zuordnung offen.
    "Liegeort A (53,541 / 9,975)": {"typ": "unbekannt", "pos": (53.5410, 9.9748), "radius_m": 250},
    "Liegeort B (53,542 / 9,982)": {"typ": "unbekannt", "pos": (53.5420, 9.9820), "radius_m": 200},
    "Liegeort C (53,534 / 10,014)": {"typ": "unbekannt", "pos": (53.5340, 10.0140), "radius_m": 250},
    "Liegeort D (53,528 / 9,965)": {"typ": "unbekannt", "pos": (53.5285, 9.9645), "radius_m": 250},
    "Liegeort E (53,525 / 10,009)": {"typ": "unbekannt", "pos": (53.5250, 10.0090), "radius_m": 250},
    "Liegeort F (53,539 / 9,868)": {"typ": "unbekannt", "pos": (53.5395, 9.8675), "radius_m": 200},
})

TYP_TEXT = {"betriebshof": "Betriebshof", "liegeplatz": "Liegeplatz",
            "werft": "Werft", "unbekannt": "abgestellt"}

# So lange zurück wird die letzte Position gesucht. Ältere Schiffe gelten
# als „ohne Meldung“.
SUCHE_TAGE = 60
# Jüngere letzte Meldung in Fahrt oder am Fahrgastanleger: im Einsatz.
EINSATZ_MIN = 45


def liegeort(lat: float, lon: float) -> tuple[str, dict] | None:
    """Nächster Liegeort innerhalb seines Radius."""
    best = None
    for name, ort in LIEGEORTE.items():
        d = fi.hav(lat, lon, *ort["pos"])
        if d <= ort["radius_m"] and (best is None or d < best[0]):
            best = (d, name, ort)
    return (best[1], best[2]) if best else None


def letzte_positionen(conn: sqlite3.Connection, flotte: dict[str, str],
                      jetzt: datetime) -> dict[str, fi.Ping]:
    """Je Schiffsname die jüngste Meldung der letzten SUCHE_TAGE Tage."""
    grenze = fi.utc_praefix(jetzt - timedelta(days=SUCHE_TAGE))
    ergebnis: dict[str, fi.Ping] = {}
    for mmsi, name in flotte.items():
        zeile = conn.execute(
            "SELECT ts_utc, lat, lon, sog FROM positions WHERE mmsi = ? "
            "AND ts_utc >= ? AND ts_utc <= ? AND lat IS NOT NULL AND lon IS NOT NULL "
            "ORDER BY ts_utc DESC LIMIT 1",
            (str(mmsi), grenze, fi.utc_praefix(jetzt))).fetchone()
        if not zeile:
            continue
        try:
            ping = fi.Ping(fi.parse_ts(zeile[0]), zeile[1], zeile[2], zeile[3] or 0.0)
        except ValueError:
            continue
        alt = ergebnis.get(name)
        if alt is None or ping.zeit > alt.zeit:
            ergebnis[name] = ping
    return ergebnis


def abgestellt(conn: sqlite3.Connection, flotte: dict[str, str],
               jetzt: datetime) -> dict[str, list[dict]]:
    """Schiffe außer Dienst, gruppiert nach Typ des Liegeorts.

    Ein Schiff gilt als außer Dienst, wenn es an einem Liegeort still
    liegt, oder wenn seine letzte Meldung älter als EINSATZ_MIN ist. Im
    zweiten Fall entscheidet die letzte Position über die Gruppe: Liegeort,
    Fahrgastanleger („liegt am Anleger“) oder sonstige (letzte Meldung
    auf freier Strecke). Ohne Meldung in SUCHE_TAGE: ohne_meldung.
    """
    gruppen: dict[str, list[dict]] = {t: [] for t in
                                      ("betriebshof", "liegeplatz", "werft",
                                       "unbekannt", "anleger", "sonstige",
                                       "ohne_meldung")}
    letzte = letzte_positionen(conn, flotte, jetzt)
    for name in sorted(set(flotte.values())):
        p = letzte.get(name)
        if p is None:
            gruppen["ohne_meldung"].append({"schiff": name, "seit": None})
            continue
        alter_min = (jetzt - p.zeit).total_seconds() / 60
        frisch = alter_min < EINSATZ_MIN
        lo = liegeort(p.lat, p.lon)
        if lo and p.sog < fi.STOPP_KN:
            name_ort, ort = lo
            gruppen[ort["typ"]].append({"schiff": name, "ort": name_ort,
                                        "seit": p.zeit.isoformat(timespec="seconds")})
            continue
        if frisch:
            continue                       # im Einsatz, steht in der Live-Auskunft
        anleger, ist_depot = fi.locate(p.lat, p.lon)
        eintrag = {"schiff": name, "ort": anleger,
                   "seit": p.zeit.isoformat(timespec="seconds")}
        if anleger and not ist_depot:
            gruppen["anleger"].append(eintrag)
        else:
            eintrag["ort"] = None
            gruppen["sonstige"].append(eintrag)
    return gruppen
