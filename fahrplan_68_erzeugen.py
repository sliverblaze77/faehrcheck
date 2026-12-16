#!/usr/bin/env python3
"""
Soll-Fahrplan Linie 68 (Teufelsbrück <-> Airbus) aus dem HVV-Linienfahrplan
===========================================================================

Linie 68 fehlt im HVV-GTFS. Dieses Skript schreibt den Fahrplan aus den auf
hvv.de verlinkten Linienfahrplänen F68 im Format von faehre_fahrplan.csv,
damit ausfaelle_leerfahrten.py ihn wie jede andere Linie verarbeiten kann.

Mehrere Aushänge stehen nebeneinander in PERIODEN. Jede Periode bekommt eine
eigene service_id (68_MOFR_<von>_<bis>); ausfaelle_leerfahrten.py wertet
jede Fahrt nur Mo–Fr innerhalb ihrer Gültigkeit. So bleiben Auswertungen
zurückliegender Tage richtig, wenn ein neuer Aushang dazukommt.
Neuer Aushang: neue Periode anhängen, alte stehen lassen.

Taktangaben im Aushang ("7/8 Min", "15 Min", "30 Min") stehen zwischen zwei
ausgeschriebenen Abfahrten und werden hier aufgefüllt. "7/8" heißt
abwechselnd +7 und +8 Minuten, so dass die nächste ausgeschriebene Zeit genau
getroffen wird. Ob der Takt mit 7 oder 8 beginnt, ist dem Aushang nicht zu
entnehmen; für den Abgleich mit ±Toleranz ist das unerheblich. Aufgefüllte
Fahrten tragen in der trip_id den Zusatz "_takt" und bekommen 7 Minuten
Fahrzeit. Ausgeschriebene Fahrten übernehmen die Ankunftszeit des Aushangs.

trip_ids müssen über alle Perioden eindeutig sein (lies_fahrplan() fasst
Zeilen nach trip_id zusammen). Die Sommerperiode behält die bisherigen IDs
(68_T_0525), spätere Perioden tragen ihr Kürzel (68_W26_T_0519).

Aufruf:
    python3 fahrplan_68_erzeugen.py            -> fahrplan_68.csv
"""

import csv
from datetime import date

T, A = "Teufelsbrück", "Airbus (Schiffsanleger)"

# Je Richtung: Liste von (ab, an) wie im Aushang; ("takt", "7/8"|"15"|"30")
# markiert eine Taktlücke zwischen dem vorherigen und dem nächsten Eintrag.

# --- Sommer 2026: 30.03.2026–01.11.2026 -----------------------------------
SOMMER26_T_NACH_A = [
    ("5.25", "5.32"), ("5.33", "5.40"), ("5.39", "5.46"), ("5.45", "5.52"),
    ("5.55", "6.02"), ("6.04", "6.11"), ("takt", "7/8"),
    ("9.04", "9.11"), ("9.08", "9.15"), ("9.22", "9.29"), ("12.40", "12.47"),
    ("13.04", "13.11"), ("13.34", "13.41"), ("13.49", "13.56"),
    ("14.04", "14.11"), ("14.13", "14.20"), ("14.24", "14.31"),
    ("14.31", "14.38"), ("14.39", "14.46"), ("14.47", "14.54"),
    ("14.54", "15.01"), ("takt", "7/8"),
    ("16.39", "16.46"), ("16.47", "16.54"), ("16.54", "17.01"),
    ("17.01", "17.08"), ("17.09", "17.16"),
    ("17.17", "17.24"), ("17.24", "17.31"), ("17.31", "17.38"),
    ("17.39", "17.46"), ("17.47", "17.54"), ("17.54", "18.01"),
    ("18.04", "18.11"), ("18.09", "18.16"), ("18.34", "18.41"),
    ("19.04", "19.11"), ("19.34", "19.41"), ("19.52", "19.59"),
    ("20.34", "20.41"), ("21.04", "21.11"), ("21.22", "21.29"),
    ("21.37", "21.44"), ("21.57", "22.04"),
]
SOMMER26_A_NACH_T = [
    ("5.42", "5.49"), ("5.48", "5.55"), ("5.53", "6.00"), ("6.03", "6.10"),
    ("6.13", "6.20"), ("takt", "7/8"),
    ("9.13", "9.20"), ("9.17", "9.24"), ("9.31", "9.38"), ("12.30", "12.37"),
    ("12.51", "12.58"), ("13.19", "13.26"), ("takt", "15"),
    ("14.04", "14.11"), ("14.15", "14.22"), ("14.22", "14.29"),
    ("14.30", "14.37"), ("14.38", "14.45"), ("14.45", "14.52"),
    ("takt", "7/8"),
    ("16.30", "16.37"), ("16.38", "16.45"), ("16.45", "16.52"),
    ("16.52", "16.59"), ("17.00", "17.07"), ("17.08", "17.15"),
    ("17.15", "17.22"),
    ("17.22", "17.29"), ("17.30", "17.37"), ("17.38", "17.45"),
    ("17.45", "17.52"), ("17.52", "17.59"), ("18.00", "18.07"),
    ("18.07", "18.14"), ("18.15", "18.22"), ("18.20", "18.27"),
    ("18.45", "18.52"), ("takt", "30"),
    ("21.15", "21.22"), ("21.30", "21.37"), ("21.50", "21.57"),
    ("22.10", "22.17"),
]

