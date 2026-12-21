#!/usr/bin/env python3
"""
quoten_berechnen — Quoten mit Konfidenzintervall für faehrcheck.de
==================================================================
Ersetzt auf der Website alle absoluten Zahlen durch Quoten mit
95-%-Intervall (Briefing vom 20.10.2026, Stufe 1). Zwei Schritte:

1. Tracker-Laufzeit je Tag (Tabelle tag_laufzeit)
   Betriebsfenster 5–24 Uhr Ortszeit. Ein Tracker-Ausfall ist eine
   flottenweite Funkstille von mehr als STILLE_MIN Minuten; die ganze
   Stille zählt als Ausfall. Laufzeit = 1 − Ausfall / Fensterlänge.
   Auswertbar ist ein Tag mit Laufzeit ≥ MIN_LAUFZEIT (F0, festgelegt
   von GQ). Tage in AUSGENOMMEN gelten unabhängig davon als nicht
   auswertbar (Grund steht in der Tabelle).

2. Quoten (Tabelle quoten) für den Gesamtzeitraum und die gleitenden
   letzten FENSTER_TAGE Tage, nur aus auswertbaren Tagen:
     ausfall            Ausfälle / Soll-Fahrten je Linie
                        (Ausfall = Bewertung beginnt mit „Ausfall“,
                        „Fahrt liegt in der Zukunft“ entfällt)
     ausfall_zaehlung   Linie 68: Fehlbestand der Überfahrtszählung
                        (pendel_68.py) / Soll — Untergrenze
     anteil_fehlt       Anteil der Ausfälle in Stunden mit fehlendem Schiff
     ausfall_voll       Ausfallquote in Stunden bei vollem Einsatz
     ausfall_fehlt      Ausfallquote in Stunden mit fehlendem Schiff
     leer_tag           gesicherte Leerfahrten (ohne Betriebshof-/
                        Liegeplatzfahrten) je auswertbarem Tag
     leer_100           dieselben je 100 Soll-Fahrten der Linien 62/64/68

   Intervall: Tages-Bootstrap. Tage mit Zurücklegen ziehen (so viele wie
   Tage im Zeitraum), Kennzahl der Stichprobe, BOOT-mal; 2,5- und
   97,5-%-Quantil (Quantil-Typ 7 wie R). Jede Kennzahl startet mit
   demselben festen Seed, damit gleiche Daten gleiche Zahlen geben.
   Unter MIN_TAGE auswertbaren Tagen wird keine Quote gespeichert
   (genug = 0), die Seite zeigt dann „zu wenig Daten“.

Reine Standardbibliothek. Referenz für die Abnahme bleiben die R-Skripte.

Aufruf (nach importiere_auswertung.py, siehe nacht_auswertung.sh):
    ./venv/bin/python web/quoten_berechnen.py --von 2026-10-17 --bis 2026-10-19
Ohne --von/--bis wird die Laufzeit nur für Tage ohne Eintrag berechnet.
--alle rechnet die Laufzeit für alle Tage neu.
"""

from __future__ import annotations

import argparse
import csv
import math
import os
import random
import sqlite3
from collections import Counter, defaultdict
from datetime import date, datetime, time, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Berlin")
UTC = timezone.utc

# --- Festlegungen (Briefing; offene Entscheidungen sind markiert) ----------
SEED = 20261020
BOOT = 2000
MIN_TAGE = 10            # offene Entscheidung: Mindestumfang je Zeitraum
FENSTER_TAGE = 28        # offene Entscheidung: gleitend 28 Tage
BETRIEB_VON_H = 5
BETRIEB_BIS_H = 24
STILLE_MIN = 30
MIN_LAUFZEIT = 0.95

LINIEN = ("62", "64", "68", "73")
# Wochenverlauf (Tabelle verlauf) nur für die Linien, die die Seite zeigt.
LINIEN_VERLAUF = ("62", "64")
MIN_TAGE_WOCHE = 4       # so viele auswertbare Tage braucht eine Woche

