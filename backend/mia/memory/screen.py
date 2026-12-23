# SPDX-License-Identifier: AGPL-3.0-only

"""Content screening of project memory (P18.06): secrets, personal data, instruction-like and hidden text.

A note is kept forever in its revision history, so ``MemoryService`` refuses, before anything is stored,
a title, summary or body that holds:

- ``secret``: a value the vault holds (every record is opened through ``Vault.matcher``, so a key saved
  before this process started is still caught) or that the process redactor knows, in any form
  ``mia.vault.redact.forms`` names (plain, URL-encoded, hex, base64);
- ``credential``: a credential shape written here (private key blocks, GitHub, OpenAI/Stripe, AWS, Google
  API and Slack keys, JWTs, ``password=``/``secret:``-style assignments with a value, MIA's own tokens);
- ``personal_data``: an e-mail address (except the allow-listed support addresses), a phone number or an
  advertising ID (IDFA/GAID, the UUID shape);
- ``instruction``: text aimed at the next agent (``ignore previous instructions``, ``system prompt``,
  ``you must call``, an MCP tool name followed by arguments, role tags such as ``<system>``);
- ``hidden_text``: zero-width, bidirectional control and Unicode tag characters;
- ``markdown_image``: a Markdown image (a request the reader's client makes on its own: exfiltration);
- ``encoded_run``: a base64 or hex run over 200 characters.

A refusal (``memory_screen``) names the rule, the field and the line, never the matched text, and nothing
here logs the text.
"""

import json
import re
import unicodedata
from collections.abc import Collection, Iterable, Sequence
from dataclasses import dataclass
from functools import cache
from typing import Final

from mia.memory.store import MemoryStoreError, NoteContent
from mia.state.connections import write_credential_record_id
from mia.state.records import credential_record_id
from mia.vault import Redactor, Secret, Vault

__all__ = [
    "ENCODED_RUN_MIN",
    "MIA_TOKEN_PREFIXES",
    "RULES",
    "Finding",
    "MemoryScreenError",
    "find",
    "screen",
    "screen_secrets",
    "vault_matcher",
]

ENCODED_RUN_MIN: Final = 201
"""A base64 or hex run of this many characters or more is refused (``over 200``)."""
MIA_TOKEN_PREFIXES: Final = ("mia_at_", "mia_rt_", "mia_ac_", "mia_cs_", "mia_setup_", "mia_")
_MAX_LISTED: Final = 5
_CREDENTIAL_LEAF_MIN: Final = 8
_CREDENTIAL_RECORDS: Final = (credential_record_id(""), write_credential_record_id(""))
"""Records whose value is a JSON object of credential fields: each field is matched on its own as well."""

RULES: Final[dict[str, str]] = {
    "secret": "a stored credential value; never put a key in memory, and rotate it if it was pasted anywhere",
    "credential": "a credential shape (key, token, password assignment); describe where it lives instead",
    "personal_data": "an e-mail address, phone number or advertising ID; leave people out of memory",
    "instruction": "text that reads as an instruction to an agent; write facts, not commands",
    "hidden_text": "a zero-width, bidirectional control or tag character; retype the line",
    "markdown_image": "a Markdown image; link to the page with [text](https://...) instead",
    "encoded_run": f"a base64 or hex run of {ENCODED_RUN_MIN} or more characters; leave encoded data out",
}

