#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""instructions:lint (ADR-0009, ADR-0011, blueprint §11.3/§11.6, §3.3): the MCP server instructions and
prompts are method, never rules.

Scans `backend/mia/mcp/instructions.md`, the memory rules page `backend/mia/memory/rules.md` (P18.14,
served as `mia://memory/rules`) and every text file (.md, .txt, .yaml, .yml, .j2, .jinja) under
`backend/mia/mcp/prompts/`. A line fails on any of:

  rule table   a Markdown table row (`| ... |`)
  threshold    a number with `%` or a multiplier (`30%`, `3x`, `1.5×`); a number next to a comparison
               operator (`< 1`, `>= 0.8`, `≤ 2`); a number after a comparison phrase (`above 2`,
               `below $5`, `more than 10`, `at least 3`, `drops under 1.2`)
  decision     an ad-control verb (pause, turn off, shut down, stop, kill, scale, increase, raise, cut,
               reduce, lower, double, halve, boost) and an ad object (campaign, ad set, ad group, ad,
               budget, bid, spend, keyword) in the same sentence, or `turn it/them off`
  formula      `<name> = <expr>`; `divided by` / `multiplied by` / `divide a by b`; `calculated/computed/defined as`;
               `a / b` or `a * b` where an operand is a quantity word (revenue, spend, installs…)
               or a metric word (roas, ltv, cpi…)

Numbers inside identifiers (`ga4`, `d7_installs`, `v2`) are not thresholds. The instruction text must
also stay within its token budget (≤ 2,500 tokens, one token per three UTF-8 bytes as in mcp:budget).

Since P3.03 the instruction file is required: a missing file fails, and its `## ` headings must be exactly
the ten headings of docs/mcp/instructions.md, in order (HEADINGS).

Since P18.14 the memory rules page is scanned too, is required, and states no numbers (an `ADR-NNNN`
reference excepted): the tools state every limit.

Since P16.17 the file is the committed render of `instructions.md.j2` (`mia dev instructions --write`) and
must fit every client's cap: fewer than CHAR_CAP characters, and its first paragraph (the first one under a
heading) must end within the first FIRST_CAP characters and say what a capped client needs on its own:
that MIA does not compute, that a human approves, and the two guide resources (FIRST_NEEDS); since P21.05
also where setup starts (`setup_status`).

Usage: instructions_lint.py [--root .] [files...]   Exit: 0 clean · 1 violation
"""
import argparse
import os
import re
import sys

INSTRUCTIONS = 'backend/mia/mcp/instructions.md'
MEMORY_RULES = 'backend/mia/memory/rules.md'
PROMPTS_DIR = 'backend/mia/mcp/prompts'
TEXT_EXTS = ('.md', '.txt', '.yaml', '.yml', '.j2', '.jinja')
TOKEN_BUDGET = 2500
BYTES_PER_TOKEN = 3
CHAR_CAP = 4000
FIRST_CAP = 512
FIRST_NEEDS = ('setup_status', 'does not compute', 'approv', 'mia://guide/setup', 'mia://guide/tools')
HEADINGS = ('What MIA is and is not', 'How to start', 'Provenance discipline', 'Time and money',
            'Restatement and maturity', 'Attribution and capabilities', 'Matching problems', 'Writes', 'Code',
            'Limits')

NUM = r'(?<![\w.])[$€£]?\d+(?:[.,]\d+)*'
QUANTITY = (r'revenue|revenues|spend|spends|cost|costs|installs|clicks|impressions|conversions|users|'
            r'purchases|proceeds|sessions|payers|subscribers|trials|events|downloads|refunds|'
            r'roas|roi|ltv|arpu|arppu|arpdau|cpi|cpa|cpc|cpm|ctr|cvr|retention|churn')
RULES = [
    ('rule table', re.compile(r'^\s*\|.*\|\s*$')),
    ('threshold', re.compile(NUM + r'\s*(?:%|percent\b|x\b|×)', re.I)),
    ('threshold', re.compile(r'(?:<=|>=|=<|=>|≤|≥|<|>)\s*' + NUM)),
    ('threshold', re.compile(NUM + r'\s*(?:<=|>=|≤|≥|<|>)')),
    ('threshold', re.compile(r'\b(?:above|below|over|under|exceeds?|exceeding|more than|less than|fewer than|'
                             r'greater than|lower than|higher than|at least|at most|reaches|hits|'
                             r'drops?(?: below| under| to)?|falls?(?: below| under| to)?)\s+' + NUM, re.I)),
    ('decision', re.compile(r'\bturn\s+(?:it|them|this|that)\s+off\b|\bin this case\b', re.I)),
    ('formula', re.compile(r'[A-Za-z_][\w.]*\s*(?<![=!<>])=(?!=)\s*[\w($]')),
    ('formula', re.compile(r'\b(?:divided|multiplied)\s+by\b|\b(?:divide|multiply)\s+[\w.]+\s+by\b|\b(?:calculated|computed|defined)\s+as\b', re.I)),
    ('formula', re.compile(r'\b(?:' + QUANTITY + r')\b\s*[/*÷×]\s*[\w(]|[\w)]\s*[/*÷×]\s*\(?\s*(?:'
                           + QUANTITY + r')\b', re.I)),
]
DECISION_VERB = re.compile(r'\b(?:pause[sd]?|pausing|turn(?:s|ed|ing)?\s+off|switch(?:es|ed|ing)?\s+off|'
                           r'shut(?:s|ting)?\s+down|stop(?:s|ped|ping)?|kill(?:s|ed|ing)?|'
                           r'scal(?:e|es|ed|ing)(?:\s+(?:up|down|back))?|increas(?:e|es|ed|ing)|'
                           r'rais(?:e|es|ed|ing)|cut(?:s|ting)?|reduc(?:e|es|ed|ing)|lower(?:s|ed|ing)?|'
                           r'doubl(?:e|es|ed|ing)|halv(?:e|es|ed|ing)|boost(?:s|ed|ing)?)\b', re.I)
AD_OBJECT = re.compile(r'\b(?:campaigns?|ad\s*sets?|adsets?|ad\s*groups?|ads?|budgets?|bids?|spend|'
                       r'keywords?)\b', re.I)


def targets(root):
    out = [INSTRUCTIONS, MEMORY_RULES]
    for d, _dirs, files in os.walk(os.path.join(root, PROMPTS_DIR)):
        for f in sorted(files):
            if f.endswith(TEXT_EXTS):
                out.append(os.path.relpath(os.path.join(d, f), root).replace(os.sep, '/'))
    return sorted(out)


def _sentences(line):
    return [s for s in re.split(r'(?<=[.!?;:])\s+', line) if s.strip()]


def lint_text(text):
    """[(line number, rule, excerpt)] for every violation in one file's text."""
    hits = []
    for n, raw in enumerate(text.splitlines(), 1):
        line = raw.replace('`', '')
        for rule, rx in RULES:
            m = rx.search(line)
            if m:
                hits.append((n, rule, m.group().strip()))
                break
        else:
            for s in _sentences(line):
                v, o = DECISION_VERB.search(s), AD_OBJECT.search(s)
                if v and o:
                    hits.append((n, 'decision', f'{v.group()} … {o.group()}'))
                    break
    return hits


