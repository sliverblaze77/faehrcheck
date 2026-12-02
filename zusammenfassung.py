#!/usr/bin/env python3
"""
Zusammenfassung mehrerer Stichtage aus ausfaelle_leerfahrten.py
===============================================================

Liest aus einem Ordner alle ausgabe_<datum>.txt (Block "Je Linie") und
ausfaelle_<datum>.csv und erzeugt:

  1. Tagesübersicht: Soll, belastbare Ausfälle, unklare Fälle je Linie,
     dazu die Tracker-Laufzeit und ob der Tag auswertbar ist
  2. Quoten je Linie über den Zeitraum — einmal über alle Tage, einmal nur
     über auswertbare Tage, jeweils mit 95-%-Intervall (Tages-Bootstrap)
  3. Ausfälle je Linie und Stunde (Mo–Fr, auswertbare Tage)
  4. Gleichzeitigkeit: Fallen Ausfälle auf 62/64 häufiger in Stunden, in
     denen auch 68/73 Ausfälle hat? Rein beschreibend, kein Kausalnachweis.

Stufe 2 (Briefing 20.10.2026, freigegeben):
  4  „Tag mit gutem Empfang“ (höchstens 5 % unklar) ersetzt durch das
     F0-Kriterium: Tracker-Laufzeit im Betriebsfenster 5–24 Uhr mindestens
     95 %, Tracker-Ausfall = flottenweite Stille über 30 Minuten. Die
     Laufzeit kommt aus der Tabelle tag_laufzeit der Website-Datenbank
     (quoten_berechnen.py); fehlt ein Tag dort, wird sie aus der
     Tracker-Datenbank berechnet. Alte Logik: --alt-empfang
  5  Quoten mit 95-%-Konfidenzintervall, Tages-Bootstrap wie auf der
     Website (2.000 Ziehungen, Seed 20261020).

Schreibt außerdem tage.csv und stunden.csv in den Ordner.

Aufruf (in /opt/hadag):
    ./venv/bin/python zusammenfassung.py --dir auswertung
"""

import argparse
import csv
import glob
import os
import re
import sqlite3
import sys
from collections import defaultdict
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "web"))
import quoten_berechnen as qb   # noqa: E402  F0-Kriterium und Bootstrap an einer Stelle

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