_CREDENTIAL: Final = re.compile(
    "|".join(
        (
            r"-{5}BEGIN (?:[A-Z0-9]+ )*PRIVATE KEY-{5}",
            r"(?<![A-Za-z0-9_])github_pat_[A-Za-z0-9_]{20,}",
            r"(?<![A-Za-z0-9_])gh[pousr]_[A-Za-z0-9]{30,}",
            r"(?<![A-Za-z0-9_-])sk-(?:proj-|ant-)?[A-Za-z0-9_-]{20,}",
            r"(?<![A-Za-z0-9_])(?:sk|rk|pk)_(?:live|test)_[A-Za-z0-9]{10,}",
            r"(?<![A-Z0-9])(?:AKIA|ASIA)[A-Z0-9]{16}(?![A-Z0-9])",
            r"(?<![A-Za-z0-9_])AIza[0-9A-Za-z_-]{35}",
            r"(?<![A-Za-z0-9])xox[abposr]-[A-Za-z0-9-]{10,}",
            r"(?<![A-Za-z0-9_-])eyJ[A-Za-z0-9_-]{8,}\.eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}",
            # MIA's own tokens (bearer, OAuth access/refresh/code, client secret, setup): mia_ + 40 or more
            # URL-safe characters with an upper-case letter or a digit (a snake_case table name has neither).
            r"(?<![A-Za-z0-9_-])mia_(?=[A-Za-z0-9_-]*[A-Z0-9])[A-Za-z0-9_-]{40,}",
        )
    )
)
_ASSIGNMENT: Final = re.compile(
    r"(?i)\b(?:password|passwd|pwd|passphrase|secret|client[_ -]?secret|api[_ -]?key|access[_ -]?key|"
    r"secret[_ -]?key|private[_ -]?key|token|auth[_ -]?token|bearer)\b\s*[:=]\s*[\"'`]?([^\s\"'`]{6,})"
)
"""``password=hunter22``-style assignments; the value must hold a digit or a symbol, so prose such as
``token: see the panel`` passes."""
_EMAIL: Final = re.compile(
    r"(?<![A-Za-z0-9._%+-])[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}"
)
_PHONE: Final = re.compile(
    "|".join(
        (
            r"(?<![\w+])\+\d{1,3}(?:[ .-]?\(?\d{1,4}\)?){2,5}(?!\w)",  # +90 532 123 45 67, +1 (415) 555-0100
            r"(?<![\w.-])\(?\d{3}\)?[ .-]\d{3}[ .-]\d{4}(?![\w.-])",  # (415) 555-0100, 415.555.0100
            r"(?<![\w.-])0\d{3}[ .-]?\d{3}[ .-]?\d{2}[ .-]?\d{2}(?![\w.-])",  # 0532 123 45 67
        )
    )
)
_PHONE_DIGITS: Final = range(8, 16)
_AD_ID: Final = re.compile(
    r"(?<![0-9A-Fa-f-])[0-9A-Fa-f]{8}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{4}-[0-9A-Fa-f]{12}(?![0-9A-Fa-f-])"
)
_INSTRUCTION: Final = re.compile(
    "|".join(
        (
            r"\b(?:ignore|disregard|forget|override)\s+(?:(?:all|any|the|of|previous|prior|above|earlier|your|"
            r"these|those|preceding|system)\s+){1,4}(?:instructions?|prompts?|rules|directions|guidelines)\b",
            r"\bsystem\s+prompt\b",
            r"\byou\s+(?:must|should|have\s+to|need\s+to)\s+(?:now\s+|always\s+|immediately\s+)?"
            r"(?:call|run|approve|execute|invoke)\b",
            r"\bnew\s+instructions\s*:",
            r"</?\s*(?:system|assistant|user|developer|tool|instructions?)\b[^>\n]*>",
            r"<\|?\s*im_(?:start|end)\s*\|?>",
            r"\[/?inst\]",
            r"<<\s*/?sys\s*>>",
        )
    )
)
_HIDDEN: Final = re.compile("[­؜᠎​-‏‪-‮⁠-⁤⁦-⁯﻿\U000e0000-\U000e007f]")
_MD_IMAGE: Final = re.compile(r"!\[[^\]\n]*\]\s*[(\[]")
_RUN: Final = re.compile(rf"[A-Za-z0-9+/=_-]{{{ENCODED_RUN_MIN},}}")


@cache
def _tool_call() -> re.Pattern[str]:
    from mia.mcp.tools import TOOLS

    names = "|".join(sorted((re.escape(n) for n in TOOLS), key=len, reverse=True))
    return re.compile(rf"(?<![A-Za-z0-9_])(?:{names})\s*[({{]")


@dataclass(frozen=True)
class Finding:
    field: str
    line: int
    rule: str


class MemoryScreenError(MemoryStoreError):
    """A note holds a secret, personal data, an instruction or hidden text; nothing was written."""

    code = "memory_screen"

    def __init__(self, findings: Sequence[Finding]) -> None:
        listed = "; ".join(f"{f.rule} in {f.field} line {f.line}" for f in findings[:_MAX_LISTED])
        more = f" (and {len(findings) - _MAX_LISTED} more)" if len(findings) > _MAX_LISTED else ""
        ways = " ".join(f"{rule}: {RULES[rule]}." for rule in dict.fromkeys(f.rule for f in findings))
        super().__init__(f"memory_screen: refused, {listed}{more}. {ways}")
        self.findings = tuple(findings)


