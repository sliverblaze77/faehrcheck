#!/usr/bin/env python3
"""
vergleich_lokal.py — Vorher-nachher: nur aisstream gegen aisstream + lokal
=========================================================================
Rechnet ausfaelle_leerfahrten.py und pendel_68.py für einen Zeitraum
zweimal:

  aisstream    --tabelle positions             (heutiger Stand der Website)
  kombiniert   --tabelle positions_kombiniert  (mit lokalem Empfänger)

und stellt je Linie gegenüber: Soll-Fahrten, Ausfallquote (belastbar),
Anteil unklar, Unterschied in Prozentpunkten und wie viele Fahrten ihre
Bewertung wechseln (z. B. „unklar“ -> „gefahren“). Dazu der Fehlbestand
der 68-Zählung.

Nur auswertbare Tage, wenn die Website-Datenbank eine Tabelle tag_laufzeit
hat (sonst alle Tage). Die Ergebnisse landen unter
auswertung_vergleich_lokal/<variante>/ und ändern weder auswertung/ noch
die Website.

Mit --halte-alt rechnen beide Varianten mit der Halteerkennung bis
Stufe 3 (docs/STUFE4_METHODIK.md); --ziel trennt die Ergebnisse.

Aufruf (in /opt/hadag, am besten in tmux oder mit nohup):
    nice ./venv/bin/python vergleich_lokal.py --von 2026-11-02 --bis 2026-11-15
Nur auswerten, ohne neu zu rechnen:
    ./venv/bin/python vergleich_lokal.py --von 2026-11-02 --bis 2026-11-15 --nur-auswerten
"""

import argparse
import csv
import os
import sqlite3
import subprocess
import sys
from collections import Counter, defaultdict
from datetime import date, timedelta

VARIANTEN = {"aisstream": "positions", "kombiniert": "positions_kombiniert"}
LINIEN = ["62", "64", "68", "73"]


def tage(von, bis):
    t = date.fromisoformat(von)
    while t <= date.fromisoformat(bis):
        yield t.isoformat()
        t += timedelta(days=1)


def rechne(args, variante, tag, out):
    cmd = [sys.executable, "ausfaelle_leerfahrten.py", "--db", args.db,
           "--fahrplan", *args.fahrplan, "--gtfs-dir", args.gtfs_dir,
           "--linien", args.linien, "--datum", tag, "--out-dir", out,
           "--tabelle", VARIANTEN[variante]]
    if args.halte_alt:
        cmd.append("--halte-alt")
    with open(os.path.join(out, f"ausgabe_{tag}.txt"), "w", encoding="utf-8") as f:
        return subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT).returncode == 0


def rechne_pendel(args, variante, out):
    ziel = os.path.join(out, "pendel_68.csv")
    cmd = [sys.executable, "pendel_68.py", "--db", args.db,
           "--fahrplan", args.fahrplan_68, "--von", args.von, "--bis", args.bis,
           "--auswertung-dir", out, "--out", ziel, "--tabelle", VARIANTEN[variante]]
    with open(os.path.join(out, "pendel_68.txt"), "w", encoding="utf-8") as f:
        subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT)
    return ziel


def lies_abgleich(out, tag):
    p = os.path.join(out, f"abgleich_{tag}.csv")
    if not os.path.exists(p):
        return None
    with open(p, encoding="utf-8") as f:
        return {r["trip_id"] + "|" + r["soll_ab"]: r for r in csv.DictReader(f, delimiter=";")}


def lies_pendel(pfad, basis):
    if not os.path.exists(pfad):
        return None
    soll = fehl = 0
    with open(pfad, encoding="utf-8") as f:
        for r in csv.DictReader(f, delimiter=";"):
            if r["datum"] in basis:
                soll += int(r["soll"])
                fehl += int(r["fehlbestand"])
    return soll, fehl


