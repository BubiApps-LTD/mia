#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""MIA README hero, version 2 (base: h1 'Signal flow'). One generator, one COPY dict, colours from tokens.json only.

Run:  python3 -I build_hero_v2.py <repo_root> <out_dir> [<logo_dir>]
Writes hero.svg (vendor source marks), hero-free.svg (permission-free chips: name + MIA-drawn glyph),
hero-mobile.svg and hero-mobile-free.svg (portrait recomposition), and text-metrics.json (every text run with
its box, measured with DejaVu Sans as the wide worst case; the build fails if any run has < 15 % width headroom).

Research copy (public-readiness pack, 2026-12-21). The SVG output carries vendor marks and is not committed; write it to a
scratch folder. P25.03 turns this prototype into the real generator. Known gaps against the owner decisions of
2026-12-21, kept as found so the copy matches the judged prototype:
  * Superseded 2026-12-21: the owner chose the nameplate (decisions.md). logo_symbols() still reads the round-2
    insignia files (mark.svg, logo-dark.svg); pass the nameplate files as <logo_dir> once P23.01 has drawn them
    (the default is docs/assets/brand/, whose current files may not match the expected shapes).
  * The Apple logo is never used: apple_ads and app_store_connect must become text tiles (J-10, P23.03).
  * Copy fixes J-06 (PR #212, no "per install"), J-08 (no ECB FX tile) and J-39 belong to P25.03.

Rules this file follows (sources in hero-design.md of the research pack):
  * the resting state (no animation, reduced motion, WebKit <img>) is the complete end frame: every default style
    is the end state, and @keyframes only take things away before their beat;
  * vendor marks are static, unmodified, full opacity, on a neutral paper tile; the read highlight is a frame drawn
    around the whole chip, never on the mark; anything that fades uses MIA-drawn glyphs only (legal-brand.md 3.2);
  * agents are names in text; the agent card is MIA's own, not a vendor chat UI;
  * one travelling pulse at a time, plus the slow scan ring: at most two things move at once;
  * every animation runs for exactly T seconds with no delay, so a frame at time t is reproducible by
    `animation-delay:-t s; animation-play-state:paused` (used by the render script).
"""
import json, math, re, sys
from pathlib import Path
from PIL import ImageFont

ROOT = Path(sys.argv[1]); OUT = Path(sys.argv[2])
HERE = Path(__file__).resolve().parent
MARKS = ROOT / "panel/src/sources/marks"
LOGO = Path(sys.argv[3]) if len(sys.argv) > 3 else ROOT / "docs/assets/brand"
TOKENS = json.loads((HERE.parent / "brand-tokens.json").read_text())

# ------------------------------------------------------------------------------------------------ COPY (one dict)
# Story and numbers: demo-story.md section 1 (seeded parameters; the README quotes a recorded run later).
COPY = {
    "agents_label": "YOUR AGENT",
    "agents": ["Claude Code", "Codex", "Cursor", "ChatGPT", "any MCP client"],
    "question": "Why is Snap Recipes earning less than my other apps?",
    # (glyph, source, what, value). Arrows are words: Noto Sans has no U+2192, so a fallback font drew it.
    "evidence": [
        ("subs", "RevenueCat", "trial starts per install", "Android 7% to 2%"),
        ("store", "Stores", "Google Play release", "4.12.0, 100% on Aug 21"),
        ("analytics", "GA4", "paywall tap to purchase", "82% to 30%"),
        ("code", "GitHub", "paywall code", "commit #212, Aug 11"),
        ("memory", "Memory", "notes from last time", ""),
    ],
    # phone: the same five facts, cut to fit 26 px type
    "evidence_mobile": [
        ("subs", "RevenueCat", "Android trials", "7% to 2%"),
        ("store", "Google Play", "4.12.0 at 100%", "Aug 21"),
        ("analytics", "GA4", "tap to purchase", "82% to 30%"),
        ("code", "GitHub", "paywall code", "#212, Aug 11"),
        ("memory", "Memory", "notes from last time", ""),
    ],
    "thinking": "Your agent compares the numbers…",
    # no-break spaces keep "Google Play" and the button label on one line
    "finding": "Commit #212 picks the annual plan by an ID that Google\u00a0Play writes differently, "
               "so \u201cStart\u00a0free\u00a0trial\u201d does nothing.",
    "close": "Fix suggested · saved to project memory",
    "close_mobile": "Fix suggested · saved to memory",
    "server": "your server",
    "memory": "project memory",
    "fx": "ECB FX rates",
    "mcp": "MCP",
    "caption": "Mobile Intelligence Agent",
    "groups": [  # label, sources (connector ids) in display order
        ("ADS", ["google_ads", "meta_ads", "tiktok_ads", "apple_ads"]),
        ("REVENUE", ["revenuecat", "adapty", "superwall", "admob", "applovin_max"]),
        ("STORES", ["app_store_connect", "google_play"]),
        ("ANALYTICS", ["ga4", "bigquery_bridge", "appsflyer", "adjust", "tenjin"]),
        ("CODE", ["github"]),
    ],
    "free_groups": ["Ads", "Revenue", "Stores", "Analytics", "Code"],  # phone, permission-free band
}
NAMES = {"google_ads": "Google Ads", "meta_ads": "Meta Ads", "tiktok_ads": "TikTok Ads", "apple_ads": "Apple Ads",
         "revenuecat": "RevenueCat", "adapty": "Adapty", "superwall": "Superwall", "admob": "AdMob",
         "applovin_max": "AppLovin MAX", "app_store_connect": "App Store Connect", "google_play": "Google Play",
         "ga4": "GA4", "bigquery_bridge": "BigQuery", "appsflyer": "AppsFlyer", "adjust": "Adjust",
         "tenjin": "Tenjin", "github": "GitHub"}
GLYPH_OF = {"google_ads": "ads", "meta_ads": "ads", "tiktok_ads": "ads", "apple_ads": "ads", "revenuecat": "subs",
            "adapty": "subs", "superwall": "subs", "admob": "adrev", "applovin_max": "adrev",
            "app_store_connect": "store", "google_play": "store", "ga4": "analytics", "bigquery_bridge": "warehouse",
            "appsflyer": "attribution", "adjust": "attribution", "tenjin": "attribution", "github": "code"}
# reads in order: (group index, connector ids framed); the fifth read is project memory
READS = [(1, ["revenuecat"]), (2, ["google_play"]), (3, ["ga4"]), (4, ["github"]), (None, ["memory"])]
# marks whose file carries its own clear space fill the tile (panel/src/sources/provider-marks.ts `clearspace`)
CLEARSPACE = {"revenuecat", "applovin_max"}
NO_FILE = {"adjust"}  # the panel shows a monogram; no vector file exists (provider-marks.ts adjust.reason)

# ------------------------------------------------------------------------------------------------ timing (seconds)
T = 18.0
REQ = (0.6, 0.7)                                   # request pulse card -> MIA
READ_T = [1.5 + 1.3 * k for k in range(5)]         # frame 0.3 s, pulse 0.65 s, chip 0.3 s
THINK = (8.2, 9.8)
FIND = 10.0
SAVE = (10.8, 0.7)
CLOSE = 11.5
INGEST = [12.2 + 1.0 * g for g in range(5)]        # dim sync pulses during the hold, one at a time
OUT_T = 17.4                                       # story fades 17.4-17.9; 17.9-18.0 = base frame

# ------------------------------------------------------------------------------------------------ colours (tokens)
P, D = TOKENS["primitive"], TOKENS["dark"]
INK, RAISED, DEEP, RULE = P["ink"], P["ink-raised"], P["ink-deep"], P["ink-rule"]
SLATE, SLATE_L, PAPER, PAPER_R, BONE = P["slate"], P["slate-light"], P["paper"], P["paper-raised"], P["bone"]
BRASS, BRASS_PULSE, BRASS_WASH = P["brass"], P["brass-pulse"], P["brass-wash-dark"]
OK = D["success"]
SANS = 'ui-sans-serif,system-ui,-apple-system,"Segoe UI",Roboto,"Helvetica Neue",Arial,sans-serif'

# ------------------------------------------------------------------------------------------------ text measurement
DJ = {False: "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf", True: "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"}
_fonts = {}
def dj(s, size, bold=False, ls=0.0):
    k = (size, bold)
    if k not in _fonts:
        _fonts[k] = ImageFont.truetype(DJ[bold], size)
    return _fonts[k].getlength(s) + ls * max(0, len(s) - 1)
HEAD = 1.15

def esc(s):
    return s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")

def wrap(text, size, bold, box, ls=0.0):
    """Balanced wrap: the fewest lines that fit `box` with 15 % headroom, then the smallest longest line."""
    words = text.split(" ")
    fits = lambda a, b: dj(" ".join(words[a:b]), size, bold, ls) * HEAD <= box
    n = len(words)
    for lines in range(1, n + 1):
        best = None
        def rec(i, left, acc):
            nonlocal best
            if left == 1:
                if fits(i, n):
                    cand = acc + [(i, n)]
                    worst = max(dj(" ".join(words[a:b]), size, bold, ls) for a, b in cand)
                    if best is None or worst < best[0]:
                        best = (worst, cand)
                return
            for j in range(i + 1, n - left + 2):
                if not fits(i, j):
                    break
                rec(j, left - 1, acc + [(i, j)])
        rec(0, lines, [])
        if best:
            return [" ".join(words[a:b]) for a, b in best[1]]
    raise SystemExit(f"cannot wrap {text!r} into {box}")


def wrap_tokens(tokens, sep, size, bold, box):
    """Wrap a list of names joined by `sep`; a line never starts with the separator."""
    best = None
    n = len(tokens)
    for k in range(1, n):
        a, b = tokens[:k], tokens[k:]
        wa, wb = (dj(sep.join(x), size, bold) * HEAD for x in (a, b))
        if wa <= box and wb <= box and (best is None or max(wa, wb) < best[0]):
            best = (max(wa, wb), [a, b])
    if dj(sep.join(tokens), size, bold) * HEAD <= box:
        return [tokens]
    if best is None:
        raise SystemExit("names do not fit in two lines")
    return best[1]


class Doc:
    def __init__(self, name, w, h):
        self.name, self.W, self.H = name, w, h
        self.body, self.css, self.rules, self.runs, self.pulses, self.front = [], [], [], [], [], []
        self.n = 0

    # every <text> goes through here: (text runs, box) are recorded for the headroom check
    def text(self, x, y, runs, box, cls, anchor="start", eid=None, size=None, bold=False, ls=0.0):
        """runs: list of (string, tspan class or '', size, bold)."""
        width = sum(dj(s, sz, b, ls) for s, _, sz, b in runs)
        label = "".join(s for s, *_ in runs)
        self.runs.append({"file": self.name, "text": label, "dejavu_px": round(width, 1), "box_px": round(box, 1),
                          "headroom": round(box / width - 1, 3) if width else None, "x": x, "y": y, "anchor": anchor})
        spans = "".join(f'<tspan class="{c}">{esc(s)}</tspan>' if c else esc(s) for s, c, _, _ in runs)
        a = f' text-anchor="{anchor}"' if anchor != "start" else ""
        i = f' id="{eid}"' if eid else ""
        return f'<text{i} x="{x:.1f}" y="{y:.1f}"{a} class="{cls}">{spans}</text>'

    def kf(self, frames):
        """frames: list of (time s, css decl). Times outside [0, T] are clamped."""
        self.n += 1
        name = f"k{self.n}"
        parts = []
        for t, decl in frames:
            parts.append(f"{max(0, min(100, t / T * 100)):.2f}%{{{decl}}}")
        self.css.append(f"@keyframes {name}{{{''.join(parts)}}}")
        return name

    def animate(self, eid, name):
        self.rules.append(f"#{eid}{{animation:{name} {T}s linear infinite}}")

    def fade_in(self, eid, on, dur=0.3):
        self.animate(eid, self.kf([(0, "opacity:0"), (on, "opacity:0"), (on + dur, "opacity:1"), (T, "opacity:1")]))

    def pulse(self, eid, d, length, start, dur, cls="pul", dash=22):
        L = length
        self.pulses.append(f'<path id="{eid}" d="{d}" class="{cls}" style="stroke-dasharray:{dash} {L + 60:.0f};'
                         f'stroke-dashoffset:{dash}"/>')
        self.animate(eid, self.kf([(0, f"stroke-dashoffset:{dash};opacity:0"), (start, f"stroke-dashoffset:{dash};opacity:0"),
                                   (start + 0.01, "opacity:1"), (start + dur - 0.01, "opacity:1"),
                                   (start + dur, f"stroke-dashoffset:{-L:.0f};opacity:0"), (T, f"stroke-dashoffset:{-L:.0f};opacity:0")]))


# ------------------------------------------------------------------------------------------------ geometry helpers
def seglen(pts):
    return sum(math.dist(a, b) for a, b in zip(pts, pts[1:]))
def bez(p0, p1, p2, p3, n=40):
    out = []
    for i in range(n + 1):
        t = i / n
        out.append(tuple((1 - t) ** 3 * a + 3 * (1 - t) ** 2 * t * b + 3 * (1 - t) * t * t * c + t ** 3 * d
                         for a, b, c, d in zip(p0, p1, p2, p3)))
    return out

# ------------------------------------------------------------------------------------------------ symbols
def vendor_symbol(pid):
    t = (MARKS / f"{pid}.svg").read_text()
    t = re.sub(r"<\?xml[^>]*\?>", "", t)
    t = re.sub(r"<title>.*?</title>", "", t, flags=re.S)
    m = re.search(r"<svg([^>]*)>(.*)</svg>", t, flags=re.S)
    attrs, body = m.group(1), m.group(2).strip()
    vb = re.search(r'viewBox="([^"]+)"', attrs).group(1)
    root_fill = re.search(r'\sfill="([^"]+)"', attrs)
    body = re.sub(r">\s+<", "><", body)
    if root_fill:
        body = f'<g fill="{root_fill.group(1)}">{body}</g>'
    return f'<symbol id="m-{pid}" viewBox="{vb}">{body}</symbol>'

GLYPHS = {  # MIA-drawn category pictograms, 24 box, stroke only; none traced from a vendor shape
    "ads": '<path d="M4 10v4h3l8 4.5v-13L7 10z"/><path d="M18 9.5a3.2 3.2 0 0 1 0 5"/><path d="M7 14l1.5 5"/>',
    "subs": '<ellipse cx="12" cy="7" rx="6.5" ry="2.6"/><path d="M5.5 7v4.5c0 1.4 2.9 2.6 6.5 2.6s6.5-1.2 6.5-2.6V7"/>'
            '<path d="M5.5 11.5V16c0 1.4 2.9 2.6 6.5 2.6s6.5-1.2 6.5-2.6v-4.5"/>',
    "adrev": '<rect x="3" y="4.5" width="13" height="11" rx="2"/><path d="M6 8.5h7M6 11.5h4"/>'
             '<circle cx="17" cy="16.5" r="4.5"/><path d="M17 14.5v4"/>',
    "fx": '<path d="M5 9h13M15 6l3 3-3 3"/><path d="M19 15H6M9 12l-3 3 3 3"/>',
    "store": '<path d="M5.5 9h13l-1.2 10.5H6.7z"/><path d="M9 9V7.5a3 3 0 0 1 6 0V9"/>',
    "analytics": '<path d="M4 4v16h16"/><path d="M7.5 15l3.5-4 3 2.5 5-6"/>',
    "warehouse": '<ellipse cx="12" cy="6" rx="7" ry="2.6"/><path d="M5 6v12c0 1.4 3.1 2.6 7 2.6s7-1.2 7-2.6V6"/>'
                 '<path d="M5 12c0 1.4 3.1 2.6 7 2.6s7-1.2 7-2.6"/>',
    "attribution": '<circle cx="6" cy="12" r="2.6"/><circle cx="18" cy="6" r="2.6"/><circle cx="18" cy="18" r="2.6"/>'
                   '<path d="M8.4 10.8l7.2-3.6M8.4 13.2l7.2 3.6"/>',
    "code": '<path d="M9 7l-5 5 5 5M15 7l5 5-5 5"/>',
    "memory": '<rect x="5" y="3.5" width="14" height="17" rx="2"/><path d="M8.5 8.5h7M8.5 12h7M8.5 15.5h4"/>',
}

def logo_symbols():
    mark = (LOGO / "mark.svg").read_text()
    paths = "".join(re.findall(r"<path[^>]*/>", mark))
    dark = (LOGO / "logo-dark.svg").read_text()
    word = re.search(r'(<g transform="translate\(86 47\)[^>]*>.*?</g>)', dark, flags=re.S).group(1)
    return (f'<symbol id="mia" viewBox="0 0 64 64">{paths}</symbol>'
            f'<symbol id="lockup" viewBox="0 0 215.3 64"><use href="#mia" width="64" height="64"/>{word}</symbol>')


def defs(free, used):
    out = [logo_symbols()]
    for g in sorted({"memory", "fx", "check"} | {GLYPH_OF[p] for p in NAMES} | {e[0] for e in COPY["evidence"]}):
        if g == "check":
            continue
        out.append(f'<symbol id="g-{g}" viewBox="0 0 24 24"><g fill="none" stroke-width="1.8" stroke-linecap="round" '
                   f'stroke-linejoin="round">{GLYPHS[g]}</g></symbol>')
    if not free:
        out += [vendor_symbol(p) for p in used if p not in NO_FILE]
    return "".join(out)


def tile(pid, x, y, s, free, glyph_cls="gl-src"):
    """A source tile. Vendor mode: the bundled mark, unmodified, on a static paper tile. Free mode (or no vendor
    file): a MIA glyph on an ink tile."""
    if free or pid in NO_FILE or pid in ("memory", "fx"):
        g = pid if pid in ("memory", "fx") else GLYPH_OF[pid]
        return (f'<rect x="{x:.1f}" y="{y:.1f}" width="{s}" height="{s}" rx="{s * .22:.1f}" class="gt"/>'
                f'<use href="#g-{g}" x="{x + s * .14:.1f}" y="{y + s * .14:.1f}" width="{s * .72:.1f}" height="{s * .72:.1f}" class="{glyph_cls}"/>')
    inset = 0 if pid in CLEARSPACE else s * 0.19
    return (f'<rect x="{x:.1f}" y="{y:.1f}" width="{s}" height="{s}" rx="{s * .22:.1f}" class="vt"/>'
            f'<use href="#m-{pid}" x="{x + inset:.1f}" y="{y + inset:.1f}" width="{s - 2 * inset:.1f}" height="{s - 2 * inset:.1f}"/>')


def check(x, y, s):
    return f'<path d="M{x:.1f} {y + s * .52:.1f}l{s * .3:.1f} {s * .3:.1f} {s * .62:.1f}-{s * .66:.1f}" class="ck"/>'


def style(doc, extra, sizes):
    s = sizes
    css = f"""
text{{font-family:{SANS}}}
.cap{{font-size:{s['cap']}px;fill:{SLATE_L}}}
.grp{{font-size:{s['grp']}px;font-weight:700;fill:{SLATE_L};letter-spacing:{s['grp_ls']}px}}
.chipt{{font-size:{s['chip']}px;fill:{BONE}}}
.srv{{font-size:{s['srv']}px;fill:{SLATE_L}}}
.bi{{font-size:{s['bi']}px;fill:{BONE}}}
.agl{{font-size:{s['agl']}px;font-weight:700;fill:{BRASS};letter-spacing:{s['agl_ls']}px}}
.agn{{font-size:{s['agn']}px;fill:{BONE}}}
.ags{{fill:{SLATE}}}
.mcpt{{font-size:{s['mcp']}px;font-weight:700;fill:{BRASS};letter-spacing:{s['mcp_ls']}px}}
.q{{font-size:{s['q']}px;fill:{PAPER};letter-spacing:{s['q_ls']}px}}
.ev{{font-size:{s['ev']}px;fill:{SLATE_L}}}
.evn{{font-weight:700;fill:{PAPER}}}
.evv{{font-size:{s['ev']}px;font-weight:700;fill:{BRASS}}}
.think{{font-size:{s['think']}px;font-style:italic;fill:{SLATE_L};opacity:0}}
.fd{{font-size:{s['fd']}px;font-weight:700;fill:{PAPER}}}
.cl{{font-size:{s['cl']}px;font-weight:700;fill:{BONE}}}
.ln{{fill:none;stroke:{SLATE};stroke-opacity:.75;stroke-width:1.5}}
.lit{{fill:none;stroke:{BRASS};stroke-width:2}}
.mcpl{{fill:none;stroke:{BRASS};stroke-width:2.5}}
.box{{fill:none;stroke:{SLATE};stroke-dasharray:6 6}}
.chip{{fill:{RAISED};stroke:{RULE}}}
.evc{{fill:{INK};stroke:{RULE}}}
.vt{{fill:{PAPER_R}}}
.gt{{fill:{INK};stroke:{RULE}}}
.gl-src{{stroke:{BONE}}}
.gl-ev{{stroke:{BRASS}}}
.hl{{fill:none;stroke:{BRASS};stroke-width:2.5}}
.ck{{fill:none;stroke:{OK};stroke-width:3;stroke-linecap:round;stroke-linejoin:round}}
.pul{{fill:none;stroke:{PAPER};stroke-width:5;stroke-linecap:round;opacity:0}}
.ing{{fill:none;stroke:{SLATE_L};stroke-width:3;stroke-linecap:round;opacity:0}}
.scan{{fill:none;stroke:{BRASS};stroke-opacity:.6;stroke-width:2.5;stroke-linecap:round}}
.track{{fill:none;stroke:{RULE};stroke-width:1.5}}

{extra}
{''.join(doc.css)}
{''.join(doc.rules)}
@media (prefers-reduced-motion:reduce){{*{{animation:none!important}}}}
"""
    return "\n".join(l.strip() for l in css.strip().splitlines() if l.strip())


def finish(doc, free, used, title, desc, sizes, extra=""):
    st = style(doc, extra, sizes)
    marks_note = ("No third-party logo is used: sources are names with category glyphs drawn for MIA." if free else
                  "Source marks are the files bundled in panel/src/sources/marks/ (provenance in provider-marks.ts and "
                  "panel/NOTICE), used unmodified on static tiles; trademarks stay with their owners.")
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" width="{doc.W}" height="{doc.H}" viewBox="0 0 {doc.W} {doc.H}" '
           f'role="img" aria-labelledby="t d">\n<!-- SPDX-License-Identifier: AGPL-3.0-only -->\n'
           f'<!-- MIA README hero v2 (CEO design round 2, 2026-12-21). Generated by build_hero_v2.py; question, '
           f'evidence and finding are SEEDED demo values (demo-story.md 1), not a recorded run. {marks_note} -->\n'
           f'<title id="t">{esc(title)}</title>\n<desc id="d">{esc(desc)}</desc>\n'
           f'<defs><style>{st}</style>{defs(free, used)}</defs>\n' + "\n".join(doc.body) + "\n</svg>\n")
    return svg


def describe():
    ev = "; ".join(f"{s} {w}{(' ' + v) if v else ''}" for _, s, w, v in COPY["evidence"])
    srcs = ", ".join(NAMES[p] for _, g in COPY["groups"] for p in g)
    return (f"Data sources ({srcs}) send data to MIA on your server; ECB FX rates and project memory are built in. "
            f"One MCP channel leads to your agent ({', '.join(COPY['agents'])}). Asked \u201c{COPY['question']}\u201d, the "
            f"agent reads {ev}. {COPY['thinking']} It answers: {COPY['finding']} {COPY['close']}.")


# ================================================================================================ desktop 1280 x 640
def desktop(free):
    doc = Doc("hero-free.svg" if free else "hero.svg", 1280, 640)
    W, H = doc.W, doc.H
    S = dict(cap=16, grp=14, grp_ls=2, chip=17, srv=15, bi=15, agl=14, agl_ls=2, agn=17, mcp=15, mcp_ls=2,
             q=40, q_ls=-0.8, ev=17, think=22, fd=30, cl=19)
    b = doc.body
    b.append(f'<rect width="{W}" height="{H}" rx="20" fill="{INK}"/>')
    b.append(f'<rect x=".75" y=".75" width="{W - 1.5}" height="{H - 1.5}" rx="19.25" fill="none" stroke="{RULE}" stroke-width="1.5"/>')

    # header: lockup + caption
    LX, LY, LH = 28, 22, 34
    lw = LH * 215.3 / 64
    b.append(f'<use href="#lockup" x="{LX}" y="{LY}" width="{lw:.1f}" height="{LH}"/>')
    b.append(doc.text(LX + lw + 16, LY + 24, [(COPY["caption"], "", S["cap"], False)], 300, "cap"))

    # card geometry (right)
    CX0, CY0, CX1, CY1 = 572, 20, 1256, 620
    PAD = 20
    IX, IW = CX0 + PAD, CX1 - CX0 - 2 * PAD

    # sources (left): chips packed into rows per group
    SX0, SX1 = 28, 326
    SPINE = 338
    CH, TS, GAP = 28, 22, 6
    def chip_w(pid):
        return 3 + TS + 7 + dj(NAMES[pid], S["chip"]) * HEAD + 8
    y = 80
    geo, rows_of, group_mid = {}, [], []
    for gi, (label, pids) in enumerate(COPY["groups"]):
        b.append(doc.text(SX0, y + 13, [(label, "", S["grp"], True)], SX1 - SX0, "grp", ls=S["grp_ls"]))
        y += 20
        rows, cur, cx = [], [], SX0
        for pid in pids:
            w = chip_w(pid)
            if cur and cx + w > SX1:
                rows.append(cur); cur, cx = [], SX0
            cur.append((pid, cx, w)); cx += w + GAP
        rows.append(cur)
        row_ends = []
        for r, row in enumerate(rows):
            for pid, x, w in row:
                tb = w - (3 + TS + 7 + 8)
                b.append(f'<rect x="{x}" y="{y}" width="{w:.1f}" height="{CH}" rx="8" class="chip"/>' + tile(pid, x + 3, y + 3, TS, free))
                b.append(doc.text(x + 3 + TS + 7 + tb / 2, y + 19.5, [(NAMES[pid], "", S["chip"], False)], tb, "chipt", anchor="middle"))
                geo[pid] = (x, y, w, gi, r)
            row_ends.append((row[-1][1] + row[-1][2], y + CH / 2))
            y += CH + 6
        rows_of.append(row_ends)
        y += 10
    SRC_BOTTOM = y - 13
    if SRC_BOTTOM > 614:
        raise SystemExit(f"source column overflow: {SRC_BOTTOM}")

    # MIA node, server box, built-ins
    NX, NY, PL, RING = 440, 318, 74, 50
    BX0, BX1, BY0, BY1 = 354, 532, 150, 566
    b.append(f'<rect x="{BX0}" y="{BY0}" width="{BX1 - BX0}" height="{BY1 - BY0}" rx="16" class="box"/>')
    b.append(doc.text((BX0 + BX1) / 2, BY0 + 27, [(COPY["server"], "", S["srv"], False)], BX1 - BX0 - 24, "srv", anchor="middle"))

    # group lines: row end -> spine -> group mid -> curve into the ring
    entry = {}
    paths = {}
    for gi, ends in enumerate(rows_of):
        ymid = (ends[0][1] + ends[-1][1]) / 2
        a = (gi - 2) * 0.36
        ex, ey = NX - (RING + 6) * math.cos(a), NY + (RING + 6) * math.sin(a)
        c1, c2 = (SPINE + 34, ymid), (SPINE + 24, ey)
        for xe, ym in ends:
            b.append(f'<path d="M{xe + 5:.1f} {ym:.1f}H{SPINE}" class="ln"/>')
        if len(ends) > 1:
            b.append(f'<path d="M{SPINE} {ends[0][1]:.1f}V{ends[-1][1]:.1f}" class="ln"/>')
        b.append(f'<path d="M{SPINE} {ymid:.1f}C{c1[0]:.1f} {c1[1]:.1f} {c2[0]:.1f} {c2[1]:.1f} {ex:.1f} {ey:.1f}" class="ln"/>')
        curve = bez((SPINE, ymid), c1, c2, (ex, ey))
        for r, (xe, ym) in enumerate(ends):
            pts = [(xe + 5, ym), (SPINE, ym), (SPINE, ymid)] + curve
            d = f"M{xe + 5:.1f} {ym:.1f}H{SPINE}V{ymid:.1f}C{c1[0]:.1f} {c1[1]:.1f} {c2[0]:.1f} {c2[1]:.1f} {ex:.1f} {ey:.1f}"
            paths[(gi, r)] = (d, seglen(pts))
        entry[gi] = (ex, ey)

    # built-ins (inside the box, under the node, right of the incoming curves)
    BIX, BIT = 404, 30
    bi = {}
    for k, (key, label) in enumerate([("memory", COPY["memory"]), ("fx", COPY["fx"])]):
        yy = 432 + k * 62
        b.append(tile(key, BIX, yy, BIT, True))
        lines = wrap(label, S["bi"], False, BX1 - 10 - (BIX + BIT + 9))
        for i, ln in enumerate(lines):
            b.append(doc.text(BIX + BIT + 9, yy + 12 + i * 18 + (0 if len(lines) > 1 else 9), [(ln, "", S["bi"], False)],
                              BX1 - 10 - (BIX + BIT + 9), "bi"))
        bi[key] = (BIX, yy, BIT)
    mx, my, ms = bi["memory"]
    mem_top = (mx + ms / 2, my)
    b.append(f'<path d="M{mem_top[0]:.1f} {my - 4:.1f}V{NY + RING + 6:.1f}" class="ln"/>')

    # ring, scan, plate
    fr = doc.front  # drawn above the story layer: pulses pass under the plate and the MCP door
    fr.append(f'<circle cx="{NX}" cy="{NY}" r="{RING}" class="track"/>')
    circ = 2 * math.pi * RING
    fr.append(f'<circle id="scan" cx="{NX}" cy="{NY}" r="{RING}" class="scan" style="stroke-dasharray:{circ * .16:.1f} {circ:.1f};'
              f'transform-origin:{NX}px {NY}px;transform:rotate(200deg)"/>')
    doc.rules.append(f"#scan{{animation:scan {T}s linear infinite}}")
    doc.css.append(f"@keyframes scan{{from{{transform:rotate(200deg)}}to{{transform:rotate(560deg)}}}}")
    fr.append(f'<circle cx="{NX}" cy="{NY}" r="{PL * .5 + 3}" fill="{INK}"/>')
    fr.append(f'<use href="#mia" x="{NX - PL / 2}" y="{NY - PL / 2}" width="{PL}" height="{PL}"/>')

    # MCP line + door pill on the box edge
    m0, m1 = NX + RING + 6, CX0
    b.append(f'<path d="M{m0} {NY}H{m1}" class="mcpl"/>')
    pw = dj(COPY["mcp"], S["mcp"], True, S["mcp_ls"]) * HEAD + 16
    # the MCP tag sits on the server boundary above the line, so the whole channel stays visible for the pulses
    fr.append(f'<rect x="{BX1 - pw / 2:.1f}" y="{NY - 42}" width="{pw:.1f}" height="27" rx="13.5" fill="{INK}" stroke="{BRASS}" stroke-width="2"/>')
    fr.append(doc.text(BX1 + S["mcp_ls"] / 2, NY - 23, [(COPY["mcp"], "", S["mcp"], True)], pw - 16, "mcpt", anchor="middle", ls=S["mcp_ls"]))

    # card
    b.append(f'<rect x="{CX0}" y="{CY0}" width="{CX1 - CX0}" height="{CY1 - CY0}" rx="16" fill="{RAISED}" stroke="{RULE}"/>')
    b.append(doc.text(IX, CY0 + 30, [(COPY["agents_label"], "", S["agl"], True)], IW, "agl", ls=S["agl_ls"]))
    runs = []
    for i, n in enumerate(COPY["agents"]):
        if i:
            runs.append((" · ", "ags", S["agn"], False))
        runs.append((n, "", S["agn"], False))
    b.append(doc.text(IX, CY0 + 56, runs, IW, "agn"))
    b.append(f'<path d="M{CX0} {CY0 + 72}H{CX1}" stroke="{RULE}" stroke-width="1.5"/>')

    q = wrap(COPY["question"], S["q"], False, IW, S["q_ls"])
    if len(q) != 2:
        raise SystemExit(f"question needs {len(q)} lines at {S['q']} px in {IW}")
    qy = CY0 + 122
    for i, ln in enumerate(q):
        b.append(doc.text(IX, qy + i * 47, [(ln, "", S["q"], False)], IW, "q", ls=S["q_ls"]))
    ey0 = qy + (len(q) - 1) * 47 + 24

    story = []  # elements inside the fading story group
    EH, EP = 31, 37
    ev_y = []
    for k, (g, src, what, val) in enumerate(COPY["evidence"]):
        yy = ey0 + k * EP
        ev_y.append(yy + EH / 2)
        vbox = dj(val, S["ev"], True) * HEAD if val else 0
        lbox = IW - 34 - 12 - vbox - (14 if val else 0)
        el = [f'<rect x="{IX}" y="{yy}" width="{IW}" height="{EH}" rx="8" class="evc"/>',
              f'<rect x="{IX + 4}" y="{yy + 4}" width="23" height="23" rx="5" fill="{BRASS_WASH}"/>'
              f'<use href="#g-{g}" x="{IX + 6.5}" y="{yy + 6.5}" width="18" height="18" class="gl-ev"/>',
              doc.text(IX + 34, yy + 21.5, [(src, "evn", S["ev"], True), (" · " + what, "", S["ev"], False)], lbox, "ev")]
        if val:
            el.append(doc.text(IX + IW - 12, yy + 21.5, [(val, "", S["ev"], True)], vbox, "evv", anchor="end"))
        story.append((f"ev{k}", "".join(el), READ_T[k] + 0.95))

    # thinking beat and finding share one slot (never on screen together)
    fy0 = ey0 + 5 * EP + 14
    fl = wrap(COPY["finding"], S["fd"], True, IW - 18)
    b_think = doc.text(IX, fy0 + 30, [(COPY["thinking"], "", S["think"], False)], IW, "think", eid="think")
    fd = [f'<rect x="{IX}" y="{fy0 + 2}" width="4" height="{len(fl) * 37 - 6}" rx="2" fill="{BRASS}"/>']
    for i, ln in enumerate(fl):
        fd.append(doc.text(IX + 18, fy0 + 26 + i * 37, [(ln, "", S["fd"], True)], IW - 18, "fd"))
    story.append(("fd", "".join(fd), FIND))
    cy = fy0 + len(fl) * 37 + 30
    cl = [check(IX, cy - 17, 20), doc.text(IX + 30, cy, [(COPY["close"], "", S["cl"], True)], IW - 30, "cl")]
    story.append(("cl", "".join(cl), CLOSE))
    if cy + 14 > CY1:
        raise SystemExit(f"card overflow: close line at {cy}")

    # highlights (frames around whole chips, lit lines)
    hl = []
    for k, (gi, pids) in enumerate(READS):
        t0 = READ_T[k]
        if gi is None:
            x, yy, s = bi["memory"]
            d = f"M{mem_top[0]:.1f} {my - 4:.1f}V{NY + RING + 6:.1f}"
            hl.append((f"lit{k}", f'<path d="{d}" class="lit"/>', t0))
            hl.append((f"fr{k}", f'<rect x="{x - 4}" y="{yy - 4}" width="{s + 8}" height="{s + 8}" rx="9" class="hl"/>', t0))
            src_pts = [(mem_top[0], my - 4), (mem_top[0], NY + RING + 6)]
            src_d = d
        else:
            pid = pids[0]
            x, yy, w, g, r = geo[pid]
            d, L = paths[(gi, r)]
            hl.append((f"lit{k}", f'<path d="{d}" class="lit"/>', t0))
            hl.append((f"fr{k}", f'<rect x="{x - 3.5}" y="{yy - 3.5}" width="{w + 7:.1f}" height="{CH + 7}" rx="10" class="hl"/>', t0))
            src_d = d
        # pulse: one continuous path source -> node centre (under the plate) -> MCP -> card.
        # (Chromium restarts a dash pattern on every subpath, so no moveto jumps.)
        if gi is None:
            pd = f"M{mem_top[0]:.1f} {my - 4:.1f}V{NY}H{m1}"
            L = (my - 4 - NY) + (m1 - NX)
        else:
            ex, ey = entry[gi]
            pd = f"{src_d}L{NX} {NY}H{m1}"
            L = paths[(gi, geo[pids[0]][4])][1] + math.dist((ex, ey), (NX, NY)) + (m1 - NX)
        doc.pulse(f"p{k}", pd, L, t0 + 0.3, 0.65)

    # request (card -> MIA) and save (card -> MIA -> memory) pulses
    doc.pulse("preq", f"M{m1} {NY}H{NX}", m1 - NX, REQ[0], REQ[1])
    sd = f"M{m1} {NY}H{mem_top[0]:.1f}V{my - 4:.1f}"
    doc.pulse("psav", sd, (m1 - mem_top[0]) + (my - 4 - NY), SAVE[0], SAVE[1])
    hl.append(("frm", f'<rect x="{mx - 4}" y="{my - 4}" width="{ms + 8}" height="{ms + 8}" rx="9" class="hl"/>', CLOSE))

    # ingest pulses: one group at a time, first row, dim, during the hold
    for gi in range(5):
        d, L = paths[(gi, 0)]
        ex, ey = entry[gi]
        doc.pulse(f"in{gi}", f"{d}L{NX} {NY}", L + math.dist((ex, ey), (NX, NY)), INGEST[gi], 0.75, cls="ing", dash=12)

    # story group: highlights + evidence + finding + close; fades out as one at the loop end
    g = ['<g id="story">']
    merged = {}  # pieces that start together fade as one element (one beat = one moving thing)
    for eid, svg, t in hl + story:
        merged.setdefault(round(t, 3), []).append(svg)
    for i, (t, parts) in enumerate(sorted(merged.items())):
        g.append(f'<g id="s{i}">{"".join(parts)}</g>')
        doc.fade_in(f"s{i}", t)
    g.extend(doc.pulses)
    g.append("</g>")
    b.extend(g)
    b.extend(doc.front)
    b.append(b_think)
    doc.animate("think", doc.kf([(0, "opacity:0"), (THINK[0], "opacity:0"), (THINK[0] + 0.3, "opacity:1"),
                                 (THINK[1] - 0.3, "opacity:1"), (THINK[1], "opacity:0"), (T, "opacity:0")]))
    doc.animate("story", doc.kf([(0, "opacity:1"), (OUT_T, "opacity:1"), (OUT_T + 0.5, "opacity:0"), (T, "opacity:0")]))

    used = [p for _, ps in COPY["groups"] for p in ps]
    title = "MIA: your app data sources, one MCP channel, and your agent finds the bug"
    return doc, finish(doc, free, used, title, describe(), S), {"src_bottom": SRC_BOTTOM, "close_y": cy, "finding_lines": fl, "question_lines": q}


# ================================================================================================ mobile 760 x H
def mobile(free):
    doc = Doc("hero-mobile-free.svg" if free else "hero-mobile.svg", 760, 0)
    W = doc.W
    MIN = 26  # 26 SVG px = 11.08 CSS px at 324 px wide
    S = dict(cap=26, grp=26, grp_ls=1, chip=26, srv=26, bi=26, agl=26, agl_ls=2, agn=26, mcp=26, mcp_ls=3,
             q=40, q_ls=-0.8, ev=26, think=28, fd=30, cl=26)
    b = doc.body
    PADX = 28
    # ---- sources band
    top = 28
    used = [p for _, ps in COPY["groups"] for p in ps]
    frames = {}
    if not free:
        TS, TG, GG = 58, 10, 26
        rows = [[0, 1], [2, 3, 4]]  # groups per row: ADS+REVENUE / STORES+ANALYTICS+CODE
        y = top
        for row in rows:
            n = sum(len(COPY["groups"][g][1]) for g in row)
            wrow = n * TS + (n - len(row)) * TG + (len(row) - 1) * GG
            x = (W - wrow) / 2
            for gi in row:
                for j, pid in enumerate(COPY["groups"][gi][1]):
                    b.append(tile(pid, x, y, TS, False))
                    frames[pid] = (x, y, TS, TS)
                    x += TS + (TG if j < len(COPY["groups"][gi][1]) - 1 else GG)
            y += TS + 14
        band_bottom = y - 14
    else:
        y = top
        labels = COPY["free_groups"]
        gly = ["ads", "subs", "store", "analytics", "code"]
        rows = [[0, 1, 2], [3, 4]]
        for row in rows:
            ws = [10 + 38 + 10 + dj(labels[i], MIN) * HEAD + 14 for i in row]
            x = (W - sum(ws) - 12 * (len(row) - 1)) / 2
            for i, w in zip(row, ws):
                b.append(f'<rect x="{x:.1f}" y="{y}" width="{w:.1f}" height="58" rx="12" class="chip"/>')
                b.append(f'<rect x="{x + 10:.1f}" y="{y + 10}" width="38" height="38" rx="8" class="gt"/>'
                         f'<use href="#g-{gly[i]}" x="{x + 15:.1f}" y="{y + 15}" width="28" height="28" class="gl-src"/>')
                b.append(doc.text(x + 58, y + 38, [(labels[i], "", MIN, False)], w - 58 - 4, "chipt"))
                frames[["ads", "revenuecat", "google_play", "ga4", "github"][i]] = (x, y, w, 58)
                x += w + 12
            y += 58 + 12
        band_bottom = y - 12
    # ---- funnel: base line, two converging diagonals (the mark's own gesture), trunk
    NX, PL, RING = W / 2, 78, 50
    base_y = band_bottom + 16
    NY = base_y + 34 + RING
    bx0, bx1 = 120, W - 120
    b.append(f'<path d="M{bx0} {base_y}H{bx1}" class="ln"/>')
    ex = RING + 4
    for sx in (bx0, bx1):
        sgn = -1 if sx < NX else 1
        tx, ty = NX + sgn * (RING + 4) * math.cos(math.radians(45)), NY - (RING + 4) * math.sin(math.radians(45))
        b.append(f'<path d="M{sx} {base_y}L{tx:.1f} {ty:.1f}" class="ln"/>')
    trunk = f"M{NX} {base_y}V{NY - RING - 4}"
    b.append(f'<path d="{trunk}" class="ln"/>')
    fr = doc.front
    fr.append(f'<circle cx="{NX}" cy="{NY}" r="{RING}" class="track"/>')
    circ = 2 * math.pi * RING
    fr.append(f'<circle id="scan" cx="{NX}" cy="{NY}" r="{RING}" class="scan" style="stroke-dasharray:{circ * .16:.1f} {circ:.1f};'
              f'transform-origin:{NX}px {NY}px;transform:rotate(200deg)"/>')
    doc.rules.append(f"#scan{{animation:scan {T}s linear infinite}}")
    doc.css.append("@keyframes scan{from{transform:rotate(200deg)}to{transform:rotate(560deg)}}")
    fr.append(f'<circle cx="{NX}" cy="{NY}" r="{PL * .5 + 3}" fill="{INK}"/>')
    fr.append(f'<use href="#mia" x="{NX - PL / 2}" y="{NY - PL / 2}" width="{PL}" height="{PL}"/>')
    # left: wordmark lockup text + server; right: memory
    lw = 44 * 215.3 / 64
    b.append(f'<use href="#lockup" x="{PADX}" y="{NY - 46}" width="{lw:.1f}" height="44"/>')
    b.append(doc.text(PADX, NY + 30, [(COPY["server"], "", S["srv"], False)], NX - RING - 12 - PADX, "srv"))
    MX = NX + RING + 22
    b.append(tile("memory", MX, NY - 20, 40, True))
    mem_lines = wrap(COPY["memory"], S["bi"], False, W - PADX - (MX + 52))
    for i, ln in enumerate(mem_lines):
        b.append(doc.text(MX + 52, NY - 4 + i * 30 - (len(mem_lines) - 1) * 15 + 9, [(ln, "", S["bi"], False)], W - PADX - (MX + 52), "bi"))
    mem_link = f"M{MX - 4} {NY}H{NX + RING + 4}"
    b.append(f'<path d="{mem_link}" class="ln"/>')
    # ---- MCP line down to the card
    CY0 = NY + RING + 58
    m0, m1 = NY + RING + 4, CY0
    b.append(f'<path d="M{NX} {m0}V{m1}" class="mcpl"/>')
    pw = dj(COPY["mcp"], S["mcp"], True, S["mcp_ls"]) * HEAD + 24
    pm = (m0 + m1) / 2
    fr.append(f'<rect x="{NX + 20:.1f}" y="{pm - 20}" width="{pw:.1f}" height="40" rx="20" fill="{INK}" stroke="{BRASS}" stroke-width="2.5"/>')
    fr.append(doc.text(NX + 20 + pw / 2 + S["mcp_ls"] / 2, pm + 9.5, [(COPY["mcp"], "", S["mcp"], True)], pw - 24, "mcpt", anchor="middle", ls=S["mcp_ls"]))
    # ---- card
    CX0, CX1 = PADX, W - PADX
    PAD = 24
    IX, IW = CX0 + PAD, CX1 - CX0 - 2 * PAD
    nl = wrap_tokens(COPY["agents"], " · ", S["agn"], False, IW)
    y = CY0 + 42
    out = []
    for i, parts in enumerate(nl):
        runs = []
        for j, p in enumerate(parts):
            if j:
                runs.append((" · ", "ags", S["agn"], False))
            runs.append((p, "", S["agn"], False))
        out.append(doc.text(IX, y + i * 34, runs, IW, "agn"))
    y += (len(nl) - 1) * 34 + 22
    rule_y = y
    q = wrap(COPY["question"], S["q"], False, IW, S["q_ls"])
    y += 58
    for i, ln in enumerate(q):
        out.append(doc.text(IX, y + i * 48, [(ln, "", S["q"], False)], IW, "q", ls=S["q_ls"]))
    y += (len(q) - 1) * 48 + 30
    story, EH, EP = [], 44, 50
    for k, (g, src, what, val) in enumerate(COPY["evidence_mobile"]):
        yy = y + k * EP
        vbox = dj(val, S["ev"], True) * HEAD if val else 0
        lbox = IW - 48 - 10 - vbox - (8 if val else 0)
        el = [f'<rect x="{IX}" y="{yy}" width="{IW}" height="{EH}" rx="10" class="evc"/>',
              f'<rect x="{IX + 6}" y="{yy + 6}" width="32" height="32" rx="7" fill="{BRASS_WASH}"/>'
              f'<use href="#g-{g}" x="{IX + 9.5}" y="{yy + 9.5}" width="25" height="25" class="gl-ev"/>',
              doc.text(IX + 48, yy + 31, [(src, "evn", S["ev"], True), (" · " + what, "", S["ev"], False)], lbox, "ev")]
        if val:
            el.append(doc.text(IX + IW - 10, yy + 31, [(val, "", S["ev"], True)], vbox, "evv", anchor="end"))
        story.append((f"ev{k}", "".join(el), READ_T[k] + 0.95))
    y += 5 * EP + 16
    fl = wrap(COPY["finding"], S["fd"], True, IW - 20)
    think = doc.text(IX, y + 34, [(COPY["thinking"], "", S["think"], False)], IW, "think", eid="think")
    fd = [f'<rect x="{IX}" y="{y + 4}" width="5" height="{len(fl) * 39 - 8}" rx="2.5" fill="{BRASS}"/>']
    for i, ln in enumerate(fl):
        fd.append(doc.text(IX + 20, y + 28 + i * 39, [(ln, "", S["fd"], True)], IW - 20, "fd"))
    story.append(("fd", "".join(fd), FIND))
    y += len(fl) * 39 + 34
    cl_lines = wrap(COPY["close_mobile"], S["cl"], True, IW - 38)
    cl = [check(IX, y - 21, 26)]
    for i, ln in enumerate(cl_lines):
        cl.append(doc.text(IX + 38, y + i * 32, [(ln, "", S["cl"], True)], IW - 38, "cl"))
    story.append(("cl", "".join(cl), CLOSE))
    CY1 = y + (len(cl_lines) - 1) * 32 + 26
    doc.H = H = int(CY1 + 28)
    # background first
    b.insert(0, f'<rect x=".75" y=".75" width="{W - 1.5}" height="{H - 1.5}" rx="19.25" fill="none" stroke="{RULE}" stroke-width="1.5"/>')
    b.insert(0, f'<rect width="{W}" height="{H}" rx="20" fill="{INK}"/>')
    b.append(f'<rect x="{CX0}" y="{CY0}" width="{CX1 - CX0}" height="{CY1 - CY0}" rx="18" fill="{RAISED}" stroke="{RULE}"/>')
    b.append(f'<path d="M{CX0} {rule_y}H{CX1}" stroke="{RULE}" stroke-width="1.5"/>')
    b.extend(out)
    # highlights + pulses
    hl = []
    for k, (gi, pids) in enumerate(READS):
        t0 = READ_T[k]
        if gi is None:
            hl.append((f"lit{k}", f'<path d="{mem_link}" class="lit"/>', t0))
            hl.append((f"fr{k}", f'<rect x="{MX - 5}" y="{NY - 25}" width="50" height="50" rx="12" class="hl"/>', t0))
            pd = f"M{MX - 4} {NY}H{NX}V{m1}"
            L = (MX - 4 - NX) + (m1 - NY)
        else:
            key = pids[0] if not free else ["ads", "revenuecat", "google_play", "ga4", "github"][gi]
            x, yy, w, h = frames[key]
            hl.append((f"lit{k}", f'<path d="{trunk}" class="lit"/>', t0))
            hl.append((f"fr{k}", f'<rect x="{x - 4:.1f}" y="{yy - 4}" width="{w + 8:.1f}" height="{h + 8}" rx="14" class="hl"/>', t0))
            pd = f"M{NX} {base_y}V{m1}"
            L = m1 - base_y
        doc.pulse(f"p{k}", pd, L, t0 + 0.3, 0.65, dash=22)
    doc.pulse("preq", f"M{NX} {m1}V{NY}", m1 - NY, REQ[0], REQ[1], dash=22)
    doc.pulse("psav", f"M{NX} {m1}V{NY}H{MX - 4}", (m1 - NY) + (MX - 4 - NX), SAVE[0], SAVE[1], dash=22)
    hl.append(("frm", f'<rect x="{MX - 5}" y="{NY - 25}" width="50" height="50" rx="12" class="hl"/>', CLOSE))
    for gi, sx in enumerate([bx0, (bx0 + NX) / 2, NX, (NX + bx1) / 2, bx1]):
        d = f"M{sx:.0f} {base_y}H{NX}V{NY}"
        L = abs(NX - sx) + (NY - base_y)
        doc.pulse(f"in{gi}", d, L, INGEST[gi], 0.75, cls="ing", dash=16)
    g = ['<g id="story">']
    merged = {}  # pieces that start together fade as one element (one beat = one moving thing)
    for eid, svg, t in hl + story:
        merged.setdefault(round(t, 3), []).append(svg)
    for i, (t, parts) in enumerate(sorted(merged.items())):
        g.append(f'<g id="s{i}">{"".join(parts)}</g>')
        doc.fade_in(f"s{i}", t)
    g.extend(doc.pulses)
    g.append("</g>")
    b.extend(g)
    b.extend(doc.front)
    b.append(think)
    doc.animate("think", doc.kf([(0, "opacity:0"), (THINK[0], "opacity:0"), (THINK[0] + 0.3, "opacity:1"),
                                 (THINK[1] - 0.3, "opacity:1"), (THINK[1], "opacity:0"), (T, "opacity:0")]))
    doc.animate("story", doc.kf([(0, "opacity:1"), (OUT_T, "opacity:1"), (OUT_T + 0.5, "opacity:0"), (T, "opacity:0")]))
    title = "MIA: your app data sources, one MCP channel, and your agent finds the bug (phone layout)"
    return doc, finish(doc, free, used, title, describe(), S), {"height": H, "finding_lines": fl, "question_lines": q, "names": nl}


def main():
    OUT.mkdir(parents=True, exist_ok=True)
    report, all_runs = {}, []
    for fn, args in [("hero.svg", (desktop, False)), ("hero-free.svg", (desktop, True)),
                     ("hero-mobile.svg", (mobile, False)), ("hero-mobile-free.svg", (mobile, True))]:
        doc, svg, info = args[0](args[1])
        (OUT / fn).write_text(svg)
        report[fn] = {"bytes": len(svg.encode()), "width": doc.W, "height": doc.H, **info}
        all_runs += doc.runs
    bad = [r for r in all_runs if r["headroom"] is not None and r["headroom"] < 0.15]
    (OUT / "text-metrics.json").write_text(json.dumps({"rule": "box >= 1.15 x DejaVu Sans width (bold for weight >= 600)",
                                                       "files": report, "runs": all_runs, "failures": bad}, indent=1, ensure_ascii=False))
    for fn, r in report.items():
        print(f"{fn}: {r['bytes']} bytes, {r['width']}x{r['height']}")
    mins = {}
    for r in all_runs:
        if r["headroom"] is not None:
            mins[r["file"]] = min(mins.get(r["file"], 9), r["headroom"])
    print("min headroom per file:", {k: f"{v:.1%}" for k, v in mins.items()}, "| runs:", len(all_runs), "| failures:", len(bad))
    if bad:
        for r in bad:
            print("  FAIL", r)
        sys.exit(1)


if __name__ == "__main__":
    main()
