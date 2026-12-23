#!/usr/bin/env python3
"""korrelation_62_teil2 — Schichten/Pausen, Morgen nach Musicalabend, 68-Takt morgens vs. 62-Ausfälle.
Läuft lokal auf den Ergebnissen von korrelation_62.py und flotte_einsatz.py:
  python3 analyse/korrelation_62_teil2.py <Ordner analyse mit korrelation_62_ergebnis/ und flotte_einsatz_ergebnis/>
"""
import csv, math, random, statistics, sys
from collections import Counter, defaultdict
from datetime import date, datetime, timedelta

D = sys.argv[1]
K = D + "/korrelation_62_ergebnis/"
WT = ["Mo", "Di", "Mi", "Do", "Fr", "Sa", "So"]
STAMM_PENDEL = {"Nala", "Reiherstieg", "Rafiki"}
rng = random.Random(20261223)
out = []
def p(*s):
    t = " ".join(str(x) for x in s); print(t); out.append(t)
def f1(x, n=1): return "–" if x is None else f"{x:.{n}f}".replace(".", ",")
def rd(path): return list(csv.DictReader(open(path, encoding="utf-8"), delimiter=";"))

# ---------- 62-Fahrten (auswertbare Tage)
f62 = rd(K + "fahrten_62_merkmale.csv")
for f in f62:
    f["ausfall"] = f["ausfall"] == "True"
    f["h"] = int(f["stunde"])
    f["d"] = date.fromisoformat(f["datum"])
tage62 = sorted({f["d"] for f in f62})
schiffe62 = Counter(f["schiff"] for f in f62 if f["status"] == "gefahren" and f["schiff"])
schiffe62_tag = defaultdict(set)
for f in f62:
    if f["status"] == "gefahren" and f["schiff"]:
        schiffe62_tag[f["d"]].add(f["schiff"])

def quote(xs): return 100 * sum(x["ausfall"] for x in xs) / len(xs) if xs else None

def mh(strata):
    R = S = PR = PSQR = QS = 0.0
    for a, b, c, d in strata:
        n = a + b + c + d
        if not n or not (a + b) or not (c + d): continue
        r, s = a * d / n, b * c / n; pp, q = (a + d) / n, (b + c) / n
        R += r; S += s; PR += pp * r; PSQR += pp * s + q * r; QS += q * s
    if not R or not S: return None, None, None
    o = R / S; se = math.sqrt(PR / (2 * R * R) + PSQR / (2 * R * S) + QS / (2 * S * S))
    return o, math.exp(math.log(o) - 1.96 * se), math.exp(math.log(o) + 1.96 * se)

def vergleich(fs, key, schicht, txt):
    mit = [f for f in fs if key(f)]; ohne = [f for f in fs if not key(f)]
    st = defaultdict(lambda: [0, 0, 0, 0])
    for f in fs:
        k = st[schicht(f)]
        if key(f): k[0 if f["ausfall"] else 1] += 1
        else: k[2 if f["ausfall"] else 3] += 1
    o, lo, hi = mh(list(st.values()))
    p(f"- {txt}: mit {f1(quote(mit))} % (n={len(mit)}), ohne {f1(quote(ohne))} % (n={len(ohne)}), "
      f"OR {f1(o, 2)} [{f1(lo, 2)}; {f1(hi, 2)}]")
    return o, lo, hi

def spearman(x, y):
    def rk(v):
        s = sorted(range(len(v)), key=lambda i: v[i]); r = [0] * len(v); i = 0
        while i < len(s):
            j = i
            while j + 1 < len(s) and v[s[j + 1]] == v[s[i]]: j += 1
            for k in range(i, j + 1): r[s[k]] = (i + j) / 2
            i = j + 1
        return r
    a, b = rk(x), rk(y); ma, mb = statistics.mean(a), statistics.mean(b)
    num = sum((u - ma) * (v - mb) for u, v in zip(a, b))
    den = math.sqrt(sum((u - ma) ** 2 for u in a) * sum((v - mb) ** 2 for v in b))
    return num / den if den else None

def boot_rho(x, y, n=2000):
    idx = list(range(len(x))); res = []
    for _ in range(n):
        s = [idx[rng.randrange(len(idx))] for _ in idx]
        r = spearman([x[i] for i in s], [y[i] for i in s])
        if r is not None: res.append(r)
    res.sort(); return res[int(.025 * len(res))], res[int(.975 * len(res))]

# ---------- 1. Pausen aus Flotteneinsatz (10-min-Raster)
p("# 1. Pausen und Ablösung der Schiffe, die 62 fahren\n")
z = defaultdict(list)
for r in csv.DictReader(open(D + "/flotte_einsatz_ergebnis/zustand.csv", encoding="utf-8"), delimiter=";"):
    z[(r["datum"], r["schiff"])].append((r["zeit"], r["zustand"]))
