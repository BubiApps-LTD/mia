#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Which sources can be connected in this version (P25.23): one list for the README, the site and the figures.

The registry's connectors (backend/mia/connectors/registry.py, in its order), each with its connector.yaml
(`id`, `display_name`, `category`, `verification`) and whether the panel may connect it: a connector class
marked `schedulable = False` (P14.08) has no scheduled pull yet, its card says "Not syncing in this version"
and the panel refuses its key; `syncs_on_schedule` in backend/mia/connectors/base/card.py reads the same mark.
Read as text, without importing the backend, so the gates run without its dependencies.

Usage: source_status.py [--root .]   print the lists
"""
import argparse
import os
import re
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.abspath(os.path.join(HERE, '../..'))

REGISTRY = 'backend/mia/connectors/registry.py'
CONNECTORS_DIR = 'backend/mia/connectors'
NOT_YET = '(not yet: no scheduled sync in this version)'
"""The mark a page puts after the name of a source that cannot be connected yet."""
MARKERS = ('not yet: no scheduled sync', 'not connectable yet', 'cannot be connected yet',
           'cannot be connected in this version', 'not syncing in this version')
"""Phrases that say, on a line, that a source cannot be connected in this version (case ignored)."""
ALIASES = {'bigquery_bridge': ('BigQuery bridge',)}
"""Other names the pages use for a source, besides its `display_name`."""


def _read(root, rel):
    path = os.path.join(root, rel)
    return open(path, encoding='utf-8').read() if os.path.isfile(path) else ''


def _class_body(text, cls):
    m = re.search(rf'^class {cls}\b[^\n]*:\n((?:[ \t]+[^\n]*\n|\n)*)', text, flags=re.M)
    return m.group(1) if m else None


def _schedulable(root, mod, cls):
    """False when the connector class is marked `schedulable = False` (any module of its package)."""
    pkg = os.path.join(root, CONNECTORS_DIR, mod)
    for name in sorted(os.listdir(pkg)) if os.path.isdir(pkg) else []:
        if not name.endswith('.py'):
            continue
        body = _class_body(_read(root, f'{CONNECTORS_DIR}/{mod}/{name}'), cls)
        if body is not None:
            return re.search(r'^[ \t]+schedulable(?:\s*:\s*bool)?\s*=\s*False\b', body, flags=re.M) is None
    return True


def sources(root=REPO):
    """[{id, module, name, category, verification, connectable}] of the registry, in its order (reference data
    such as ECB exchange rates included; filter on `category`)."""
    import yaml
    reg = _read(root, REGISTRY)
    modules = dict((cls, mod) for mod, cls in re.findall(r'^from mia\.connectors\.(\w+) import (\w+Connector)$',
                                                          reg, flags=re.M))
    block = re.search(r'^CONNECTORS[^=]*= \((.*?)^\)', reg, flags=re.M | re.S)
    out = []
    for cls in re.findall(r'(\w+Connector)\b', block.group(1)) if block else []:
        mod = modules[cls]
        spec = yaml.safe_load(_read(root, f'{CONNECTORS_DIR}/{mod}/connector.yaml')) or {}
        out.append({'id': spec.get('id', mod), 'module': mod, 'name': spec.get('display_name', mod),
                    'category': spec.get('category'), 'verification': spec.get('verification'),
                    'connectable': _schedulable(root, mod, cls)})
    return out


def data_sources(root=REPO):
    """The sources a page counts: the registry without reference data."""
    return [s for s in sources(root) if s['category'] != 'reference']


def not_connectable_ids(root=REPO):
    return [s['id'] for s in data_sources(root) if not s['connectable']]


def main(argv=None):
    ap = argparse.ArgumentParser(description='P25.23: which sources can be connected in this version')
    ap.add_argument('--root', default=REPO)
    root = os.path.abspath(ap.parse_args(argv).root)
    srcs = data_sources(root)
    for label, pick in (('connectable, checked on a real account',
                         lambda s: s['connectable'] and s['verification'] == 'account'),
                        ('connectable, checked against the documentation',
                         lambda s: s['connectable'] and s['verification'] == 'docs'),
                        ('built, not connectable yet', lambda s: not s['connectable'])):
        names = [s['name'] for s in srcs if pick(s)]
        print(f'{label} ({len(names)}): {", ".join(names)}')
    return 0


if __name__ == '__main__':
    sys.exit(main())
