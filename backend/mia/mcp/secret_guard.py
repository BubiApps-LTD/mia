# SPDX-License-Identifier: AGPL-3.0-only

"""A secret pasted into a tool argument is refused and kept out of the audit (P16.12, ADR-0043, U-08/S-01).

A user may paste a key into the chat and the agent may pass it on in a tool argument. Before any tool
runs, ``MiaMCPServer.call_tool`` scans every string argument (nested lists and objects included) for:

- the credential shapes the connectors declare (``secret_pattern`` on a ``connector.yaml`` credential field);
- a PEM private-key block (an App Store Connect or Apple Ads ``.p8`` key, a service account key);
- MIA's own secrets: ``mia_`` bearer tokens, OAuth ``mia_at_``/``mia_rt_``/``mia_ac_`` tokens and codes,
  ``mia_cs_`` client secrets and ``mia_setup_`` setup tokens.

On a match the call is refused with ``SECRET_REFUSAL`` (the tool never runs), each argument that held a
match is audited as ``[redacted]``, and the matched values (and the whole strings that held them) are
registered with the log redactor so no later log record carries them.

A person's key given to an erasure tool (P17.30, ``PERSONAL_ARGUMENTS``: ``person_purge(user_key)``) is not a
secret and the call runs, but the key never sits in the audit in clear: ``mask_personal`` replaces it with
the prefix of its erasure hash (``mia.manage.ops.key_hash``) and registers it with the log redactor.
"""

import re
from collections.abc import Iterable, Mapping
from functools import cache
from typing import Any, Final

from mia.vault import REDACTOR, Redactor

__all__ = [
    "MIA_SECRET_PREFIXES",
    "PERSONAL_ARGUMENTS",
    "REDACTED_ARGUMENT",
    "SECRET_REFUSAL",
    "builtin_shapes",
    "connector_shapes",
    "find_secrets",
    "mask_personal",
    "redact_arguments",
    "secret_shapes",
]

SECRET_REFUSAL: Final = (
    "this looks like a secret; MIA never takes secrets in chat. Rotate it and use "  # noqa: S105 - refusal text
    "`connection_credential_link`."
)
REDACTED_ARGUMENT: Final = "[redacted]"

MIA_SECRET_PREFIXES: Final = ("mia_at_", "mia_rt_", "mia_ac_", "mia_cs_", "mia_setup_", "mia_")
"""MIA's own secret prefixes: ``mia.oauth.store`` (codes, access and refresh tokens), ``mia.oauth.registry``
(client secrets), the P16.14 setup token and ``mia.mcp.tokens`` (bearer tokens). Every one is followed by
``secrets.token_urlsafe(32)`` (43 characters); a ``mia_client_`` ID is far shorter and never matches."""

_TOKEN_BODY_MIN: Final = 40
_PEM_BEGIN: Final = r"-{5}BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-{5}"
_PEM_BLOCK: Final = re.compile(_PEM_BEGIN + r"(?:.*?-{5}END (?:[A-Z0-9]+ )*PRIVATE KEY-{5}|.*)", re.DOTALL)
"""A whole private-key block; a block cut short (no END line) matches to the end of the string."""
_MIA_TOKEN: Final = re.compile(
    rf"(?<![A-Za-z0-9_-])mia_(?=[A-Za-z0-9_-]*[A-Z0-9])[A-Za-z0-9_-]{{{_TOKEN_BODY_MIN},}}"
)
"""A ``mia_`` prefix with at least 40 URL-safe characters, one of them upper case or a digit (random token
bodies always have one; a long snake_case identifier such as a table name does not)."""


def builtin_shapes() -> tuple[re.Pattern[str], ...]:
    """The shapes MIA knows without any connector: a PEM private key and MIA's own tokens."""
    return (_PEM_BLOCK, _MIA_TOKEN)


@cache
def connector_shapes() -> tuple[re.Pattern[str], ...]:
    """Every ``secret_pattern`` the shipped connectors declare on a credential field."""
    from mia.connectors.base.spec import ConnectorSpec
    from mia.connectors.registry import CONNECTORS

    patterns: list[str] = []
    for factory in CONNECTORS:
        spec = getattr(factory(), "spec", None)
        if not isinstance(spec, ConnectorSpec):
            continue
        properties = spec.auth.credential_schema.get("properties") or {}
        for prop in properties.values():
            pattern = prop.get("secret_pattern") if isinstance(prop, Mapping) else None
            if isinstance(pattern, str) and pattern not in patterns:
                patterns.append(pattern)
    return tuple(re.compile(p) for p in patterns)


def secret_shapes() -> tuple[re.Pattern[str], ...]:
    return builtin_shapes() + connector_shapes()


def _strings(value: Any) -> Iterable[str]:
    if isinstance(value, str):
        yield value
    elif isinstance(value, Mapping):
        for key, item in value.items():
            yield from _strings(key)
            yield from _strings(item)
    elif isinstance(value, list | tuple | set | frozenset):
        for item in value:
            yield from _strings(item)


def find_secrets(value: Any, shapes: Iterable[re.Pattern[str]] | None = None) -> list[str]:
    """The secret-shaped substrings of every string in ``value`` (nested lists and mappings included)."""
    found: list[str] = []
    patterns = tuple(shapes) if shapes is not None else secret_shapes()
    for text in _strings(value):
        for pattern in patterns:
            for match in pattern.finditer(text):
                if match.group(0) and match.group(0) not in found:
                    found.append(match.group(0))
    return found


def redact_arguments(
    arguments: Mapping[str, Any],
    shapes: Iterable[re.Pattern[str]] | None = None,
    redactor: Redactor = REDACTOR,
) -> dict[str, Any] | None:
    """``None`` when no argument holds a secret shape; otherwise the arguments with each holder replaced by
    ``[redacted]``, after every match and every string that held one is registered with ``redactor``."""
    patterns = tuple(shapes) if shapes is not None else secret_shapes()
    cleaned: dict[str, Any] = {}
    hit = False
    for key, value in arguments.items():
        found = find_secrets(value, patterns)
        if not found and not find_secrets(key, patterns):
            cleaned[key] = value
            continue
        hit = True
        for secret in found:
            redactor.register(secret)
        for text in _strings(value):
            if any(secret in text for secret in found):
                redactor.register(text)
        cleaned[REDACTED_ARGUMENT if find_secrets(key, patterns) else key] = REDACTED_ARGUMENT
    return cleaned if hit else None


PERSONAL_ARGUMENTS: Final[Mapping[str, tuple[str, ...]]] = {"person_purge": ("user_key",)}
"""Tool arguments that name a person: audited only as their key hash prefix (P17.30)."""
MIN_REDACTED_KEY: Final = 4
"""A shorter key is not registered with the log redactor: it would blank common text in every log line."""


def mask_personal(
    tool: str, arguments: Mapping[str, Any], redactor: Redactor = REDACTOR
) -> dict[str, Any] | None:
    """``None`` when ``tool`` takes no personal argument; otherwise the arguments as the audit stores them,
    each personal string replaced by ``[key hash <prefix>]`` after it was registered with ``redactor``."""
    names = PERSONAL_ARGUMENTS.get(tool)
    if not names:
        return None
    from mia.manage.ops import key_hash

    masked = dict(arguments)
    for name in names:
        value = masked.get(name)
        if isinstance(value, str):
            if len(value) >= MIN_REDACTED_KEY:
                redactor.register(value)
            masked[name] = f"[key hash {key_hash(value)}]"
        elif value is not None:
            masked[name] = REDACTED_ARGUMENT
    return masked
