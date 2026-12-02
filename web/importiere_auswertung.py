#!/usr/bin/env python3
"""
importiere_auswertung — Ergebnisse von ausfaelle_leerfahrten.py in die Website
==============================================================================
Überträgt je Tag die vollständige Abgleichsliste (abgleich_<datum>.csv) und
die Leerfahrten (leerfahrten_<datum>.csv) in faehrinfo.sqlite. Die Website
(app.py) liest daraus die Tabellen `abgleich`, `leerfahrten` und `meta`;
die Quoten berechnet anschließend quoten_berechnen.py.

Damit zeigt die Website dieselben Zahlen wie die Auswertung für den
Vorstand: alle Linien aus nacht_auswertung.sh, vollständige Fahrten statt nur
Abfahrten/Ankünfte in Finkenwerder, Zeitbilanz für nicht empfangene Halte,
letzte Fahrt zum Liegeplatz als erbracht.

Je importiertem Tag werden die alten Einträge dieses Tages vorher gelöscht —
ein erneuter Lauf ersetzt, er addiert nicht.

Bewertung (Spalte bewertung, seit 20.10.2026): Die vollständige Bewertung
aus abgleich_<datum>.csv wird mitgespeichert. Die Quoten brauchen sie, weil
„Fahrt liegt in der Zukunft“ aus dem Nenner fällt, die übrigen unklaren
Fälle aber nicht. Ältere Einträge ohne Bewertung: einmal den ganzen
Zeitraum neu importieren.

Fahrzeit (Spalte soll_min): Für jede Fahrt wird die Fahrzeit laut Fahrplan
vom ersten bis zum letzten Anleger übernommen, genau so abgegrenzt wie in
ausfaelle_leerfahrten.py (erster und letzter Halt, der im AIS-Geofence
abgebildet ist). Das Netzdiagramm gewichtet damit die gefahrenen Fahrten:
Eine lange 62-Fahrt zählt mehr als eine kurze 64-Querung. Die Soll-Zeit
statt der AIS-Zeit, weil bei lückenhaftem Empfang Anfang oder Ende einer
Fahrt oft fehlen und die gemessene Dauer dann zu kurz wäre.

Leerfahrten: übernommen wird nur, was ausfaelle_leerfahrten.py als
"Leerfahrt" einordnet, also Fahrten ohne Fahrgäste mit Finkenwerder-Bezug.
Umsetzfahrten im Hafen (z.B. 72/73) und unklare Fälle bleiben draußen.

Aufruf:
    ./venv/bin/python web/importiere_auswertung.py --dir auswertung \\
        --von 2026-09-03 --bis 2026-10-04 \\
        --fahrplan gtfs/faehre_fahrplan.csv fahrplan_68.csv
"""

from __future__ import annotations

import argparse
import csv
import os
import sqlite3
import sys
from datetime import date, datetime, timedelta

SCHEMA = """
CREATE TABLE IF NOT EXISTS abgleich (
    datum     TEXT NOT NULL,
    linie     TEXT NOT NULL,
    soll_zeit TEXT NOT NULL,
    trip_id   TEXT NOT NULL,
    richtung  TEXT,
    ist_zeit  TEXT,
    schiff    TEXT,
    art       TEXT NOT NULL DEFAULT 'abfahrt',
    status    TEXT NOT NULL,
    soll_min  REAL,
    bewertung TEXT,
    PRIMARY KEY (datum, linie, soll_zeit, trip_id)
);
CREATE INDEX IF NOT EXISTS idx_abgleich_datum ON abgleich (datum);
CREATE TABLE IF NOT EXISTS leerfahrten (
    datum     TEXT NOT NULL,
    zeit      TEXT NOT NULL,
    schiff    TEXT NOT NULL,
    ziel      TEXT NOT NULL,
    kategorie TEXT NOT NULL,
    grund     TEXT,
    art       TEXT NOT NULL DEFAULT 'abfahrt',
    PRIMARY KEY (datum, zeit, schiff, art)
);
CREATE INDEX IF NOT EXISTS idx_leer_datum ON leerfahrten (datum);
CREATE TABLE IF NOT EXISTS meta (
    schluessel TEXT PRIMARY KEY,
    wert       TEXT
);
"""

FINKENWERDER_SEITE = {
    "Finkenwerder", "Rüschpark", "Airbus (Schiffsanleger)",
    "Liegeplatz Finkenwerder Süd", "Liegeplatz Finkenwerder West",
}


def kategorie(grund: str) -> str:
    g = grund.lower()
    if "betriebshof" in g or "liegeplatz" in g:
        return "depot"
    if "ausgelassen" in g:
        return "ausgelassen"
    if "keine fahrgastverbindung" in g:
        return "ohne_verbindung"
    return "sonstige"


def lies(pfad: str) -> list[dict]:
    with open(pfad, encoding="utf-8") as f:
        return list(csv.DictReader(f, delimiter=";"))


def setze_meta(conn, k, v):
    conn.execute("INSERT INTO meta (schluessel, wert) VALUES (?,?) "
                 "ON CONFLICT(schluessel) DO UPDATE SET wert=excluded.wert", (k, v))


def migriere(conn: sqlite3.Connection) -> None:
    """Ältere Datenbanken bekommen soll_min und bewertung nachgerüstet."""
    spalten = {r[1] for r in conn.execute("PRAGMA table_info(abgleich)")}
    if "soll_min" not in spalten:
        conn.execute("ALTER TABLE abgleich ADD COLUMN soll_min REAL")
    if "bewertung" not in spalten:
        conn.execute("ALTER TABLE abgleich ADD COLUMN bewertung TEXT")