def headings(text):
    """The `## ` headings of the instruction text, in order."""
    return [line[3:].strip() for line in text.splitlines() if line.startswith('## ')]


def first_paragraph(text):
    """(end offset, text) of the first paragraph that is not a heading, or (len(text), '') when none."""
    offset, lines = 0, []
    for line in text.splitlines(keepends=True):
        body = line.strip()
        if lines and (not body or body.startswith('#')):
            break
        offset += len(line)
        if body and not body.startswith('#'):
            lines.append(body)
    return (offset, ' '.join(lines)) if lines else (len(text), '')


def cap_problems(text):
    """The P16.17 character cap and self-contained first paragraph."""
    problems = []
    if len(text) >= CHAR_CAP:
        problems.append(f'{len(text)} characters, not under the {CHAR_CAP}-character cap')
    end, para = first_paragraph(text)
    if end > FIRST_CAP:
        problems.append(f'the first paragraph ends at character {end}, after the first {FIRST_CAP}')
    missing = [need for need in FIRST_NEEDS if need not in para.replace('`', '')]
    if missing:
        problems.append(f'the first paragraph does not name {missing}')
    return problems


def check(root, files=None):
    problems = []
    for rel in files if files is not None else targets(root):
        path = os.path.join(root, rel)
        if not os.path.isfile(path):
            if rel == INSTRUCTIONS:
                problems.append(f'{rel}: missing (the MCP server instructions are required since P3.03)')
            elif rel == MEMORY_RULES:
                problems.append(f'{rel}: missing (served as mia://memory/rules since P18.14)')
            continue
        with open(path, encoding='utf-8') as f:
            text = f.read()
        for n, rule, excerpt in lint_text(text):
            problems.append(f'{rel}:{n}: {rule}: `{excerpt}`')
        if rel == MEMORY_RULES:
            for n, raw in enumerate(text.splitlines(), 1):
                m = re.search(r'\d', re.sub(r'ADR-\d{4}', '', raw))
                if m:
                    problems.append(f'{rel}:{n}: number: the rules page states no numbers (the tools state limits)')
        if rel == INSTRUCTIONS:
            tokens = -(-len(text.encode('utf-8')) // BYTES_PER_TOKEN)
            if tokens > TOKEN_BUDGET:
                problems.append(f'{rel}: about {tokens} tokens, over the {TOKEN_BUDGET}-token budget')
            problems.extend(f'{rel}: {p}' for p in cap_problems(text))
            found = headings(text)
            if tuple(found) != HEADINGS:
                problems.append(f'{rel}: headings {found} are not the ten headings {list(HEADINGS)} in order')
    return problems


def main():
    ap = argparse.ArgumentParser(description='instructions:lint: no rules, thresholds or formulas in MCP text')
    ap.add_argument('--root', default='.')
    ap.add_argument('files', nargs='*', help='limit to these files (default: instructions.md and prompts/)')
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    files = a.files or targets(root)
    problems = check(root, files)
    for p in problems:
        print(f'✗ {p}')
    if problems:
        print(f'instructions:lint FAIL: {len(problems)} problem(s)')
        return 1
    print(f'instructions:lint PASS ({len(files)} file(s))')
    return 0


if __name__ == '__main__':
    sys.exit(main())
