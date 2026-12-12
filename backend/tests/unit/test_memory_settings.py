# SPDX-License-Identifier: AGPL-3.0-only

"""P19 review r1 (P19-R0-2): changing one memory setting never undoes another change made meanwhile.

``mia.memory.settings.update`` reads the stored record and writes it back whole; the read and the write run
in one ``BEGIN IMMEDIATE`` transaction, so an agent's support e-mail change that began before the owner
turned **Review every agent write** on cannot write the old review value back.
"""

import threading
from dataclasses import replace as real_replace
from pathlib import Path
from typing import Any

import pytest

from mia.memory import settings as memory_settings
from mia.state import open_state


def test_a_concurrent_email_change_keeps_the_owners_review_switch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    engine = open_state(tmp_path / "state.sqlite")
    owner: list[threading.Thread] = []

    def interleaved(obj: Any, **changes: Any) -> Any:
        # The agent has read the settings (review off); the owner turns review on before the agent saves
        if not owner:
            thread = threading.Thread(
                target=memory_settings.update, args=(engine, "proj-a"), kwargs={"review_every_write": True}
            )
            owner.append(thread)
            thread.start()
            thread.join(timeout=1.0)
        return real_replace(obj, **changes)

    monkeypatch.setattr(memory_settings, "replace", interleaved)
    memory_settings.update(engine, "proj-a", support_email="support@example.com")
    owner[0].join(timeout=10)
    assert not owner[0].is_alive()

    stored = memory_settings.load(engine, "proj-a")
    assert stored.review_every_write is True
    assert stored.support_email == "support@example.com"
