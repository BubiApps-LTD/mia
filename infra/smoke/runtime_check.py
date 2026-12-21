# SPDX-License-Identifier: AGPL-3.0-only
"""verify:smoke runtime check, run inside the container with `python -` (S-07 as deployed).

Prints `runtime ok`, or `runtime FAIL: <problems>` and exits 1. With the argument `worker` (after the MCP
read tools started the query worker) it checks only the open-file limits: the writer (PID 1) and the query
worker must both run with a soft `nofile` of at least 65536 (P11.29).
"""

import os
import sys

NOFILE_MIN = 65536
WORKER_MODULE = "mia.warehouse.worker"


def writable(directory: str) -> bool:
    probe = os.path.join(directory, ".mia-smoke-probe")
    try:
        with open(probe, "w"):
            pass
        os.remove(probe)
    except OSError:
        return False
    return True


def soft_nofile(pid: str) -> int | None:
    """The soft "Max open files" of process ``pid``; None when unlimited."""
    with open(f"/proc/{pid}/limits", encoding="ascii") as f:
        for line in f:
            if line.startswith("Max open files"):
                soft = line.split()[3]
                return None if soft == "unlimited" else int(soft)
    raise ValueError(f"/proc/{pid}/limits has no Max open files line")


def worker_pids() -> list[str]:
    pids = []
    for pid in filter(str.isdigit, os.listdir("/proc")):
        try:
            with open(f"/proc/{pid}/cmdline", "rb") as f:
                argv = f.read().split(b"\0")
        except OSError:
            continue
        if WORKER_MODULE.encode() in argv:
            pids.append(pid)
    return pids


def nofile_problems(require_worker: bool) -> list[str]:
    processes = {"writer (pid 1)": "1"}
    workers = worker_pids()
    if require_worker and not workers:
        return ["the query worker is not running"]
    processes.update({f"query worker (pid {pid})": pid for pid in workers})
    problems = []
    for name, pid in processes.items():
        soft = soft_nofile(pid)
        if soft is not None and soft < NOFILE_MIN:
            problems.append(f"{name} soft nofile is {soft}, expected at least {NOFILE_MIN}")
    return problems


def main() -> int:
    if sys.argv[1:] == ["worker"]:
        problems = nofile_problems(require_worker=True)
        if problems:
            print("runtime FAIL: " + "; ".join(problems))
            return 1
        print(f"runtime ok: writer and query worker soft nofile >= {NOFILE_MIN}")
        return 0
    problems = nofile_problems(require_worker=False)
    if os.getuid() != 10001:
        problems.append(f"uid is {os.getuid()}, expected 10001")
    # The root file system must be mounted read-only; a write probe alone would pass for any non-root user.
    problems += [f"{d} is not on a read-only mount" for d in ("/", "/app") if not os.statvfs(d).f_flag & os.ST_RDONLY]
    problems += [f"{d} is not writable" for d in ("/data", "/tmp") if not writable(d)]
    # P21.01: the master key comes from the secret or the key volume mounted at /keys.
    if not os.path.exists("/run/secrets/mia_master_key") and not os.path.ismount("/keys"):
        problems.append("neither the secret mia_master_key nor a key volume at /keys is mounted")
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
