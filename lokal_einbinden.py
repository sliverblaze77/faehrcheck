#!/usr/bin/env python3
"""
lokal_einbinden.py — baut die Option --tabelle in die Auswertungsskripte ein
=========================================================================
ÜBERHOLT: Das Repo enthält die Option bereits (Standard positions_kombiniert,
lokale Doppelmeldungen werden entfernt). Auf dem VPS stattdessen git pull.
Dieses Skript erzeugt den älteren Zwischenstand (Standard positions) und
lässt bereits geänderte Dateien in Ruhe.

Ändert auf dem VPS (in /opt/hadag):

  ausfaelle_leerfahrten.py
      --tabelle positions | positions_lokal | positions_kombiniert
                                               (Standard: positions)
      Tracker-Lücken (flottenweite Funkstille) werden IMMER nur aus der
      Tabelle positions (aisstream) bestimmt, auch bei positions_lokal und
      positions_kombiniert.
  pendel_68.py
      --tabelle positions | positions_lokal | positions_kombiniert
                                               (Standard: positions)
  web/nacht_auswertung.sh
      Variable TABELLE=positions (unverändertes Verhalten), wird an beide
      Skripte durchgereicht. Umschalten auf positions_lokal/positions_kombiniert erst nach
      Freigabe (Anleitung, Teil 4).

Ohne --tabelle rechnen beide Skripte genau wie bisher.

Sicherheit:
  * Jede Datei wird vorher als <datei>.vor-lokal gesichert.
  * Jede Ersetzung muss genau einmal passen. Passt eine nicht, wird an
    dieser Datei NICHTS geändert und das Skript meldet die Stelle.
  * Ein zweiter Aufruf erkennt bereits geänderte Dateien und lässt sie in Ruhe.

Aufruf (in /opt/hadag):
    ./venv/bin/python lokal_einbinden.py            # ändern
    ./venv/bin/python lokal_einbinden.py --pruefen  # nur prüfen, nichts schreiben
"""

import argparse
import os
import py_compile
import shutil
import subprocess
import sys

MARKE = "positions_kombiniert"

AUSFAELLE = [
    # 1 Signatur von load_positions
    ('def load_positions(db: str, tag: date, puffer_h: int = 3,\n'
     '                   flotte: Optional[dict[str, str]] = None):\n',
     'def load_positions(db: str, tag: date, puffer_h: int = 3,\n'
     '                   flotte: Optional[dict[str, str]] = None,\n'
     '                   tabelle: str = "positions"):\n'),
    # 2 Tabelle in der Abfrage
    ('        "SELECT mmsi, ship_name, ts_utc, lat, lon, sog FROM positions "\n',
     '        f"SELECT mmsi, ship_name, ts_utc, lat, lon, sog FROM {tabelle} "\n'),
    # 3 Meldezeiten nur aisstream, für die Tracker-Lücken
    ('def tracker_luecken(alle_zeiten: list[datetime], von: datetime, bis: datetime,\n',
     'def lade_tracker_zeiten(db: str, tag: date, puffer_h: int = 3) -> list[datetime]:\n'
     '    """Meldezeiten NUR aus positions (aisstream) — Grundlage der\n'
     '    Tracker-Lücken, auch wenn die Fahrten aus positions_lokal oder\n'
     '    positions_kombiniert kommen.\n'
     '    Der lokale Empfänger deckt nur den Westen ab; eine Funkstille des\n'
     '    aisstream-Trackers bleibt deshalb eine Tracker-Lücke."""\n'
     '    start_local = datetime.combine(tag, datetime.min.time(), tzinfo=TZ) - timedelta(hours=puffer_h)\n'
     '    end_local = datetime.combine(tag, datetime.min.time(), tzinfo=TZ) + timedelta(days=1, hours=puffer_h)\n'
     '    conn = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=30)\n'
     '    conn.execute("PRAGMA busy_timeout = 30000")\n'
     '    zeiten = []\n'
     '    for (ts,) in conn.execute(\n'
     '            "SELECT ts_utc FROM positions WHERE lat IS NOT NULL AND ts_utc >= ? AND ts_utc < ?",\n'
     '            (start_local.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"),\n'
     '             end_local.astimezone(UTC).strftime("%Y-%m-%d %H:%M:%S"))):\n'
     '        try:\n'
     '            zeiten.append(parse_ts_utc(ts).astimezone(TZ))\n'
     '        except ValueError:\n'
     '            continue\n'
     '    conn.close()\n'
     '    zeiten.sort()\n'
     '    return zeiten\n'
     '\n'
     '\n'
     'def tracker_luecken(alle_zeiten: list[datetime], von: datetime, bis: datetime,\n'),
    # 4 neue Option
    ('    args = ap.parse_args()\n\n    global AUSLASSBAR\n',
     '    ap.add_argument("--tabelle", default="positions",\n'
     '                    choices=["positions", "positions_lokal", "positions_kombiniert"],\n'
     '                    help="Datenquelle der Fahrten: positions (nur aisstream), "\n'
     '                         "positions_lokal (nur lokaler Empfänger) oder "\n'
     '                         "positions_kombiniert (aisstream + lokaler Empfänger). "\n'
     '                         "Tracker-Lücken immer aus positions.")\n'
     '    args = ap.parse_args()\n\n    global AUSLASSBAR\n'),
    # 5 Aufruf
    ('    by_ship, alle_zeiten, alle_punkte = load_positions(args.db, tag, flotte=flotte)\n',
     '    by_ship, alle_zeiten, alle_punkte = load_positions(args.db, tag, flotte=flotte,\n'
     '                                                       tabelle=args.tabelle)\n'
     '    zeiten_tracker = (alle_zeiten if args.tabelle == "positions"\n'
     '                      else lade_tracker_zeiten(args.db, tag))\n'),
    # 6 Tracker-Lücken nur aus aisstream
    ('    luecken = tracker_luecken(alle_zeiten, tag_start - timedelta(hours=3),\n',
     '    luecken = tracker_luecken(zeiten_tracker, tag_start - timedelta(hours=3),\n'),
    # 7 Kopfzeile der Ausgabe
    ('    print(f"Schiffe mit Meldungen              : {len(by_ship)}")\n',
     '    print(f"Schiffe mit Meldungen              : {len(by_ship)}")\n'
     '    print(f"Datenquelle                        : {args.tabelle}"\n'
     '          + ("" if args.tabelle == "positions" else\n'
     '             f" (Tracker-Lücken aus positions, {len(zeiten_tracker)} Meldungen)"))\n'),
]

