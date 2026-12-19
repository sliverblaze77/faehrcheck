#!/usr/bin/env python3
"""
korrelation_62 — Ausfälle der Linie 62 vs. Airbus-Mehrfachbedienung und Musical-Pendel
======================================================================================
Läuft auf dem VPS, nur Standardbibliothek, liest beide Datenbanken nur lesend.

1. Datenqualität Theater im Hafen: Anläufe von HADAG-Schiffen am Musicalanleger
   je Quelle (aisstream / lokal / Open Waters), Meldeabstände im Umkreis,
   erkannte Pendelphasen (≥ 3 Anläufe, Lücke ≤ 45 min) je Tag.
2. Airbus: je Stunde Anzahl verschiedener Schiffe, die den Airbus-Anleger
   anlaufen (alle Quellen).
3. Korrelation: jede Soll-Fahrt der 62 an auswertbaren Tagen (Definition wie
   quoten_berechnen.py) mit den Merkmalen
     musical   Soll-Abfahrt liegt in einer Pendelphase (±15 min)
     airbus2   in derselben Stunde laufen ≥ 2 Schiffe Airbus an
   Ausgabe: Quoten mit/ohne, Mantel-Haenszel-OR nach Stunde, Tages-Bootstrap.
4. Ranking aller Linien nach Ausfallquote (auswertbare Tage).

Aufruf:
  ./venv/bin/python analyse/korrelation_62.py \
      --ais hadag_ais.sqlite --app web/faehrinfo.sqlite --out auswertung/korrelation_62
"""
from __future__ import annotations

import argparse
import csv
import math
import os
import random
import sqlite3
import statistics
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta, timezone
from zoneinfo import ZoneInfo

TZ = ZoneInfo("Europe/Berlin")
UTC = timezone.utc

THEATER = (53.540572, 9.974721)
AIRBUS = (53.5448, 9.84095)
LANDUNGSBRUECKEN = (53.54503, 9.97062)
R_ANLEGER = 200.0       # m, wie ausfaelle_leerfahrten.py
R_UMKREIS = 1000.0      # m, für Meldedichte
MAX_SOG_HALT = 2.0      # kn
CALL_LUECKE = 10        # min, Pings eines Anlaufs
PENDEL_LUECKE = 45      # min zwischen Anläufen einer Pendelphase
PENDEL_MIN = 3          # Anläufe je Pendelphase
PUFFER_MIN = 15         # Soll-Abfahrt zählt zur Phase, wenn ±15 min
QUELLEN = (("positions", "aisstream"), ("positions_lokal", "lokal"),
           ("positions_openwaters", "openwaters"))
BOOT = 2000
SEED = 20261219
WT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]


def hav(a, b):
    la1, lo1, la2, lo2 = map(math.radians, (a[0], a[1], b[0], b[1]))
    h = math.sin((la2 - la1) / 2) ** 2 + math.cos(la1) * math.cos(la2) * math.sin((lo2 - lo1) / 2) ** 2
    return 2 * 6371000 * math.asin(math.sqrt(h))


def parse_ts(raw):
    s = (raw or "").strip()
    for m in (" +0000", "Z", "+00:00"):
        if m in s:
            s = s.split(m)[0]
            break
    s = s.replace("T", " ")[:19]
    try:
        return datetime.strptime(s, "%Y-%m-%d %H:%M:%S").replace(tzinfo=UTC).astimezone(TZ)
    except ValueError:
        return None


def flotte(pfad):
    d = {}
    try:
        with open(pfad, encoding="utf-8") as f:
            for z in csv.DictReader(f):
                d[z["mmsi"]] = z.get("schiff") or z.get("schiffsname")
    except OSError:
        pass
    return d


