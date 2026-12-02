#!/usr/bin/env python3
"""
flotte_namen_angleichen — Flottenliste und AIS-Datenbank abgleichen
===================================================================
Die Auswertungen arbeiten mit dem Schiffsnamen (positions.ship_name), nicht
mit der MMSI. Der Tracker schreibt für Schiffe aus HADAG_FLEET den Namen aus
dieser Liste. Meldungen aus der Zeit, bevor ein Schiff in der Liste stand
(z.B. aus dem ungefilterten Anfangsbetrieb), tragen dagegen den Namen aus
dem AIS-Signal, etwa "KIRCHDORF" statt "Kirchdorf". Für die Auswertung sind
das zwei verschiedene Schiffe.

Dieses Skript
  1. zeigt je Schiff der Flottenliste, wie viele Meldungen die Datenbank
     hat und unter welchen Namen,
  2. zeigt Schiffe mit vielen Meldungen, die NICHT in der Liste stehen
     (Kandidaten für eine Ergänzung),
  3. setzt mit --schreiben den Namen aller Meldungen einer Flotten-MMSI auf
     den Namen aus der Liste.

Fehlende Positionsdaten lassen sich damit nicht nachholen: Was der Tracker
wegen des MMSI-Filters nie empfangen hat, ist nicht in der Datenbank.

Aufruf (auf dem VPS, in /opt/hadag):
    ./venv/bin/python flotte_namen_angleichen.py              # nur anzeigen
    ./venv/bin/python flotte_namen_angleichen.py --schreiben  # angleichen
"""

from __future__ import annotations

import argparse
import ast
import sqlite3


def lies_flotte(pfad: str) -> dict[str, str]:
    with open(pfad, encoding="utf-8") as f:
        baum = ast.parse(f.read())
    for knoten in ast.walk(baum):
        if isinstance(knoten, ast.Assign) and any(
                isinstance(z, ast.Name) and z.id == "HADAG_FLEET"
                for z in knoten.targets):
            return ast.literal_eval(knoten.value)
    raise SystemExit(f"HADAG_FLEET nicht gefunden in {pfad}")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default="/opt/hadag/hadag_ais.sqlite")
    ap.add_argument("--tracker", default="/opt/hadag/hadag_ais_tracker.py")
    ap.add_argument("--schreiben", action="store_true",
                    help="Namen tatsächlich angleichen (sonst nur anzeigen)")
    args = ap.parse_args()

    flotte = lies_flotte(args.tracker)
    conn = sqlite3.connect(args.db, timeout=30)
    conn.execute("PRAGMA busy_timeout = 30000")   # der Tracker schreibt parallel

    namen: dict[str, list[tuple[str, int, str, str]]] = {}
    for mmsi, name, n, erste, letzte in conn.execute(
            "SELECT mmsi, ship_name, COUNT(*), MIN(ts_utc), MAX(ts_utc) "
            "FROM positions GROUP BY mmsi, ship_name"):
        namen.setdefault(mmsi, []).append((name or "", n, erste[:10], letzte[:10]))

    print(f"Flottenliste: {len(flotte)} Schiffe\n")
    print(f"{'MMSI':<11}{'Schiff':<19}{'Meldungen':>10}  {'erste':<11}{'letzte':<11}Hinweis")
    abweichend = 0
    for mmsi, soll in sorted(flotte.items(), key=lambda x: x[1]):
        eintraege = namen.get(mmsi, [])
        n = sum(e[1] for e in eintraege)
        if not eintraege:
            print(f"{mmsi:<11}{soll:<19}{0:>10}  {'–':<11}{'–':<11}keine Meldung in der Datenbank")
            continue
        erste = min(e[2] for e in eintraege)
        letzte = max(e[3] for e in eintraege)
        andere = [(nm, k) for nm, k, _, _ in eintraege if nm != soll]
        hinweis = ", ".join(f'{k} als "{nm}"' for nm, k in andere)
        abweichend += sum(k for _, k in andere)
        print(f"{mmsi:<11}{soll:<19}{n:>10}  {erste:<11}{letzte:<11}{hinweis}")

    fremd = sorted(((sum(e[1] for e in v), mmsi, v[0][0])
                    for mmsi, v in namen.items() if mmsi not in flotte), reverse=True)
    if fremd:
        print("\nMeldungen von Schiffen außerhalb der Flottenliste (größte zuerst):")
        for n, mmsi, name in fremd[:15]:
            print(f"  {mmsi:<11}{name:<24}{n:>8}")

    if not abweichend:
        print("\nAlle Meldungen der Flotte tragen bereits den Namen aus der Liste.")
    elif not args.schreiben:
        print(f"\n{abweichend} Meldungen tragen einen abweichenden Namen. "
              f"Mit --schreiben angleichen.")
    else:
        geaendert = 0
        for mmsi, soll in flotte.items():
            geaendert += conn.execute(
                "UPDATE positions SET ship_name = ? WHERE mmsi = ? "
                "AND (ship_name IS NULL OR ship_name != ?)",
                (soll, mmsi, soll)).rowcount
            conn.commit()
        print(f"\n{geaendert} Meldungen auf den Namen aus der Flottenliste gesetzt.")
    conn.close()


if __name__ == "__main__":
    main()
