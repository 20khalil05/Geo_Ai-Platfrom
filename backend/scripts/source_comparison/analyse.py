"""Compares TerraClimate water deficit and SPEIbase drought with ERA5-Land-based alternatives.
Run extract.py first (it writes data/rows_<first>.json), then: python analyse.py > results.txt
"""
import json, glob, statistics as st
from collections import defaultdict
import os
D = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data")
rows = [r for f in glob.glob(os.path.join(D, "rows_*.json")) for r in json.load(open(f))]
by = defaultdict(dict)
for r in rows: by[r["name"]][r["season"]] = r
names = list(by)
def corr(a, b):
    ma, mb = st.mean(a), st.mean(b)
    num = sum((x-ma)*(y-mb) for x, y in zip(a, b))
    return num / ((sum((x-ma)**2 for x in a) * sum((y-mb)**2 for y in b)) ** 0.5)
def rate_def(v): return "good" if v < 500 else "fair" if v < 1000 else "poor"
S = list(range(2005, 2025)); REF = list(range(1991, 2021)); LAST10 = list(range(2015, 2025))
print(f"rows={len(rows)} places={len(names)}\n")

print("1) Evaporation demand (PET), mean of seasons 2005–2024, mm/season")
print(f"{'place':24}{'TerraClim':>10}{'ERA5 pev':>10}{'ERA5 PM':>10}")
for n in names:
    g = lambda k: st.mean(by[n][y][k] for y in S)
    print(f"{n:24}{g('tc_pet'):10.0f}{g('e5_pev'):10.0f}{g('e5_pm'):10.0f}")

print("\n2) Water deficit (PET − AET): last-10-season mean and its rating, + season-to-season correlation with TerraClimate (2005–2024)")
print(f"{'place':24}{'TerraClim':>15}{'ERA5-PM':>15}{'r(PM)':>7}{'ERA5-pev':>15}{'r(pev)':>7}")
agree_pm = agree_pev = 0; rs_pm = []; rs_pev = []; gaps_pm = []
for n in names:
    tc = [by[n][y]["tc_def"] for y in S]
    pm = [by[n][y]["e5_pm"] - by[n][y]["e5_aet"] for y in S]
    pv = [by[n][y]["e5_pev"] - by[n][y]["e5_aet"] for y in S]
    m = lambda k: st.mean(k[-10:])
    r1, r2 = corr(tc, pm), corr(tc, pv); rs_pm.append(r1); rs_pev.append(r2)
    gaps_pm.append(m(pm) - m(tc))
    agree_pm += rate_def(m(tc)) == rate_def(m(pm)); agree_pev += rate_def(m(tc)) == rate_def(m(pv))
    print(f"{n:24}{m(tc):7.0f} {rate_def(m(tc)):7}{m(pm):7.0f} {rate_def(m(pm)):7}{r1:7.2f}{m(pv):7.0f} {rate_def(m(pv)):7}{r2:7.2f}")
print(f"→ same rating: ERA5-PM {agree_pm}/{len(names)}, ERA5-pev {agree_pev}/{len(names)}; "
      f"median r: PM {st.median(rs_pm):.2f}, pev {st.median(rs_pev):.2f}; mean gap PM−TC {st.mean(gaps_pm):+.0f} mm")
print("AET check (mm/season, 2005–2024 mean) TerraClim vs ERA5:",
      ", ".join(f"{n.split(' ')[0]} {st.mean(by[n][y]['tc_aet'] for y in S):.0f}/{st.mean(by[n][y]['e5_aet'] for y in S):.0f}" for n in names))

print("\n3) Drought index: SPEIbase SPEI-12 (Aug) vs our own index = (CHIRPS − PET) standardised on 1991–2020 seasons")
print("   correlation 2005–2024 | drought seasons (< −1) in 2005–2024: SPEIbase vs ours | seasons flagged by both")
def z(n, pet_key):
    wb = {y: by[n][y]["chirps"] - by[n][y][pet_key] for y in by[n]}
    ref = [wb[y] for y in REF]; mu, sd = st.mean(ref), st.stdev(ref)
    return {y: (wb[y]-mu)/sd for y in wb}
tot = defaultdict(lambda: [0, 0, 0, []])
print(f"{'place':24}{'SPEIbase':>9} | {'TC-PET (method)':>18} | {'ERA5-PM':>18} | {'ERA5-pev':>18}")
for n in names:
    base = [by[n][y]["speibase"] for y in S]; bd = {y for y in S if by[n][y]["speibase"] < -1}
    line = f"{n:24}{len(bd):9d} |"
    for key in ("tc_pet", "e5_pm", "e5_pev"):
        zz = z(n, key); ours = [zz[y] for y in S]; od = {y for y in S if zz[y] < -1}
        r = corr(base, ours); t = tot[key]; t[0] += len(od); t[1] += len(od & bd); t[2] += len(od | bd); t[3].append(r)
        line += f" r={r:4.2f} n={len(od):2d} both={len(od & bd):2d} |"
    print(line)
nb = sum(1 for n in names for y in S if by[n][y]["speibase"] < -1)
for key, label in (("tc_pet", "TerraClimate PET (method only)"), ("e5_pm", "ERA5 Penman-Monteith"), ("e5_pev", "ERA5 potential evap.")):
    t = tot[key]
    print(f"→ {label:32} median r {st.median(t[3]):.2f}; drought seasons {t[0]} vs SPEIbase {nb}; agreement (both / either) {t[1]}/{t[2]} = {100*t[1]/t[2]:.0f}%")

print("\n4) Does the ERA5 bias cancel once standardised? our index with TerraClimate PET vs with ERA5-PM, 1991–2024")
rs = []; same = either = 0
for n in names:
    a, b = z(n, "tc_pet"), z(n, "e5_pm"); ys = sorted(a)
    rs.append(corr([a[y] for y in ys], [b[y] for y in ys]))
    da = {y for y in ys if a[y] < -1}; db = {y for y in ys if b[y] < -1}; same += len(da & db); either += len(da | db)
print(f"median r {st.median(rs):.2f} (min {min(rs):.2f}); drought seasons flagged by both / either: {same}/{either} = {100*same/either:.0f}%")
print("SPEIbase mean SPEI-12 (Aug) over 2005–2024 by place:", ", ".join(f"{n.split(' ')[0]} {st.mean(by[n][y]['speibase'] for y in S):+.2f}" for n in names))