# Tage, die unabhängig von der Laufzeit nicht in die Quoten eingehen.
AUSGENOMMEN = {
    "2026-10-25": "Zeitumstellung — Fahrplanzeiten ab Mitternacht nicht geprüft",
}
# Letzter Tag mit gültigem Soll je Linie; danach keine Quote für die Linie.
# Für 68 aus fahrplan_68.csv: Ende der jüngsten Periode
# (service_id 68_MOFR_<von>_<bis>). Neuer Aushang verlängert das automatisch.
FAHRPLAN_68 = os.path.join(os.path.dirname(os.path.abspath(__file__)),
                           "..", "fahrplan_68.csv")


def _bis_68(pfad: str = FAHRPLAN_68) -> dict[str, str]:
    try:
        with open(pfad, encoding="utf-8", newline="") as f:
            enden = {z["service_id"].rsplit("_", 1)[-1]
                     for z in csv.DictReader(f)
                     if z["service_id"].startswith("68_MOFR_")}
    except OSError:
        return {}
    if not enden:
        return {}
    b = max(enden)
    return {"68": f"{b[:4]}-{b[4:6]}-{b[6:]}"}


LINIE_BIS = _bis_68()

SCHEMA = """
CREATE TABLE IF NOT EXISTS tag_laufzeit (
    datum        TEXT PRIMARY KEY,
    laufzeit     REAL NOT NULL,      -- Anteil 0..1 im Fenster 5–24 Uhr
    ausfall_min  REAL NOT NULL,      -- Summe der Stillen > STILLE_MIN
    laengste_min REAL NOT NULL,      -- längste Stille im Fenster
    meldungen    INTEGER NOT NULL,   -- Meldungen im Fenster
    auswertbar   INTEGER NOT NULL,
    grund        TEXT,
    berechnet    TEXT
);
CREATE TABLE IF NOT EXISTS quoten (
    kennzahl      TEXT NOT NULL,
    linie         TEXT NOT NULL,     -- '' für linienübergreifende Kennzahlen
    zeitraum      TEXT NOT NULL,     -- 'gesamt' | 'fenster'
    von           TEXT,
    bis           TEXT,
    tage          INTEGER NOT NULL,  -- auswertbare Tage mit Soll
    genug         INTEGER NOT NULL,
    wert          REAL,              -- Quote in %, Leerfahrten als Rate
    ki_unten      REAL,
    ki_oben       REAL,
    spanne_unklar REAL,              -- Quote, wenn alle unklaren Ausfälle wären
    soll          INTEGER,           -- Soll-Fahrten (Bezugsgröße)
    PRIMARY KEY (kennzahl, linie, zeitraum)
);
CREATE TABLE IF NOT EXISTS zeitraeume (
    zeitraum        TEXT PRIMARY KEY,
    von             TEXT,
    bis             TEXT,
    tage            INTEGER,
    tage_auswertbar INTEGER
);
CREATE TABLE IF NOT EXISTS verlauf (
    linie     TEXT NOT NULL,
    woche     TEXT NOT NULL,         -- ISO-Woche, z. B. '2026-W45'
    von       TEXT NOT NULL,         -- Montag
    bis       TEXT NOT NULL,         -- Sonntag
    tage      INTEGER NOT NULL,      -- auswertbare Tage mit Soll
    genug     INTEGER NOT NULL,
    wert      REAL,                  -- Ausfallquote in %
    ki_unten  REAL,
    ki_oben   REAL,
    PRIMARY KEY (linie, woche)
);
CREATE TABLE IF NOT EXISTS meta (
    schluessel TEXT PRIMARY KEY,
    wert       TEXT
);
"""


# ---------------------------------------------------------------------------
# 1. Tracker-Laufzeit
# ---------------------------------------------------------------------------

def _ts(raw: str) -> datetime | None:
    """ts_utc ('2026-09-12 20:03:11.123 +0000 UTC') -> aware UTC, Sekunden."""
    try:
        return datetime.fromisoformat(raw[:19].replace("T", " ")).replace(tzinfo=UTC)
    except ValueError:
        return None


TRACKER_TABELLEN = ("positions", "positions_openwaters")


