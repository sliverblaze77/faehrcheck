#!/usr/bin/env python3
"""
app — Website und API für die Fährinfo Finkenwerder
===================================================
Vier Endpunkte plus eine statische Seite:

  GET /api/live           welches Schiff fährt als nächstes ab Finkenwerder
  GET /api/statistik      Ausfallquoten und Leerfahrten-Rate mit 95-%-Intervall
                          für Gesamtzeitraum und letzte 28 Tage
  GET /api/heatmap        Ausfallquote bzw. Leerfahrten je Tag nach Wochentag
                          und Stunde für einen frei wählbaren Zeitraum
                          (?von=…&bis=…), nur auswertbare Tage; bis 14
                          Tage je Kalendertag und Stunde
  GET /api/linieneinsatz  Fahrzeit der gefahrenen Fahrplanfahrten je Schiff und Linie
                          für einen frei wählbaren Zeitraum (?von=…&bis=…)
  GET /                   die Seite selbst

Seit 20.10.2026 zeigt die Seite keine absoluten Zahlen von Ausfällen oder
Leerfahrten mehr, nur Quoten mit Konfidenzintervall aus Tagen mit
vollständiger Datenerfassung. Die Quoten berechnet quoten_berechnen.py
nachts (Tabellen quoten, zeitraeume, tag_laufzeit); die Website liest sie
nur aus.

Die Live-Auskunft liest direkt die letzten Minuten aus der
Tracker-Datenbank. Statistik, Heatmap und Linieneinsatz lesen den
vorberechneten Soll-Ist-Abgleich (importiere_auswertung.py) — die Website
rechnet nichts über Wochen hinweg.

Start:
    ./venv/bin/uvicorn app:app --host 127.0.0.1 --port 8000
"""

from __future__ import annotations

import ast
import html
import json
import os
import sqlite3
from datetime import date, datetime, timedelta

from fastapi import FastAPI
from fastapi.responses import FileResponse, HTMLResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

import faehrinfo as fi
import flotte as fl
import quoten_berechnen as qb   # Festlegungen (Mindesttage, Fenster) an einer Stelle

TRACKER_DB = os.environ.get("HADAG_TRACKER_DB", "/opt/hadag/hadag_ais.sqlite")
APP_DB = os.environ.get("HADAG_APP_DB", "/opt/hadag/web/faehrinfo.sqlite")
HIER = os.path.dirname(os.path.abspath(__file__))

# Ab dieser Stille gilt die Live-Auskunft als veraltet.
VERALTET_MIN = 15

# Linien, für die die Seite Ausfallquoten zeigt. Die Abgleichstabelle
# enthält alle HADAG-Linien (Grundlage des Netzdiagramms). Seit 12/2026 nur
# 62 und 64: Für die übrigen Linien ist die AIS-Abdeckung noch zu lückenhaft,
# solange der lokale Empfänger nicht an den Server liefert. quoten_berechnen.py
# rechnet weiter alle Linien; die Seite zeigt nur diese.
LINIEN_AUSFALL = ("62", "64")
_IN_AUSFALL = "linie IN (" + ",".join("?" * len(LINIEN_AUSFALL)) + ")"

# --- Offene Entscheidungen aus dem Briefing (Vorschlagswerte) --------------
# Ausfälle in Stunden mit fehlendem Schiff: erst einschalten, wenn die
# Definition in quoten_berechnen.py mit faehrcheck_F2_F4_ausfaelle.R
# abgeglichen ist.
ZEIGE_SCHIFFSFEHLEN = False
# Heatmap: Zellen mit weniger Soll-Fahrten zeigen keine Quote.
MIN_SOLL_ZELLE = 20
# Bis zu so vielen Tagen zeigt die Heatmap jeden Kalendertag einzeln (Tag ×
# Stunde) statt Wochentage zu mitteln. In so kurzen Zeiträumen hätte ein
# Wochentagsfeld nie MIN_SOLL_ZELLE Fahrten; je Tag und Stunde gibt es keine
# Mindestzahl, die Quote zeigt, was an diesem Tag geschah.
MAX_TAGE_EINZELN = 14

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
# Alle Schiffe im Dienst, je Linie
# ---------------------------------------------------------------------------

