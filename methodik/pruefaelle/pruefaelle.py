#!/usr/bin/env python3
"""
pruefaelle — bekannte Einzelfahrten gegen die Auswertung prüfen
================================================================
Jede Zeile in pruefaelle.csv beschreibt eine Fahrt, deren Ergebnis bekannt
ist (etwa eine beobachtete ausgefallene Fähre): Datum, Linie, Abfahrtshalt
und Uhrzeit laut Fahrplan an diesem Halt, Fahrtrichtung (ein späterer Halt)
und das erwartete Ergebnis.

Das Skript sucht die Fahrt im Soll-Fahrplan — die Uhrzeit darf auch die
eines Zwischenhalts sein (z. B. 62 ab Neumühlen 21:01) — und liest ihren
Status aus abgleich_<datum>.csv, die Belege aus ausfaelle_<datum>.csv.
Ergebnis je Fall: stimmt / weicht ab / nicht gefunden. Rückgabewert 1, wenn
ein Fall abweicht oder fehlt; so lässt es sich nach jeder Methodenänderung
als Regressionstest laufen lassen.

Aufruf auf dem Server (nach nacht_auswertung.sh):
    cd /opt/hadag
    ./venv/bin/python methodik/pruefaelle/pruefaelle.py \\
        --fahrplan gtfs/faehre_fahrplan.csv fahrplan_68.csv \\
        --auswertung auswertung

Für einen Prüffall ohne Tagesdateien vorher den Tag rechnen:
    ./venv/bin/python ausfaelle_leerfahrten.py --datum 2026-10-16 \\
        --fahrplan gtfs/faehre_fahrplan.csv fahrplan_68.csv --gtfs-dir gtfs \\
        --linien 62,64 --out-dir auswertung

--umfeld 20 zeigt zusätzlich alle Soll-Fahrten der Linie ±20 min.
--markdown datei.md schreibt das Ergebnis als Tabelle (für ERGEBNIS.md).
"""

from __future__ import annotations

import argparse
import csv
import os
import sys
from collections import defaultdict
from pathlib import Path

WURZEL = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(WURZEL))
from ausfaelle_leerfahrten import canon, norm_stop  # noqa: E402

STATUS_TEXT = {"gefahren": "gefahren", "ausgefallen": "ausgefallen",
               "unbekannt": "unklar", "zu_frueh": "zu früh abgelegt"}


def halt(raw: str) -> str | None:
    return canon(norm_stop(raw))


def minuten(hhmm: str) -> int:
    h, m = hhmm.split(":")[:2]
    return int(h) * 60 + int(m)


def lade_fahrplan(pfade: list[str]) -> dict[str, list[dict]]:
    """trip_id -> Halte (sortiert), je Halt kanonischer Name und Minuten."""
    trips: dict[str, list[dict]] = defaultdict(list)
    for p in pfade:
        with open(p, encoding="utf-8-sig", newline="") as f:
            for r in csv.DictReader(f):
                trips[r["trip_id"]].append({
                    "linie": r["linie"], "seq": int(r["stop_sequence"]),
                    "halt": halt(r["haltestelle"]),
                    "ab": minuten(r["abfahrt"] or r["ankunft"]),
                })
    for t in trips.values():
        t.sort(key=lambda h: h["seq"])
    return trips


def kandidaten(trips, linie: str, ab_halt: str, ab_zeit: str, nach: str) -> set[str]:
    """Trip-IDs der Linie, die ab_halt zur Zeit ab_zeit verlassen und danach
    nach anlaufen. Zeiten nach Mitternacht (GTFS 24:xx) werden mitgeprüft."""
    ziel_min = {minuten(ab_zeit), minuten(ab_zeit) + 24 * 60}
    ab_halt, nach = canon(ab_halt), canon(nach)
    gefunden = set()
    for tid, halte in trips.items():
        if not halte or halte[0]["linie"] != linie:
            continue
        for i, h in enumerate(halte):
            if h["halt"] == ab_halt and h["ab"] in ziel_min and \
                    any(x["halt"] == nach for x in halte[i + 1:]):
                gefunden.add(tid)
                break
    return gefunden


def lies_csv(pfad: Path) -> list[dict]:
    if not pfad.exists():
        return []
    with open(pfad, encoding="utf-8-sig", newline="") as f:
        return list(csv.DictReader(f, delimiter=";"))


