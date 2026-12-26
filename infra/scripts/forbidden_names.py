#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Forbidden-name scan and brand vocabulary lint (P23.04, ADR-0057), run by lang:check.

Name scan: the repository names no real national intelligence or security service. The closed list lives in
infra/scripts/forbidden-names.sha256 as hashes only: each line is `<kind> <sha256 hex>`, the hash of
`mia-forbidden-v1:<kind>:<normalised text>`. Kinds:
  name     word sequences of 1-6 words; normalised by NFKD, combining marks dropped, casefold, and every run
           of non-letter, non-digit characters made one space. Every 1-6-word window of a file is hashed,
           across line breaks; a hit reports the line the window starts on.
  acronym  whole tokens of 2-6 uppercase letters (marks dropped, case kept), bounded by non-alphanumerics,
           also in dotted form (`X.Y.Z.` reads as `XYZ`, also before a file extension: `X.Y.Z.md`). In a
           path every component is matched whole and on each stem left by stripping its extensions one at
           a time (`X.Y.Z.tar.gz` -> `X.Y.Z.tar`, `X.Y.Z`), so no extension changes the result (P23.08); a
           one-letter suffix is an extension in either case (`X.Y.Z.C` reads as `X.Y.Z.c`), so a path
           `X.Y.Z.A` hits through its stem, an accepted over-match (P23.09). In text `X.Y.Z.A` stays one token.
  cjk      names in scripts written without spaces: every substring of 2-12 characters inside a run of
           CJK, Hangul or Kana characters, normalised by NFKC.
Every tracked or new (not ignored) text file and every file path is scanned (a path reports line 0); binary
and empty files are skipped. There is no path exemption. A hit prints the path, the line and the list entry
number, never the matched text.

Vocabulary lint (brand surfaces only; brand voice section 4.4): whole-word, case-insensitive refusal of the
classification and cosplay words in README.md, site/src/content/, the titles and alt texts in docs/assets/,
backend/mia/mcp/instructions.md*, backend/mia/mcp/prompts/ and the panel copy in panel/src/ (code comments and
test files are not copy); of the hype words in README.md, site/src/content/ and the MCP text. Exempt from this
lint only: docs/product/brand.md (it lists the words) and the generated site reference and source pages (vendor
field names).