def laufzeiten(tage, app_db, tracker_db):
    """{datum: Laufzeit 0..1} — aus tag_laufzeit, sonst aus der Tracker-DB."""
    erg = {}
    if app_db and os.path.exists(app_db):
        conn = sqlite3.connect(f"file:{app_db}?mode=ro", uri=True)
        try:
            erg = dict(conn.execute("SELECT datum, laufzeit FROM tag_laufzeit"))
        except sqlite3.OperationalError:
            pass
        conn.close()
    fehlt = [t for t in tage if t not in erg]
    if fehlt and tracker_db and os.path.exists(tracker_db):
        tconn = sqlite3.connect(f"file:{tracker_db}?mode=ro", uri=True, timeout=30)
        for t in fehlt:
            erg[t] = qb.laufzeit_tag(tconn, date.fromisoformat(t))["laufzeit"]
        tconn.close()
    return erg


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--dir", default="auswertung")
    ap.add_argument("--von", default="0000-00-00", help="erster Tag, z.B. 2026-09-03")
    ap.add_argument("--bis", default="9999-99-99", help="letzter Tag, z.B. 2026-10-04")
    ap.add_argument("--app-db", default="web/faehrinfo.sqlite",
                    help="Website-Datenbank mit tag_laufzeit")
    ap.add_argument("--db", default="hadag_ais.sqlite",
                    help="Tracker-Datenbank (für Tage ohne tag_laufzeit)")
    ap.add_argument("--alt-empfang", action="store_true",
                    help="alte Abgrenzung: gut = höchstens --max-unklar %% unklar")
    ap.add_argument("--max-unklar", type=float, default=5.0,
                    help="nur mit --alt-empfang")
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

    lz = {} if args.alt_empfang else laufzeiten(list(tage), args.app_db, args.db)
    ausgenommen = qb.AUSGENOMMEN

    # ---------------- 1. Tagesübersicht ----------------
    print("=" * 78)
    print(f"ZEITRAUM {min(tage)} bis {max(tage)} — {len(tage)} Tage mit Auswertung")
    print("=" * 78)
    print(f"\n{'Datum':<12}{'Tag':<4}{'AIS':>7}  " +
          "".join(f"{'L' + l + ' Ausf/Soll':>15}" for l in LINIEN) + "  Datenbasis")
    tage_rows = []
    gut = set()
    for tag, (werte, meld) in sorted(tage.items()):
        wt = WT[date.fromisoformat(tag).weekday()]
        soll_ges = sum(w[0] for w in werte.values())
        unklar_ges = sum(w[3] for w in werte.values())
        anteil_unklar = unklar_ges / soll_ges * 100 if soll_ges else 0
        if args.alt_empfang:
            ok = anteil_unklar <= args.max_unklar and soll_ges
            empfang = "gut" if ok else f"lückenhaft ({anteil_unklar:.0f} % unklar)"
        else:
            l_ = lz.get(tag)
            if tag in ausgenommen:
                ok, empfang = False, f"ausgenommen ({ausgenommen[tag]})"
            elif l_ is None:
                ok, empfang = False, "Laufzeit unbekannt"
            else:
                ok = l_ >= qb.MIN_LAUFZEIT and soll_ges
                empfang = (f"auswertbar ({l_ * 100:.1f} %)" if ok
                           else f"nicht auswertbar ({l_ * 100:.1f} % Laufzeit)")
        if ok:
            gut.add(tag)
        zellen = ""
        for l in LINIEN:
            s, e, b, u = werte.get(l, (0, 0, 0, 0))
            zellen += f"{(f'{b}/{s}' + (f' +{u}?' if u else '')) if s else '–':>15}"
            tage_rows.append({"datum": tag, "wochentag": wt, "linie": l, "soll": s,
                              "erkannt": e, "ausfall_belastbar": b, "unklar": u,
                              "ais_meldungen": meld or "",
                              "laufzeit": "" if tag not in lz else round(lz[tag], 4),
                              "auswertbar": int(tag in gut), "empfang": empfang})
        print(f"{tag:<12}{wt:<4}{(meld or 0):>7}  {zellen}  {empfang}")
    print("\n  (Zelle: belastbare Ausfälle / Soll-Fahrten; '+n?' = zusätzlich n unklar)")

    # ---------------- 2. Quoten mit Intervall ----------------
    fmt = lambda x: "–" if x is None else f"{x:.1f}"
    titel_gut = (f"nur Tage mit gutem Empfang (≤ {args.max_unklar:.0f} % unklar)"
                 if args.alt_empfang else
                 f"nur auswertbare Tage (Tracker-Laufzeit ≥ {qb.MIN_LAUFZEIT * 100:.0f} %)")
    for titel, auswahl in (("alle Tage", sorted(tage)), (titel_gut, sorted(gut))):
        print("\n" + "-" * 78)
        print(f"AUSFALLQUOTE JE LINIE — {titel}, {len(auswahl)} Tage")
        print("-" * 78)
        print(f"{'Linie':<8}{'Tage':>5}{'Soll':>8}{'Quote':>8}{'95-%-Intervall':>18}"
              f"{'bis unklar=Ausfall':>21}")
        for l in LINIEN:
            je_tag = [tage[t][0][l] for t in auswahl if tage[t][0].get(l, (0,))[0]]
            if not je_tag:
                print(f"{l:<8}{'–':>5}")
                continue
            paare = [(b, s) for s, _e, b, _u in je_tag]
            s_sum = sum(s for s, *_ in je_tag)
            quote = qb.verhaeltnis(paare)
            ku, ko = qb.bootstrap(paare, qb.verhaeltnis) if len(je_tag) >= 5 else (None, None)
            bis = 100 * sum(b + u for _s, _e, b, u in je_tag) / s_sum
            print(f"{l:<8}{len(je_tag):>5}{s_sum:>8}{fmt(quote):>7}%"
                  f"{(f'{fmt(ku)} – {fmt(ko)} %' if ku is not None else '–'):>18}"
                  f"{fmt(bis) + ' %':>21}")
        print("  Intervall: Tages-Bootstrap (2.000 Ziehungen, Seed 20261020); "
              "unter 5 Tagen keines.")

    # ---------------- 3. Stunden ----------------
    stunden = defaultdict(lambda: defaultdict(int))     # linie -> stunde -> n
    slot = defaultdict(lambda: defaultdict(int))        # (tag, stunde) -> linie -> n
    halt_aus = defaultdict(int)
    basis = sorted(gut)
    for tag in basis:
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
    print(f"BELASTBARE AUSFÄLLE JE STUNDE (Mo–Fr, Summe über {len(basis)} "
          f"{'gute' if args.alt_empfang else 'auswertbare'} Tage)")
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
    for tag in basis:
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
