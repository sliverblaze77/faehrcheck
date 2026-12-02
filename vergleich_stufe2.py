#!/usr/bin/env python3
"""
Vorher-nachher-Vergleich der Methodenänderungen Stufe 2
=======================================================
Rechnet ausfaelle_leerfahrten.py für einen Zeitraum in sechs Varianten und
stellt die Ergebnisse je Linie gegenüber:

  alt    alle Änderungen aus (Stand vor dem 20.10.2026)
  nur1   nur Änderung 1 (Linienkorridor, Tracker-Lücke)
  nur2   nur Zeitfenster (seit Stufe 3: −2/+10 min statt halber Takt)
  nur6   nur Änderung 6 (Schiffsnamen über MMSI)
  nur7   nur Änderung 7 (Bezugszeitpunkt Ende Verkehrstag)
  neu    alle Änderungen an (neuer Standard)

Je Variante und Linie: Soll-Fahrten, Ausfallquote, Anteil unklar,
Abweichung zur Variante „alt“ in Prozentpunkten, Zahl der Fahrten mit
geänderter Bewertung, mit geändertem Schiff, und Ist-Fahrten ohne
Soll-Entsprechung (wächst mit Änderung 2, wenn verspätete Fahrten nicht
mehr zugeordnet werden). Nur auswertbare Tage, wenn die Website-Datenbank
eine Tabelle tag_laufzeit hat (sonst alle Tage).

Die Ergebnisse landen unter auswertung_vergleich/<variante>/ und ändern
weder auswertung/ noch die Website.

Laufzeit: je Tag und Variante etwa so lange wie ein nächtlicher Lauf —
für 46 Tage × 6 Varianten mehrere Stunden. Zum Einstieg 1–2 Wochen.

Aufruf (in /opt/hadag, am besten in tmux/screen oder mit nohup):
    nice ./venv/bin/python vergleich_stufe2.py --von 2026-10-05 --bis 2026-10-18
Nur auswerten, ohne neu zu rechnen:
    ./venv/bin/python vergleich_stufe2.py --von 2026-10-05 --bis 2026-10-18 --nur-auswerten
"""

import argparse
import csv
import os
import re
import sqlite3
import subprocess
import sys
from collections import defaultdict
from datetime import date, timedelta

VARIANTEN = {
    "alt":  ["--alt-belastbar", "--toleranz-fest", "--namen-roh", "--bezug-jetzt"],
    "nur1": ["--toleranz-fest", "--namen-roh", "--bezug-jetzt"],
    "nur2": ["--alt-belastbar", "--namen-roh", "--bezug-jetzt"],
    "nur6": ["--alt-belastbar", "--toleranz-fest", "--bezug-jetzt"],
    "nur7": ["--alt-belastbar", "--toleranz-fest", "--namen-roh"],
    "neu":  [],
}
LINIEN = ["62", "64", "68", "73"]


def tage(von, bis):
    t = date.fromisoformat(von)
    while t <= date.fromisoformat(bis):
        yield t.isoformat()
        t += timedelta(days=1)


def rechne(args, variante, tag, out):
    os.makedirs(out, exist_ok=True)
    cmd = [sys.executable, "ausfaelle_leerfahrten.py", "--db", args.db,
           "--fahrplan", *args.fahrplan, "--gtfs-dir", args.gtfs_dir,
           "--linien", args.linien, "--datum", tag, "--out-dir", out,
           *VARIANTEN[variante]]
    with open(os.path.join(out, f"ausgabe_{tag}.txt"), "w", encoding="utf-8") as f:
        r = subprocess.run(cmd, stdout=f, stderr=subprocess.STDOUT)
    return r.returncode == 0


