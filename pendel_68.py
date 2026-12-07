#!/usr/bin/env python3
"""
Gegenprobe Linie 68: Überfahrten zählen statt Anleger-Halte erkennen
====================================================================

Warum: Im 7/8-Minuten-Takt liegen die Schiffe nur kurz am Anleger. Bei
lückenhaftem AIS-Empfang fällt dann leicht ein Halt durchs Raster, und der
Soll/Ist-Abgleich in ausfaelle_leerfahrten.py meldet einen Ausfall, obwohl
gefahren wurde. Die 68 ist aber ein reiner Pendel zwischen zwei Anlegern:
Jeder Wechsel eines Schiffs von der Teufelsbrück- auf die Airbus-Seite (oder
umgekehrt) ist eine Überfahrt — egal, ob der Halt selbst gemeldet wurde.

Vorgehen:
  * Positionen im Korridor Teufelsbrück–Airbus (höchstens KORRIDOR_M
    seitlich der Verbindungslinie)
  * Lage entlang der Linie: 0 = Teufelsbrück, 1 = Airbus; Seite T bei
    < 0.25, Seite A bei > 0.75, dazwischen = unterwegs
  * Jeder Seitenwechsel eines Schiffs = eine Überfahrt
  * Vergleich mit dem Soll aus fahrplan_68.csv je Tag, Richtung und Stunde

Grenzen (bitte bei der Darstellung nennen):
  * Gezählt wird netto je Richtung und Tag. Eine Verstärkerfahrt gleicht
    einen Ausfall rechnerisch aus. Der Fehlbestand ist daher eine
    UNTERGRENZE der Ausfälle.
  * Fahrten der 62-Variante über Airbus–Teufelsbrück werden mitgezählt.
  * Fehlen alle Meldungen auf einer Seite, wird eine Hin- und Rückfahrt
    nicht gesehen (zwei Überfahrten fehlen). Das wirkt in die andere
    Richtung: Der Fehlbestand ist dann zu hoch. Deshalb Tage mit dünnem
    Empfang getrennt ausweisen.

Website (seit 20.10.2026): Mit --app-db werden die Tageswerte zusätzlich in
die Tabelle pendel_68 der Website-Datenbank geschrieben (je Tag ersetzt).
quoten_berechnen.py bildet daraus die Untergrenze der 68-Ausfallquote.

Aufruf (in /opt/hadag):
    ./venv/bin/python pendel_68.py --von 2026-09-03 --bis 2026-10-04
    ./venv/bin/python pendel_68.py --von 2026-10-17 --bis 2026-10-19 \\
        --app-db web/faehrinfo.sqlite --out auswertung/pendel_68_nacht.csv
"""

import argparse
import csv
import math
import os
import sqlite3
import sys
from collections import defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Berlin")
UTC = timezone.utc

T = (53.54756, 9.86366)   # Teufelsbrück
A = (53.54480, 9.84095)   # Airbus (Schiffsanleger)
KORRIDOR_M = 350.0
SEITE_T, SEITE_A = 0.25, 0.75
WT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def xy(lat, lon):
    """Ebene Meter-Koordinaten relativ zu Teufelsbrück."""
    return ((lon - T[1]) * math.cos(math.radians(T[0])) * 111320.0,
            (lat - T[0]) * 110540.0)


AX, AY = xy(*A)
AL2 = AX * AX + AY * AY


def lage(lat, lon):
    """(Anteil entlang T->A, seitlicher Abstand in m)."""
    px, py = xy(lat, lon)
    f = (px * AX + py * AY) / AL2
    quer = abs(px * AY - py * AX) / math.sqrt(AL2)
    return f, quer


def parse_ts(raw):
    s = (raw or "").strip()
    for m in (" +0000", "Z"):
        if m in s:
            s = s.split(m)[0]
            break
    s = s.replace("T", " ")
    if "." in s:
        h, fr = s.split(".", 1)
        fr = "".join(c for c in fr if c.isdigit())[:6]
        s = f"{h}.{fr}" if fr else h
    fmt = "%Y-%m-%d %H:%M:%S.%f" if "." in s else "%Y-%m-%d %H:%M:%S"
    return datetime.strptime(s, fmt).replace(tzinfo=UTC).astimezone(TZ)