# ---------------------------------------------------------------- AIS lesen
def lade_ais(db, namen):
    """Pings in Theater- und Airbus-Umkreis je Quelle; Meldungen je Tag/Quelle."""
    con = sqlite3.connect(f"file:{db}?mode=ro", uri=True, timeout=60)
    tabellen = {r[0] for r in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
    pings = defaultdict(list)          # (ort, quelle) -> [(t, mmsi, lat, lon, sog)]
    je_tag = Counter()                 # (datum, quelle) -> Meldungen
    for tab, q in QUELLEN:
        if tab not in tabellen:
            print(f"  Tabelle {tab} fehlt")
            continue
        n = 0
        for mmsi, ts, lat, lon, sog in con.execute(
                f"SELECT mmsi, ts_utc, lat, lon, sog FROM {tab}"):
            n += 1
            if lat is None or lon is None:
                continue
            je_tag[(ts[:10], q)] += 1
            if 53.530 < lat < 53.552:
                if 9.955 < lon < 9.995:
                    ort = "theater"
                elif 9.825 < lon < 9.858:
                    ort = "airbus"
                else:
                    continue
                t = parse_ts(ts)
                if t is None:
                    continue
                pings[(ort, q)].append((t, str(mmsi), lat, lon, sog if sog is not None else 99.0))
        print(f"  {tab}: {n} Zeilen gelesen")
    con.close()
    for v in pings.values():
        v.sort()
    return pings, je_tag


def anlaeufe(pings, ziel, namen, radius=R_ANLEGER):
    """Anläufe: Folgen von Pings eines Schiffs ≤ R_ANLEGER, Lücke ≤ CALL_LUECKE,
    mit Halt (min. SOG ≤ MAX_SOG_HALT oder Dauer ≥ 90 s)."""
    je_schiff = defaultdict(list)
    for t, m, la, lo, sog in pings:
        if hav((la, lo), ziel) <= radius:
            je_schiff[m].append((t, sog))
    out = []
    for m, ps in je_schiff.items():
        grp = [ps[0]]
        for p in ps[1:] + [None]:
            if p is not None and (p[0] - grp[-1][0]).total_seconds() <= CALL_LUECKE * 60:
                grp.append(p)
                continue
            t0, t1 = grp[0][0], grp[-1][0]
            minsog = min(x[1] for x in grp)
            halt = minsog <= MAX_SOG_HALT or (t1 - t0).total_seconds() >= 90
            out.append({"schiff": namen.get(m, m), "mmsi": m, "von": t0, "bis": t1,
                        "pings": len(grp), "min_sog": minsog, "halt": halt})
            if p is not None:
                grp = [p]
    out.sort(key=lambda c: c["von"])
    return out


def meldeabstaende(pings, ziel):
    """Median-Abstand aufeinanderfolgender Meldungen je Schiff im Umkreis (s)."""
    je = defaultdict(list)
    for t, m, la, lo, sog in pings:
        if hav((la, lo), ziel) <= R_UMKREIS:
            je[m].append(t)
    gaps = []
    for ts in je.values():
        for a, b in zip(ts, ts[1:]):
            d = (b - a).total_seconds()
            if 0 < d <= 600:
                gaps.append(d)
    return gaps


def pendelphasen(calls):
    """Je Tag Phasen mit ≥ PENDEL_MIN Anläufen, Lücke ≤ PENDEL_LUECKE."""
    phasen = []
    je_tag = defaultdict(list)
    for c in calls:
        if c["halt"]:
            je_tag[c["von"].date()].append(c)
    for tag, cs in je_tag.items():
        cs.sort(key=lambda c: c["von"])
        grp = [cs[0]]
        for c in cs[1:] + [None]:
            if c is not None and (c["von"] - grp[-1]["bis"]).total_seconds() <= PENDEL_LUECKE * 60:
                grp.append(c)
                continue
            if len(grp) >= PENDEL_MIN:
                abst = [(b["von"] - a["von"]).total_seconds() / 60 for a, b in zip(grp, grp[1:])]
                phasen.append({"datum": tag, "von": grp[0]["von"], "bis": grp[-1]["bis"],
                               "anlaeufe": len(grp),
                               "schiffe": sorted({x["schiff"] for x in grp}),
                               "takt_median_min": round(statistics.median(abst), 1),
                               "anlaeufe": len(grp)})
            if c is not None:
                grp = [c]
    phasen.sort(key=lambda p: p["von"])
    return phasen


def zusammenfuehren(calls_je_quelle):
    """Anläufe aller Quellen vereinigen (gleiches Schiff, überlappend ±3 min)."""
    alle = sorted((c for cs in calls_je_quelle.values() for c in cs if c["halt"]),
                  key=lambda c: (c["mmsi"], c["von"]))
    out = []
    for c in alle:
        if out and out[-1]["mmsi"] == c["mmsi"] and \
                c["von"] <= out[-1]["bis"] + timedelta(minutes=3):
            out[-1]["bis"] = max(out[-1]["bis"], c["bis"])
            continue
        out.append(dict(c))
    out.sort(key=lambda c: c["von"])
    return out


MAX_LEG_MIN = 15        # Landungsbrücken -> Theater (oder zurück) höchstens
MAX_HALT_THEATER = 15   # längerer Halt = Liegezeit, kein Pendel
R_LB = 250.0            # Brücke 1–3 um Brücke 2


def pendelfahrten(calls_lb, calls_th):
    """Fahrten LB -> Theater oder Theater -> LB eines Schiffs: Halt am einen
    Anleger, direkt danach (≤ MAX_LEG_MIN) Halt am anderen; Halt am Theater
    ≤ MAX_HALT_THEATER (sonst Liegezeit)."""
    ev = [(c["von"], c["bis"], "LB", c) for c in calls_lb] + \
         [(c["von"], c["bis"], "TH", c) for c in calls_th]
    je = defaultdict(list)
    for e in ev:
        je[e[3]["mmsi"]].append(e)
    legs = []
    for m, es in je.items():
        es.sort(key=lambda e: e[0])
        for a, b in zip(es, es[1:]):
            if a[2] == b[2]:
                continue
            luecke = (b[0] - a[1]).total_seconds() / 60
            th = a if a[2] == "TH" else b
            if 0 <= luecke <= MAX_LEG_MIN and \
                    (th[1] - th[0]).total_seconds() / 60 <= MAX_HALT_THEATER:
                legs.append({"schiff": a[3]["schiff"], "mmsi": m, "ab": a[1], "an": b[0],
                             "richtung": "LB->TH" if a[2] == "LB" else "TH->LB"})
    legs.sort(key=lambda l: l["ab"])
    return legs


def phasen_aus_fahrten(legs, luecke_min=30, minimum=3):
    phasen = []
    je_tag = defaultdict(list)
    for l in legs:
        je_tag[l["ab"].date()].append(l)
    for tag, ls in je_tag.items():
        grp = [ls[0]]
        for l in ls[1:] + [None]:
            if l is not None and (l["ab"] - grp[-1]["an"]).total_seconds() <= luecke_min * 60:
                grp.append(l)
                continue
            hin = [x for x in grp if x["richtung"] == "LB->TH"]
            if len(hin) >= minimum or len(grp) >= 2 * minimum:
                abst = [(b["ab"] - a["ab"]).total_seconds() / 60 for a, b in zip(hin, hin[1:])]
                phasen.append({"datum": tag, "von": grp[0]["ab"], "bis": grp[-1]["an"],
                               "fahrten_hin": len(hin), "fahrten_zurueck": len(grp) - len(hin),
                               "schiffe": sorted({x["schiff"] for x in grp}),
                               "takt_median_min": round(statistics.median(abst), 1) if abst else None})
            if l is not None:
                grp = [l]
    phasen.sort(key=lambda p: p["von"])
    return phasen


# ---------------------------------------------------------------- Abgleich
def soll_dt(datum, soll_zeit):
    s = soll_zeit.strip()
    if len(s) >= 16:
        try:
            return datetime.fromisoformat(s[:16]).replace(tzinfo=TZ)
        except ValueError:
            pass
    h, m = int(s[:2]), int(s[3:5])
    return datetime.combine(date.fromisoformat(datum), datetime.min.time(), tzinfo=TZ) + timedelta(hours=h, minutes=m)


def lade_fahrten(app):
    con = sqlite3.connect(f"file:{app}?mode=ro", uri=True, timeout=60)
    ausw = {d for (d,) in con.execute("SELECT datum FROM tag_laufzeit WHERE auswertbar = 1")}
    fahrten = []
    for linie, datum, soll_zeit, status, schiff, b in con.execute(
            "SELECT linie, datum, soll_zeit, status, schiff, bewertung FROM abgleich"):
        if b is None:
            ausfall, unklar = status == "ausgefallen", status == "unbekannt"
        else:
            if "Zukunft" in b:
                continue
            ausfall, unklar = b.startswith("Ausfall"), b.startswith("unklar")
        fahrten.append({"linie": linie, "datum": datum, "t": soll_dt(datum, soll_zeit),
                        "ausfall": ausfall, "unklar": unklar, "status": status,
                        "schiff": schiff, "auswertbar": datum in ausw})
    con.close()
    return fahrten, ausw


# ---------------------------------------------------------------- Statistik
def quantil(w, p):
    w = sorted(w)
    if not w:
        return None
    h = (len(w) - 1) * p
    lo = math.floor(h)
    return w[lo] + (h - lo) * (w[min(lo + 1, len(w) - 1)] - w[lo])


def boot_diff(je_tag, rng):
    """je_tag: datum -> (a_mit, n_mit, a_ohne, n_ohne). KI der Differenz in Pp."""
    tage = list(je_tag.values())
    res = []
    for _ in range(BOOT):
        s = [tage[rng.randrange(len(tage))] for _ in tage]
        am, nm, ao, no = (sum(x[i] for x in s) for i in range(4))
        if nm and no:
            res.append(100 * (am / nm - ao / no))
    return quantil(res, 0.025), quantil(res, 0.975)


def mantel_haenszel(strata):
    """strata: Liste (a, b, c, d) = (Ausfall mit, ok mit, Ausfall ohne, ok ohne).
    OR_MH mit Robins-Breslow-Greenland-KI."""
    R = S = P_R = PS_QR = Q_S = 0.0
    for a, b, c, d in strata:
        n = a + b + c + d
        if n == 0 or (a + b) == 0 or (c + d) == 0:
            continue
        r, s = a * d / n, b * c / n
        p, q = (a + d) / n, (b + c) / n
        R += r; S += s
        P_R += p * r; PS_QR += p * s + q * r; Q_S += q * s
    if R == 0 or S == 0:
        return None, None, None
    orm = R / S
    var = P_R / (2 * R * R) + PS_QR / (2 * R * S) + Q_S / (2 * S * S)
    se = math.sqrt(var)
    return orm, math.exp(math.log(orm) - 1.96 * se), math.exp(math.log(orm) + 1.96 * se)


def vergleich(fahrten, merkmal, schicht, rng):
    mit = [f for f in fahrten if f[merkmal]]
    ohne = [f for f in fahrten if not f[merkmal]]
    q = lambda xs: 100 * sum(f["ausfall"] for f in xs) / len(xs) if xs else None
    je_tag = defaultdict(lambda: [0, 0, 0, 0])
    for f in fahrten:
        k = je_tag[f["datum"]]
        if f[merkmal]:
            k[0] += f["ausfall"]; k[1] += 1
        else:
            k[2] += f["ausfall"]; k[3] += 1
    lo, hi = boot_diff({d: tuple(v) for d, v in je_tag.items()}, rng)
    st = defaultdict(lambda: [0, 0, 0, 0])
    for f in fahrten:
        k = st[schicht(f)]
        if f[merkmal]:
            k[0 if f["ausfall"] else 1] += 1
        else:
            k[2 if f["ausfall"] else 3] += 1
    orm, olo, ohi = mantel_haenszel([tuple(v) for v in st.values()])
    return {"merkmal": merkmal, "n_mit": len(mit), "ausfall_mit": sum(f["ausfall"] for f in mit),
            "quote_mit": q(mit), "n_ohne": len(ohne), "ausfall_ohne": sum(f["ausfall"] for f in ohne),
            "quote_ohne": q(ohne), "diff_pp": (q(mit) - q(ohne)) if mit and ohne else None,
            "diff_ki": (lo, hi), "or_mh": orm, "or_ki": (olo, ohi)}


def fmt(x, n=1):
    return "–" if x is None else f"{x:.{n}f}".replace(".", ",")


def schreibe(pfad, zeilen, felder):
    with open(pfad, "w", encoding="utf-8", newline="") as f:
        w = csv.DictWriter(f, fieldnames=felder, delimiter=";", extrasaction="ignore")
        w.writeheader()
        for z in zeilen:
            w.writerow({k: (v.strftime("%Y-%m-%d %H:%M:%S") if isinstance(v, datetime) else
                            ", ".join(v) if isinstance(v, list) else v) for k, v in z.items()})


# ---------------------------------------------------------------- Hauptteil
def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--ais", default="hadag_ais.sqlite")
    ap.add_argument("--app", default="web/faehrinfo.sqlite")
    ap.add_argument("--flotte", default="methodik/referenz/flotte.csv")
    ap.add_argument("--out", default="auswertung/korrelation_62")
    a = ap.parse_args()
    os.makedirs(a.out, exist_ok=True)
    rng = random.Random(SEED)
    namen = flotte(a.flotte)
    rep = []
    p = lambda *s: (print(*s), rep.append(" ".join(str(x) for x in s)))

    print("AIS lesen …")
    pings, je_tag = lade_ais(a.ais, namen)

    # --- 1. Datenqualität Theater
    p("# 1. Datenqualität Musicalanleger Theater im Hafen\n")
    calls_q = {}
    for _, q in QUELLEN:
        ps = pings.get(("theater", q), [])
        calls_q[q] = anlaeufe(ps, THEATER, namen)
        gaps = meldeabstaende(ps, THEATER)
        tage = sorted({c["von"].date() for c in calls_q[q]})
        halt = [c for c in calls_q[q] if c["halt"]]
        p(f"{q}: {len(ps)} Pings im Hafenausschnitt, Meldeabstand im 1-km-Umkreis "
          f"Median {fmt(statistics.median(gaps) if gaps else None, 0)} s, "
          f"P90 {fmt(quantil(gaps, .9), 0)} s; Anläufe mit Halt {len(halt)} "
          f"(ohne Halt {len(calls_q[q]) - len(halt)}), Tage mit Anlauf {len(tage)}"
          + (f" ({tage[0]} bis {tage[-1]})" if tage else ""))
    alle_calls = zusammenfuehren(calls_q)
    schreibe(os.path.join(a.out, "theater_anlaeufe.csv"),
             [dict(c, quelle=q) for q, cs in calls_q.items() for c in cs],
             ["quelle", "schiff", "mmsi", "von", "bis", "pings", "min_sog", "halt"])

    # Abgleich der Quellen an Tagen, an denen alle drei Daten haben
    p("\nAnläufe mit Halt je Tag und Quelle (nur Tage ab 16.12., Überlappung):")
    tq = defaultdict(Counter)
    for q, cs in calls_q.items():
        for c in cs:
            if c["halt"]:
                tq[c["von"].date()][q] += 1
    for d in sorted(tq):
        if d >= date(2026, 12, 14):
            p(f"  {d} {WT[d.weekday()]}: " + ", ".join(f"{q} {tq[d][q]}" for _, q in QUELLEN)
              + f" | vereinigt {sum(1 for c in alle_calls if c['von'].date() == d)}")

    alt = pendelphasen(alle_calls)
    p(f"\n(Nur Anläufe am Theater, ohne Fahrtbezug: {len(alt)} Phasen – enthält Liegezeiten "
      f"und Linienverkehr, daher nicht verwendet.)")
    th_q = {q: [c for c in cs if c["halt"]] for q, cs in calls_q.items()}
    lb_q = {q: [c for c in anlaeufe(pings.get(("theater", q), []), LANDUNGSBRUECKEN, namen, R_LB)
                if c["halt"]] for _, q in QUELLEN}
    lb_calls = zusammenfuehren(lb_q)
    legs = pendelfahrten(lb_calls, alle_calls)
    schreibe(os.path.join(a.out, "pendelfahrten.csv"), legs, ["schiff", "mmsi", "richtung", "ab", "an"])
    leg_schiff = Counter(l["schiff"] for l in legs)
    p(f"\nPendelfahrten Landungsbrücken <-> Theater (≤ {MAX_LEG_MIN} min, Halt Theater ≤ {MAX_HALT_THEATER} min): "
      f"{len(legs)}; je Schiff: " + ", ".join(f"{s} {n}" for s, n in leg_schiff.most_common()))
    tq2 = defaultdict(Counter)
    for q in th_q:
        for l in pendelfahrten(lb_q[q], th_q[q]):
            tq2[l["ab"].date()][q] += 1
    p("Pendelfahrten je Tag und Quelle (ab 14.12.):")
    for d in sorted(tq2):
        if d >= date(2026, 12, 14):
            p(f"  {d} {WT[d.weekday()]}: " + ", ".join(f"{q} {tq2[d][q]}" for _, q in QUELLEN)
              + f" | vereinigt {sum(1 for l in legs if l['ab'].date() == d)}")
    phasen = phasen_aus_fahrten(legs)
    schreibe(os.path.join(a.out, "pendelphasen.csv"), phasen,
             ["datum", "von", "bis", "fahrten_hin", "fahrten_zurueck", "schiffe", "takt_median_min"])
    p(f"\nPendelphasen (≥ 3 Hinfahrten LB->Theater, Lücke ≤ 30 min): {len(phasen)}")
    wt_ph = Counter(ph["datum"].weekday() for ph in phasen)
    wt_tage = Counter()
    if alle_calls:
        d0, d1 = alle_calls[0]["von"].date(), alle_calls[-1]["von"].date()
        d = d0
        while d <= d1:
            wt_tage[d.weekday()] += 1
            d += timedelta(days=1)
        p(f"Zeitraum der Anläufe: {d0} bis {d1}")
    p("Pendelphasen je Wochentag (Phasen / Kalendertage): " +
      ", ".join(f"{WT[i]} {wt_ph[i]}/{wt_tage[i]}" for i in range(7)))
    beginn = defaultdict(list)
    for ph in phasen:
        beginn[ph["datum"].weekday()].append(ph["von"].hour + ph["von"].minute / 60)
    p("Beginn der Phasen je Wochentag (Uhrzeiten, Median): " +
      ", ".join(f"{WT[i]} {fmt(statistics.median(beginn[i]))} h" for i in range(7) if beginn[i]))
    p("Takt in den Phasen (Median der Mediane): "
      f"{fmt(statistics.median([ph['takt_median_min'] for ph in phasen if ph['takt_median_min']]) if phasen else None)} min")
    p("Phasen je Wochentag nach Beginn (Uhrzeit von–bis):")
    for i in range(7):
        xs = [ph for ph in phasen if ph["datum"].weekday() == i]
        if xs:
            p(f"  {WT[i]}: " + "; ".join(f"{ph['von']:%H:%M}–{ph['bis']:%H:%M}" for ph in xs[-6:])
              + f" (letzte {min(6, len(xs))} von {len(xs)})")
    sch = Counter(s for ph in phasen for s in ph["schiffe"])
    p("Schiffe im Pendel (Phasen): " + ", ".join(f"{s} {n}" for s, n in sch.most_common()))

    # Tage mit Datenlücke im Osten: aisstream-Meldungen je Tag
    # --- 2. Airbus
    p("\n# 2. Airbus-Anleger\n")
    airbus_calls = zusammenfuehren({q: anlaeufe(pings.get(("airbus", q), []), AIRBUS, namen)
                                    for _, q in QUELLEN})
    airbus_std = defaultdict(set)       # (datum, stunde) -> Schiffe
    for c in airbus_calls:
        t = c["von"]
        airbus_std[(t.date().isoformat(), t.hour)].add(c["schiff"])
    verteil = Counter(len(v) for v in airbus_std.values())
    p("Stunden nach Anzahl Schiffe am Airbus-Anleger: " +
      ", ".join(f"{k} Schiff(e): {verteil[k]}" for k in sorted(verteil)))
    mehr = Counter(h for (d, h), v in airbus_std.items() if len(v) >= 2)
    p("Stunden mit ≥ 2 Schiffen nach Uhrzeit: " + ", ".join(f"{h} Uhr {n}" for h, n in sorted(mehr.items())))
    schreibe(os.path.join(a.out, "airbus_stunden.csv"),
             [{"datum": d, "stunde": h, "schiffe": sorted(v), "anzahl": len(v)}
              for (d, h), v in sorted(airbus_std.items())],
             ["datum", "stunde", "anzahl", "schiffe"])

    # --- 3. Korrelation
    fahrten, ausw = lade_fahrten(a.app)
    p("\n# 3. Korrelation Linie 62\n")
    # Tage, an denen im Hafenausschnitt überhaupt Meldungen ankamen
    tage_ais_theater = {t.date().isoformat() for (ort, q), ps in pings.items()
                        if ort == "theater" for t, *_ in ps}
    f62 = [f for f in fahrten if f["linie"] == "62" and f["auswertbar"]]
    p(f"Soll-Fahrten 62 an auswertbaren Tagen: {len(f62)} an {len({f['datum'] for f in f62})} Tagen, "
      f"Ausfälle {sum(f['ausfall'] for f in f62)} ({fmt(100 * sum(f['ausfall'] for f in f62) / max(1, len(f62)))} %)")
    ph_tag = defaultdict(list)
    for ph in phasen:
        ph_tag[ph["datum"].isoformat()].append(ph)
    pu = timedelta(minutes=PUFFER_MIN)
    schiffe_62_tag = defaultdict(set)
    for f in fahrten:
        if f["linie"] == "62" and f["status"] == "gefahren" and f["schiff"]:
            schiffe_62_tag[f["datum"]].add(f["schiff"])
    for f in f62:
        f["musical"] = any(ph["von"] - pu <= f["t"] <= ph["bis"] + pu for ph in ph_tag.get(f["datum"], ()))
        f["musical_tag"] = f["datum"] in ph_tag
        f["airbus2"] = len(airbus_std.get((f["datum"], f["t"].hour), ())) >= 2
        f["airbus3"] = len(airbus_std.get((f["datum"], f["t"].hour), ())) >= 3
        f["musical_linienschiff"] = any(
            ph["von"] - pu <= f["t"] <= ph["bis"] + pu and set(ph["schiffe"]) & schiffe_62_tag.get(f["datum"], set())
            for ph in ph_tag.get(f["datum"], ()))
        f["airbus2_pm1"] = any(len(airbus_std.get((f["datum"], f["t"].hour + k), ())) >= 2 for k in (-1, 0))
        f["stunde"] = f["t"].hour
        f["wt"] = "WE" if f["t"].weekday() >= 5 else "WT"
    # nur Tage, an denen der Musicalanleger überhaupt beobachtet werden konnte
    f62_m = [f for f in f62 if f["datum"] in tage_ais_theater or f["musical_tag"]]
    p(f"Davon Tage mit Daten am Musicalanleger: {len({f['datum'] for f in f62_m})}")
    nach_std = lambda f: (f["stunde"], f["wt"])
    erg = []
    for merkmal, basis, txt in (("musical", f62_m, "Soll-Abfahrt in Pendelphase ±15 min"),
                                ("musical_linienschiff", f62_m, "Pendelphase mit Schiff, das am selben Tag 62 fuhr"),
                                ("musical_tag", f62_m, "Tag mit Pendelphase (ganzer Tag)"),
                                ("airbus2", f62, "≥ 2 Schiffe am Airbus in derselben Stunde"),
                                ("airbus2_pm1", f62, "≥ 2 Schiffe am Airbus in dieser oder der Vorstunde"),
                                ("airbus3", f62, "≥ 3 Schiffe am Airbus in derselben Stunde")):
        e = vergleich(basis, merkmal, nach_std, rng)
        e["text"] = txt
        erg.append(e)
        p(f"- {txt}: mit {fmt(e['quote_mit'])} % ({e['ausfall_mit']}/{e['n_mit']}), "
          f"ohne {fmt(e['quote_ohne'])} % ({e['ausfall_ohne']}/{e['n_ohne']}), "
          f"Differenz {fmt(e['diff_pp'])} Pp [KI {fmt(e['diff_ki'][0])}; {fmt(e['diff_ki'][1])}], "
          f"OR nach Stunde×Werktag/WE {fmt(e['or_mh'], 2)} [{fmt(e['or_ki'][0], 2)}; {fmt(e['or_ki'][1], 2)}]")
    # Kombination
    p("\nAusfallquote 62 nach Kombination (Tage mit Musical-Daten):")
    for m in (False, True):
        for ab in (False, True):
            xs = [f for f in f62_m if f["musical"] == m and f["airbus2"] == ab]
            if xs:
                p(f"  Musical {'ja' if m else 'nein'}, Airbus≥2 {'ja' if ab else 'nein'}: "
                  f"{fmt(100 * sum(f['ausfall'] for f in xs) / len(xs))} % ({sum(f['ausfall'] for f in xs)}/{len(xs)})")
    p("\nAusfallquote 62 je Stunde (alle auswertbaren Tage) mit Anteil Fahrten in Pendelphase / Airbus≥2:")
    for h in sorted({f["stunde"] for f in f62}):
        xs = [f for f in f62 if f["stunde"] == h]
        xm = [f for f in xs if f.get("musical")]
        p(f"  {h:02d} Uhr: {fmt(100 * sum(f['ausfall'] for f in xs) / len(xs))} % (n={len(xs)}), "
          f"Musical {len(xm)} Fahrten, Airbus≥2 {sum(f['airbus2'] for f in xs)} Fahrten")
    # Schiffe: fahren Pendel-Schiffe sonst 62?
    schiffe62 = Counter(f["schiff"] for f in fahrten if f["linie"] == "62" and f["status"] == "gefahren" and f["schiff"])
    p("\nPendelschiffe und ihre 62-Fahrten (gesamt): " +
      ", ".join(f"{s} {schiffe62.get(s, 0)}" for s, _ in sch.most_common()))
    schreibe(os.path.join(a.out, "fahrten_62_merkmale.csv"), f62,
             ["datum", "t", "stunde", "wt", "ausfall", "unklar", "status", "schiff",
              "musical", "musical_linienschiff", "musical_tag", "airbus2", "airbus2_pm1", "airbus3"])
    with open(os.path.join(a.out, "korrelation.csv"), "w", encoding="utf-8", newline="") as fh:
        w = csv.writer(fh, delimiter=";")
        w.writerow(["merkmal", "text", "n_mit", "ausfall_mit", "quote_mit", "n_ohne", "ausfall_ohne",
                    "quote_ohne", "diff_pp", "diff_ki_unten", "diff_ki_oben", "or_mh", "or_ki_unten", "or_ki_oben"])
        for e in erg:
            w.writerow([e["merkmal"], e["text"], e["n_mit"], e["ausfall_mit"], e["quote_mit"], e["n_ohne"],
                        e["ausfall_ohne"], e["quote_ohne"], e["diff_pp"], *e["diff_ki"], e["or_mh"], *e["or_ki"]])

    # --- 4. Ranking
    p("\n# 4. Ranking Ausfallquote (auswertbare Tage)\n")
    rank = []
    for linie in sorted({f["linie"] for f in fahrten}):
        xs = [f for f in fahrten if f["linie"] == linie and f["auswertbar"]]
        if not xs:
            continue
        je = defaultdict(lambda: [0, 0])
        for f in xs:
            je[f["datum"]][0] += f["ausfall"]; je[f["datum"]][1] += 1
        tage = list(je.values())
        bs = []
        for _ in range(BOOT):
            s = [tage[rng.randrange(len(tage))] for _ in tage]
            bs.append(100 * sum(x[0] for x in s) / sum(x[1] for x in s))
        a_, n_ = sum(f["ausfall"] for f in xs), len(xs)
        rank.append({"linie": linie, "tage": len(je), "soll": n_, "ausfaelle": a_,
                     "unklar": sum(f["unklar"] for f in xs), "quote": 100 * a_ / n_,
                     "ki_unten": quantil(bs, .025), "ki_oben": quantil(bs, .975),
                     "von": min(je), "bis": max(je)})
    rank.sort(key=lambda r: -r["quote"])
    for i, r in enumerate(rank, 1):
        p(f"{i}. Linie {r['linie']}: {fmt(r['quote'])} % [{fmt(r['ki_unten'])}; {fmt(r['ki_oben'])}] "
          f"– {r['ausfaelle']}/{r['soll']} Soll-Fahrten, {r['tage']} Tage ({r['von']}–{r['bis']}), unklar {r['unklar']}")
    schreibe(os.path.join(a.out, "ranking.csv"), rank,
             ["linie", "quote", "ki_unten", "ki_oben", "ausfaelle", "soll", "unklar", "tage", "von", "bis"])

    p("\n# Anhang: Meldungen je Tag und Quelle\n")
    for d in sorted({k[0] for k in je_tag}):
        p(f"  {d}: " + ", ".join(f"{q} {je_tag[(d, q)]}" for _, q in QUELLEN))
    with open(os.path.join(a.out, "bericht.txt"), "w", encoding="utf-8") as f:
        f.write("\n".join(rep) + "\n")
    print(f"\nErgebnisse in {a.out}")


if __name__ == "__main__":
    main()