def lies(out, tag):
    p = os.path.join(out, f"abgleich_{tag}.csv")
    if not os.path.exists(p):
        return None, None
    with open(p, encoding="utf-8") as f:
        zeilen = {r["trip_id"]: r for r in csv.DictReader(f, delimiter=";")}
    ohne_soll = None
    pa = os.path.join(out, f"ausgabe_{tag}.txt")
    if os.path.exists(pa):
        m = re.search(r"AIS-Fahrten ohne Soll-Entsprechung\s*:\s*(\d+)",
                      open(pa, encoding="utf-8").read())
        ohne_soll = int(m.group(1)) if m else None
    return zeilen, ohne_soll


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--von", required=True)
    ap.add_argument("--bis", required=True)
    ap.add_argument("--db", default="hadag_ais.sqlite")
    ap.add_argument("--fahrplan", nargs="+",
                    default=["gtfs/faehre_fahrplan.csv", "fahrplan_68.csv"])
    ap.add_argument("--gtfs-dir", default="gtfs")
    ap.add_argument("--linien", default="61,62,64,65,68,72,73,75")
    ap.add_argument("--app-db", default="web/faehrinfo.sqlite")
    ap.add_argument("--ziel", default="auswertung_vergleich")
    ap.add_argument("--varianten", default=",".join(VARIANTEN))
    ap.add_argument("--nur-auswerten", action="store_true")
    args = ap.parse_args()

    varianten = [v for v in args.varianten.split(",") if v in VARIANTEN]
    if "alt" not in varianten:
        varianten.insert(0, "alt")
    alle_tage = list(tage(args.von, args.bis))

    if not args.nur_auswerten:
        for tag in alle_tage:
            for v in varianten:
                ok = rechne(args, v, tag, os.path.join(args.ziel, v))
                print(f"  {tag} {v:<5} {'ok' if ok else 'FEHLER'}", flush=True)

    auswertbar = None
    if os.path.exists(args.app_db):
        conn = sqlite3.connect(f"file:{args.app_db}?mode=ro", uri=True)
        try:
            auswertbar = {d for (d,) in conn.execute(
                "SELECT datum FROM tag_laufzeit WHERE auswertbar = 1")}
        except sqlite3.OperationalError:
            pass
        conn.close()
    basis = [t for t in alle_tage if auswertbar is None or t in auswertbar]

    daten = {v: {} for v in varianten}
    ohne = {v: 0 for v in varianten}
    for v in varianten:
        for t in basis:
            z, o = lies(os.path.join(args.ziel, v), t)
            if z is not None:
                daten[v][t] = z
                ohne[v] += o or 0

    def kennzahlen(v):
        k = defaultdict(lambda: {"soll": 0, "aus": 0, "unklar": 0,
                                 "bew_anders": 0, "schiff_anders": 0})
        for t, zeilen in daten[v].items():
            alt = daten["alt"].get(t, {})
            for tid, r in zeilen.items():
                if r["linie"] not in LINIEN or "Zukunft" in r["bewertung"]:
                    continue
                e = k[r["linie"]]
                e["soll"] += 1
                e["aus"] += r["bewertung"].startswith("Ausfall")
                e["unklar"] += r["bewertung"].startswith("unklar")
                a = alt.get(tid)
                if a is not None:
                    e["bew_anders"] += (a["bewertung"] != r["bewertung"])
                    e["schiff_anders"] += (a["schiff"] != r["schiff"])
        return k

    alt_k = kennzahlen("alt")
    zeilen_csv = []
    print("\n" + "=" * 92)
    print(f"VORHER-NACHHER STUFE 2 — {basis[0] if basis else '–'} bis "
          f"{basis[-1] if basis else '–'}, {len(basis)} "
          f"{'auswertbare ' if auswertbar is not None else ''}Tage")
    print("=" * 92)
    print(f"{'Variante':<9}{'Linie':<7}{'Soll':>7}{'Ausfall':>9}{'Δ pp':>8}"
          f"{'unklar':>9}{'Δ pp':>8}{'Bew. anders':>13}{'Schiff anders':>15}")
    for v in varianten:
        k = kennzahlen(v)
        for l in LINIEN:
            e, a = k[l], alt_k[l]
            if not e["soll"]:
                continue
            q = 100 * e["aus"] / e["soll"]
            u = 100 * e["unklar"] / e["soll"]
            qa = 100 * a["aus"] / a["soll"] if a["soll"] else 0
            ua = 100 * a["unklar"] / a["soll"] if a["soll"] else 0
            print(f"{v:<9}{l:<7}{e['soll']:>7}{q:>8.1f}%{q - qa:>+8.1f}"
                  f"{u:>8.1f}%{u - ua:>+8.1f}{e['bew_anders']:>13}{e['schiff_anders']:>15}")
            zeilen_csv.append({"variante": v, "linie": l, "soll": e["soll"],
                               "ausfall_pct": round(q, 2), "delta_pp": round(q - qa, 2),
                               "unklar_pct": round(u, 2), "delta_unklar_pp": round(u - ua, 2),
                               "bewertung_anders": e["bew_anders"],
                               "schiff_anders": e["schiff_anders"]})
        print(f"{'':<9}{'':<7}Ist-Fahrten ohne Soll (alle Linien): {ohne[v]}")
    if zeilen_csv:
        p = os.path.join(args.ziel, "vergleich_stufe2.csv")
        with open(p, "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(zeilen_csv[0]), delimiter=";")
            w.writeheader()
            w.writerows(zeilen_csv)
        print(f"\nGeschrieben: {p}")
    print("Δ pp = Abweichung zur Variante „alt“ in Prozentpunkten. Steigt bei nur2 die "
          "Zahl der Ist-Fahrten ohne Soll deutlich, werden verspätete Fahrten zu Ausfällen.")


if __name__ == "__main__":
    main()