PENDEL = [
    ('def ueberfahrten(conn, tag):\n',
     'def ueberfahrten(conn, tag, tabelle="positions"):\n'),
    ('        "SELECT ship_name, ts_utc, lat, lon FROM positions WHERE lat IS NOT NULL "\n',
     '        f"SELECT ship_name, ts_utc, lat, lon FROM {tabelle} WHERE lat IS NOT NULL "\n'),
    ('    args = ap.parse_args()\n\n    soll_alle = lies_soll(args.fahrplan)\n',
     '    ap.add_argument("--tabelle", default="positions",\n'
     '                    choices=["positions", "positions_lokal", "positions_kombiniert"],\n'
     '                    help="positions (nur aisstream), positions_lokal (nur lokal) "\n'
     '                         "oder positions_kombiniert (beide)")\n'
     '    args = ap.parse_args()\n\n    soll_alle = lies_soll(args.fahrplan)\n'),
    ('        ist = ueberfahrten(conn, tag)\n',
     '        ist = ueberfahrten(conn, tag, args.tabelle)\n'),
]

NACHT = [
    ('APP_DB=/opt/hadag/web/faehrinfo.sqlite\n',
     'APP_DB=/opt/hadag/web/faehrinfo.sqlite\n'
     '# Datenquelle: positions (nur aisstream), positions_lokal (nur lokaler\n'
     '# Empfänger) oder positions_kombiniert (beide). Umschalten nur nach Freigabe.\n'
     'TABELLE=positions\n'),
    ('        --datum "$TAG" \\\n',
     '        --datum "$TAG" \\\n'
     '        --tabelle "$TABELLE" \\\n'),
    ('    --von "$VON" --bis "$BIS" --auswertung-dir "$OUT" \\\n',
     '    --von "$VON" --bis "$BIS" --auswertung-dir "$OUT" --tabelle "$TABELLE" \\\n'),
    ('echo "=== $(date \'+%F %T\') Website-Auswertung $VON bis $BIS"\n',
     'echo "=== $(date \'+%F %T\') Website-Auswertung $VON bis $BIS (Quelle: $TABELLE)"\n'),
]

DATEIEN = [
    ("ausfaelle_leerfahrten.py", AUSFAELLE, "python"),
    ("pendel_68.py", PENDEL, "python"),
    ("web/nacht_auswertung.sh", NACHT, "bash"),
]


def bearbeite(pfad, ersetzungen, art, nur_pruefen):
    if not os.path.exists(pfad):
        return f"FEHLT       {pfad} nicht gefunden"
    with open(pfad, encoding="utf-8") as f:
        text = f.read()
    if MARKE in text or "TABELLE=" in text:
        return f"SCHON DRIN  {pfad} enthält die Änderung bereits — nichts getan"
    neu = text
    for nr, (alt, ersatz) in enumerate(ersetzungen, 1):
        n = neu.count(alt)
        if n != 1:
            erste = alt.strip().splitlines()[0][:70]
            return (f"ABBRUCH     {pfad}: Stelle {nr} passt {n}-mal statt 1-mal "
                    f"(„{erste}“). Datei NICHT geändert.")
        neu = neu.replace(alt, ersatz)
    if nur_pruefen:
        return f"PRÜFUNG OK  {pfad}: alle {len(ersetzungen)} Stellen gefunden"
    sicherung = pfad + ".vor-lokal"
    shutil.copy2(pfad, sicherung)
    with open(pfad, "w", encoding="utf-8") as f:
        f.write(neu)
    # Syntax prüfen; bei Fehler Sicherung zurück
    try:
        if art == "python":
            py_compile.compile(pfad, doraise=True)
        else:
            subprocess.run(["bash", "-n", pfad], check=True, capture_output=True)
    except Exception as e:
        shutil.copy2(sicherung, pfad)
        return f"ABBRUCH     {pfad}: Syntaxfehler nach Änderung ({e}); Original wiederhergestellt"
    return f"GEÄNDERT    {pfad} ({len(ersetzungen)} Stellen), Sicherung: {sicherung}"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pruefen", action="store_true", help="nur prüfen, nichts schreiben")
    ap.add_argument("--basis", default=".", help="Projektordner (Standard: aktueller Ordner)")
    args = ap.parse_args()
    fehler = False
    for name, ersetzungen, art in DATEIEN:
        meldung = bearbeite(os.path.join(args.basis, name), ersetzungen, art, args.pruefen)
        print(meldung)
        fehler |= meldung.startswith(("ABBRUCH", "FEHLT"))
    sys.exit(1 if fehler else 0)


if __name__ == "__main__":
    main()