def lies_soll(pfad):
    """[(richtung 'T>A'|'A>T', minute_des_tages, gueltig_von, gueltig_bis)]"""
    out = []
    with open(pfad, encoding="utf-8") as f:
        for r in csv.DictReader(f):
            if r["stop_sequence"] != "1":
                continue
            teile = r["service_id"].split("_")
            von = bis = None
            if len(teile) == 4:
                von = date(int(teile[2][:4]), int(teile[2][4:6]), int(teile[2][6:]))
                bis = date(int(teile[3][:4]), int(teile[3][4:6]), int(teile[3][6:]))
            h, m, _ = (int(x) for x in r["abfahrt"].split(":"))
            richtung = "T>A" if r["haltestelle"].startswith("Teufels") else "A>T"
            out.append((richtung, h * 60 + m, von, bis))
    return out


def tabelle_pruefen(db, tabelle):
    """Fällt auf positions zurück, wenn die gewählte Tabelle/Sicht fehlt
    (z.B. lokaler Empfänger noch nie gestartet)."""
    if tabelle == "positions":
        return tabelle
    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)
    da = conn.execute("SELECT 1 FROM sqlite_master WHERE name = ?", (tabelle,)).fetchone()
    conn.close()
    if da:
        return tabelle
    print(f"WARNUNG: {tabelle} fehlt in {db}, nutze positions.", file=sys.stderr)
    return "positions"


