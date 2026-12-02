#!/usr/bin/env python3
"""
Zusammenfassung mehrerer Stichtage aus ausfaelle_leerfahrten.py
===============================================================

Liest aus einem Ordner alle ausgabe_<datum>.txt (Block "Je Linie") und
ausfaelle_<datum>.csv und erzeugt:

  1. Tagesübersicht: Soll, belastbare Ausfälle, unklare Fälle je Linie
  2. Quoten je Linie über den Zeitraum — einmal über alle Tage, einmal nur
     über Tage mit gutem Empfang (Anteil "unklar" an allen Soll-Fahrten
     unter --max-unklar), damit Empfangslücken die Quote nicht verzerren
  3. Ausfälle je Linie und Stunde (Mo–Fr)
  4. Gleichzeitigkeit: Fallen Ausfälle auf 62/64 häufiger in Stunden, in
     denen auch 68/73 Ausfälle hat? Rein beschreibend, kein Kausalnachweis.

Schreibt außerdem tage.csv und stunden.csv in den Ordner.

Aufruf:
    python3 zusammenfassung.py --dir auswertung
"""

import argparse
import csv
import glob
import os
import re
from collections import defaultdict
from datetime import date

LINIEN = ["62", "64", "68", "73"]
WT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def lies_je_linie(pfad):
    """{'62': (soll, erkannt, belastbar, unklar), ...} und AIS-Meldungen."""
    werte, meldungen = {}, None
    im_block = False
    with open(pfad, encoding="utf-8") as f:
        for z in f:
            m = re.match(r"AIS-Positionsmeldungen am Stichtag\s*:\s*(\d+)", z)
            if m:
                meldungen = int(m.group(1))
            if z.startswith("Je Linie"):
                im_block = True
                continue
            if im_block:
                teile = z.split()
                if len(teile) >= 5 and teile[0].isdigit():
                    werte[teile[0]] = tuple(int(x) for x in teile[1:5])
                elif not z.strip():
                    break
    return werte, meldungen


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="auswertung")
    ap.add_argument("--von", default="0000-00-00", help="erster Tag, z.B. 2026-09-03")
    ap.add_argument("--bis", default="9999-99-99", help="letzter Tag, z.B. 2026-10-04")
    ap.add_argument("--max-unklar", type=float, default=5.0,
                    help="Tage mit mehr als diesem Prozentanteil unklarer "
                         "Fälle gelten als Tage mit schlechtem Empfang")
    args = ap.parse_args()

    tage = {}
    for pfad in sorted(glob.glob(os.path.join(args.dir, "ausgabe_*.txt"))):
        tag = os.path.basename(pfad)[8:18]
        if not args.von <= tag <= args.bis:
            continue
        werte, meldungen = lies_je_linie(pfad)
        if werte:
            tage[tag] = (werte, meldungen)

    if not tage:
        print("Keine auswertbaren Tage gefunden.")
        return

    # ---------------- 1. Tagesübersicht ----------------
    print("=" * 78)
    print(f"ZEITRAUM {min(tage)} bis {max(tage)} — {len(tage)} Tage mit Auswertung")
    print("=" * 78)
    print(f"\n{'Datum':<12}{'Tag':<4}{'AIS':>7}  " +
          "".join(f"{'L' + l + ' Ausf/Soll':>15}" for l in LINIEN) + "  Empfang")
    tage_rows = []
    gut = set()
    for tag, (werte, meld) in sorted(tage.items()):
        wt = WT[date.fromisoformat(tag).weekday()]
        soll_ges = sum(w[0] for w in werte.values())
        unklar_ges = sum(w[3] for w in werte.values())
        anteil_unklar = unklar_ges / soll_ges * 100 if soll_ges else 0
        empfang = "gut" if anteil_unklar <= args.max_unklar else f"lückenhaft ({anteil_unklar:.0f} % unklar)"
        if anteil_unklar <= args.max_unklar and soll_ges:
            gut.add(tag)
        zellen = ""
        for l in LINIEN:
            s, e, b, u = werte.get(l, (0, 0, 0, 0))
            zellen += f"{(f'{b}/{s}' + (f' +{u}?' if u else '')) if s else '–':>15}"
            tage_rows.append({"datum": tag, "wochentag": wt, "linie": l, "soll": s,
                              "erkannt": e, "ausfall_belastbar": b, "unklar": u,
                              "ais_meldungen": meld or "", "empfang": empfang})
        print(f"{tag:<12}{wt:<4}{(meld or 0):>7}  {zellen}  {empfang}")
    print("\n  (Zelle: belastbare Ausfälle / Soll-Fahrten; '+n?' = zusätzlich n unklar wegen Empfangslücke)")

    # ---------------- 2. Quoten ----------------
    def quoten(auswahl):
        summe = defaultdict(lambda: [0, 0, 0])
        for tag in auswahl:
            for l, (s, e, b, u) in tage[tag][0].items():
                summe[l][0] += s
                summe[l][1] += b
                summe[l][2] += u
        return summe

    for titel, auswahl in (("alle Tage", list(tage)),
                           (f"nur Tage mit gutem Empfang (≤ {args.max_unklar:.0f} % unklar)", sorted(gut))):
        q = quoten(auswahl)
        print("\n" + "-" * 78)
        print(f"AUSFALLQUOTE JE LINIE — {titel}, {len(auswahl)} Tage")
        print("-" * 78)
        print(f"{'Linie':<8}{'Soll':>8}{'Ausfälle':>10}{'Quote':>9}{'unklar':>9}{'Spanne bei unklar=Ausfall':>28}")
        for l in LINIEN:
            s, b, u = q[l]
            if not s:
                print(f"{l:<8}{'–':>8}")
                continue
            print(f"{l:<8}{s:>8}{b:>10}{b / s * 100:>8.1f}%{u:>9}"
                  f"{f'{b / s * 100:.1f} – {(b + u) / s * 100:.1f} %':>28}")

    # ---------------- 3. Stunden ----------------
    stunden = defaultdict(lambda: defaultdict(int))     # linie -> stunde -> n
    slot = defaultdict(lambda: defaultdict(int))        # (tag, stunde) -> linie -> n
    halt_aus = defaultdict(int)
    for tag in tage:
        pfad = os.path.join(args.dir, f"ausfaelle_{tag}.csv")
        if not os.path.exists(pfad):
            continue
        if date.fromisoformat(tag).weekday() >= 5:
            continue
        with open(pfad, encoding="utf-8") as f:
            for r in csv.DictReader(f, delimiter=";"):
                if not r["bewertung"].startswith("Ausfall"):
                    continue
                h = int(r["soll_ab"][:2])
                stunden[r["linie"]][h] += 1
                slot[(tag, h)][r["linie"]] += 1
                if "ausgelassen" in r["bewertung"]:
                    halt_aus[r["linie"]] += 1

    print("\n" + "-" * 78)
    print("BELASTBARE AUSFÄLLE JE STUNDE (Mo–Fr, Summe über alle Tage)")
    print("-" * 78)
    std = list(range(5, 24)) + [0]
    print(f"{'Linie':<7}" + "".join(f"{h:>4}" for h in std))
    st_rows = []
    for l in LINIEN:
        print(f"{l:<7}" + "".join(f"{(stunden[l][h] or '.'):>4}" for h in std))
        for h in std:
            st_rows.append({"linie": l, "stunde": h, "ausfaelle": stunden[l][h]})
    if halt_aus:
        print("\n  davon wegen nachweislich ausgelassenem Halt: " +
              ", ".join(f"Linie {l}: {n}" for l, n in sorted(halt_aus.items())))

    # ---------------- 4. Gleichzeitigkeit ----------------
    mit, ohne = [0, 0], [0, 0]    # [stunden, ausfälle 62/64]
    for tag in tage:
        if date.fromisoformat(tag).weekday() >= 5:
            continue
        for h in range(5, 24):
            n_ff = slot[(tag, h)]["62"] + slot[(tag, h)]["64"]
            n_mm = slot[(tag, h)]["68"] + slot[(tag, h)]["73"]
            ziel = mit if n_mm else ohne
            ziel[0] += 1
            ziel[1] += n_ff
    print("\n" + "-" * 78)
    print("GLEICHZEITIGKEIT (Mo–Fr, je Tag und Stunde 5–23 Uhr)")
    print("-" * 78)
    for name, (n_std, n_aus) in (("Stunden MIT Ausfall auf 68/73 ", mit),
                                 ("Stunden OHNE Ausfall auf 68/73", ohne)):
        rate = n_aus / n_std if n_std else 0
        print(f"  {name}: {n_std:>4} Stunden, {n_aus:>3} Ausfälle 62/64 "
              f"→ {rate:.2f} je Stunde")
    print("  Beschreibend, kein Kausalnachweis: Spitzenzeiten treffen alle Linien.\n"
          "  Belastbar sind nur die Einzelketten (Schiff verlässt 62/64 → fährt 68/73)\n"
          "  in den Tagesdateien zusammenhang_<datum>.csv.")

    for name, rows in (("tage.csv", tage_rows), ("stunden.csv", st_rows)):
        with open(os.path.join(args.dir, name), "w", encoding="utf-8", newline="") as f:
            w = csv.DictWriter(f, fieldnames=list(rows[0].keys()), delimiter=";")
            w.writeheader()
            w.writerows(rows)
    print(f"\nGeschrieben: {args.dir}/tage.csv, {args.dir}/stunden.csv")


if __name__ == "__main__":
    main()
