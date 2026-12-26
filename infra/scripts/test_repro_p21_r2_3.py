#!/usr/bin/env python3
# SPDX-License-Identifier: AGPL-3.0-only
"""Repro P21-R2-3: Compose config output doubles a literal $ in the secret file path."""
import os
import sys
import tempfile

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from test_install_sh import REAL_DOCKER, run  # noqa: E402


def test_configured_key_with_dollar_is_kept():
    with tempfile.TemporaryDirectory() as home:
        os.makedirs(os.path.join(home, 'keys'))
        key = os.path.join(home, 'keys', 'mia$2026.key')
        first = os.urandom(32)
        with open(key, 'wb') as f:
            f.write(first)
        r = run(home, env_extra={'MIA_MASTER_KEY_FILE': key})
        assert r.returncode == 0, r.stdout + r.stderr
        assert open(key, 'rb').read() == first


def test_main_installer_folder_with_dollar_upgrades():
    with tempfile.TemporaryDirectory() as home:
        d = os.path.join(home, 'mia$2026')
        os.makedirs(d)
        key = os.path.join(d, 'mia_master_key')
        with open(key, 'wb') as f:
            f.write(os.urandom(32))
        os.chmod(key, 0o400)
        r = run(home, env_extra={'MIA_DIR': d})
        assert r.returncode == 0, r.stdout + r.stderr


def test_fresh_install_in_folder_with_dollar():
    with tempfile.TemporaryDirectory() as home:
        d = os.path.join(home, 'mia$2026')
        r = run(home, env_extra={'MIA_DIR': d})
        assert r.returncode == 0, r.stdout + r.stderr
        assert os.path.getsize(os.path.join(d, 'mia_master_key')) == 32


if __name__ == '__main__':
    print('REAL_DOCKER', REAL_DOCKER)
    fails = 0
    for name, fn in list(globals().items()):
        if name.startswith('test_'):
            try:
                fn()
                print('PASS', name)
            except AssertionError as e:
                fails += 1
                print('FAIL', name, str(e)[-400:])
    sys.exit(1 if fails else 0)