# Linien außer 62/64, für die die Seite die Schiffe im Umlauf zeigt.
LINIEN_ANDERE = ("61", "65", "68", "72", "73", "75")


def _minuten_bis_heimat(linie: str, spur: list[fi.Ping]) -> tuple[str, float | None]:
    """(Richtung, Minuten bis Finkenwerder) für ein Schiff der 62/64.

    Richtung "hin" (nähert sich Finkenwerder), "weg" (entfernt sich) oder
    "am Anleger" (liegt in Finkenwerder). Hin: Entfernung durch gemeldete
    Geschwindigkeit wie in fi.naechste_schiffe. Weg: Rückkehrschätzung wie
    in im_umlauf. Grobe Schätzung, kein Fahrplanwert.
    """
    heimat = _koord(fi.HEIMAT)
    letzte = spur[-1]
    dist = fi.hav(letzte.lat, letzte.lon, *heimat)
    if dist <= fi.RADIUS_M and letzte.sog < fi.STOPP_KN:
        return "am Anleger", 0.0
    frueher = spur[max(0, len(spur) - 6)]
    if dist < fi.hav(frueher.lat, frueher.lon, *heimat):
        tempo = max(letzte.sog, 1.0) * 1852 / 60
        return "hin", round(dist / tempo, 1)
    u = im_umlauf({"_": spur}, (linie,)).get(linie)
    return "weg", (u["minuten"] if u else None)


def schiffe_im_dienst(pings: dict[str, list[fi.Ping]]
                      ) -> tuple[dict[str, list[dict]], list[dict]]:
    """Je Linie alle Schiffe, die gerade auf ihr fahren oder am Anleger liegen.

    Linie wie in der Live-Auskunft aus den zuletzt angelaufenen Anlegern
    (fi._letzte_linie). Schiffe, die an einem Liegeplatz oder Betriebshof
    still liegen, sind außer Dienst und fehlen. Schiffe ohne eindeutige
    Linie kommen in die zweite Liste.
    """
    je_linie: dict[str, list[dict]] = {}
    unklar: list[dict] = []
    for schiff, spur in pings.items():
        if len(spur) < 2 or schiff in NICHT_IM_NETZ:
            continue
        letzte = spur[-1]
        ort, ist_depot = fi.locate(letzte.lat, letzte.lon)
        if ist_depot and letzte.sog < fi.STOPP_KN:
            continue
        if fl.liegeort(letzte.lat, letzte.lon) and letzte.sog < fi.STOPP_KN:
            continue
        hs = fi.halte(spur)
        linie = fi._letzte_linie(hs)
        letzter_halt = next((h.ort for h in reversed(hs) if not h.ist_depot), None)
        am_anleger = ort is not None and not ist_depot and letzte.sog < fi.STOPP_KN
        eintrag = {
            "schiff": schiff,
            "link": marinetraffic_link(schiff),
            "zustand": "am Anleger" if am_anleger else "unterwegs",
            "ort": ort if am_anleger else None,
            "letzter_halt": letzter_halt,
            "stand": letzte.zeit.isoformat(timespec="seconds"),
        }
        if linie in fi.LINIEN_WEBSITE:
            richtung, minuten = _minuten_bis_heimat(linie, spur)
            eintrag.update(richtung=richtung, minuten=minuten)
        if linie == "?":
            if not am_anleger and letzte.sog >= fi.STOPP_KN:
                unklar.append(eintrag)
            continue
        je_linie.setdefault(linie, []).append(eintrag)
    for liste in je_linie.values():
        liste.sort(key=lambda e: (e.get("minuten") is None,
                                  e.get("minuten") or 0, e["schiff"]))
    return je_linie, unklar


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

    # Weitere Schiffe im Umlauf derselben Linie (ohne das nächste) und die
    # Schiffe aller anderen Linien.
    im_dienst, linie_unklar = schiffe_im_dienst(pings)
    for linie, e in ergebnis.items():
        e["weitere"] = [s for s in im_dienst.get(linie, [])
                        if s["schiff"] != e["schiff"]]
    andere = {l: im_dienst.get(l, []) for l in LINIEN_ANDERE}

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
        "andere_linien": andere,
        "linie_unklar": linie_unklar,
    })