def laufzeit_tag(tconn: sqlite3.Connection, tag: date,
                 tabelle: str = "positions") -> dict:
    """Laufzeit des Trackers im Betriebsfenster eines Tages.

    tabelle: positions (aisstream) oder positions_openwaters (Open Waters).
    """
    if tabelle not in TRACKER_TABELLEN:
        raise ValueError(f"unbekannte Tracker-Tabelle {tabelle!r}")
    f0 = datetime.combine(tag, time(BETRIEB_VON_H), tzinfo=TZ)
    f1 = datetime.combine(tag + timedelta(days=BETRIEB_BIS_H // 24),
                          time(BETRIEB_BIS_H % 24), tzinfo=TZ)
    # Etwas Vorlauf, damit eine Stille, die vor 5 Uhr beginnt, richtig lang
    # gemessen wird. Ohne Meldung im Vorlauf zählt dessen Beginn als letzte
    # Meldung (konservativ: Stille ab dort).
    l0, l1 = f0 - timedelta(hours=2), f1 + timedelta(hours=1)
    fmt = "%Y-%m-%d %H:%M:%S"
    zeiten = [l0.astimezone(UTC)]
    meldungen = 0
    for (raw,) in tconn.execute(
            f"SELECT ts_utc FROM {tabelle} WHERE ts_utc >= ? AND ts_utc < ? "
            "ORDER BY ts_utc",
            (l0.astimezone(UTC).strftime(fmt), l1.astimezone(UTC).strftime(fmt))):
        t = _ts(raw)
        if t is None:
            continue
        zeiten.append(t)
        if f0 <= t < f1:
            meldungen += 1
    zeiten.append(l1.astimezone(UTC))

    fenster_s = (f1 - f0).total_seconds()
    ausfall_s = laengste_s = 0.0
    for a, b in zip(zeiten, zeiten[1:]):
        if (b - a).total_seconds() <= STILLE_MIN * 60:
            continue
        # Nur der Teil der Stille, der im Fenster liegt
        s = (min(b, f1) - max(a, f0)).total_seconds()
        if s > 0:
            ausfall_s += s
            laengste_s = max(laengste_s, s)
    anteil = max(0.0, 1 - ausfall_s / fenster_s)
    return {"laufzeit": anteil, "ausfall_min": ausfall_s / 60,
            "laengste_min": laengste_s / 60, "meldungen": meldungen}


def aktualisiere_laufzeit(conn: sqlite3.Connection, tracker_db: str,
                          tage: list[date], tabelle: str = "positions") -> int:
    if not tage:
        return 0
    tconn = sqlite3.connect(f"file:{tracker_db}?mode=ro", uri=True, timeout=30)
    tconn.execute("PRAGMA busy_timeout = 30000")
    jetzt = datetime.now(TZ).isoformat(timespec="seconds")
    for tag in tage:
        w = laufzeit_tag(tconn, tag, tabelle)
        d = tag.isoformat()
        grund = AUSGENOMMEN.get(d)
        if grund is None and w["laufzeit"] < MIN_LAUFZEIT:
            grund = (f"Tracker-Laufzeit {w['laufzeit'] * 100:.1f} % "
                     f"(unter {MIN_LAUFZEIT * 100:.0f} %)")
        conn.execute(
            "INSERT OR REPLACE INTO tag_laufzeit (datum, laufzeit, ausfall_min, "
            "laengste_min, meldungen, auswertbar, grund, berechnet) "
            "VALUES (?,?,?,?,?,?,?,?)",
            (d, round(w["laufzeit"], 5), round(w["ausfall_min"], 1),
             round(w["laengste_min"], 1), w["meldungen"],
             0 if grund else 1, grund, jetzt))
    tconn.close()
    return len(tage)


def ausnahmen_auffrischen(conn: sqlite3.Connection) -> None:
    """AUSGENOMMEN auch auf bereits berechnete Tage anwenden."""
    for datum, laufzeit in conn.execute(
            "SELECT datum, laufzeit FROM tag_laufzeit").fetchall():
        grund = AUSGENOMMEN.get(datum)
        if grund is None and laufzeit < MIN_LAUFZEIT:
            grund = (f"Tracker-Laufzeit {laufzeit * 100:.1f} % "
                     f"(unter {MIN_LAUFZEIT * 100:.0f} %)")
        conn.execute("UPDATE tag_laufzeit SET auswertbar = ?, grund = ? "
                     "WHERE datum = ?", (0 if grund else 1, grund, datum))


# ---------------------------------------------------------------------------
# 2. Bootstrap
# ---------------------------------------------------------------------------

def quantil(werte: list[float], p: float) -> float:
    """Quantil Typ 7 (Standard in R)."""
    xs = sorted(werte)
    h = (len(xs) - 1) * p
    lo = math.floor(h)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (h - lo) * (xs[hi] - xs[lo])


def bootstrap(tage: list, kennzahl) -> tuple[float | None, float | None]:
    """95-%-Intervall einer Kennzahl über Tage (Ziehen mit Zurücklegen)."""
    rng = random.Random(SEED)
    k = len(tage)
    werte = []
    for _ in range(BOOT):
        v = kennzahl(rng.choices(tage, k=k))
        if v is not None:
            werte.append(v)
    if len(werte) < BOOT * 0.5:
        return None, None
    return quantil(werte, 0.025), quantil(werte, 0.975)


def verhaeltnis(paare) -> float | None:
    """Summe Zähler / Summe Nenner in Prozent; paare = [(zaehler, nenner)]."""
    z = sum(p[0] for p in paare)
    n = sum(p[1] for p in paare)
    return 100.0 * z / n if n else None


def mittel(werte) -> float | None:
    return sum(werte) / len(werte) if werte else None


# ---------------------------------------------------------------------------
# 3. Tageswerte aus der Website-Datenbank
# ---------------------------------------------------------------------------

def stunde(soll_zeit: str) -> int:
    """Stunde der Soll-Abfahrt aus ISO-Zeit oder HH:MM."""
    s = soll_zeit[11:13] if len(soll_zeit) >= 13 else soll_zeit[:2]
    return int(s)


def tagtyp(datum: str) -> str:
    wt = date.fromisoformat(datum).weekday()
    return "werktag" if wt < 5 else ("sa" if wt == 5 else "so")


def lade_abgleich(conn: sqlite3.Connection, linien) -> tuple[dict, int]:
    """Je (linie, datum): Liste von (stunde, ausfall, unklar, schiff|None).

    Ausfall = Bewertung beginnt mit „Ausfall“; unklar = beginnt mit
    „unklar“; „Fahrt liegt in der Zukunft“ entfällt. Ältere Importe ohne
    Bewertung werden über den Status eingeordnet (gezählt in ohne_bew).
    """
    platz = ",".join("?" * len(linien))
    spalten = {r[1] for r in conn.execute("PRAGMA table_info(abgleich)")}
    bew = "bewertung" if "bewertung" in spalten else "NULL"
    daten: dict[tuple[str, str], list] = defaultdict(list)
    ohne_bew = 0
    for linie, datum, soll_zeit, status, schiff, b in conn.execute(
            f"SELECT linie, datum, soll_zeit, status, schiff, {bew} FROM abgleich "
            f"WHERE linie IN ({platz})", tuple(linien)):
        if b is None:
            ohne_bew += 1
            ausfall = status == "ausgefallen"
            unklar = status == "unbekannt"
        else:
            if "Zukunft" in b:
                continue
            ausfall = b.startswith("Ausfall")
            unklar = b.startswith("unklar")
        bis = LINIE_BIS.get(linie)
        if bis and datum > bis:
            continue
        gefahren_schiff = schiff if (status == "gefahren" and schiff) else None
        daten[(linie, datum)].append((stunde(soll_zeit), ausfall, unklar,
                                      gefahren_schiff))
    return daten, ohne_bew


def lade_zu_frueh(conn: sqlite3.Connection, linien) -> dict[tuple[str, str], int]:
    """Je (linie, datum): Fahrten mit Status zu_frueh (Stufe 3)."""
    platz = ",".join("?" * len(linien))
    return {(l, d): n for l, d, n in conn.execute(
        f"SELECT linie, datum, COUNT(*) FROM abgleich WHERE status = 'zu_frueh' "
        f"AND linie IN ({platz}) GROUP BY 1, 2", tuple(linien))}


def fehlende_schiffe(daten: dict, linie: str, auswertbar: set[str]) -> dict:
    """Je Tag: (a_voll, n_voll, a_fehlt, n_fehlt) für eine Linie.

    „Stunde mit fehlendem Schiff“: In dieser Stunde haben weniger
    verschiedene Schiffe Fahrten der Linie erbracht als üblich. Üblich ist
    der häufigste Wert derselben Stunde über alle auswertbaren Tage
    desselben Tagtyps (Werktag, Samstag, Sonntag); bei Gleichstand der
    größere. Datenbasierte Näherung — mit der Definition aus
    faehrcheck_F2_F4_ausfaelle.R abgleichen, bevor die Werte live gehen.
    """
    schiffe: dict[tuple[str, int], int] = {}
    for (l, datum), fahrten in daten.items():
        if l != linie or datum not in auswertbar:
            continue
        je_h: dict[int, set] = defaultdict(set)
        for h, _a, _u, s in fahrten:
            je_h[h]
            if s:
                je_h[h].add(s)
        for h, menge in je_h.items():
            schiffe[(datum, h)] = len(menge)

    verteilung: dict[tuple[str, int], Counter] = defaultdict(Counter)
    for (datum, h), n in schiffe.items():
        verteilung[(tagtyp(datum), h)][n] += 1
    ueblich = {k: max(c.items(), key=lambda kv: (kv[1], kv[0]))[0]
               for k, c in verteilung.items()}

    je_tag: dict[str, list[int]] = {}
    for (l, datum), fahrten in daten.items():
        if l != linie or datum not in auswertbar:
            continue
        w = [0, 0, 0, 0]
        for h, a, _u, _s in fahrten:
            fehlt = schiffe.get((datum, h), 0) < ueblich.get((tagtyp(datum), h), 0)
            i = 2 if fehlt else 0
            w[i] += int(a)
            w[i + 1] += 1
        je_tag[datum] = w
    return je_tag


# ---------------------------------------------------------------------------
# 4. Quoten
# ---------------------------------------------------------------------------

def quote_zeile(kennzahl, linie, zeitraum, von, bis, tage_werte,
                wert_fn, soll=None, spanne=None) -> tuple:
    n = len(tage_werte)
    genug = n >= MIN_TAGE
    wert = ki_u = ki_o = None
    if genug:
        wert = wert_fn(tage_werte)
        if wert is not None:
            ki_u, ki_o = bootstrap(tage_werte, wert_fn)
        else:
            genug = False
    r = lambda x: None if x is None else round(x, 4)
    return (kennzahl, linie, zeitraum, von, bis, n, int(genug), r(wert),
            r(ki_u), r(ki_o), r(spanne) if genug else None, soll)


def berechne_quoten(conn: sqlite3.Connection) -> list[tuple]:
    erster, letzter = conn.execute(
        "SELECT MIN(datum), MAX(datum) FROM abgleich").fetchone()
    if erster is None:
        return []
    auswertbar = {d for (d,) in conn.execute(
        "SELECT datum FROM tag_laufzeit WHERE auswertbar = 1")}
    alle_tage = {d for (d,) in conn.execute("SELECT DISTINCT datum FROM abgleich")}

    letzter_d = date.fromisoformat(letzter)
    zeitraeume = {
        "gesamt": (erster, letzter),
        "fenster": (max(erster, (letzter_d - timedelta(days=FENSTER_TAGE - 1))
                        .isoformat()), letzter),
    }
    conn.execute("DELETE FROM zeitraeume")
    for name, (von, bis) in zeitraeume.items():
        im = [d for d in alle_tage if von <= d <= bis]
        conn.execute("INSERT INTO zeitraeume VALUES (?,?,?,?,?)",
                     (name, von, bis, len(im), sum(1 for d in im if d in auswertbar)))

    daten, ohne_bew = lade_abgleich(conn, LINIEN)
    if ohne_bew:
        print(f"Hinweis: {ohne_bew} Fahrten ohne gespeicherte Bewertung — "
              "importiere_auswertung.py für den ganzen Zeitraum erneut laufen lassen.")

    zu_frueh = lade_zu_frueh(conn, LINIEN)

    # Tageswerte je Linie: (a, n, u)
    je_linie_tag: dict[str, dict[str, tuple[int, int, int]]] = defaultdict(dict)
    for (linie, datum), fahrten in daten.items():
        if datum not in auswertbar or not fahrten:
            continue
        je_linie_tag[linie][datum] = (sum(f[1] for f in fahrten), len(fahrten),
                                      sum(f[2] for f in fahrten))

    pendel = {}
    if conn.execute("SELECT name FROM sqlite_master WHERE type='table' "
                    "AND name='pendel_68'").fetchone():
        bis68 = LINIE_BIS.get("68", "9999-12-31")
        pendel = {d: (f, s) for d, s, f in conn.execute(
            "SELECT datum, soll, fehlbestand FROM pendel_68 WHERE soll > 0")
            if d in auswertbar and d <= bis68}

    zeilen = []
    for zr, (von, bis) in zeitraeume.items():
        im = lambda d: von <= d <= bis
        for linie in LINIEN:
            tage = [v for d, v in sorted(je_linie_tag[linie].items()) if im(d)]
            paare = [(a, n) for a, n, _u in tage]
            soll = sum(n for _a, n, _u in tage)
            spanne = (100.0 * sum(a + u for a, _n, u in tage) / soll) if soll else None
            zeilen.append(quote_zeile("ausfall", linie, zr, von, bis, paare,
                                      verhaeltnis, soll, spanne))
            # Zu früh abgelegt: eigener Anteil an allen Soll-Fahrten, kein Ausfall
            zf = [(zu_frueh.get((linie, d), 0), v[1]) for d, v in
                  sorted(je_linie_tag[linie].items()) if im(d)]
            zeilen.append(quote_zeile("zu_frueh", linie, zr, von, bis, zf,
                                      verhaeltnis, soll))

            fs = fehlende_schiffe(daten, linie, auswertbar)
            werte = [w for d, w in sorted(fs.items()) if im(d)]
            zeilen.append(quote_zeile(
                "anteil_fehlt", linie, zr, von, bis,
                [(w[2], w[0] + w[2]) for w in werte], verhaeltnis))
            zeilen.append(quote_zeile(
                "ausfall_voll", linie, zr, von, bis,
                [(w[0], w[1]) for w in werte], verhaeltnis))
            zeilen.append(quote_zeile(
                "ausfall_fehlt", linie, zr, von, bis,
                [(w[2], w[3]) for w in werte], verhaeltnis))

        p = [v for d, v in sorted(pendel.items()) if im(d)]
        zeilen.append(quote_zeile("ausfall_zaehlung", "68", zr, von, bis, p,
                                  verhaeltnis, sum(s for _f, s in p)))

        # Leerfahrten (leer_tag, leer_100) werden seit 12/2026 nicht mehr
        # berechnet (Stufe 3).

    conn.execute("DELETE FROM quoten")
    conn.executemany("INSERT INTO quoten VALUES (?,?,?,?,?,?,?,?,?,?,?,?)", zeilen)
    berechne_verlauf(conn, je_linie_tag)
    return zeilen


def berechne_verlauf(conn: sqlite3.Connection,
                     je_linie_tag: dict[str, dict[str, tuple[int, int, int]]]) -> None:
    """Ausfallquote je ISO-Woche mit Tages-Bootstrap (Tabelle verlauf).

    Gleiche Tageswerte wie die Quoten (nur auswertbare Tage, Ausfall nach
    Bewertung). Eine Woche braucht MIN_TAGE_WOCHE auswertbare Tage; mit so
    wenigen Tagen ist das Intervall breit — die Seite zeigt es mit an.
    """
    zeilen = []
    for linie in LINIEN_VERLAUF:
        wochen: dict[tuple[int, int], list[tuple[int, int]]] = defaultdict(list)
        for d, (a, n, _u) in je_linie_tag.get(linie, {}).items():
            if n:
                wochen[date.fromisoformat(d).isocalendar()[:2]].append((a, n))
        for (jahr, kw), paare in sorted(wochen.items()):
            montag = date.fromisocalendar(jahr, kw, 1)
            genug = len(paare) >= MIN_TAGE_WOCHE
            wert = verhaeltnis(paare) if genug else None
            ku = ko = None
            if wert is not None:
                ku, ko = bootstrap(paare, verhaeltnis)
            r4 = lambda x: None if x is None else round(x, 4)
            zeilen.append((linie, f"{jahr}-W{kw:02d}", montag.isoformat(),
                           (montag + timedelta(days=6)).isoformat(), len(paare),
                           int(genug and wert is not None), r4(wert), r4(ku), r4(ko)))
    conn.execute("DELETE FROM verlauf")
    conn.executemany("INSERT INTO verlauf VALUES (?,?,?,?,?,?,?,?,?)", zeilen)


# ---------------------------------------------------------------------------

def main() -> None:
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--app-db", default=os.environ.get(
        "HADAG_APP_DB", "/opt/hadag/web/faehrinfo.sqlite"))
    ap.add_argument("--tracker-db", default=os.environ.get(
        "HADAG_TRACKER_DB", "/opt/hadag/hadag_ais.sqlite"))
    ap.add_argument("--tracker-tabelle", default=os.environ.get(
        "HADAG_TRACKER_TABELLE", "positions"), choices=TRACKER_TABELLEN,
                    help="Quelle der Tracker-Laufzeit: positions (aisstream) "
                         "oder positions_openwaters (Open Waters)")
    ap.add_argument("--von", help="Laufzeit ab diesem Tag neu rechnen")
    ap.add_argument("--bis", help="Laufzeit bis zu diesem Tag neu rechnen")
    ap.add_argument("--alle", action="store_true",
                    help="Laufzeit für alle Tage der Abgleichstabelle neu rechnen")
    args = ap.parse_args()

    conn = sqlite3.connect(args.app_db)
    conn.executescript(SCHEMA)

    tage_db = sorted(d for (d,) in conn.execute("SELECT DISTINCT datum FROM abgleich"))
    bekannt = {d for (d,) in conn.execute("SELECT datum FROM tag_laufzeit")}
    neu = set() if not args.alle else set(tage_db)
    neu |= {d for d in tage_db if d not in bekannt}
    if args.von and args.bis:
        t, ende = date.fromisoformat(args.von), date.fromisoformat(args.bis)
        while t <= ende:
            neu.add(t.isoformat())
            t += timedelta(days=1)
    n = aktualisiere_laufzeit(conn, args.tracker_db,
                              [date.fromisoformat(d) for d in sorted(neu)],
                              args.tracker_tabelle)
    ausnahmen_auffrischen(conn)

    zeilen = berechne_quoten(conn)
    jetzt = datetime.now(TZ).isoformat(timespec="seconds")
    conn.execute("INSERT INTO meta VALUES ('quoten_stand', ?) ON CONFLICT(schluessel) "
                 "DO UPDATE SET wert = excluded.wert", (jetzt,))
    conn.commit()

    print(f"Laufzeit für {n} Tage berechnet.")
    for zr, von, bis, t, ta in conn.execute("SELECT * FROM zeitraeume"):
        print(f"  {zr:<8} {von} bis {bis}: {ta} von {t} Tagen auswertbar")
    fmt = lambda x: "–" if x is None else f"{x:.1f}"
    print(f"\n{'Kennzahl':<17}{'Linie':<6}{'Zeitraum':<9}{'Tage':>5}"
          f"{'Wert':>8}{'KI unten':>10}{'KI oben':>9}{'unklar':>8}")
    for k, l, zr, _v, _b, t, g, w, u, o, s, _n in zeilen:
        print(f"{k:<17}{l or '–':<6}{zr:<9}{t:>5}"
              f"{(fmt(w) if g else 'zu wenig'):>8}{fmt(u):>10}{fmt(o):>9}{fmt(s):>8}")
    conn.close()


if __name__ == "__main__":
    main()