def _sekunden(hhmmss: str) -> int | None:
    """GTFS-Zeit (auch über 24 Uhr) in Sekunden seit Betriebstagbeginn."""
    try:
        h, m, s = (int(x) for x in hhmmss.strip().split(":"))
    except (ValueError, AttributeError):
        return None
    return h * 3600 + m * 60 + s


def soll_fahrzeiten(pfade: list[str]) -> dict[str, float]:
    """trip_id -> Fahrzeit in Minuten vom ersten bis zum letzten Anleger.

    Nutzt das Fahrplan-Einlesen aus ausfaelle_leerfahrten.py, damit Anfang
    und Ende der Fahrt genau so bestimmt werden wie dort (erster und letzter
    Halt mit bekanntem Anleger und gültiger Zeit).
    """
    vorhanden = [p for p in pfade if os.path.exists(p)]
    for p in pfade:
        if p not in vorhanden:
            print(f"Hinweis: Fahrplandatei fehlt, ohne Fahrzeiten: {p}")
    if not vorhanden:
        return {}
    sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    import ausfaelle_leerfahrten as alf

    trips, _ = alf.lies_fahrplan(vorhanden)
    dauer: dict[str, float] = {}
    for tid, t in trips.items():
        punkte = [(s, _sekunden(z)) for s, z in t["halte"]]
        punkte = [(s, z) for s, z in punkte if s and z is not None]
        if len(punkte) >= 2 and punkte[-1][1] > punkte[0][1]:
            dauer[tid] = round((punkte[-1][1] - punkte[0][1]) / 60, 1)
    return dauer


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="/opt/hadag/auswertung",
                    help="Ordner mit abgleich_/leerfahrten_<datum>.csv")
    ap.add_argument("--app-db", default=os.environ.get(
        "HADAG_APP_DB", "/opt/hadag/web/faehrinfo.sqlite"))
    ap.add_argument("--von", required=True)
    ap.add_argument("--bis", required=True)
    ap.add_argument("--fahrplan", nargs="+",
                    default=["/opt/hadag/gtfs/faehre_fahrplan.csv",
                             "/opt/hadag/fahrplan_68.csv"],
                    help="Fahrplandateien wie bei ausfaelle_leerfahrten.py; "
                         "Quelle der Soll-Fahrzeit je Fahrt")
    args = ap.parse_args()

    fahrzeit = soll_fahrzeiten(args.fahrplan)

    conn = sqlite3.connect(args.app_db)
    conn.executescript(SCHEMA)
    migriere(conn)

    tag = date.fromisoformat(args.von)
    ende = date.fromisoformat(args.bis)
    n_tage = n_fahrten = n_leer = n_ohne_zeit = 0
    fehlend = []
    while tag <= ende:
        d = tag.isoformat()
        p_abgl = os.path.join(args.dir, f"abgleich_{d}.csv")
        p_leer = os.path.join(args.dir, f"leerfahrten_{d}.csv")
        if not os.path.exists(p_abgl):
            fehlend.append(d)
            tag += timedelta(days=1)
            continue

        conn.execute("DELETE FROM abgleich WHERE datum = ?", (d,))
        conn.execute("DELETE FROM leerfahrten WHERE datum = ?", (d,))
        # Tabellen der alten Methode für diesen Tag leeren, damit nichts
        # Veraltetes daneben stehen bleibt (falls vorhanden)
        for alt in ("soll_abfahrten", "ist_abfahrten"):
            try:
                conn.execute(f"DELETE FROM {alt} WHERE datum = ?", (d,))
            except sqlite3.OperationalError:
                pass

        zeilen = []
        for r in lies(p_abgl):
            minuten = fahrzeit.get(r["trip_id"])
            if minuten is None:
                n_ohne_zeit += 1
            zeilen.append((d, r["linie"], r["soll_ab"], r["trip_id"],
                           f"{r['von']} → {r['nach']}", r["ist_ab"] or None,
                           r["schiff"] or None, "fahrt", r["status"], minuten,
                           r.get("bewertung") or None))
        conn.executemany(
            "INSERT OR REPLACE INTO abgleich (datum, linie, soll_zeit, trip_id, "
            "richtung, ist_zeit, schiff, art, status, soll_min, bewertung) "
            "VALUES (?,?,?,?,?,?,?,?,?,?,?)", zeilen)
        n_fahrten += len(zeilen)

        if os.path.exists(p_leer):
            leer = []
            for r in lies(p_leer):
                if r.get("einordnung") != "Leerfahrt" or not r.get("ab_iso"):
                    continue
                von_fi = r["ableger"] in FINKENWERDER_SEITE
                leer.append((d, r["ab_iso"], r["schiff"],
                             r["anleger"] if von_fi else r["ableger"],
                             kategorie(r["grund"]), r["grund"],
                             "abfahrt" if von_fi else "ankunft"))
            conn.executemany(
                "INSERT OR REPLACE INTO leerfahrten (datum, zeit, schiff, ziel, "
                "kategorie, grund, art) VALUES (?,?,?,?,?,?,?)", leer)
            n_leer += len(leer)
        n_tage += 1
        tag += timedelta(days=1)

    setze_meta(conn, "letzter_lauf", datetime.now().astimezone().isoformat(timespec="seconds"))
    setze_meta(conn, "methode", "ausfaelle_leerfahrten")
    conn.commit()
    conn.close()

    print(f"{n_tage} Tage importiert: {n_fahrten} Soll-Fahrten, {n_leer} Leerfahrten.")
    if n_ohne_zeit:
        print(f"Ohne Fahrzeit (trip_id nicht im Fahrplan gefunden): {n_ohne_zeit} Fahrten.")
    if fehlend:
        print(f"Ohne Auswertung übersprungen: {', '.join(fehlend)}")


if __name__ == "__main__":
    main()