@app.get("/api/flotte")
def flotte_ausser_dienst() -> JSONResponse:
    """Schiffe außer Dienst: Betriebshof, Liegeplatz, Werft und Übrige.

    Je Schiff die letzte bekannte Position (bis flotte.SUCHE_TAGE zurück).
    Schiffe im Einsatz fehlen hier; sie stehen in /api/live.
    """
    jetzt = datetime.now(fi.BERLIN)
    try:
        conn = fi.oeffne_tracker(TRACKER_DB)
        gruppen = fl.abgestellt(conn, {m: n for m, n in _flotte_roh().items()
                                       if n not in NICHT_IM_NETZ}, jetzt)
        conn.close()
    except sqlite3.Error as exc:
        return JSONResponse({"hinweis": f"Datenbank nicht lesbar: {exc}"},
                            status_code=503)
    for liste in gruppen.values():
        for e in liste:
            e["link"] = marinetraffic_link(e["schiff"])
    return JSONResponse({
        "stand": jetzt.isoformat(timespec="seconds"),
        "gruppen": gruppen,
        "typen": fl.TYP_TEXT,
        "einsatz_min": fl.EINSATZ_MIN,
    })


# ---------------------------------------------------------------------------
# Statistik: Quoten mit Konfidenzintervall
# ---------------------------------------------------------------------------

def _hat_tabelle(conn: sqlite3.Connection, name: str) -> bool:
    return conn.execute("SELECT 1 FROM sqlite_master WHERE type='table' "
                        "AND name=?", (name,)).fetchone() is not None


def _auswertbar(conn: sqlite3.Connection, spalte: str = "datum") -> str:
    """SQL-Bedingung: nur auswertbare Tage (F0); ohne Laufzeittabelle alle."""
    if _hat_tabelle(conn, "tag_laufzeit"):
        return (f"{spalte} IN (SELECT datum FROM tag_laufzeit "
                "WHERE auswertbar = 1)")
    return "1 = 1"


def _wert(x: float | None) -> float | None:
    return None if x is None else round(x, 2)


@app.get("/api/statistik")
def statistik() -> JSONResponse:
    if not os.path.exists(APP_DB):
        return JSONResponse({"hinweis": "Noch keine Auswertung vorhanden."},
                            status_code=503)
    conn = sqlite3.connect(f"file:{APP_DB}?mode=ro", uri=True)
    if not _hat_tabelle(conn, "quoten"):
        conn.close()
        return JSONResponse({"hinweis": "Die Quoten werden gerade neu "
                                        "berechnet — bitte später erneut versuchen."},
                            status_code=503)

    zeitraeume = {
        zr: {"von": von, "bis": bis, "tage": t, "tage_auswertbar": ta}
        for zr, von, bis, t, ta in conn.execute(
            "SELECT zeitraum, von, bis, tage, tage_auswertbar FROM zeitraeume")}

    # Ausfallquoten und der Anteil zu früh abgelegter Fahrten (Stufe 3).
    # Leerfahrten und die Überfahrtszählung der 68 zeigt die Seite seit
    # 12/2026 nicht mehr.
    erlaubt = {"ausfall", "zu_frueh"}
    if ZEIGE_SCHIFFSFEHLEN:
        erlaubt |= {"anteil_fehlt", "ausfall_voll", "ausfall_fehlt"}
    quoten: dict[str, dict] = {}
    for k, linie, zr, tage, genug, wert, ku, ko, unklar in conn.execute(
            "SELECT kennzahl, linie, zeitraum, tage, genug, wert, ki_unten, "
            "ki_oben, spanne_unklar FROM quoten"):
        if k not in erlaubt or linie not in LINIEN_AUSFALL:
            continue
        name = k
        eintrag = {"tage": tage, "genug": bool(genug)}
        if genug:
            eintrag.update(wert=_wert(wert), ki_unten=_wert(ku), ki_oben=_wert(ko))
            if unklar is not None and wert is not None and unklar > wert + 0.05:
                eintrag["bis_unklar"] = _wert(unklar)
        quoten.setdefault(name, {}).setdefault(linie or "alle", {})[zr] = eintrag

    nicht_auswertbar = []
    if _hat_tabelle(conn, "tag_laufzeit") and "gesamt" in zeitraeume:
        g = zeitraeume["gesamt"]
        nicht_auswertbar = [
            {"datum": d, "grund": grund} for d, grund in conn.execute(
                "SELECT datum, grund FROM tag_laufzeit WHERE auswertbar = 0 "
                "AND datum >= ? AND datum <= ? ORDER BY datum",
                (g["von"], g["bis"]))]
    meta = dict(conn.execute("SELECT schluessel, wert FROM meta").fetchall())
    conn.close()

    return JSONResponse({
        "stand": meta.get("quoten_stand") or meta.get("letzter_lauf"),
        "zeitraeume": zeitraeume,
        "fenster_tage": qb.FENSTER_TAGE,
        "min_tage": qb.MIN_TAGE,
        "min_laufzeit": qb.MIN_LAUFZEIT,
        "linien": list(LINIEN_AUSFALL),
        "schiffsfehlen": ZEIGE_SCHIFFSFEHLEN,
        "quoten": quoten,
        "nicht_auswertbar": nicht_auswertbar,
    })