def klasse(bewertung):
    if bewertung.startswith("Ausfall"):
        return "Ausfall"
    if bewertung.startswith("unklar"):
        return "unklar"
    return "gefahren"


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--von", required=True)
    ap.add_argument("--bis", required=True)
    ap.add_argument("--db", default="hadag_ais.sqlite")
    ap.add_argument("--fahrplan", nargs="+", default=["gtfs/faehre_fahrplan.csv", "fahrplan_68.csv"])
    ap.add_argument("--fahrplan-68", default="fahrplan_68.csv")
    ap.add_argument("--gtfs-dir", default="gtfs")
    ap.add_argument("--linien", default="61,62,64,65,68,72,73,75")
    ap.add_argument("--app-db", default="web/faehrinfo.sqlite")
    ap.add_argument("--ziel", default="auswertung_vergleich_lokal")
    ap.add_argument("--nur-auswerten", action="store_true")
    ap.add_argument("--halte-alt", action="store_true",
                    help="Halteerkennung bis Stufe 3 (an ausfaelle_leerfahrten.py durchgereicht)")
    args = ap.parse_args()

    alle_tage = list(tage(args.von, args.bis))
    pendel = {}
    for v in VARIANTEN:
        out = os.path.join(args.ziel, v)
        os.makedirs(out, exist_ok=True)
        if not args.nur_auswerten:
            for t in alle_tage:
                ok = rechne(args, v, t, out)
                print(f"  {v:<11}{t}  {'ok' if ok else 'FEHLER, siehe ' + out + '/ausgabe_' + t + '.txt'}",
                      flush=True)
            pendel[v] = rechne_pendel(args, v, out)
        else:
            pendel[v] = os.path.join(out, "pendel_68.csv")

    auswertbar = None
    if os.path.exists(args.app_db):
        conn = sqlite3.connect(f"file:{args.app_db}?mode=ro", uri=True)
        try:
            auswertbar = {r[0] for r in conn.execute(
                "SELECT datum FROM tag_laufzeit WHERE auswertbar = 1")}
        except sqlite3.OperationalError:
            pass
        conn.close()
    basis = [t for t in alle_tage if auswertbar is None or t in auswertbar]

    daten = {v: {} for v in VARIANTEN}
    for v in VARIANTEN:
        for t in basis:
            z = lies_abgleich(os.path.join(args.ziel, v), t)
            if z is not None:
                daten[v][t] = z
    gemeinsam = sorted(set(daten["aisstream"]) & set(daten["kombiniert"]))

    k = {v: defaultdict(Counter) for v in VARIANTEN}
    wechsel = defaultdict(Counter)
    for t in gemeinsam:
        for v in VARIANTEN:
            for r in daten[v][t].values():
                if r["linie"] in LINIEN and "Zukunft" not in r["bewertung"]:
                    k[v][r["linie"]]["soll"] += 1
                    k[v][r["linie"]][klasse(r["bewertung"])] += 1
        for key, a in daten["aisstream"][t].items():
            b = daten["kombiniert"][t].get(key)
            if b is None or a["linie"] not in LINIEN:
                continue
            ka, kb = klasse(a["bewertung"]), klasse(b["bewertung"])
            if ka != kb:
                wechsel[a["linie"]][f"{ka} -> {kb}"] += 1

    print("\n" + "=" * 86)
    print(f"VORHER-NACHHER LOKALER EMPFÄNGER — {gemeinsam[0] if gemeinsam else '–'} bis "
          f"{gemeinsam[-1] if gemeinsam else '–'}, {len(gemeinsam)} "
          f"{'auswertbare ' if auswertbar is not None else ''}Tage")
    print("=" * 86)
    print(f"{'Linie':<7}{'Soll':>7}{'Ausfall alt':>13}{'neu':>8}{'Δ pp':>8}"
          f"{'unklar alt':>12}{'neu':>8}{'Δ pp':>8}  Bewertung gewechselt")
    zeilen = []
    for lin in LINIEN:
        a, b = k["aisstream"][lin], k["kombiniert"][lin]
        if not a["soll"]:
            continue
        qa, qb = a["Ausfall"] / a["soll"] * 100, b["Ausfall"] / b["soll"] * 100
        ua, ub = a["unklar"] / a["soll"] * 100, b["unklar"] / b["soll"] * 100
        w = ", ".join(f"{n}× {x}" for x, n in wechsel[lin].most_common())
        print(f"{lin:<7}{a['soll']:>7}{qa:>12.1f}%{qb:>7.1f}%{qb - qa:>+8.1f}"
              f"{ua:>11.1f}%{ub:>7.1f}%{ub - ua:>+8.1f}  {w or '–'}")
        zeilen.append({"linie": lin, "soll": a["soll"],
                       "ausfall_aisstream_pct": round(qa, 2), "ausfall_kombiniert_pct": round(qb, 2),
                       "unklar_aisstream_pct": round(ua, 2), "unklar_kombiniert_pct": round(ub, 2),
                       "wechsel": w})

    p = {v: lies_pendel(pendel[v], set(gemeinsam)) for v in VARIANTEN}
    if all(p.values()):
        (sa, fa), (sb, fb) = p["aisstream"], p["kombiniert"]
        if sa:
            print(f"\n68-Zählung (Untergrenze): Fehlbestand {fa} von {sa} "
                  f"({fa / sa * 100:.1f} %) -> {fb} von {sb} ({fb / sb * 100:.1f} %)")

    print("\nLesart: Wechsel „unklar -> gefahren“ und „Ausfall -> gefahren“ sind Fahrten,")
    print("die aisstream nicht gesehen hat. „unklar -> Ausfall“ heißt: Mit mehr Empfang")
    print("ist der Ausfall jetzt belegbar. „gefahren -> Ausfall/unklar“ sollte selten sein;")
    print("viele solcher Fälle bitte melden.")

    ziel = os.path.join(args.ziel, "vergleich.csv")
    if zeilen:
        with open(ziel, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(zeilen[0]), delimiter=";")
            w.writeheader()
            w.writerows(zeilen)
        print(f"\nGeschrieben: {ziel}")


if __name__ == "__main__":
    main()
