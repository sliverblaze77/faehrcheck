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
# "unbekannt" ist für neu entdeckte Orte gedacht, die noch keinem Zweck
# zugeordnet sind; die Seite zeigt sie als „abgestellt“ ohne Typ.
#
# Zuordnung von GQ, 02.12.2026. Werft Finkenwerder und Werft Oortkaten
# liegen dort, wo faehrinfo.DEPOTS „Liegeplatz Finkenwerder Süd“ und
# „Liegeplatz Südost“ führt (40 bzw. 70 m daneben). DEPOTS bleibt
# unverändert, weil es die Auswertung steuert; hier zählt die Zuordnung.
# Liegeplätze A–F: Orte, an denen die AIS-Daten 29.07.–24.11.2026 Schiffe
# über viele Tage stillliegend zeigen (< 0,3 kn außerhalb aller Anleger).
LIEGEORTE: dict[str, dict] = {
    "Betriebshof":                  {"typ": "betriebshof", "pos": (53.544711, 9.956421), "radius_m": 200},
    "Werft Finkenwerder":           {"typ": "werft",       "pos": (53.532865, 9.883401), "radius_m": 200},
    "Werft Oortkaten":              {"typ": "werft",       "pos": (53.447386, 10.096722), "radius_m": 200},
    "Liegeplatz Finkenwerder West": {"typ": "liegeplatz",
                                     "pos": fi.DEPOTS["Liegeplatz Finkenwerder West"], "radius_m": 200},
    "Theater am Hafen":             {"typ": "liegeplatz", "pos": (53.5410, 9.9748), "radius_m": 250},
    "Sandtorhöft":                  {"typ": "liegeplatz", "pos": (53.5420, 9.9820), "radius_m": 200},
    "Veddel":                       {"typ": "liegeplatz", "pos": (53.5340, 10.0140), "radius_m": 250},
    "Steinwerder":                  {"typ": "liegeplatz", "pos": (53.5285, 9.9645), "radius_m": 250},
    "Kleiner Grasbrook":            {"typ": "liegeplatz", "pos": (53.5250, 10.0090), "radius_m": 250},
    "Steendieckkanal":              {"typ": "liegeplatz", "pos": (53.5395, 9.8675), "radius_m": 200},
}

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
    von = jetzt - timedelta(days=SUCHE_TAGE)
    quellen = fi.live_quellen(conn)
    ergebnis: dict[str, fi.Ping] = {}
    for mmsi, name in flotte.items():
        for tabelle, tr in quellen:
            zeile = conn.execute(
                f"SELECT ts_utc, lat, lon, sog FROM {tabelle} WHERE mmsi = ? "
                "AND ts_utc >= ? AND ts_utc <= ? AND lat IS NOT NULL AND lon IS NOT NULL "
                "ORDER BY ts_utc DESC LIMIT 1",
                (str(mmsi), fi.praefix_fuer(von, tr),
                 fi.praefix_fuer(jetzt, tr))).fetchone()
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