Usage: forbidden_names.py [--root .] [paths...]   Exit: 0 clean · 1 hit
"""
import argparse
import fnmatch
import hashlib
import os
import re
import subprocess
import sys
import unicodedata
from collections import namedtuple

LIST = 'infra/scripts/forbidden-names.sha256'
PREFIX = 'mia-forbidden-v1'
KINDS = ('name', 'acronym', 'cjk')
MAX_WORDS = 6
CJK_LENGTHS = range(2, 13)
NON_WORD = re.compile(r'[\W_]+')
CJK_RUN = re.compile('[\u1100-\u11ff\u3040-\u30ff\u3130-\u318f\u31f0-\u31ff\u3400-\u4dbf\u4e00-\u9fff'
                     '\ua960-\ua97f\uac00-\ud7af\uf900-\ufaff\uff66-\uff9f]{2,}')
# a dotted acronym (X.Y.Z. or X.Y.Z) or a plain run of letters; the boundary check is done in code. The
# last letter is never followed by a letter and the trailing dot is taken only when no letter or digit follows
# it, so `X.Y.Z.md` backtracks to `X.Y.Z` instead of swallowing the extension's first letter (P23.05)
ACRONYM = re.compile(r'(?:[^\W\d_]\.){1,5}[^\W\d_](?![^\W\d_])(?:\.(?![^\W_]))?|[^\W\d_]+')
SNIFF = 8192

Hit = namedtuple('Hit', 'path line entry')

COSPLAY = ('classified', 'top secret', 'eyes only', 'covert', 'spy', 'spies', 'surveillance', 'clearance',
           'agency', 'bureau')
HYPE = ('revolutionary', 'seamless', 'seamlessly', 'supercharge', 'supercharged', 'unleash', 'magic',
        'game-changer', 'game-changing', 'blazing', 'ai-powered', 'world-leading', 'cutting-edge')
VOCAB_EXEMPT = (
    'docs/product/brand.md',  # the brand page lists the banned words
    # generated from the catalog, the connector manifests and the MCP tool schemas (backend/mia/sitegen.py):
    # vendor field names such as an ad network's "agency" column, not brand copy
    'site/src/content/docs/reference/*', 'site/src/content/docs/sources/*',
    'panel/src/*.test.*',  # tests: fixture names and test titles are not user-visible copy
)
COMMENT = re.compile(r'/\*.*?\*/|(?<![:\w"\'])//[^\n]*', re.S)
COSPLAY_PATHS = ('README.md', 'site/src/content/*', 'backend/mia/mcp/instructions.md*', 'backend/mia/mcp/prompts/*',
                 'panel/src/*')
HYPE_PATHS = ('README.md', 'site/src/content/*', 'backend/mia/mcp/instructions.md*', 'backend/mia/mcp/prompts/*')
ASSET_PATHS = ('docs/assets/*',)
ASSET_TEXT = re.compile(r'<(title|desc)\b[^>]*>(.*?)</\1>|\b(?:alt|title|aria-label)\s*=\s*"([^"]*)"', re.S)


def _strip_marks(text):
    if text.isascii():
        return text
    return ''.join(c for c in unicodedata.normalize('NFKD', text) if not unicodedata.category(c).startswith('M'))


def normalise(text):
    """The `name` normalisation: NFKD, marks dropped, casefold, non-letter/non-digit runs to one space."""
    return NON_WORD.sub(' ', _strip_marks(text).casefold()).strip()


def _digest(kind, text):
    return hashlib.sha256(f'{PREFIX}:{kind}:{text}'.encode()).hexdigest()


def load(path):
    """The list as {(kind, hash): entry number}, numbered from 1 in file order."""
    entries = {}
    for line in open(path, encoding='utf-8'):
        line = line.strip()
        if not line or line.startswith('#'):
            continue
        kind, _, value = line.partition(' ')
        if kind not in KINDS or not re.fullmatch(r'[0-9a-f]{64}', value):
            raise ValueError(f'{path}: malformed line {line[:20]!r}')
        entries.setdefault((kind, value), len(entries) + 1)
    return entries


def _acronyms(text):
    """Acronym tokens of a line whose marks are already dropped."""
    for m in ACRONYM.finditer(text):
        s, e = m.span()
        if (s and text[s - 1].isalnum()) or (e < len(text) and text[e].isalnum()):
            continue
        token = m.group().replace('.', '')
        if 2 <= len(token) <= 6 and token.isupper() and token.isalpha():
            yield token


def _scan_text(text, entries, kinds):
    """(line, entry) pairs for every listed hash in text; line numbers from 1."""
    found = []
    words = []  # (token, line)
    for n, line in enumerate(text.split('\n'), 1):
        bare = _strip_marks(line)
        words += [(w, n) for w in NON_WORD.sub(' ', bare.casefold()).split()]
        if 'acronym' in kinds:
            for token in _acronyms(bare):
                entry = entries.get(('acronym', _digest('acronym', token)))
                if entry:
                    found.append((n, entry))
        if 'cjk' in kinds and not line.isascii():
            for run in CJK_RUN.findall(unicodedata.normalize('NFKC', line)):
                for size in CJK_LENGTHS:
                    for i in range(len(run) - size + 1):
                        entry = entries.get(('cjk', _digest('cjk', run[i:i + size])))
                        if entry:
                            found.append((n, entry))
    if 'name' in kinds:
        # one running hash per start word: the state after k words is the hash input of the k-word window
        names = {bytes.fromhex(h): e for (k, h), e in entries.items() if k == 'name'}
        base = hashlib.sha256(f'{PREFIX}:name:'.encode())
        tokens = [w.encode() for w, _ in words]
        for i in range(len(tokens)):
            h = base.copy()
            h.update(tokens[i])
            for j in range(i, min(i + MAX_WORDS, len(tokens))):
                if j > i:
                    h.update(b' ' + tokens[j])
                entry = names.get(h.digest())
                if entry:
                    found.append((words[i][1], entry))
    return found


def _read_text(path):
    try:
        with open(path, 'rb') as f:
            data = f.read()
    except OSError:
        return None
    if not data or b'\x00' in data[:SNIFF]:
        return None
    try:
        return data.decode('utf-8')
    except UnicodeDecodeError:
        return None


def _stems(component):
    """The stems of one path component, longest first, without the component itself: each one drops one more
    trailing extension (a dot and a non-empty run, a one-letter one in either case: `.c` and `.C` alike, so a
    dotted acronym before `.C`, `.H`, `.R` or `.S` still hits, P23.09); a stem is never empty."""
    stem = component
    while True:
        head, dot, ext = stem.rpartition('.')
        if not dot or not head or not ext:
            return
        stem = head
        yield stem


def _scan_path(rel, entries, kinds):
    """Entries hit by a path: the whole path with every kind, and each component's stems for acronyms, so a
    dotted acronym is matched on the stem and on the full name alike (P23.08)."""
    found = {entry for _, entry in _scan_text(rel, entries, kinds)}
    if 'acronym' in kinds:
        for component in rel.split('/'):
            for stem in _stems(component):
                found.update(entry for _, entry in _scan_text(stem, entries, {'acronym'}))
    return found


def _scan_files(args):
    root, files, entries = args
    kinds = {k for k, _ in entries}
    hits = set()
    for rel in files:
        hits.update(Hit(rel, 0, entry) for entry in _scan_path(rel, entries, kinds))
        p = os.path.join(root, rel)
        if not os.path.isfile(p) or os.path.islink(p):
            continue
        text = _read_text(p)
        if text:
            hits.update(Hit(rel, line, entry) for line, entry in _scan_text(text, entries, kinds))
    return hits


def scan(root, files, entries):
    """Sorted hits; a large file set is split over worker processes."""
    jobs = min(os.cpu_count() or 1, 8)
    if len(files) < 200 or jobs < 2:
        return sorted(_scan_files((root, files, entries)))
    import multiprocessing
    chunks = [(root, files[i::jobs * 4], entries) for i in range(jobs * 4)]
    with multiprocessing.get_context('spawn').Pool(jobs) as pool:
        return sorted(set().union(*pool.map(_scan_files, chunks)))


def report(hits):
    return '\n'.join(f'  {h.path}:{h.line}: forbidden-name list entry {h.entry}' for h in hits)


def _match(path, patterns):
    return any(fnmatch.fnmatch(path, p) for p in patterns)


def _word_re(words):
    return re.compile(r'(?<!\w)(?:' + '|'.join(re.escape(w).replace(r'\ ', r'\s+') for w in words) + r')(?!\w)',
                      re.I)


COSPLAY_RE = _word_re(COSPLAY)
HYPE_RE = _word_re(HYPE)


def vocabulary(root, files):
    """[(path, line, word)] for a banned brand word on a brand surface."""
    out = []
    for rel in files:
        if _match(rel, VOCAB_EXEMPT):
            continue
        cosplay, hype, asset = _match(rel, COSPLAY_PATHS), _match(rel, HYPE_PATHS), _match(rel, ASSET_PATHS)
        if not (cosplay or hype or asset):
            continue
        text = _read_text(os.path.join(root, rel))
        if not text:
            continue
        if rel.startswith('panel/src/'):  # user-visible copy only: code comments are dropped, lines kept
            text = COMMENT.sub(lambda m: '\n' * m.group().count('\n'), text)
        if asset:
            for m in ASSET_TEXT.finditer(text):
                value = m.group(2) if m.group(2) is not None else m.group(3)
                line = text.count('\n', 0, m.start()) + 1
                out += [(rel, line, w.group()) for w in COSPLAY_RE.finditer(value)]
                out += [(rel, line, w.group()) for w in HYPE_RE.finditer(value)]
            continue
        for n, line in enumerate(text.splitlines(), 1):
            if cosplay:
                out += [(rel, n, w.group()) for w in COSPLAY_RE.finditer(line)]
            if hype:
                out += [(rel, n, w.group()) for w in HYPE_RE.finditer(line)]
    return out


def repo_files(root):
    """Tracked and new (not ignored) paths, NUL-separated so git never quotes a non-ASCII path."""
    r = subprocess.run(['git', '-C', root, 'ls-files', '-z', '--cached', '--others', '--exclude-standard'],
                       capture_output=True)
    return [f for f in r.stdout.decode('utf-8', 'surrogateescape').split('\0') if f]


def check(root, files):
    """Problem lines of both checks, [] when clean."""
    problems = []
    hits = scan(root, files, load(os.path.join(root, LIST) if os.path.isfile(os.path.join(root, LIST))
                                  else os.path.join(os.path.dirname(os.path.abspath(__file__)),
                                                    os.path.basename(LIST))))
    if hits:
        problems.append(f'forbidden names: {len(hits)} hit(s) (ADR-0057; the list is hashed, see {LIST}):')
        problems.append(report(hits))
    words = vocabulary(root, files)
    if words:
        problems.append(f'brand vocabulary: {len(words)} banned word(s) on a brand surface '
                        '(docs/product/brand.md, Voice):')
        problems += [f'  {p}:{n}: {w}' for p, n, w in words]
    return problems


def main():
    ap = argparse.ArgumentParser(description='ADR-0057: hashed forbidden-name scan and brand vocabulary lint')
    ap.add_argument('--root', default='.')
    ap.add_argument('paths', nargs='*')
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    files = a.paths or repo_files(root)
    problems = check(root, files)
    if problems:
        print('\n'.join(problems))
        return 1
    print(f'forbidden names and brand vocabulary PASS ({len(files)} files)')
    return 0


if __name__ == '__main__':
    sys.exit(main())
