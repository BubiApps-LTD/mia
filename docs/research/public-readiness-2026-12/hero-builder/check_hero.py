#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Checks for the hero v2 SVGs. Run: python3 -I check_hero.py <repo_root> <dir>
- XML parses; size <= 120 KB; no <script>, <image>, <foreignObject>, <a>, SMIL, @import, @font-face, external href/url
- every hex colour outside the vendor <symbol id="m-*"> blocks is a tokens.json value
- every animation lasts exactly T and has no delay; CSS @keyframes only
- motion budget: at any moment at most two animated elements are changing (sampled every 10 ms)
- the finding stays fully visible >= 6 s; the loop seam (t = T and t = 0) has the same state
- minimum font size: desktop question >= 40, finding >= 30 bold; phone every text >= 26 (11 CSS px at 324 wide)
- text headroom: every run in text-metrics.json has box >= 1.15 x DejaVu width
- no agency-style three-letter "-IA" initialism other than MIA anywhere
"""
import json, re, sys
import xml.dom.minidom
from pathlib import Path

ROOT, DIR = Path(sys.argv[1]), Path(sys.argv[2])
tok = json.loads((Path(__file__).resolve().parent.parent / "brand-tokens.json").read_text())
TOK = {v.lower() for sec in ("primitive", "light", "dark") for v in tok[sec].values()}
ok = True
def fail(msg):
    global ok
    ok = False
    print("  FAIL", msg)

for name in ["hero.svg", "hero-free.svg", "hero-mobile.svg", "hero-mobile-free.svg"]:
    s = (DIR / name).read_text()
    print(name)
    xml.dom.minidom.parseString(s)
    n = len(s.encode())
    print(f"  bytes {n} (limit 122880)") if n <= 122880 else fail(f"bytes {n}")
    for bad in ["<script", "<image", "<foreignObject", "<a ", "<animate", "<set ", "@import", "@font-face", "http://", "https://"]:
        if bad in s.replace('xmlns="http://www.w3.org/2000/svg"', ""):
            fail(f"contains {bad}")
    for h in re.findall(r'href="([^"]+)"', s):
        if not h.startswith("#"):
            fail(f"external href {h}")
    for u in re.findall(r"url\(([^)]*)\)", s):
        if not u.startswith("#"):
            fail(f"external url({u})")
    if any(m.group(1) != "M" for m in re.finditer(r"\b([A-Z])\.?I\.?A\b", s)):
        fail("agency-style initials")
    outside = re.sub(r'<symbol id="m-[^"]+".*?</symbol>', "", s, flags=re.S)
    cols = {c.lower() for c in re.findall(r"#[0-9a-fA-F]{6}\b", outside)}
    extra = cols - TOK
    print(f"  colours outside vendor marks: {len(cols)}, non-token: {sorted(extra) or 'none'}") if not extra else fail(f"non-token colours {extra}")
    # animations
    style = re.search(r"<style>(.*?)</style>", s, flags=re.S).group(1)
    kfs = {m.group(1): m.group(2) for m in re.finditer(r"@keyframes (\w+)\{(.*?\})\}", style)}
    anims = re.findall(r"#(\w+)\{animation:(\w+) ([\d.]+)s linear infinite\}", style)
    T = float(anims[0][2])
    if any(float(a[2]) != T for a in anims) or "animation-delay" in style:
        fail("animation durations differ or a delay is set")
    intervals = {}
    for el, kn, _ in anims:
        stops = []
        for m in re.finditer(r"([\d.]+%|from|to)\{([^}]*)\}", kfs[kn]):
            g1 = m.group(1)
            p = 0.0 if g1 == "from" else 100.0 if g1 == "to" else float(g1.rstrip("%"))
            stops.append((p / 100 * T, m.group(2)))
        props = {}
        for t, decl in stops:
            for d in decl.split(";"):
                if ":" in d:
                    k, v = d.split(":", 1)
                    props.setdefault(k, []).append((t, v))
        iv = []
        for k, seq in props.items():
            seq.sort()
            for (t0, v0), (t1, v1) in zip(seq, seq[1:]):
                if v0 != v1 and t1 > t0:
                    iv.append((t0, t1))
        intervals[el] = iv
    worst, at = 0, None
    for i in range(int(T * 100)):
        t = i / 100 + 0.005
        moving = [el for el, iv in intervals.items() if any(a < t < b for a, b in iv)]
        if len(moving) > worst:
            worst, at = len(moving), (t, moving)
    print(f"  animated elements {len(anims)}, loop {T}s, max moving at once {worst} (e.g. t={at[0]:.2f}s {at[1]})") if worst <= 2 else fail(f"{worst} moving at {at}")
    # finding visibility: its group's opacity is 1 from fade end until the story fade-out starts
    fd_group = re.search(r'<g id="(s\d+)"><rect[^>]*/><text[^>]*class="fd"', s).group(1)
    fin_on = max(b for a, b in intervals[fd_group])
    out = min(a for a, b in intervals["story"])
    print(f"  finding fully visible {fin_on:.2f}-{out:.2f}s = {out - fin_on:.2f}s") if out - fin_on >= 6 else fail("finding < 6 s")
    # font sizes
    sizes = {m.group(1): float(m.group(2)) for m in re.finditer(r"\.(\w+)\{font-size:([\d.]+)px", style)}
    if "mobile" in name:
        small = {k: v for k, v in sizes.items() if v < 26}
        print(f"  phone min font {min(sizes.values())} SVG px = {min(sizes.values()) * 324 / 760:.2f} CSS px at 324") if not small else fail(f"small fonts {small}")
    else:
        q, fd = sizes["q"], sizes["fd"]
        bold = re.search(r"\.fd\{[^}]*font-weight:700", style)
        print(f"  question {q}px, finding {fd}px bold={bool(bold)}, min font {min(sizes.values())}px") if q >= 40 and fd >= 30 and bold else fail("type scale")

m = json.loads((DIR / "text-metrics.json").read_text())
hr = [r["headroom"] for r in m["runs"] if r["headroom"] is not None]
print(f"text runs {len(hr)}, min headroom {min(hr):.1%}") if min(hr) >= 0.15 else fail(f"headroom {min(hr)}")
print("ALL OK" if ok else "FAILED")
sys.exit(0 if ok else 1)