# ---------------------------------------------------------------------------

def _datum(wert: str | None, ersatz: date) -> date:
    try:
        return date.fromisoformat(wert) if wert else ersatz
    except ValueError:
        return ersatz


def _grenzen(conn: sqlite3.Connection, von: str | None,
             bis: str | None, tage: int = 30) -> tuple[date, date, str, str] | None:
    """Gewählter Zeitraum, auf die vorhandenen Daten begrenzt.

    Ohne Angabe: die letzten `tage` ausgewerteten Tage. Rückgabe (von, bis,
    erster Tag, letzter Tag mit Daten); None, wenn die Tabelle leer ist.
    """
    erster, letzter = conn.execute(
        "SELECT MIN(datum), MAX(datum) FROM abgleich").fetchone()
    if erster is None:
        return None
    erster_d, letzter_d = date.fromisoformat(erster), date.fromisoformat(letzter)
    bis_d = min(_datum(bis, letzter_d), letzter_d)
    von_d = max(_datum(von, bis_d - timedelta(days=tage - 1)), erster_d)
    if von_d > bis_d:
        von_d = bis_d
    return von_d, bis_d, erster, letzter


# ---------------------------------------------------------------------------
# Heatmap: Ausfallquote bzw. Leerfahrten je Tag, nach Wochentag und Stunde
# ---------------------------------------------------------------------------

# Wochentag des Verkehrstags, Montag = 0 (SQLite: %w zählt ab Sonntag = 0)
_WOCHENTAG = "(CAST(strftime('%w', datum) AS INTEGER) + 6) % 7"


def _stunde(spalte: str) -> str:
    """SQL-Ausdruck: Stunde (Ortszeit) aus ISO-Zeit oder HH:MM."""
    return (f"CAST(CASE WHEN length({spalte}) >= 13 "
            f"THEN substr({spalte}, 12, 2) ELSE substr({spalte}, 1, 2) END "
            "AS INTEGER)")