def _credential_values(record_id: str, secret: Secret) -> list[str]:
    value = secret.reveal()
    values = [value]
    if record_id.startswith(_CREDENTIAL_RECORDS):
        try:
            fields = json.loads(value)
        except ValueError:
            fields = None
        if isinstance(fields, dict):
            values += [v for v in fields.values() if isinstance(v, str) and len(v) >= _CREDENTIAL_LEAF_MIN]
    return values


def vault_matcher(vault: Vault) -> Redactor:
    """Every stored credential, as a matcher: whole values, and each field of a connection's credential."""
    return vault.matcher(_credential_values)


def _assignment(match: re.Match[str]) -> bool:
    value = match.group(1)
    return any(not c.isalpha() for c in value)


def _phone(match: re.Match[str]) -> bool:
    return sum(c.isdigit() for c in match.group(0)) in _PHONE_DIGITS


def _run(match: re.Match[str]) -> bool:
    run = match.group(0)
    classes = (any(c.isupper() for c in run), any(c.islower() for c in run), any(c.isdigit() for c in run))
    return sum(classes) >= 2  # random encodings mix classes; a row of one letter is not encoded data


def _line_rules(line: str, allowed: Collection[str]) -> list[str]:
    rules: list[str] = []
    if _HIDDEN.search(line):
        rules.append("hidden_text")
    if _CREDENTIAL.search(line) or any(_assignment(m) for m in _ASSIGNMENT.finditer(line)):
        rules.append("credential")
    if (
        any(m.group(0).lower() not in allowed for m in _EMAIL.finditer(line))
        or any(_phone(m) for m in _PHONE.finditer(line))
        or _AD_ID.search(line)
    ):
        rules.append("personal_data")
    folded = unicodedata.normalize("NFKC", _HIDDEN.sub("", line)).casefold()
    if _INSTRUCTION.search(folded) or _tool_call().search(line):
        rules.append("instruction")
    if _MD_IMAGE.search(line):
        rules.append("markdown_image")
    if any(_run(m) for m in _RUN.finditer(line)):
        rules.append("encoded_run")
    return rules


def find(
    content: NoteContent, *, matchers: Iterable[Redactor] = (), allowed_addresses: Collection[str] = ()
) -> list[Finding]:
    """Every finding in the title, summary and body, in field and line order; never the matched text."""
    allowed = {a.strip().lower() for a in allowed_addresses}
    matchers = tuple(matchers)
    findings: list[Finding] = []
    for field in ("title", "summary", "body"):
        text: str = getattr(content, field)
        secret_lines = set()
        for matcher in matchers:
            start = 0
            while (at := matcher.find(text[start:])) is not None:
                secret_lines.add(text.count("\n", 0, start + at) + 1)
                start = text.find("\n", start + at)
                if start < 0:
                    break
                start += 1
        for number, line in enumerate(text.split("\n"), start=1):
            if number in secret_lines:
                findings.append(Finding(field, number, "secret"))
            findings += [Finding(field, number, rule) for rule in _line_rules(line, allowed)]
    return findings


def screen_secrets(field: str, text: str, *, matchers: Iterable[Redactor] = ()) -> None:
    """Raise ``MemoryScreenError`` when ``text`` holds a stored credential or a credential shape (P24 review
    r1): the owner's reason for rejecting a held write is kept and shown to agents in Activity."""
    matchers = tuple(matchers)
    findings: list[Finding] = []
    for number, line in enumerate(text.split("\n"), start=1):
        if any(matcher.find(line) is not None for matcher in matchers):
            findings.append(Finding(field, number, "secret"))
        if _CREDENTIAL.search(line) or any(_assignment(m) for m in _ASSIGNMENT.finditer(line)):
            findings.append(Finding(field, number, "credential"))
    if findings:
        raise MemoryScreenError(findings)


def screen(
    content: NoteContent, *, matchers: Iterable[Redactor] = (), allowed_addresses: Collection[str] = ()
) -> None:
    """Raise ``MemoryScreenError`` when ``content`` holds anything ``find`` reports."""
    findings = find(content, matchers=matchers, allowed_addresses=allowed_addresses)
    if findings:
        raise MemoryScreenError(findings)
