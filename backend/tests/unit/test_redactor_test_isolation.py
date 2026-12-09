# SPDX-License-Identifier: AGPL-3.0-only

"""A secret a test registers with the process-wide ``REDACTOR`` does not reach the next test.

The vault registers every value it stores (S-01). A test that saves the fake credential "bad" used to
leave it registered for the rest of its pytest-xdist worker, so ``vendor_reason`` turned a later test's
"bad window" into "[REDACTED] window", depending on which tests the worker ran before it.
"""

from mia.connectors.base.http import vendor_reason
from mia.vault.redact import REDACTOR


def test_a_test_registers_a_short_fake_secret() -> None:
    REDACTOR.register("bad")
    assert REDACTOR.redact("bad window") == "[REDACTED] window"


def test_the_next_test_does_not_see_it() -> None:
    assert REDACTOR.redact("bad window") == "bad window"
    assert vendor_reason({"errors": [{"message": "bad window"}]}) == "bad window"