# --- Winter 2026: 02.11.2026–11.12.2026 -----------------------------------
# Morgens bis 9.10 im 7-Minuten-Takt ausgeschrieben (keine Taktlücke mehr).
WINTER26_T_NACH_A = [
    ("5.19", "5.26"), ("5.26", "5.33"), ("5.33", "5.40"), ("5.40", "5.47"),
    ("5.47", "5.54"), ("5.54", "6.01"), ("6.01", "6.08"), ("6.08", "6.15"),
    ("6.15", "6.22"), ("6.22", "6.29"), ("6.29", "6.36"), ("6.36", "6.43"),
    ("6.43", "6.50"), ("6.50", "6.57"), ("6.57", "7.04"), ("7.04", "7.11"),
    ("7.11", "7.18"), ("7.18", "7.25"), ("7.25", "7.32"), ("7.32", "7.39"),
    ("7.39", "7.46"), ("7.46", "7.53"), ("7.53", "8.00"), ("8.00", "8.07"),
    ("8.07", "8.14"), ("8.14", "8.21"), ("8.21", "8.28"),
    ("8.28", "8.35"), ("8.35", "8.42"), ("8.42", "8.49"), ("8.49", "8.56"),
    ("8.56", "9.03"), ("9.03", "9.10"), ("9.10", "9.17"), ("9.22", "9.29"),
    ("12.40", "12.47"), ("13.04", "13.11"), ("13.34", "13.41"),
    ("13.49", "13.56"), ("14.04", "14.11"), ("14.13", "14.20"),
    ("14.24", "14.31"), ("14.31", "14.38"), ("14.39", "14.46"),
    ("14.47", "14.54"), ("14.54", "15.01"), ("takt", "7/8"),
    ("16.39", "16.46"), ("16.47", "16.54"), ("16.54", "17.01"),
    ("17.01", "17.08"), ("17.09", "17.16"), ("17.17", "17.24"),
    ("17.24", "17.31"),
    ("17.31", "17.38"), ("17.39", "17.46"), ("17.47", "17.54"),
    ("17.54", "18.01"), ("18.04", "18.11"), ("18.09", "18.16"),
    ("18.34", "18.41"), ("19.04", "19.11"), ("19.34", "19.41"),
    ("19.52", "19.59"), ("20.34", "20.41"), ("21.04", "21.11"),
    ("21.22", "21.29"), ("21.37", "21.44"), ("21.57", "22.04"),
]
WINTER26_A_NACH_T = [
    ("5.27", "5.34"), ("5.34", "5.41"), ("5.41", "5.48"), ("5.48", "5.55"),
    ("5.55", "6.02"), ("6.02", "6.09"), ("6.09", "6.16"), ("6.16", "6.23"),
    ("6.23", "6.30"), ("6.30", "6.37"), ("6.37", "6.44"), ("6.44", "6.51"),
    ("6.51", "6.58"), ("6.58", "7.05"), ("7.05", "7.12"), ("7.12", "7.19"),
    ("7.19", "7.26"), ("7.26", "7.33"), ("7.33", "7.40"), ("7.40", "7.47"),
    ("7.47", "7.54"), ("7.54", "8.01"), ("8.01", "8.08"), ("8.08", "8.15"),
    ("8.15", "8.22"), ("8.22", "8.29"), ("8.29", "8.36"),
    ("8.36", "8.43"), ("8.43", "8.50"), ("8.50", "8.57"), ("8.57", "9.04"),
    ("9.04", "9.11"), ("9.11", "9.18"), ("9.18", "9.25"), ("9.30", "9.37"),
    ("12.30", "12.37"), ("12.51", "12.58"), ("13.19", "13.26"),
    ("takt", "15"),
    ("14.04", "14.11"), ("14.15", "14.22"), ("14.22", "14.29"),
    ("14.30", "14.37"), ("14.38", "14.45"), ("14.45", "14.52"),
    ("takt", "7/8"),
    ("16.30", "16.37"), ("16.38", "16.45"), ("16.45", "16.52"),
    ("16.52", "16.59"), ("17.00", "17.07"), ("17.08", "17.15"),
    ("17.15", "17.22"), ("17.22", "17.29"),
    ("17.30", "17.37"), ("17.38", "17.45"), ("17.45", "17.52"),
    ("17.52", "17.59"), ("18.00", "18.07"), ("18.07", "18.14"),
    ("18.15", "18.22"), ("18.20", "18.27"), ("18.45", "18.52"),
    ("takt", "30"),
    ("21.15", "21.22"), ("21.30", "21.37"), ("21.50", "21.57"),
    ("22.10", "22.17"),
]

