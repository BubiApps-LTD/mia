# SPDX-License-Identifier: AGPL-3.0-only
"""verify:smoke runtime check, run inside the container with `python -` (S-07 as deployed).

Prints `runtime ok`, or `runtime FAIL: <problems>` and exits 1.
"""

import os
import sys


def writable(directory: str) -> bool:
    probe = os.path.join(directory, ".mia-smoke-probe")
    try:
        with open(probe, "w"):
            pass
        os.remove(probe)
    except OSError:
        return False
    return True


def main() -> int:
    problems = []
    if os.getuid() != 10001:
        problems.append(f"uid is {os.getuid()}, expected 10001")
    # The root file system must be mounted read-only; a write probe alone would pass for any non-root user.
    problems += [f"{d} is not on a read-only mount" for d in ("/", "/app") if not os.statvfs(d).f_flag & os.ST_RDONLY]
    problems += [f"{d} is not writable" for d in ("/data", "/tmp") if not writable(d)]
    if not os.path.exists("/run/secrets/mia_master_key"):
        problems.append("secret mia_master_key is not mounted")
    with open("/proc/self/status", encoding="ascii") as f:
        status = dict(line.split(":", 1) for line in f if ":" in line)
    if status.get("NoNewPrivs", "").strip() != "1":
        problems.append("no-new-privileges is not set")
    if int(status.get("CapEff", "1").strip(), 16) != 0:
        problems.append("effective capabilities are not empty")
    if problems:
        print("runtime FAIL: " + "; ".join(problems))
        return 1
    print("runtime ok")
    return 0


if __name__ == "__main__":
    sys.exit(main())
