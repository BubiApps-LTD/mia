#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""One-time outlining of the nameplate letters (P23.01, ADR-0057): writes docs/assets/brand/src/glyphs.json.

The nameplate is drawn from outlines only; no font file is committed and none is read at run time. This
script is the record of how the outlines were made: it instances the Archivo variable font (Omnibus-Type,
SIL Open Font License 1.1, see NOTICE) at the three settings of the nameplate and stores each needed glyph as
absolute SVG path commands in font units (y up, baseline 0) with its advance and ink box. It needs fontTools
and a local copy of the font, so it is not part of any gate; infra/scripts/brand_build.py (stdlib only)
composes every logo file from the JSON. Run: python3 brand_glyphs.py <Archivo[wdth,wght].ttf>"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, '../../docs/assets/brand/src/glyphs.json')
# set name -> (variable font location, the text the set must draw)
SETS = {
    'wordmark': ({'wdth': 62, 'wght': 840}, 'MIA.'),
    'caption': ({'wdth': 62, 'wght': 700}, 'MOBILE INTELLIGENCE AGENT'),
    'tagline': ({'wdth': 75, 'wght': 700}, 'Talk to your app data'),
}
# The square mark's M (the owner's pick r2): Archivo's M redrawn as 13 straight-line points on the 64-unit grid.
MARK_M = 'M16 48V16H28L32 36L36 16H48V48H40V28L36 48H28L24 28V48Z'


def num(v):
    s = f'{round(v, 2):.2f}'.rstrip('0').rstrip('.')
    return '0' if s in ('-0', '') else s


def main(font_path):
    from fontTools.pens.boundsPen import BoundsPen
    from fontTools.pens.svgPathPen import SVGPathPen
    from fontTools.ttLib import TTFont
    from fontTools.varLib.instancer import instantiateVariableFont

    font = TTFont(font_path)
    name = font['name']
    out = {
        'family': 'Archivo',
        'source': {
            'foundry': 'Omnibus-Type',
            'copyright': name.getDebugName(0),
            'license': 'SIL Open Font License 1.1',
            'note': 'Outlined once with fontTools by infra/scripts/brand_glyphs.py; no font file is committed.',
        },
        'unitsPerEm': font['head'].unitsPerEm,
        'capHeight': font['OS/2'].sCapHeight,
        'sets': {},
        'mark': {'grid': 64, 'M': MARK_M},
    }
    for set_name, (location, text) in SETS.items():
        inst = instantiateVariableFont(TTFont(font_path), location)
        glyphs, cmap = inst.getGlyphSet(), inst.getBestCmap()
        entries = {}
        for ch in sorted(set(text)):
            g = glyphs[cmap[ord(ch)]]
            pen = SVGPathPen(glyphs, ntos=num)
            g.draw(pen)
            bounds = BoundsPen(glyphs)
            g.draw(bounds)
            entry = {'advance': round(g.width, 2), 'd': pen.getCommands()}
            if bounds.bounds is not None:
                entry['box'] = [round(v, 2) for v in bounds.bounds]
            entries[ch] = entry
        out['sets'][set_name] = {'wdth': location['wdth'], 'wght': location['wght'], 'glyphs': entries}
    os.makedirs(os.path.dirname(OUT), exist_ok=True)
    with open(OUT, 'w', encoding='utf-8') as f:
        json.dump(out, f, indent=1, ensure_ascii=True)
        f.write('\n')


if __name__ == '__main__':
    if len(sys.argv) != 2:
        sys.exit(__doc__.rsplit('Run: ', 1)[1])
    main(sys.argv[1])
