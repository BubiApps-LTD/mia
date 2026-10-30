#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""image:size: the single MIA image stays under 400 MB (ADR-0005, docs/operations/performance.md).

Builds the image from the repo Dockerfile under one fixed local tag (unless --no-build) and compares
its unpacked size with LIMIT_BYTES (decimal megabytes, as Docker prints them). With the containerd image
store `docker image inspect` reports the compressed content size, so the gate takes the larger of that
and the unpacked disk usage that `docker image ls` prints.

Usage: image_size.py [--root .] [--tag mia:dev] [--no-build]   Exit: 0 under limit · 1 over or error
"""
import argparse
import os
import re
import subprocess
import sys

LIMIT_BYTES = 400 * 1000 * 1000
DEFAULT_TAG = 'mia:dev'


def verdict(size_bytes):
    """None when the size is under the limit, otherwise the failure message."""
    if size_bytes < LIMIT_BYTES:
        return None
    return f'image is {size_bytes / 1e6:.1f} MB, which exceeds the {LIMIT_BYTES / 1e6:.0f} MB limit'


UNITS = {'b': 1, 'kb': 1e3, 'mb': 1e6, 'gb': 1e9, 'tb': 1e12}


def parse_human(text):
    """Parse a Docker human size such as `234MB`, `1.2GB` or `512kB` (decimal units) into bytes."""
    m = re.fullmatch(r'\s*([0-9.]+)\s*([kKmMgGtT]?[bB])\s*', text)
    if not m:
        raise ValueError(f'unrecognized size {text!r}')
    return int(float(m.group(1)) * UNITS[m.group(2).lower()])


def _docker(*args):
    r = subprocess.run(['docker', *args], capture_output=True, text=True)
    if r.returncode:
        raise RuntimeError(r.stderr.strip() or f'docker {" ".join(args)} failed')
    return r.stdout.strip()


def image_bytes(tag):
    content = int(_docker('image', 'inspect', '--format', '{{.Size}}', tag))
    listed = _docker('image', 'ls', '--format', '{{.Size}}', tag).splitlines()
    unpacked = parse_human(listed[0]) if listed else 0
    return max(content, unpacked)


def main():
    ap = argparse.ArgumentParser(description='Image size gate')
    ap.add_argument('--root', default='.')
    ap.add_argument('--tag', default=DEFAULT_TAG)
    ap.add_argument('--no-build', action='store_true', help='inspect an already built tag')
    a = ap.parse_args()
    root = os.path.abspath(a.root)
    if not a.no_build:
        r = subprocess.run(['docker', 'build', '--quiet', '--label', 't3.project=mia', '-t', a.tag, root],
                           capture_output=True, text=True)
        if r.returncode:
            print((r.stdout + r.stderr).strip()[-4000:])
            print('image:size FAIL (build failed)')
            return 1
    try:
        size = image_bytes(a.tag)
    except (RuntimeError, ValueError, OSError) as e:
        print(f'image:size FAIL ({e})')
        return 1
    msg = verdict(size)
    print(f"image:size {'FAIL' if msg else 'PASS'} — {a.tag}: {size / 1e6:.1f} MB"
          f" (limit {LIMIT_BYTES / 1e6:.0f} MB){'; ' + msg if msg else ''}")
    return 1 if msg else 0


if __name__ == '__main__':
    sys.exit(main())