def ueberfahrten(conn, tag, tabelle="positions"):
    """[(richtung, abfahrt_geschätzt)] aller Seitenwechsel an diesem Tag."""
    t0 = datetime.combine(tag, datetime.min.time(), tzinfo=TZ) - timedelta(hours=1)
    t1 = t0 + timedelta(hours=26)
    cur = conn.execute(
        f"SELECT ship_name, ts_utc, lat, lon FROM {tabelle} WHERE lat IS NOT NULL "
        "AND ts_utc >= ? AND ts_utc < ? ORDER BY ship_name, ts_utc",
        (t0.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"),
         t1.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S")))
    je_schiff = defaultdict(list)
    for ship, ts, lat, lon in cur:
        f, quer = lage(lat, lon)
        if quer > KORRIDOR_M or not -0.3 <= f <= 1.3:
            continue
        seite = "T" if f < SEITE_T else "A" if f > SEITE_A else None
        if seite:
            try:
                je_schiff[ship].append((parse_ts(ts), seite))
            except ValueError:
                pass
    out = []
    tag_start = datetime.combine(tag, datetime.min.time(), tzinfo=TZ)
    for ship, punkte in je_schiff.items():
        punkte.sort()
        letzte_seite, letzte_zeit = None, None
        for zeit, seite in punkte:
            if letzte_seite and seite != letzte_seite:
                # Abfahrt: letzte Meldung auf der alten Seite; bei großer
                # Lücke lieber Ankunft minus Regelfahrzeit
                ab = letzte_zeit if (zeit - letzte_zeit) <= timedelta(minutes=15) \
                    else zeit - timedelta(minutes=7)
                if tag_start <= ab < tag_start + timedelta(days=1):
                    out.append((f"{letzte_seite}>{seite}", ab, ship))
            letzte_seite, letzte_zeit = seite, zeit
    return out


APP_SCHEMA = """
CREATE TABLE IF NOT EXISTS pendel_68 (
    datum       TEXT PRIMARY KEY,
    soll        INTEGER NOT NULL,
    gezaehlt    INTEGER NOT NULL,
    fehlbestand INTEGER NOT NULL,
    berechnet   TEXT
);
"""


def schreibe_app_db(pfad, rows):
    """Tageswerte in die Website-Datenbank (je Tag ersetzt)."""
    conn = sqlite3.connect(pfad)
    conn.executescript(APP_SCHEMA)
    jetzt = datetime.now(TZ).isoformat(timespec="seconds")
    conn.executemany(
        "INSERT OR REPLACE INTO pendel_68 (datum, soll, gezaehlt, fehlbestand, "
        "berechnet) VALUES (?,?,?,?,?)",
        [(r["datum"], r["soll"], r["gezaehlt"], r["fehlbestand"], jetzt) for r in rows])
    conn.commit()
    conn.close()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="hadag_ais.sqlite")
    ap.add_argument("--fahrplan", default="fahrplan_68.csv")
    ap.add_argument("--von", required=True)
    ap.add_argument("--bis", required=True)
    ap.add_argument("--auswertung-dir", default="auswertung",
                    help="Ordner mit ausfaelle_<datum>.csv zum Vergleich")
    ap.add_argument("--out", default="pendel_68.csv")
    ap.add_argument("--app-db", default=None,
                    help="Website-Datenbank (faehrinfo.sqlite); Tageswerte "
                         "werden dort in die Tabelle pendel_68 geschrieben")
    ap.add_argument("--tabelle", default="positions_kombiniert",
                    choices=["positions", "positions_lokal", "positions_kombiniert"],
                    help="positions (nur aisstream), positions_lokal (nur lokal) "
                         "oder positions_kombiniert (beide)")
    args = ap.parse_args()

    soll_alle = lies_soll(args.fahrplan)
    args.tabelle = tabelle_pruefen(args.db, args.tabelle)
    conn = sqlite3.connect(f"file:{args.db}?mode=ro", uri=True, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")

    print("=" * 78)
    print("GEGENPROBE LINIE 68 — gezählte Überfahrten gegen Soll")
    print("=" * 78)
    print(f"{'Datum':<12}{'Tag':<4}{'Soll':>6}{'gezählt':>9}{'Fehlbest.':>10}"
          f"{'Quote':>8}{'Abgleich-Ausf.':>16}")

    rows = []
    std_soll = defaultdict(int)
    std_ist = defaultdict(int)
    summe = [0, 0, 0, 0]   # soll, gezählt, fehlbestand, abgleich
    tag = date.fromisoformat(args.von)
    while tag <= date.fromisoformat(args.bis):
        soll = [(r, m) for r, m, v, b in soll_alle
                if tag.weekday() < 5 and (v is None or v <= tag <= b)]
        if not soll:
            tag += timedelta(days=1)
            continue
        ist = ueberfahrten(conn, tag, args.tabelle)
        fehl = 0
        for richtung in ("T>A", "A>T"):
            s_n = sum(1 for r, _ in soll if r == richtung)
            i_n = sum(1 for r, _, _ in ist if r == richtung)
            fehl += max(0, s_n - i_n)
        for r, m in soll:
            std_soll[m // 60] += 1
        for r, ab, _ in ist:
            std_ist[ab.hour] += 1

        abgleich = ""
        p = os.path.join(args.auswertung_dir, f"ausfaelle_{tag.isoformat()}.csv")
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                abgleich = sum(1 for r in csv.DictReader(f, delimiter=";")
                               if r["linie"] == "68" and r["bewertung"].startswith("Ausfall"))
        n_soll = len(soll)
        print(f"{tag.isoformat():<12}{WT[tag.weekday()]:<4}{n_soll:>6}{len(ist):>9}"
              f"{fehl:>10}{fehl / n_soll * 100:>7.1f}%{str(abgleich):>16}")
        rows.append({"datum": tag.isoformat(), "soll": n_soll, "gezaehlt": len(ist),
                     "fehlbestand": fehl, "abgleich_ausfaelle": abgleich})
        summe[0] += n_soll
        summe[1] += len(ist)
        summe[2] += fehl
        summe[3] += abgleich if isinstance(abgleich, int) else 0
        tag += timedelta(days=1)
    conn.close()

    if not rows:
        print("Keine Werktage mit 68-Soll im Zeitraum.")
        return

    print("-" * 78)
    print(f"{'Summe':<16}{summe[0]:>6}{summe[1]:>9}{summe[2]:>10}"
          f"{summe[2] / summe[0] * 100:>7.1f}%{summe[3]:>16}")
    print("\nFehlbestand = Soll minus gezählte Überfahrten, je Richtung und Tag, "
          "nicht negativ.\nUntergrenze der Ausfälle, da Verstärkerfahrten "
          "rechnerisch ausgleichen.")
    if summe[3]:
        print(f"\nDer Soll/Ist-Abgleich meldet {summe[3]} Ausfälle, die Zählung "
              f"findet einen Fehlbestand von {summe[2]}.")
        print("Liegt der Abgleich deutlich darüber, sind seine 68-Ausfälle "
              "überwiegend nicht erkannte Halte im dichten Takt.")

    print("\nJe Stunde (alle Tage): Soll / gezählt")
    for h in range(5, 23):
        if std_soll[h] or std_ist[h]:
            print(f"  {h:02d} Uhr  {std_soll[h]:>5} / {std_ist[h]:<5}"
                  f"{'  ← weniger gezählt als Soll' if std_ist[h] < std_soll[h] * 0.95 else ''}")

    with open(args.out, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), delimiter=";")
        w.writeheader()
        w.writerows(rows)
    print(f"\nGeschrieben: {args.out}")
    if args.app_db:
        schreibe_app_db(args.app_db, rows)
        print(f"In die Website-Datenbank übernommen: {len(rows)} Tage ({args.app_db})")


if __name__ == "__main__":
    main()