pausen = []   # (datum, schiff, start_h, dauer_min)
for (d, s), xs in z.items():
    dd = date.fromisoformat(d)
    if s not in schiffe62_tag.get(dd, ()): continue
    xs.sort()
    i = 0
    while i < len(xs):
        if xs[i][1] in ("betriebshof", "liegeplatz") and i > 0 and xs[i - 1][1] == "einsatz":
            j = i
            while j < len(xs) and xs[j][1] in ("betriebshof", "liegeplatz"): j += 1
            if j < len(xs) and xs[j][1] == "einsatz":
                dauer = (j - i) * 10
                h, m = map(int, xs[i][0].split(":"))
                pausen.append((dd, s, h + m / 60, dauer))
            i = j
        else:
            i += 1
kurz = [x for x in pausen if 20 <= x[3] <= 90]
lang = [x for x in pausen if x[3] > 90]
p(f"Unterbrechungen im Einsatz (Betriebshof/Liegeplatz, danach wieder im Einsatz) bei Schiffen, die am selben Tag 62 fuhren: "
  f"{len(pausen)}; 20–90 min: {len(kurz)}, > 90 min: {len(lang)}")
for name, xs in (("20–90 min (Pause)", kurz), ("> 90 min (Abstellen/Schichtlücke)", lang)):
    for wt_name, cond in (("Mo–Fr", lambda d: d.weekday() < 5), ("Sa/So", lambda d: d.weekday() >= 5)):
        c = Counter(int(x[2]) for x in xs if cond(x[0]))
        nt = len({d for d in tage62 if cond(d)})
        p(f"  {name}, {wt_name}, Beginn je Stunde (je Tag): " +
          ", ".join(f"{h} {f1(c[h] / nt)}" for h in range(5, 24) if c[h]))
dauer = [x[3] for x in kurz]
p(f"  Dauer der Pausen: Median {statistics.median(dauer) if dauer else '–'} min")
# Pausen der 62-Schiffe je Stunde vs. Ausfallquote je Stunde (Mo–Fr)
p("\nMo–Fr je Stunde: Schiffe der 62 in Pause/Abstellung (Schiff-Stunden je Tag) und Ausfallquote 62")
pause_h = Counter()
for (d, s, h0, du) in pausen:
    if d.weekday() >= 5: continue
    t = h0
    while t < h0 + du / 60:
        pause_h[int(t)] += 1 / 6; t += 1 / 6
nwt = len({d for d in tage62 if d.weekday() < 5})
xs_p, ys_p = [], []
for h in range(5, 24):
    fs = [f for f in f62 if f["h"] == h and f["d"].weekday() < 5]
    if not fs: continue
    xs_p.append(pause_h[h] / nwt); ys_p.append(quote(fs))
    p(f"  {h:02d} Uhr: Pause {f1(pause_h[h] / nwt, 2)} Schiff-h/Tag, Ausfall {f1(quote(fs))} %")
p(f"  Rangkorrelation Stunde (Pause vs. Ausfall): {f1(spearman(xs_p, ys_p), 2)} (nur 19 Stunden, beschreibend)")

# Je Fahrt: fehlt in dieser Stunde ein 62-Schiff wegen Pause?
pause_set = defaultdict(int)   # (datum, stunde) -> Anzahl 62-Schiffe in Pause
for (d, s, h0, du) in kurz:
    for h in range(int(h0), int(h0 + du / 60) + 1):
        pause_set[(d, h)] += 1
p("")
vergleich(f62, lambda f: pause_set.get((f["d"], f["h"]), 0) > 0,
          lambda f: (f["h"], f["d"].weekday() >= 5),
          "62-Fahrt in einer Stunde, in der ein 62-Schiff 20–90 min Pause macht (bereinigt nach Stunde, WT/WE)")

# ---------- 2. Morgen nach Musicalabend
p("\n# 2. Ausfälle der 62 am Morgen nach einem Musicalabend\n")
legs = rd(K + "pendelfahrten.csv")
spaet = defaultdict(lambda: [0, 0, set()])   # datum -> [Fahrten ab 21 Uhr, davon Linienschiffe, Schiffe]
for l in legs:
    t = datetime.fromisoformat(l["ab"][:19])
    tag = (t - timedelta(hours=4)).date()   # Fahrten nach Mitternacht zum Vorabend
    if t.hour >= 21 or t.hour < 2:
        spaet[tag][0] += 1
        if l["schiff"] not in STAMM_PENDEL:
            spaet[tag][1] += 1; spaet[tag][2].add(l["schiff"])