@app.get("/api/heatmap")
def heatmap(von: str | None = None, bis: str | None = None) -> JSONResponse:
    """Ausfallquote je Wochentag und Stunde in [von, bis], Linien 62 und 64.

    Nur auswertbare Tage (Tracker-Laufzeit im Betriebsfenster ≥ 95 %).
    Wochentag ist der des Verkehrstags: Eine Fahrt um 00:15 gehört zum
    Vortag und steht in der Heatmap hinter der Stunde 23. Stunde ist die
    der Soll-Abfahrt am ersten Anleger, bei Leerfahrten die der
    beobachteten Abfahrt. Alle Zeiten Ortszeit.

    Je Linie und Zelle: geplante Fahrten (soll) und die Ausfallquote in
    Prozent (Ausfälle / Soll-Fahrten ohne „Fahrt liegt in der Zukunft“);
    unter MIN_SOLL_ZELLE Soll-Fahrten keine Quote. Absolute Anzahlen von
    Ausfällen gibt der Endpunkt nicht aus; Leerfahrten zeigt die Seite seit
    12/2026 nicht mehr.
    """
    if not os.path.exists(APP_DB):
        return JSONResponse({"hinweis": "Noch keine Auswertung vorhanden."},
                            status_code=503)
    conn = sqlite3.connect(f"file:{APP_DB}?mode=ro", uri=True)
    # Ohne Angabe der Gesamtzeitraum: Einzelne Felder brauchen viele Tage,
    # um überhaupt genug Fahrten für eine Quote zu haben.
    g = _grenzen(conn, von, bis, 100000)
    if g is None:
        conn.close()
        return JSONResponse({"hinweis": "Noch keine Daten für die Heatmap."},
                            status_code=503)
    von_d, bis_d, erster, letzter = g
    zeitraum = (von_d.isoformat(), bis_d.isoformat())
    nur = _auswertbar(conn)

    spalten = {r[1] for r in conn.execute("PRAGMA table_info(abgleich)")}
    zukunft = ("AND (bewertung IS NULL OR bewertung NOT LIKE '%Zukunft%') "
               if "bewertung" in spalten else "")

    if (bis_d - von_d).days + 1 <= MAX_TAGE_EINZELN:
        antwort = _heatmap_tage(conn, zeitraum, nur, zukunft)
        conn.close()
        antwort.update({"von": von_d.isoformat(), "bis": bis_d.isoformat(),
                        "erster_tag": erster, "letzter_tag": letzter})
        return JSONResponse(antwort)

    linien: dict[str, list[dict]] = {l: [] for l in LINIEN_AUSFALL}
    for linie, wt, h, soll, aus, unklar in conn.execute(
            f"SELECT linie, {_WOCHENTAG}, {_stunde('soll_zeit')}, COUNT(*), "
            "SUM(status = 'ausgefallen'), SUM(status = 'unbekannt') "
            f"FROM abgleich WHERE datum >= ? AND datum <= ? AND {_IN_AUSFALL} "
            f"AND {nur} {zukunft}GROUP BY 1, 2, 3",
            (*zeitraum, *LINIEN_AUSFALL)).fetchall():
        genug = soll >= MIN_SOLL_ZELLE
        linien[linie].append({
            "wt": wt, "h": h, "soll": soll,
            "quote": round(100 * (aus or 0) / soll, 1) if genug else None,
            "quote_unklar": round(100 * ((aus or 0) + (unklar or 0)) / soll, 1)
            if genug and unklar else None,
        })

    tage = [0] * 7
    for wt, n in conn.execute(
            f"SELECT wt, COUNT(*) FROM (SELECT DISTINCT datum, {_WOCHENTAG} AS wt "
            f"FROM abgleich WHERE datum >= ? AND datum <= ? AND {nur}) GROUP BY wt",
            zeitraum).fetchall():
        tage[wt] = n

    tage_gesamt = conn.execute(
        "SELECT COUNT(DISTINCT datum) FROM abgleich WHERE datum >= ? AND datum <= ?",
        zeitraum).fetchone()[0]
    conn.close()

    return JSONResponse({
        "ansicht": "wochentag",
        "von": von_d.isoformat(),
        "bis": bis_d.isoformat(),
        "erster_tag": erster,
        "letzter_tag": letzter,
        "tage_je_wochentag": tage,
        "tage_auswertbar": sum(tage),
        "tage_gesamt": tage_gesamt,
        "min_soll_zelle": MIN_SOLL_ZELLE,
        "linien": linien,
    })


