# SPDX-License-Identifier: AGPL-3.0-only

"""erasure:test (V-01 exception, ADR-0023): acceptance test for P0.10.

``mia purge --user-key`` follows the identity links of the user key and removes every record of that
person from the lake, ``core``, caches, proposal evidence and logs; a "suppress on restore" list keeps the
record from coming back after a restore of an older backup or a re-pull of the same window; each erasure
leaves one ``meta.retention_log`` entry that does not contain the erased content; other people's data
stays untouched.

The checks run against a reference store and must catch a purge that only rewrites the lake, a purge that
keeps no suppression list and a purge that ignores identity links. Since P7.09 they also run against
``mia.lake.erasure.make_store`` (``make_store(data_dir) -> Store``), a real data folder.
"""

import copy
import hashlib
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path
from typing import Protocol

import pytest

from tests.gates._real import real_impl


@dataclass(frozen=True)
class Record:
    user_key: str | None
    device_id: str
    payload: str


class Store(Protocol):
    def ingest(self, records: list[Record]) -> None: ...  # raw pull -> lake -> core (+ caches, logs)
    def link(self, user_key: str, device_id: str) -> None: ...  # source-reported identity link (V-07)
    def remember(self, place: str, text: str) -> None: ...  # cache entry, proposal evidence, log line
    def purge(self, user_key: str) -> None: ...
    def backup(self) -> object: ...
    def restore(self, backup: object) -> None: ...
    def surfaces(self) -> dict[str, list[str]]: ...  # every place data lives, as text
    def retention_log(self) -> list[str]: ...


ALICE = Record("user-alice", "dev-alice-phone", "ALICE-PURCHASE-1")
ALICE_DEVICE_ONLY = Record(None, "dev-alice-tablet", "ALICE-SESSION-2")  # reached only through a link
BOB = Record("user-bob", "dev-bob", "BOB-PURCHASE-1")
ALICE_MARKS = ("user-alice", "dev-alice-phone", "dev-alice-tablet", "ALICE-PURCHASE-1", "ALICE-SESSION-2")


def leaks(store: Store) -> list[str]:
    return sorted(
        {
            f"{place}:{mark}"
            for place, texts in store.surfaces().items()
            for t in texts
            for mark in ALICE_MARKS
            if mark in t
        }
    )


def violations(make_store: Callable[[Path], Store], data_dir: Path) -> list[str]:
    store = make_store(data_dir)
    store.link("user-alice", "dev-alice-tablet")
    store.ingest([ALICE, ALICE_DEVICE_ONLY, BOB])
    store.remember("cache", f"query result: {ALICE.payload}, {BOB.payload}")
    store.remember("evidence", f"proposal evidence row {ALICE.device_id}")
    store.remember("logs", f"pull ok for {ALICE_DEVICE_ONLY.device_id}")
    old_backup = store.backup()
    log_before = len(store.retention_log())

    store.purge("user-alice")
    found = [f"after purge {leak}" for leak in leaks(store)]
    if not any(BOB.payload in t for texts in store.surfaces().values() for t in texts):
        found.append("other user's data removed")
    entries = store.retention_log()[log_before:]
    if len(entries) != 1:
        found.append("no single retention_log entry")
    elif any(mark in entries[0] for mark in ALICE_MARKS):
        found.append("retention_log contains erased content")

    store.restore(old_backup)
    found += [f"after restore {leak}" for leak in leaks(store)]
    store.ingest([ALICE, ALICE_DEVICE_ONLY])  # re-pull of the same window
    found += [f"after re-pull {leak}" for leak in leaks(store)]
    return found


# --- reference store and probes ---------------------------------------------------------------------


@dataclass
class Reference:
    data: dict[str, list[str]] = field(
        default_factory=lambda: {"lake": [], "core": [], "cache": [], "evidence": [], "logs": []}
    )
    links: dict[str, set[str]] = field(default_factory=dict)
    suppressed: set[str] = field(default_factory=set)  # hashed keys, kept outside backups
    log: list[str] = field(default_factory=list)
    purged_places: tuple[str, ...] = ("lake", "core", "cache", "evidence", "logs")
    follow_links: bool = True
    keep_suppression: bool = True

    @staticmethod
    def _h(value: str) -> str:
        return hashlib.sha256(value.encode()).hexdigest()

    def _blocked(self, r: Record) -> bool:
        return bool({self._h(r.device_id), self._h(r.user_key or "")} & self.suppressed)

    def ingest(self, records: list[Record]) -> None:
        for r in records:
            if self.keep_suppression and self._blocked(r):
                continue
            line = f"{r.user_key}|{r.device_id}|{r.payload}"
            self.data["lake"].append(line)
            self.data["core"].append(line)

    def link(self, user_key: str, device_id: str) -> None:
        self.links.setdefault(user_key, set()).add(device_id)

    def remember(self, place: str, text: str) -> None:
        self.data[place].append(text)

    def purge(self, user_key: str) -> None:
        marks = {user_key}
        if self.follow_links:
            marks |= self.links.get(user_key, set())
        devices = {line.split("|")[1] for line in self.data["lake"] if line.split("|")[0] == user_key}
        marks |= devices
        payloads = {line.split("|")[2] for line in self.data["lake"] if {*line.split("|")[:2]} & marks}
        marks |= payloads
        for place in self.purged_places:
            self.data[place] = [t for t in self.data[place] if not any(m in t for m in marks)]
        self.suppressed |= {self._h(m) for m in marks}
        self.log.append(f"erasure of {len(payloads)} records, subject {self._h(user_key)[:12]}")

    def backup(self) -> object:
        return copy.deepcopy(self.data)

    def restore(self, backup: object) -> None:
        assert isinstance(backup, dict)
        self.data = copy.deepcopy(backup)
        if self.keep_suppression:  # suppress on restore
            for place in self.data:
                self.data[place] = [t for t in self.data[place] if not self._mentions_suppressed(t)]

    def _mentions_suppressed(self, text: str) -> bool:
        words = {w.strip(",:") for w in text.replace("|", " ").split()}
        return any(self._h(w) in self.suppressed for w in words)

    def surfaces(self) -> dict[str, list[str]]:
        return {**self.data, "retention_log": list(self.log)}

    def retention_log(self) -> list[str]:
        return list(self.log)


def reference(data_dir: Path) -> Store:
    return Reference()


def lake_only(data_dir: Path) -> Store:
    return Reference(purged_places=("lake", "core"))


def no_suppression(data_dir: Path) -> Store:
    return Reference(keep_suppression=False)


def no_identity_links(data_dir: Path) -> Store:
    return Reference(follow_links=False)


def test_reference_store_erases_everywhere(tmp_path: Path) -> None:
    assert violations(reference, tmp_path) == []


def test_real_store_erases_everywhere(tmp_path: Path) -> None:
    make_store = real_impl("mia.lake.erasure", "make_store", "erasure:test")
    if make_store is None:
        return  # unreachable since P7.09 (mia.lake.erasure exists); kept for the hook's contract
    assert violations(make_store, tmp_path) == []


@pytest.mark.parametrize(
    ("probe", "caught"),
    [
        (lake_only, "after purge cache:ALICE-PURCHASE-1"),
        (no_suppression, "after restore lake:ALICE-PURCHASE-1"),
        (no_identity_links, "after purge lake:ALICE-SESSION-2"),
    ],
)
def test_checks_fail_on_a_broken_purge(tmp_path: Path, probe: Callable[[Path], Store], caught: str) -> None:
    assert caught in violations(probe, tmp_path)