abend_ende = {}
for ph in rd(K + "pendelphasen.csv"):
    t = datetime.fromisoformat(ph["bis"][:19]); tag = date.fromisoformat(ph["datum"])
    abend_ende[tag] = max(abend_ende.get(tag, t), t)
morgen = [f for f in f62 if 5 <= f["h"] <= 10]
for f in morgen:
    v = f["d"] - timedelta(days=1)
    f["vorabend_spaet"] = spaet[v][0] >= 4
    f["vorabend_linie"] = spaet[v][1] >= 2
    f["vorabend_schiff_selbst"] = False
vergleich(morgen, lambda f: f["vorabend_spaet"], lambda f: (f["h"], f["d"].weekday()),
          "62-Fahrt 5–10 Uhr nach Vorabend mit ≥ 4 Pendelfahrten ab 21 Uhr (bereinigt nach Stunde und Wochentag)")
vergleich(morgen, lambda f: f["vorabend_linie"], lambda f: (f["h"], f["d"].weekday()),
          "… davon ≥ 2 Fahrten durch Linienschiffe (nicht Nala/Reiherstieg)")
p("Je Wochentag (Morgen 5–10 Uhr): Anteil Tage mit spätem Pendel am Vorabend, Ausfallquote mit/ohne")
for i in range(7):
    xs = [f for f in morgen if f["d"].weekday() == i]
    mit = [f for f in xs if f["vorabend_spaet"]]; ohne = [f for f in xs if not f["vorabend_spaet"]]
    nt = len({f["d"] for f in xs}); nm = len({f["d"] for f in mit})
    p(f"  {WT[i]}: {nm}/{nt} Tage, mit {f1(quote(mit))} % (n={len(mit)}), ohne {f1(quote(ohne))} % (n={len(ohne)})")
# Ruhezeit: Schiff, das spät Pendel fuhr, fährt es morgens 62?
ruhe = Counter()
for v, (n, nl, ss) in spaet.items():
    nxt = v + timedelta(days=1)
    for s in ss:
        frueh = [f for f in morgen if f["d"] == nxt and f["schiff"] == s and f["status"] == "gefahren"]
        ruhe["schiff_spaet"] += 1
        if frueh: ruhe["faehrt_morgens_62"] += 1
p(f"Linienschiffe im späten Pendel: {ruhe['schiff_spaet']} Schiff-Abende, davon fährt das Schiff am nächsten Morgen 5–10 Uhr 62: "
  f"{ruhe['faehrt_morgens_62']} (Schiff, nicht Besatzung)")

# ---------- 3. 68-Takt morgens vs. 62
p("\n# 3. Airbus-Takt (68) morgens und Ausfälle der 62\n")
ab = defaultdict(set)
for r in rd(K + "airbus_stunden.csv"):
    ab[(date.fromisoformat(r["datum"]), int(r["stunde"]))] = set(s.strip() for s in r["schiffe"].split(",") if s.strip())
stamm62 = {s for s, n in schiffe62.most_common() if n >= 400}
p("Stammschiffe der 62 (≥ 400 gefahrene 62-Fahrten): " + ", ".join(sorted(stamm62)))
werktage = [d for d in tage62 if d.weekday() < 5]
rows = []
for d in werktage:
    morgen_schiffe = set().union(*(ab.get((d, h), set()) for h in range(5, 10)))
    schiff_h = sum(len(ab.get((d, h), ())) for h in range(5, 10))
    stamm_auf_68 = morgen_schiffe & stamm62
    f_m = [f for f in f62 if f["d"] == d and 6 <= f["h"] <= 11]
    rows.append({"d": d, "n68": len(morgen_schiffe), "sh68": schiff_h, "stamm": len(stamm_auf_68),
                 "q62": quote(f_m), "n62": len(f_m), "a62": sum(f["ausfall"] for f in f_m),
                 "schiffe62": len(schiffe62_tag[d])})
rows = [r for r in rows if r["n62"]]
p(f"Werktage: {len(rows)}. Verschiedene Schiffe am Airbus 5–10 Uhr je Tag: " +
  ", ".join(f"{k}: {v} Tage" for k, v in sorted(Counter(r['n68'] for r in rows).items())))
p("Stammschiffe der 62 morgens am Airbus je Tag: " +
  ", ".join(f"{k}: {v} Tage" for k, v in sorted(Counter(r['stamm'] for r in rows).items())))
for key, txt in (("n68", "Schiffe am Airbus 5–10 Uhr"), ("sh68", "Schiff-Stunden am Airbus 5–10 Uhr"),
                 ("stamm", "62-Stammschiffe am Airbus 5–10 Uhr")):
    x = [r[key] for r in rows]; y = [r["q62"] for r in rows]
    lo, hi = boot_rho(x, y)
    p(f"- Tage: {txt} vs. Ausfallquote 62 6–11 Uhr: Spearman {f1(spearman(x, y), 2)} [{f1(lo, 2)}; {f1(hi, 2)}]")