def uhrzeit(iso: str) -> str:
    return iso[11:16] if iso and len(iso) >= 16 else ""


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n")[1])
    ap.add_argument("--faelle", default=str(Path(__file__).with_name("pruefaelle.csv")))
    ap.add_argument("--fahrplan", nargs="+",
                    default=["gtfs/faehre_fahrplan.csv", "fahrplan_68.csv"])
    ap.add_argument("--auswertung", default="auswertung",
                    help="Ordner mit abgleich_<datum>.csv / ausfaelle_<datum>.csv")
    ap.add_argument("--umfeld", type=int, default=0,
                    help="Soll-Fahrten der Linie ±N min mit ausgeben")
    ap.add_argument("--markdown", default=None, help="Ergebnis als Markdown-Tabelle")
    args = ap.parse_args()

    trips = lade_fahrplan(args.fahrplan)
    aus = Path(args.auswertung)
    with open(args.faelle, encoding="utf-8-sig", newline="") as f:
        faelle = list(csv.DictReader(f, delimiter=";"))

    zeilen = []
    fehler = 0
    for fall in faelle:
        d = fall["datum"]
        abgl = lies_csv(aus / f"abgleich_{d}.csv")
        belege = {r.get("trip_id"): r for r in lies_csv(aus / f"ausfaelle_{d}.csv")}
        tids = kandidaten(trips, fall["linie"], fall["ab_halt"], fall["ab_zeit"], fall["nach"])
        treffer = [r for r in abgl if r["trip_id"] in tids and r["linie"] == fall["linie"]]

        z = {"fall": fall["fall"], "datum": d, "linie": fall["linie"],
             "fahrt": f'{fall["ab_halt"]} {fall["ab_zeit"]} → {fall["nach"]}',
             "erwartet": STATUS_TEXT.get(fall["erwartet"], fall["erwartet"]),
             "start": "", "status": "", "bewertung": "", "ist": "", "belege": "",
             "ergebnis": ""}
        if not abgl:
            z["ergebnis"] = "keine Auswertung für den Tag"
        elif len(treffer) != 1:
            z["ergebnis"] = ("Fahrt nicht im Fahrplan des Tages" if not treffer
                             else f"{len(treffer)} Fahrten passen — Fall genauer angeben")
        else:
            r = treffer[0]
            z["start"] = f'{r["von"]} {uhrzeit(r["soll_ab"])}'
            z["status"] = STATUS_TEXT.get(r["status"], r["status"])
            z["bewertung"] = r["bewertung"]
            if r.get("ist_ab"):
                z["ist"] = f'{uhrzeit(r["ist_ab"])} {r.get("schiff", "")}'.strip()
            b = belege.get(r["trip_id"])
            if b:
                z["belege"] = (f'{b.get("ais_meldungen_im_fenster", "?")} Flotte / '
                               f'{b.get("meldungen_im_korridor", "?")} Korridor')
            z["ergebnis"] = "stimmt" if r["status"] == fall["erwartet"] else "weicht ab"
        if z["ergebnis"] != "stimmt":
            fehler += 1
        zeilen.append(z)

        if args.umfeld and treffer:
            t0 = minuten(uhrzeit(treffer[0]["soll_ab"]))
            z["umfeld"] = [r for r in abgl if r["linie"] == fall["linie"]
                           and abs(minuten(uhrzeit(r["soll_ab"])) - t0) <= args.umfeld]

    # --- Ausgabe ----------------------------------------------------------
    for z in zeilen:
        print(f'Fall {z["fall"]:>2}  {z["datum"]}  {z["linie"]}  {z["fahrt"]}')
        if z["start"]:
            print(f'         Fahrplanfahrt ab {z["start"]}: {z["status"]}'
                  f' ({z["bewertung"]})' + (f', Ist {z["ist"]}' if z["ist"] else "")
                  + (f', AIS-Meldungen ±15 min: {z["belege"]}' if z["belege"] else ""))
        print(f'         erwartet {z["erwartet"]} → {z["ergebnis"].upper()}')
        for r in z.get("umfeld", []):
            print(f'           {uhrzeit(r["soll_ab"])} {r["von"]:>16} → {r["nach"]:<16}'
                  f' {STATUS_TEXT.get(r["status"], r["status"]):<16} {r.get("schiff", "")}')
    print(f"\n{len(zeilen) - fehler} von {len(zeilen)} Prüffällen stimmen.")

    if args.markdown:
        with open(args.markdown, "w", encoding="utf-8") as f:
            f.write("| Fall | Datum | Linie | Fahrt (laut Prüffall) | Fahrplanfahrt ab | "
                    "Ergebnis der Methode | AIS-Meldungen ±15 min | erwartet | Abgleich |\n")
            f.write("| ---: | --- | --- | --- | --- | --- | --- | --- | --- |\n")
            for z in zeilen:
                erg = z["bewertung"] or z["status"]
                if z["ist"]:
                    erg += f' (Ist {z["ist"]})'
                f.write(f'| {z["fall"]} | {z["datum"]} | {z["linie"]} | {z["fahrt"]} | '
                        f'{z["start"]} | {erg} | {z["belege"]} | {z["erwartet"]} | '
                        f'{"✓ stimmt" if z["ergebnis"] == "stimmt" else "✗ " + z["ergebnis"]} |\n')
    return 1 if fehler else 0


if __name__ == "__main__":
    sys.exit(main())