def _heatmap_tage(conn: sqlite3.Connection, zeitraum: tuple[str, str],
                  nur: str, zukunft: str) -> dict:
    """Heatmap Tag × Stunde für kurze Zeiträume (bis MAX_TAGE_EINZELN Tage).

    Je Kalendertag eine Spalte. Tage ohne volle Datenerfassung stehen mit
    auswertbar = false in der Liste, aber ohne Felder: Dort wäre eine
    fehlende Fahrt nicht von einer Empfangslücke zu unterscheiden. Je Feld
    die Ausfallquote ohne Mindestzahl an Fahrten.
    """
    alle = [d for (d,) in conn.execute(
        "SELECT DISTINCT datum FROM abgleich WHERE datum >= ? AND datum <= ? "
        "ORDER BY datum", zeitraum)]
    gut = {d for (d,) in conn.execute(
        "SELECT DISTINCT datum FROM abgleich WHERE datum >= ? AND datum <= ? "
        f"AND {nur}", zeitraum)}

    linien: dict[str, list[dict]] = {l: [] for l in LINIEN_AUSFALL}
    for linie, datum, h, soll, aus, unklar in conn.execute(
            f"SELECT linie, datum, {_stunde('soll_zeit')}, COUNT(*), "
            "SUM(status = 'ausgefallen'), SUM(status = 'unbekannt') "
            f"FROM abgleich WHERE datum >= ? AND datum <= ? AND {_IN_AUSFALL} "
            f"AND {nur} {zukunft}GROUP BY 1, 2, 3",
            (*zeitraum, *LINIEN_AUSFALL)).fetchall():
        linien[linie].append({
            "datum": datum, "h": h, "soll": soll,
            "quote": round(100 * (aus or 0) / soll, 1),
            "quote_unklar": round(100 * ((aus or 0) + (unklar or 0)) / soll, 1)
            if unklar else None,
        })

    return {
        "ansicht": "tage",
        "tage": [{"datum": d, "auswertbar": d in gut} for d in alle],
        "tage_auswertbar": len(gut),
        "tage_gesamt": len(alle),
        "min_soll_zelle": 1,
        "max_tage_einzeln": MAX_TAGE_EINZELN,
        "linien": linien,
    }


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
            "WHERE datum >= ? AND datum <= ? AND status IN ('gefahren', 'zu_frueh') "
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
        if status in ("gefahren", "zu_frueh"):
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

    # Nach außen nur die gefahrene Fahrzeit je Linie (Bezug für „Anteil an
    # der Linie“). Soll- und Ist-Anzahlen blieben intern: Aus ihrer Differenz
    # ließen sich absolute Ausfallzahlen ablesen, auch für Linien, deren
    # Empfang dafür zu lückenhaft ist.
    je_linie_aussen = {l: {"gefahren_min": e["gefahren_min"],
                           "ohne_fahrzeit": e["ohne_fahrzeit"]}
                       for l, e in je_linie.items()}

    return JSONResponse({
        "von": von_d.isoformat(),
        "bis": bis_d.isoformat(),
        "erster_tag": erster,
        "letzter_tag": letzter,
        "tage_mit_daten": tage_mit_daten,
        "linien": LINIEN_EINSATZ,
        "flotte": flotte(),
        "je_linie": je_linie_aussen,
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
# Einsatzzeiten: Rangliste der Schiffe
# ---------------------------------------------------------------------------

@app.get("/api/rangliste")
def rangliste(von: str | None = None, bis: str | None = None) -> JSONResponse:
    """Fahrzeit je Schiff im Zeitraum [von, bis], absteigend sortiert.

    Fahrzeit = Summe der Soll-Fahrzeiten (soll_min) aller Fahrplanfahrten,
    die das Schiff nachweislich gefahren hat, über alle Linien des
    Netzdiagramms — dieselbe Grundlage wie /api/linieneinsatz. Dazu die
    Zahl der Einsatztage und die Fahrzeit je Einsatztag. Ohne Angabe: die
    letzten 30 ausgewerteten Tage.
    """
    if not os.path.exists(APP_DB):
        return JSONResponse({"hinweis": "Noch keine Auswertung vorhanden."},
                            status_code=503)
    conn = sqlite3.connect(f"file:{APP_DB}?mode=ro", uri=True)
    g = _grenzen(conn, von, bis)
    if g is None:
        conn.close()
        return JSONResponse({"hinweis": "Noch keine Daten für die Rangliste."},
                            status_code=503)
    von_d, bis_d, erster, letzter = g
    platzhalter = ",".join("?" * len(LINIEN_EINSATZ))
    try:
        rows = conn.execute(
            "SELECT schiff, COALESCE(SUM(soll_min), 0), COUNT(DISTINCT datum), "
            "GROUP_CONCAT(DISTINCT linie) FROM abgleich "
            "WHERE datum >= ? AND datum <= ? AND status IN ('gefahren', 'zu_frueh') "
            f"AND schiff IS NOT NULL AND schiff != '' AND linie IN ({platzhalter}) "
            "GROUP BY schiff",
            (von_d.isoformat(), bis_d.isoformat(), *LINIEN_EINSATZ)).fetchall()
    except sqlite3.OperationalError:
        conn.close()
        return JSONResponse({"hinweis": "Fahrzeiten fehlen noch — "
                                        "importiere_auswertung.py einmal laufen lassen."},
                            status_code=503)
    tage_mit_daten = conn.execute(
        "SELECT COUNT(DISTINCT datum) FROM abgleich WHERE datum >= ? AND datum <= ?",
        (von_d.isoformat(), bis_d.isoformat())).fetchone()[0]
    conn.close()

    liste = []
    for schiff, minuten, tage, linien in rows:
        if schiff in NICHT_IM_NETZ:
            continue
        liste.append({
            "schiff": schiff,
            "link": marinetraffic_link(schiff),
            "stunden": round(minuten / 60, 1),
            "tage": tage,
            "stunden_je_tag": round(minuten / 60 / tage, 1) if tage else None,
            "linien": sorted((linien or "").split(","),
                             key=lambda l: LINIEN_EINSATZ.index(l)
                             if l in LINIEN_EINSATZ else 99),
        })
    liste.sort(key=lambda e: -e["stunden"])
    # Alle übrigen Schiffe der Flotte am Ende, damit die ganze Flotte auf
    # einen Blick dasteht (ohne Fahrten im Zeitraum, z. B. Werft).
    ohne = sorted(set(flotte()) - {e["schiff"] for e in liste})
    liste += [{"schiff": n, "link": marinetraffic_link(n), "stunden": 0.0,
               "tage": 0, "stunden_je_tag": None, "linien": [],
               "ohne_einsatz": True} for n in ohne]
    return JSONResponse({
        "von": von_d.isoformat(),
        "bis": bis_d.isoformat(),
        "erster_tag": erster,
        "letzter_tag": letzter,
        "tage_mit_daten": tage_mit_daten,
        "rangliste": liste,
        "ohne_einsatz": ohne,
        "hinweis": "Fahrzeit laut Fahrplan vom ersten bis zum letzten Anleger "
                   "für jede Fahrt, die das Schiff nachweislich gefahren hat. "
                   "Liegezeiten, Leer- und Überführungsfahrten zählen nicht.",
    })


# ---------------------------------------------------------------------------
# Verlauf der Ausfallquoten (62, 64)
# ---------------------------------------------------------------------------

@app.get("/api/verlauf")
def verlauf() -> JSONResponse:
    """Ausfallquote je Kalenderwoche mit 95-%-Intervall, Linien 62 und 64.

    Berechnet nachts von quoten_berechnen.py (Tabelle verlauf), nur aus
    auswertbaren Tagen. Wochen mit weniger als qb.MIN_TAGE_WOCHE
    auswertbaren Tagen haben keinen Wert.
    """
    if not os.path.exists(APP_DB):
        return JSONResponse({"hinweis": "Noch keine Auswertung vorhanden."},
                            status_code=503)
    conn = sqlite3.connect(f"file:{APP_DB}?mode=ro", uri=True)
    if not _hat_tabelle(conn, "verlauf"):
        conn.close()
        return JSONResponse({"hinweis": "Der Verlauf wird beim nächsten "
                                        "nächtlichen Lauf berechnet."},
                            status_code=503)
    linien: dict[str, list[dict]] = {l: [] for l in LINIEN_AUSFALL}
    for linie, woche, von, bis, tage, genug, wert, ku, ko in conn.execute(
            "SELECT linie, woche, von, bis, tage, genug, wert, ki_unten, ki_oben "
            "FROM verlauf ORDER BY woche"):
        if linie not in linien:
            continue
        e = {"woche": woche, "von": von, "bis": bis, "tage": tage,
             "genug": bool(genug)}
        if genug:
            e.update(wert=_wert(wert), ki_unten=_wert(ku), ki_oben=_wert(ko))
        linien[linie].append(e)
    # Letzter ausgewerteter Tag: Die jüngste Woche ist meist noch nicht
    # vorbei, die Seite kennzeichnet sie als laufend.
    letzter = conn.execute("SELECT MAX(datum) FROM abgleich").fetchone()[0] \
        if _hat_tabelle(conn, "abgleich") else None
    conn.close()
    return JSONResponse({"linien": linien, "min_tage_woche": qb.MIN_TAGE_WOCHE,
                         "letzter_tag": letzter})


# ---------------------------------------------------------------------------

@app.get("/favicon.ico", include_in_schema=False)
def favicon():
    # Browser und Feedleser fragen von sich aus nach /favicon.ico
    pfad = os.path.join(HIER, "static", "favicon.ico")
    if not os.path.exists(pfad):
        return JSONResponse({"hinweis": "kein Favicon"}, status_code=404)
    return FileResponse(pfad, media_type="image/x-icon")


@app.get("/")
@app.get("/analyse")
@app.get("/flotte")
@app.get("/methodik")
def startseite() -> FileResponse:
    # Eine Seite für alle Bereiche; welcher gezeigt wird, entscheidet das Skript am Pfad

    return FileResponse(os.path.join(HIER, "static", "index.html"))


# ---------------------------------------------------------------------------
# Impressum und Datenschutz
# ---------------------------------------------------------------------------

# Angaben zum Betreiber stehen in web/betreiber.json (nicht im öffentlichen
# Repository, siehe .gitignore; Vorlage: betreiber.example.json). Fehlt die
# Datei oder ein Feld, steht auf der Seite ein deutlich markierter Platzhalter.
BETREIBER = os.environ.get("HADAG_BETREIBER", os.path.join(HIER, "betreiber.json"))
_FELDER = ("name", "strasse", "plz_ort", "email", "stand")


def _betreiber() -> dict[str, str]:
    try:
        with open(BETREIBER, encoding="utf-8") as f:
            daten = json.load(f)
    except (OSError, ValueError):
        daten = {}
    werte = {}
    for k in _FELDER:
        v = str(daten.get(k) or "").strip()
        werte[k] = html.escape(v) if v else \
            f'<span class="fehlt">[{k} fehlt in betreiber.json]</span>'
    mail = str(daten.get("email") or "").strip()
    werte["email_link"] = (f'<a href="mailto:{html.escape(mail, quote=True)}">'
                           f'{html.escape(mail)}</a>') if mail else werte["email"]
    tel = str(daten.get("telefon") or "").strip()
    werte["telefon_zeile"] = f"<br>Telefon: {html.escape(tel)}" if tel else ""
    try:
        werte["log_tage"] = str(int(daten.get("log_tage", 14)))
    except (TypeError, ValueError):
        werte["log_tage"] = "14"
    return werte


def _rechtsseite(name: str) -> HTMLResponse:
    with open(os.path.join(HIER, "vorlagen", f"{name}.html"), encoding="utf-8") as f:
        seite = f.read()
    for k, v in _betreiber().items():
        seite = seite.replace("{{" + k + "}}", v)
    return HTMLResponse(seite)


@app.get("/impressum")
def impressum() -> HTMLResponse:
    return _rechtsseite("impressum")


@app.get("/datenschutz")
def datenschutz() -> HTMLResponse:
    return _rechtsseite("datenschutz")


app.mount("/static", StaticFiles(directory=os.path.join(HIER, "static")),
          name="static")