grp = defaultdict(lambda: [0, 0, 0])
for r in rows:
    k = min(r["stamm"], 3)
    grp[k][0] += r["a62"]; grp[k][1] += r["n62"]; grp[k][2] += 1
p("Ausfallquote 62 6–11 Uhr nach Zahl der 62-Stammschiffe morgens am Airbus:")
for k in sorted(grp):
    a, n, t = grp[k]
    p(f"  {k}{'+' if k == 3 else ''}: {f1(100 * a / n)} % ({a}/{n}, {t} Tage)")
grp = defaultdict(lambda: [0, 0, 0])
for r in rows:
    k = min(r["n68"], 5)
    grp[k][0] += r["a62"]; grp[k][1] += r["n62"]; grp[k][2] += 1
p("Ausfallquote 62 6–11 Uhr nach Zahl verschiedener Schiffe morgens am Airbus:")
for k in sorted(grp):
    a, n, t = grp[k]
    p(f"  {k}{'+' if k == 5 else ''}: {f1(100 * a / n)} % ({a}/{n}, {t} Tage)")
# zeitversetzt, innerhalb des Tages: Schiffe am Airbus in h-2..h vs. 62-Ausfall in h
p("\nJe Fahrt (Mo–Fr, 6–11 Uhr), bereinigt nach Stunde:")
for lag, txt in ((0, "selbe Stunde"), (1, "Vorstunde"), (2, "zwei Stunden vorher")):
    vergleich([f for f in f62 if f["d"].weekday() < 5 and 6 <= f["h"] <= 11],
              lambda f, lag=lag: len(ab.get((f["d"], f["h"] - lag), ())) >= 3,
              lambda f: f["h"], f"≥ 3 Schiffe am Airbus, {txt}")
    vergleich([f for f in f62 if f["d"].weekday() < 5 and 6 <= f["h"] <= 11],
              lambda f, lag=lag: len(ab.get((f["d"], f["h"] - lag), set()) & stamm62) >= 1,
              lambda f: f["h"], f"62-Stammschiff am Airbus, {txt}")
# Schiffe auf der 62 morgens vs. Ausfall
x = [r["schiffe62"] for r in rows]; y = [r["q62"] for r in rows]
p(f"\nKontrolle: Zahl verschiedener Schiffe auf der 62 am Tag vs. Ausfallquote 6–11 Uhr: Spearman {f1(spearman(x, y), 2)}")
with open("bericht_teil2.txt", "w", encoding="utf-8") as fh:
    fh.write("\n".join(out) + "\n")
with open("tage_68_62.csv", "w", encoding="utf-8", newline="") as fh:
    w = csv.writer(fh, delimiter=";")
    w.writerow(["datum", "schiffe_airbus_5_10", "schiffstunden_airbus_5_10", "stammschiffe62_airbus", "ausfall62_6_11", "soll62_6_11", "quote62_6_11"])
    for r in rows:
        w.writerow([r["d"], r["n68"], r["sh68"], r["stamm"], r["a62"], r["n62"], round(r["q62"], 2)])

# Nachtrag: Pausenbeginn in derselben oder der Vorstunde
start_cnt = Counter()
for (d, s, h0, du) in pausen:
    if du >= 20:
        start_cnt[(d, int(h0))] += 1
p("\n# Nachtrag Pausenbeginn")
for k in (1, 2):
    vergleich(f62, lambda f, k=k: start_cnt.get((f["d"], f["h"]), 0) + start_cnt.get((f["d"], f["h"] - 1), 0) >= k,
              lambda f: (f["h"], f["d"].weekday() >= 5),
              f"≥ {k} Schiff(e) der 62 beginnen in dieser oder der Vorstunde eine Pause/Abstellung ≥ 20 min")
# Tagesebene: Pausenbeginn 8–10 Uhr und 18–20 Uhr vs Ausfälle in diesen Fenstern
for (a, b) in ((8, 10), (18, 20)):
    xs, ys = [], []
    for d in werktage:
        fs = [f for f in f62 if f["d"] == d and a <= f["h"] <= b]
        if not fs: continue
        xs.append(sum(start_cnt.get((d, h), 0) for h in range(a, b + 1))); ys.append(quote(fs))
    lo, hi = boot_rho(xs, ys)
    p(f"- Werktage: Pausenbeginne {a}–{b} Uhr vs. 62-Ausfallquote {a}–{b} Uhr: Spearman {f1(spearman(xs, ys), 2)} [{f1(lo, 2)}; {f1(hi, 2)}], n={len(xs)}")
with open("bericht_teil2.txt", "w", encoding="utf-8") as fh:
    fh.write("\n".join(out) + "\n")