# --- Jahresfahrplan 2027: 13.12.2026–11.12.2027 ----------------------------
# Quelle: Linienfahrplan F68 Mo–Fr, Jahresfahrplan 13.12.2026–11.12.2027
# (abgeglichen am 16.12.2026 über nimmbus.de/fahrplanbuch, 68H-1 / 68R-1).
# Teufelsbrück -> Airbus unverändert zu Winter 2026. Airbus -> Teufelsbrück
# neu: letzte Fahrt 22.56 (an 23.03), fährt weiter nach Landungsbrücken.
# Periode beginnt am 12.12. (Sa, ohne Betrieb), damit keine Lücke entsteht.
J27_T_NACH_A = WINTER26_T_NACH_A
J27_A_NACH_T = WINTER26_A_NACH_T + [("22.56", "23.03")]

# (Kürzel für trip_id, gültig von, gültig bis, T->A, A->T)
PERIODEN = [
    ("",    "20260330", "20261101", SOMMER26_T_NACH_A, SOMMER26_A_NACH_T),
    ("W26", "20261102", "20261211", WINTER26_T_NACH_A, WINTER26_A_NACH_T),
    ("J27", "20261212", "20271211", J27_T_NACH_A, J27_A_NACH_T),
]


def minuten(hhmm: str) -> int:
    h, m = hhmm.split(".")
    return int(h) * 60 + int(m)


def hms(mins: int) -> str:
    return f"{mins // 60:02d}:{mins % 60:02d}:00"


def expandieren(folge):
    """Liefert [(ab_min, an_min, aus_takt)] mit aufgefüllten Taktfahrten."""
    out = []
    for i, e in enumerate(folge):
        if e[0] != "takt":
            out.append((minuten(e[0]), minuten(e[1]), False))
            continue
        start, ende = minuten(folge[i - 1][0]), minuten(folge[i + 1][0])
        schritte = [7, 8] if e[1] == "7/8" else [int(e[1])]
        t, k = start, 0
        while True:
            t += schritte[k % len(schritte)]
            k += 1
            if t >= ende:
                break
            out.append((t, t + 7, True))
        if t != ende:
            raise ValueError(f"Takt {e[1]} trifft {folge[i+1][0]} nicht "
                             f"(Start {folge[i-1][0]})")
    abf = [f[0] for f in out]
    if abf != sorted(abf) or len(set(abf)) != len(abf):
        raise ValueError("Abfahrten nicht streng aufsteigend — Tippfehler im Aushang?")
    return out


def pruefe_perioden():
    """Perioden dürfen sich nicht überschneiden; Lücken werden gemeldet."""
    p = sorted(PERIODEN, key=lambda x: x[1])
    for a, b in zip(p, p[1:]):
        if b[1] <= a[2]:
            raise ValueError(f"Perioden überschneiden sich: {a[1]}–{a[2]} / {b[1]}–{b[2]}")
        bis = date(int(a[2][:4]), int(a[2][4:6]), int(a[2][6:]))
        von = date(int(b[1][:4]), int(b[1][4:6]), int(b[1][6:]))
        if (von - bis).days > 1:
            print(f"Hinweis: Lücke ohne 68-Fahrplan zwischen {a[2]} und {b[1]}")


def main():
    pruefe_perioden()
    zeilen = []
    ids = set()
    for kurz, von_d, bis_d, t_a, a_t in PERIODEN:
        sid = f"68_MOFR_{von_d}_{bis_d}"
        zaehler = {}
        for kuerzel, folge, von, nach in (("T", t_a, T, A), ("A", a_t, A, T)):
            fahrten = expandieren(folge)
            zaehler[von] = (len(fahrten), sum(1 for f in fahrten if f[2]))
            for ab, an, takt in fahrten:
                tid = "_".join(x for x in ("68", kurz, kuerzel,
                                           f"{ab // 60:02d}{ab % 60:02d}") if x)
                tid += "_takt" if takt else ""
                if tid in ids:
                    raise ValueError(f"trip_id doppelt: {tid}")
                ids.add(tid)
                zeilen.append(["68", tid, sid, nach, 1, von, "", hms(ab), hms(ab)])
                zeilen.append(["68", tid, sid, nach, 2, nach, "", hms(an), hms(an)])
        (n_t, k_t), (n_a, k_a) = zaehler[T], zaehler[A]
        print(f"{sid}: {n_t} Fahrten Teufelsbrück→Airbus, {n_a} Fahrten "
              f"Airbus→Teufelsbrück je Werktag (davon {k_t + k_a} aus Taktangaben)")

    with open("fahrplan_68.csv", "w", encoding="utf-8", newline="") as f:
        w = csv.writer(f)
        w.writerow(["linie", "trip_id", "service_id", "richtung", "stop_sequence",
                    "haltestelle", "stop_id", "ankunft", "abfahrt"])
        w.writerows(zeilen)

    letzte = max(p[2] for p in PERIODEN)
    print(f"fahrplan_68.csv geschrieben. Letzter Gültigkeitstag: {letzte} — "
          f"danach neuen Aushang eintragen.")


if __name__ == "__main__":
    main()
