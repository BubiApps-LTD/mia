# SPDX-License-Identifier: AGPL-3.0-only

"""A credential value that never prints itself (S-01, U-08).

``str``, ``repr``, ``format`` and f-strings all render a fixed mask; only ``reveal()`` returns the value.
Pickling and copying to other processes is refused so that a secret cannot leave through a queue or a
cache by accident.
"""

import hmac
from typing import Final, NoReturn, final

MASK: Final = "**********"


@final
class Secret:
    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        if not isinstance(value, str):
            raise TypeError("a secret must be a str")
        self._value = value

    def reveal(self) -> str:
        """The plain value. Call only at the boundary that needs it (an HTTP header, a signature)."""
        return self._value

    def __repr__(self) -> str:
        return f"Secret('{MASK}')"

    __str__ = __repr__

    def __format__(self, spec: str) -> str:
        return repr(self)

    def __eq__(self, other: object) -> bool:
        if not isinstance(other, Secret):
            return NotImplemented
        return hmac.compare_digest(self._value.encode(), other._value.encode())

    __hash__ = None  # type: ignore[assignment]

    def __reduce__(self) -> NoReturn:
        raise TypeError("a Secret cannot be pickled")

    def __bool__(self) -> bool:
        return bool(self._value)
