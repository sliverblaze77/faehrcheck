#!/usr/bin/env python3
"""
app — Website und API für die Fährinfo Finkenwerder
===================================================
Vier Endpunkte plus eine statische Seite:

  GET /api/live           welches Schiff fährt als nächstes ab Finkenwerder
  GET /api/statistik      ausgefallene Fahrten für Tag, Woche und Monat
  GET /api/heatmap        Ausfälle und Leerfahrten je Wochentag und Stunde
                          für einen frei wählbaren Zeitraum (?von=…&bis=…)
  GET /api/linieneinsatz  Fahrzeit der gefahrenen Fahrplanfahrten je Schiff und Linie
                          für einen frei wählbaren Zeitraum (?von=…&bis=…)
  GET /                   die Seite selbst

Die Live-Auskunft liest direkt die letzten Minuten aus der
Tracker-Datenbank. Statistik, Heatmap und Linieneinsatz lesen den
vorberechneten Soll-Ist-Abgleich (importiere_auswertung.py) — die Website
rechnet nichts über Wochen hinweg.

Start:
    ./venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import ast
import os
import sqlite3
from datetime import date, datetime, timedelta

from fastapi import FastAPI
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import faehrinfo as fi

TRACKER_DB = os.environ.get("HADAG_TRACKER_DB", "/opt/hadag/hadag_ais.sqlite")
APP_DB = os.environ.get("HADAG_APP_DB", "/opt/hadag/web/faehrinfo.sqlite")
HIER = os.path.dirname(os.path.abspath(__file__))

# Ab dieser Stille gilt die Live-Auskunft als veraltet.
VERALTET_MIN = 15

# Linien, für die die Seite Ausfälle und Quoten zeigt. Die Abgleichstabelle
# enthält alle HADAG-Linien (Grundlage des Netzdiagramms); die
# Ausfallstatistik bleibt auf diese vier beschränkt.
LINIEN_AUSFALL = ("62", "64", "68", "73")
_IN_AUSFALL = "linie IN (" + ",".join("?" * len(LINIEN_AUSFALL)) + ")"

# Linien, deren Ausfallzahlen noch gegengeprüft werden. Sie werden auf der
# Seite angezeigt, aber gekennzeichnet und nicht in die Summen gerechnet.
IN_PRUEFUNG = {"68"}

app = FastAPI(title="Fährinfo Finkenwerder", docs_url=None, redoc_url=None)


# ---------------------------------------------------------------------------
# Flottenliste
# ---------------------------------------------------------------------------

# Die Flottenliste wird nicht doppelt gepflegt: Maßgeblich ist HADAG_FLEET im
# Tracker-Skript. Sie wird als Text gelesen (ast), nicht importiert — das
# Skript würde sonst websockets laden und eine Verbindung vorbereiten.
TRACKER_SKRIPT = os.environ.get("HADAG_TRACKER_SKRIPT",
                                "/opt/hadag/hadag_ais_tracker.py")

# Schiffe der Flottenliste, die nicht im Hafengebiet fahren und deshalb im
# Netzdiagramm nicht zur Auswahl stehen. Der Tracker zeichnet sie weiter auf.
NICHT_IM_NETZ = {"Rafiki"}

# MarineTraffic-Kartenansicht je Schiff, auf das Schiff gezoomt. Die Adresse
# braucht die interne shipid von MarineTraffic; sie steht in der
# Adresszeile, wenn man das Schiff dort aufruft. Für Schiffe ohne Eintrag
# wird die Detailseite über die MMSI verlinkt.
MARINETRAFFIC_SHIPID = {
    "Falkenstein": "134739",
    "Wilhelmsburg": "134781",
    "Grasbrook": "9285057",
    "Oortkaten": "135500",
    "Blankenese": "134724",
    "Waltershof": "3351355",
    "Harmonie": "134765",
    "Altona": "134716",
    "Reiherstieg": "143105",
    "Kirchdorf": "134726",
    "Neuenfelde": "134721",
    "Wolfgang Borchert": "134752",
    "St. Nikolaus": "4892816",
    "Nala": "134719",
    "Altenwerder": "131999",
    "St. Pauli": "131913",
    "Hafencity": "134734",
    "Reeperbahn": "132966",
    "Elbmeile": "134742",
    "Oevelgoenne": "128273",
    "Tollerort": "134756",
    "Harburg": "135870",
    "Hamburgensie": "8974620",
    "Kehrwieder": "5754552",
    "Elbphilharmonie": "4901082",
    "Neuland": "8847432",
    "Finkenwerder": "9125562",
}
_MT_KARTE = "https://www.marinetraffic.com/en/ais/home/shipid:{}/zoom:15"
_MT_DETAILS = "https://www.marinetraffic.com/en/ais/details/ships/mmsi:{}"


def _flotte_roh() -> dict[str, str]:
    """HADAG_FLEET als {MMSI: Name}; leer, wenn nicht lesbar."""
    try:
        with open(TRACKER_SKRIPT, encoding="utf-8") as f:
            baum = ast.parse(f.read())
    except (OSError, SyntaxError):
        return {}
    for knoten in ast.walk(baum):
        if isinstance(knoten, ast.Assign) and any(
                isinstance(z, ast.Name) and z.id == "HADAG_FLEET"
                for z in knoten.targets):
            try:
                return dict(ast.literal_eval(knoten.value))
            except ValueError:
                return {}
    return {}


def flotte() -> list[str]:
    """Schiffsnamen für das Netzdiagramm (ohne NICHT_IM_NETZ)."""
    return sorted(set(_flotte_roh().values()) - NICHT_IM_NETZ)


def marinetraffic_link(schiff: str) -> str | None:
    """Link auf das Schiff bei MarineTraffic; None, wenn nichts bekannt."""
    shipid = MARINETRAFFIC_SHIPID.get(schiff)
    if shipid:
        return _MT_KARTE.format(shipid)
    mmsi = next((m for m, n in _flotte_roh().items() if n == schiff), None)
    return _MT_DETAILS.format(mmsi) if mmsi else None


# ---------------------------------------------------------------------------
# Ersatz, wenn sich kein Schiff nähert
# ---------------------------------------------------------------------------

# Für die grobe Rückkehrschätzung eines Schiffs im Umlauf. Bewusst hier
# und nicht aus faehrinfo.py gelesen: ältere Fassungen dort kennen diese
# Werte nicht, und die Live-Auskunft soll mit jeder Fassung laufen.
UMLAUF_REISE_KN = 9.0     # übliche Reisegeschwindigkeit
UMLAUF_HALT_MIN = 1.0     # Aufenthalt je Zwischenhalt
UMLAUF_WENDE_MIN = 3.0    # Wendezeit am Endanleger


def _route_ab_heimat(linie: str) -> list[str]:
    """Halte der Linie in Fahrtrichtung weg von Finkenwerder."""
    if hasattr(fi, "route_ab"):
        return fi.route_ab(linie, fi.HEIMAT)
    halte = fi.LINES.get(linie, [])
    if fi.HEIMAT not in halte:
        return []
    k = halte.index(fi.HEIMAT)
    return list(reversed(halte[:k])) if k == len(halte) - 1 else halte[k + 1:]


def _koord(ort: str) -> tuple[float, float] | None:
    """Koordinate eines Anlegers; Landungsbrücken = Brücke 2."""
    if ort == "Landungsbrücken":
        return fi.STOPS["Landungsbrücken Brücke 2"]
    return fi.STOPS.get(ort)


def im_umlauf(pings: dict[str, list[fi.Ping]],
              linien: tuple[str, ...]) -> dict[str, dict]:
    """Je Linie das Schiff, das als nächstes nach Finkenwerder zurückkehrt.

    Gilt nur für Linien, auf denen gerade kein Schiff am Anleger liegt oder
    sich nähert — fi.naechste_schiffe() hat dort niemanden gefunden. Ein
    Schiff im Umlauf fährt dann gerade von Finkenwerder weg (bei der 62
    Richtung Landungsbrücken, bei der 64 Richtung Teufelsbrück). Die
    Linie wird genauso erschlossen wie in der Live-Auskunft; Schiffe, die
    an einem Liegeplatz oder Betriebshof liegen, sind außer Dienst.

    Rückkehr in Minuten: restlicher Weg bis zum Endanleger plus der ganze
    Rückweg, mit üblicher Reisegeschwindigkeit, dazu Aufenthalte an den
    Zwischenhalten und eine Wendezeit. Als Weg zählt die Strecke über die
    Anleger der Linie. Das ist eine grobe Schätzung, kein Fahrplanwert.
    """
    heimat = _koord(fi.HEIMAT)
    tempo = UMLAUF_REISE_KN * 1852 / 60           # Meter je Minute
    ergebnis: dict[str, dict] = {}

    for schiff, spur in pings.items():
        if len(spur) < 2:
            continue
        letzte = spur[-1]
        _ort, ist_depot = fi.locate(letzte.lat, letzte.lon)
        if ist_depot and letzte.sog < fi.STOPP_KN:
            continue
        linie = fi._letzte_linie(fi.halte(spur))
        if linie not in linien:
            continue

        route = [o for o in _route_ab_heimat(linie) if _koord(o)]
        if not route:
            continue
        # Weg über die Anleger: kumulierte Entfernung ab Finkenwerder
        punkte = [heimat] + [_koord(o) for o in route]
        kum = [0.0]
        for a, b in zip(punkte, punkte[1:]):
            kum.append(kum[-1] + fi.hav(*a, *b))
        laenge = kum[-1]

        # Position auf der Linie: Abstand zu Finkenwerder, auf die
        # Linienlänge begrenzt. Die Anleger liegen bei 62 und 64 mit
        # wachsendem Abstand zu Finkenwerder, das reicht für die Schätzung.
        dist = fi.hav(letzte.lat, letzte.lon, *heimat)
        position = min(dist, laenge)
        halte_rest = sum(1 for k in kum[1:-1] if k > position)
        halte_zurueck = len(route) - 1
        minuten = ((laenge - position) + laenge) / tempo \
            + (halte_rest + halte_zurueck) * UMLAUF_HALT_MIN + UMLAUF_WENDE_MIN

        vorhanden = ergebnis.get(linie)
        if vorhanden is None or minuten < vorhanden["minuten"]:
            ergebnis[linie] = {
                "schiff": schiff, "ziel": route[-1], "entfernung_m": dist,
                "minuten": round(minuten, 1), "stand": letzte.zeit,
            }
    return ergebnis


# ---------------------------------------------------------------------------

@app.get("/api/live")
def live() -> JSONResponse:
    """Nächstes Schiff je Linie, aus den Meldungen der letzten 45 Minuten."""
    jetzt = datetime.now(fi.BERLIN)
    try:
        conn = fi.oeffne_tracker(TRACKER_DB)
    except sqlite3.Error as exc:
        return JSONResponse(
            {"stand": jetzt.isoformat(timespec="seconds"),
             "aktuell": False,
             "hinweis": f"Datenbank nicht lesbar: {exc}",
             "linien": {}}, status_code=503)

    pings = fi.lade_pings(conn, jetzt - timedelta(minutes=45), jetzt)
    conn.close()

    letzte_meldung = max(
        (p.zeit for lst in pings.values() for p in lst), default=None)
    aktuell = (letzte_meldung is not None
               and (jetzt - letzte_meldung) < timedelta(minutes=VERALTET_MIN))

    # Zuerst die Schiffe, die am Anleger liegen oder sich nähern. Für jede
    # Linie ohne ein solches Schiff springt das Schiff ein, das als nächstes
    # zurückkommt — es ist gerade auf dem Weg weg von Finkenwerder.
    naechste = fi.naechste_schiffe(pings)
    fehlend = tuple(l for l in fi.LINIEN_WEBSITE if l not in naechste)
    umlauf = im_umlauf(pings, fehlend) if fehlend else {}

    ergebnis: dict[str, dict] = {}
    for linie, s in naechste.items():
        ergebnis[linie] = {
            "schiff": s.schiff,
            "link": marinetraffic_link(s.schiff),
            "zustand": s.zustand,
            "herkunft": s.herkunft,
            "ziel": None,
            "entfernung_m": round(s.entfernung_m),
            "minuten": s.minuten,
            "stand": s.stand.isoformat(timespec="seconds"),
        }
    for linie, u in umlauf.items():
        ergebnis[linie] = {
            "schiff": u["schiff"],
            "link": marinetraffic_link(u["schiff"]),
            "zustand": "im Umlauf",
            "herkunft": None,
            "ziel": u["ziel"],
            "entfernung_m": round(u["entfernung_m"]),
            "minuten": u["minuten"],
            "stand": u["stand"].isoformat(timespec="seconds"),
        }

    hinweis = None
    if not aktuell:
        hinweis = ("Keine aktuellen AIS-Meldungen — der Tracker steht "
                   "möglicherweise still.")

    return JSONResponse({
        "stand": jetzt.isoformat(timespec="seconds"),
        "letzte_meldung": letzte_meldung.isoformat(timespec="seconds")
        if letzte_meldung else None,
        "aktuell": aktuell,
        "hinweis": hinweis,
        "anleger": fi.HEIMAT,
        "linien": ergebnis,
    })


# ---------------------------------------------------------------------------

def _zeitraum(conn: sqlite3.Connection, von: date, bis: date) -> dict:
    """Ausfallzahlen je Linie für einen Kalenderzeitraum.

    Gezählt werden Abfahrten ab und Ankünfte in Finkenwerder gemeinsam:
    eine Fähre, die nicht ankommt, fehlt den Wartenden genauso wie eine,
    die nicht abfährt. Keine Fahrt der 62 oder 64 tut beides, also zählt
    keine doppelt. Die Aufschlüsselung steht zusätzlich unter "je_art".
    """
    rows = conn.execute(
        "SELECT linie, status, COUNT(*) FROM abgleich "
        f"WHERE datum >= ? AND datum <= ? AND {_IN_AUSFALL} "
        "GROUP BY linie, status",
        (von.isoformat(), bis.isoformat(), *LINIEN_AUSFALL)).fetchall()

    je_linie: dict[str, dict] = {}
    for linie, status, anzahl in rows:
        eintrag = je_linie.setdefault(
            linie, {"gefahren": 0, "ausgefallen": 0, "unbekannt": 0})
        eintrag[status] = anzahl

    for linie, e in je_linie.items():
        bewertbar = e["gefahren"] + e["ausgefallen"]
        e["bewertbar"] = bewertbar
        e["ausfallquote"] = round(e["ausgefallen"] / bewertbar * 100, 1) \
            if bewertbar else None

    leer = conn.execute(
        "SELECT kategorie, COUNT(*) FROM leerfahrten "
        "WHERE datum >= ? AND datum <= ? GROUP BY kategorie",
        (von.isoformat(), bis.isoformat())).fetchall()

    je_art: dict[str, dict[str, int]] = {}
    for art, status, anzahl in conn.execute(
            "SELECT art, status, COUNT(*) FROM abgleich "
            f"WHERE datum >= ? AND datum <= ? AND {_IN_AUSFALL} "
            "GROUP BY art, status",
            (von.isoformat(), bis.isoformat(), *LINIEN_AUSFALL)).fetchall():
        je_art.setdefault(art, {"gefahren": 0, "ausgefallen": 0,
                                "unbekannt": 0})[status] = anzahl

    return {
        "von": von.isoformat(),
        "bis": bis.isoformat(),
        "linien": je_linie,
        "je_art": je_art,
        "ausgefallen_gesamt": sum(e["ausgefallen"] for e in je_linie.values()),
        "leerfahrten_gesamt": sum(n for _, n in leer),
        "leerfahrten": {k: n for k, n in leer},
    }


@app.get("/api/statistik")
def statistik() -> JSONResponse:
    if not os.path.exists(APP_DB):
        return JSONResponse(
            {"hinweis": "Noch keine Auswertung vorhanden — "
                        "auswertung.py einmal laufen lassen."},
            status_code=503)

    conn = sqlite3.connect(f"file:{APP_DB}?mode=ro", uri=True)
    heute = date.today()
    gestern = heute - timedelta(days=1)

    daten = {
        "tag": _zeitraum(conn, gestern, gestern),
        "woche": _zeitraum(conn, heute - timedelta(days=7), gestern),
        "monat": _zeitraum(conn, heute - timedelta(days=30), gestern),
    }

    meta = dict(conn.execute("SELECT schluessel, wert FROM meta").fetchall())

    # Tagesverlauf des letzten Monats, für den Verlauf auf der Seite
    verlauf = conn.execute(
        "SELECT datum, linie, SUM(status = 'ausgefallen') "
        f"FROM abgleich WHERE datum >= ? AND datum <= ? AND {_IN_AUSFALL} "
        "GROUP BY datum, linie ORDER BY datum",
        ((heute - timedelta(days=30)).isoformat(), gestern.isoformat(),
         *LINIEN_AUSFALL)
    ).fetchall()
    conn.close()

    je_tag: dict[str, dict[str, int]] = {}
    for datum, linie, anzahl in verlauf:
        je_tag.setdefault(datum, {})[linie] = anzahl

    return JSONResponse({
        "zeitraeume": daten,
        "verlauf": je_tag,
        "letzter_lauf": meta.get("letzter_lauf"),
        "in_pruefung": sorted(IN_PRUEFUNG),
        "hinweis": "Gezählt wird jede planmäßige Fahrt der Linien 62, 64, 68 "
                   "und 73 als Ganzes. Als ausgefallen gilt eine Fahrt, wenn "
                   "kein Schiff sie im Zeitfenster gefahren hat, oder wenn "
                   "ein planmäßiger Halt nachweislich ausgelassen wurde — "
                   "nachweislich heißt: die Zeit zwischen zwei "
                   "Positionsmeldungen reicht nicht für den Weg über den "
                   "Anleger plus Halt. Grenzfälle und Stunden mit zu dünnem "
                   "AIS-Empfang zählen nicht als Ausfall.",
        "hinweis_leerfahrten":
            "Als Leerfahrt zählt jede Fahrt ohne Fahrgastbetrieb von oder "
            "nach Finkenwerder (einschließlich Rüschpark und Airbus) über "
            "die Elbe: weil ein planmäßiger Halt ausgelassen wurde, weil sie "
            "zu einem Liegeplatz führte, oder weil zwischen den beiden "
            "Anlegern keine Fahrgastverbindung im Fahrplan besteht. "
            "Umsetzfahrten im Hafen ohne Finkenwerder-Bezug zählen nicht.",
    })


# ---------------------------------------------------------------------------

def _datum(wert: str | None, ersatz: date) -> date:
    try:
        return date.fromisoformat(wert) if wert else ersatz
    except ValueError:
        return ersatz


def _grenzen(conn: sqlite3.Connection, von: str | None,
             bis: str | None) -> tuple[date, date, str, str] | None:
    """Gewählter Zeitraum, auf die vorhandenen Daten begrenzt.

    Ohne Angabe: die letzten 30 ausgewerteten Tage. Rückgabe (von, bis,
    erster Tag, letzter Tag mit Daten); None, wenn die Tabelle leer ist.
    """
    erster, letzter = conn.execute(
        "SELECT MIN(datum), MAX(datum) FROM abgleich").fetchone()
    if erster is None:
        return None
    erster_d, letzter_d = date.fromisoformat(erster), date.fromisoformat(letzter)
    bis_d = min(_datum(bis, letzter_d), letzter_d)
    von_d = max(_datum(von, bis_d - timedelta(days=29)), erster_d)
    if von_d > bis_d:
        von_d = bis_d
    return von_d, bis_d, erster, letzter


# ---------------------------------------------------------------------------
# Heatmap: Ausfälle und Leerfahrten je Wochentag und Stunde
# ---------------------------------------------------------------------------

# Leerfahrten haben immer Finkenwerder-Bezug. Als Fahrplanzeit für ihre
# Heatmap gilt deshalb die Betriebszeit der Linien, die Finkenwerder,
# Rüschpark oder Airbus bedienen.
LINIEN_FINKENWERDER = ("62", "64", "68")

# Wochentag des Verkehrstags, Montag = 0 (SQLite: %w zählt ab Sonntag = 0)
_WOCHENTAG = "(CAST(strftime('%w', datum) AS INTEGER) + 6) % 7"


def _stunde(spalte: str) -> str:
    """SQL-Ausdruck: Stunde (Ortszeit) aus ISO-Zeit oder HH:MM."""
    return (f"CAST(CASE WHEN length({spalte}) >= 13 "
            f"THEN substr({spalte}, 12, 2) ELSE substr({spalte}, 1, 2) END "
            "AS INTEGER)")


@app.get("/api/heatmap")
def heatmap(von: str | None = None, bis: str | None = None) -> JSONResponse:
    """Ausfälle und Leerfahrten je Wochentag und Stunde im Zeitraum [von, bis].

    Wochentag ist der des Verkehrstags: Eine Fahrt um 00:15 gehört zum
    Vortag und steht in der Heatmap hinter der Stunde 23. Stunde ist die
    der Soll-Abfahrt am ersten Anleger, bei Leerfahrten die der
    beobachteten Abfahrt. Alle Zeiten Ortszeit.

    Je Linie und Zelle: geplante Fahrten (soll), ausgefallene und unklare
    (wegen dünnen AIS-Empfangs nicht bewertbar). Eine Zelle ohne geplante
    Fahrt liegt außerhalb des Fahrplans. Die Seite summiert absolut über
    den Zeitraum; tage_je_wochentag sagt, wie oft jeder Wochentag darin
    mit Daten vorkommt.
    """
    if not os.path.exists(APP_DB):
        return JSONResponse({"hinweis": "Noch keine Auswertung vorhanden."},
                            status_code=503)
    conn = sqlite3.connect(f"file:{APP_DB}?mode=ro", uri=True)
    g = _grenzen(conn, von, bis)
    if g is None:
        conn.close()
        return JSONResponse({"hinweis": "Noch keine Daten für die Heatmap."},
                            status_code=503)
    von_d, bis_d, erster, letzter = g
    zeitraum = (von_d.isoformat(), bis_d.isoformat())

    linien: dict[str, list[dict]] = {l: [] for l in LINIEN_AUSFALL}
    for linie, wt, h, soll, aus, unklar in conn.execute(
            f"SELECT linie, {_WOCHENTAG}, {_stunde('soll_zeit')}, COUNT(*), "
            "SUM(status = 'ausgefallen'), SUM(status = 'unbekannt') "
            f"FROM abgleich WHERE datum >= ? AND datum <= ? AND {_IN_AUSFALL} "
            "GROUP BY 1, 2, 3",
            (*zeitraum, *LINIEN_AUSFALL)).fetchall():
        linien[linie].append({"wt": wt, "h": h, "soll": soll,
                              "ausgefallen": aus or 0, "unklar": unklar or 0})

    leerfahrten = [
        {"wt": wt, "h": h, "kategorie": kat, "n": n}
        for wt, h, kat, n in conn.execute(
            f"SELECT {_WOCHENTAG}, {_stunde('zeit')}, kategorie, COUNT(*) "
            "FROM leerfahrten WHERE datum >= ? AND datum <= ? "
            "GROUP BY 1, 2, 3", zeitraum).fetchall()]

    tage = [0] * 7
    for wt, n in conn.execute(
            f"SELECT wt, COUNT(*) FROM (SELECT DISTINCT datum, {_WOCHENTAG} AS wt "
            "FROM abgleich WHERE datum >= ? AND datum <= ?) GROUP BY wt",
            zeitraum).fetchall():
        tage[wt] = n
    conn.close()

    return JSONResponse({
        "von": von_d.isoformat(),
        "bis": bis_d.isoformat(),
        "erster_tag": erster,
        "letzter_tag": letzter,
        "tage_je_wochentag": tage,
        "linien": linien,
        "linien_finkenwerder": list(LINIEN_FINKENWERDER),
        "leerfahrten": leerfahrten,
        "in_pruefung": sorted(IN_PRUEFUNG),
    })


# ---------------------------------------------------------------------------

# Achsen des Netzdiagramms, in fester Reihenfolge. 66 fährt nicht mehr.
LINIEN_EINSATZ = ["61", "62", "64", "65", "68", "72", "73", "75"]


@app.get("/api/linieneinsatz")
def linieneinsatz(von: str | None = None, bis: str | None = None) -> JSONResponse:
    """Gefahrene Fahrplanfahrten je Schiff und Linie im Zeitraum [von, bis].

    Grundlage ist der Soll-Ist-Abgleich (Tabelle abgleich): jede Fahrt des
    Fahrplans, die ein Schiff nachweislich gefahren hat, mit diesem Schiff.
    Ausgefallene und unklare Fahrten zählen nicht. Ohne Angabe: die letzten
    30 ausgewerteten Tage. Die Prozentanteile rechnet die Seite selbst.
    """
    if not os.path.exists(APP_DB):
        return JSONResponse({"hinweis": "Noch keine Auswertung vorhanden."},
                            status_code=503)
    conn = sqlite3.connect(f"file:{APP_DB}?mode=ro", uri=True)
    platzhalter = ",".join("?" * len(LINIEN_EINSATZ))
    g = _grenzen(conn, von, bis)
    if g is None:
        conn.close()
        return JSONResponse({"hinweis": "Noch keine Daten zum Linieneinsatz."},
                            status_code=503)
    von_d, bis_d, erster, letzter = g
    zeitraum = (von_d.isoformat(), bis_d.isoformat())

    # Gewicht jeder gefahrenen Fahrt ist ihre Soll-Fahrzeit (soll_min, vom
    # ersten bis zum letzten Anleger laut Fahrplan). So zählt eine lange
    # 62-Fahrt mehr als eine kurze 64-Querung — entscheidend ist, wie lange
    # ein Schiff auf einer Linie gebunden ist, nicht wie oft es ablegt.
    try:
        rows = conn.execute(
            "SELECT schiff, linie, COUNT(*), COALESCE(SUM(soll_min), 0), "
            "COUNT(DISTINCT datum) FROM abgleich "
            "WHERE datum >= ? AND datum <= ? AND status = 'gefahren' "
            f"AND schiff IS NOT NULL AND schiff != '' AND linie IN ({platzhalter}) "
            "GROUP BY schiff, linie",
            (*zeitraum, *LINIEN_EINSATZ)).fetchall()
    except sqlite3.OperationalError:
        conn.close()
        return JSONResponse({"hinweis": "Fahrzeiten fehlen noch — "
                                        "importiere_auswertung.py einmal laufen lassen."},
                            status_code=503)

    # Je Linie: wie viele Fahrten der Fahrplan vorsah, wie viele gefahren
    # wurden (Anzahl und Soll-Minuten) und bei wie vielen das Schiff offen
    # bleibt (Fahrt am Liegeplatz erbracht). Ausgefallene Fahrten fehlen in
    # den Anteilen bewusst. ohne_fahrzeit > 0 heißt: Tage vor der Umstellung,
    # importiere_auswertung.py für den Zeitraum erneut laufen lassen.
    je_linie = {l: {"soll": 0, "gefahren": 0, "gefahren_min": 0.0,
                    "ohne_schiff": 0, "ohne_fahrzeit": 0}
                for l in LINIEN_EINSATZ}
    for linie, status, ohne, anzahl, minuten, ohne_zeit in conn.execute(
            "SELECT linie, status, (schiff IS NULL OR schiff = ''), COUNT(*), "
            "COALESCE(SUM(soll_min), 0), SUM(soll_min IS NULL) "
            "FROM abgleich WHERE datum >= ? AND datum <= ? "
            f"AND linie IN ({platzhalter}) GROUP BY 1, 2, 3",
            (*zeitraum, *LINIEN_EINSATZ)).fetchall():
        e = je_linie[linie]
        e["soll"] += anzahl
        if status == "gefahren":
            e["gefahren"] += anzahl
            e["gefahren_min"] = round(e["gefahren_min"] + minuten, 1)
            e["ohne_fahrzeit"] += ohne_zeit or 0
            if ohne:
                e["ohne_schiff"] += anzahl

    tage_mit_daten = conn.execute(
        "SELECT COUNT(DISTINCT datum) FROM abgleich WHERE datum >= ? AND datum <= ?",
        zeitraum).fetchone()[0]
    conn.close()

    schiffe: dict[str, dict] = {}
    for schiff, linie, fahrten, minuten, tage in rows:
        if schiff in NICHT_IM_NETZ:
            continue
        schiffe.setdefault(schiff, {"linien": {}})["linien"][linie] = {
            "fahrten": fahrten, "minuten": round(minuten, 1), "tage": tage}

    return JSONResponse({
        "von": von_d.isoformat(),
        "bis": bis_d.isoformat(),
        "erster_tag": erster,
        "letzter_tag": letzter,
        "tage_mit_daten": tage_mit_daten,
        "linien": LINIEN_EINSATZ,
        "flotte": flotte(),
        "je_linie": je_linie,
        "schiffe": schiffe,
        "hinweis": "Grundlage sind die Fahrten des HVV-Fahrplans (Linie 68: "
                   "Aushangfahrplan), die ein Schiff nachweislich gefahren hat, "
                   "jeweils gewichtet mit ihrer Fahrzeit laut Fahrplan vom "
                   "ersten bis zum letzten Anleger. Liegezeiten an den "
                   "Endanlegern zählen nicht mit. Als gefahren gilt eine Fahrt, "
                   "wenn "
                   "die beobachteten Anleger zur Haltefolge der Fahrt passen und "
                   "die Zeiten zum Fahrplan. Eine Fahrt über Neumühlen kann "
                   "deshalb nie als 61 zählen, eine über Köhlbrandhöft nie als "
                   "62. Ausgefallene Fahrten und solche, die wegen dünnen "
                   "AIS-Empfangs nicht bewertbar sind, fehlen in den Anteilen.",
    })


# ---------------------------------------------------------------------------

@app.get("/")
def startseite() -> FileResponse:
    return FileResponse(os.path.join(HIER, "static", "index.html"))


app.mount("/static", StaticFiles(directory=os.path.join(HIER, "static")),
          name="static")
