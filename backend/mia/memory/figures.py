# SPDX-License-Identifier: AGPL-3.0-only

"""Figures in project memory carry a date and a source (P18.07, ADR-0053, owner decision M41 option 1).

A body line is a figure when it holds a currency amount (``$1,200``, ``0.80 USD``, ``500 AED``: any
ISO 4217 code or Unicode currency sign, P18.22, before or after the amount, P18.24) or a number within
``_NEAR`` words of a metric word (``METRIC_WORDS``, kept here on its own: the ``metrics:guard`` script lists
forbidden SQL names and does not ship in the image). A figure line must hold ``as of YYYY-MM-DD`` (a real
calendar date, P18.20) and a source (``sql:<query_id>`` with a non-empty id, ``owner said``, ``<source> UI``,
``repo:``); otherwise ``MemoryService`` refuses the write with ``memory_figure``, quoting the line. Dates,
versions, IDs and plain counts of things ("3 campaigns paused") are not figures; neither are IDs joined by
``-`` or ``_`` (``meta-us-installs-2025-10``), nor the number of an ordered Markdown list item
(``1. Revenue comes from RevenueCat.``, P18.19), also inside quoted bullets (``- > 1. ``, P18.25).
Inline code is read as plain text: backticks do not hide a figure (P18.21), and an ID in code is still
one ID; a code span of bare digits right after the noun it identifies (``app `123456789` ``, an app or
account id) is an ID, while bare digits after no such noun
(``Installs yesterday: `1200` ``, P18.23) and a formatted value in code (`` `1,200` ``) are still read.
MIA checks that a figure is dated and sourced, never its value (U-01): memory explains, SQL answers.

The check runs after content screening, so a quoted line never holds a credential.
"""

import re
import unicodedata
from collections.abc import Sequence
from datetime import date
from typing import Final

from mia.memory.store import MemoryStoreError, NoteContent

__all__ = ["CURRENCY_CODES", "METRIC_WORDS", "MemoryFigureError", "check_figures", "find_figures"]

METRIC_WORDS: Final = frozenset(
    {
        "installs",
        "downloads",
        "spend",
        "cost",
        "revenue",
        "proceeds",
        "roas",
        "roi",
        "cpi",
        "cpa",
        "cpm",
        "cpc",
        "arpu",
        "arppu",
        "ltv",
        "ctr",
        "cvr",
        "conversion",
        "retention",
        "churn",
        "mrr",
        "arr",
        "trials",
        "subscribers",
        "impressions",
        "clicks",
        "ecpm",
    }
)
"""Words that make a nearby number a figure (singular and plural forms both count)."""

_ISO_4217: Final = (
    "AED AFN ALL AMD ANG AOA ARS AUD AWG AZN BAM BBD BDT BGN BHD BIF BMD BND BOB BRL BSD BTN BWP BYN BZD CAD "
    "CDF CHF CLP CNY COP CRC CUP CVE CZK DJF DKK DOP DZD EGP ERN ETB EUR FJD FKP GBP GEL GHS GIP GMD GNF GTQ "
    "GYD HKD HNL HTG HUF IDR ILS INR IQD IRR ISK JMD JOD JPY KES KGS KHR KMF KPW KRW KWD KYD KZT LAK LBP LKR "
    "LRD LSL LYD MAD MDL MGA MKD MMK MNT MOP MRU MUR MVR MWK MXN MYR MZN NAD NGN NIO NOK NPR NZD OMR PAB PEN "
    "PGK PHP PKR PLN PYG QAR RON RSD RUB RWF SAR SBD SCR SDG SEK SGD SHP SLE SLL SOS SRD SSP STN SVC SYP SZL "
    "THB TJS TMT TND TOP TRY TTD TWD TZS UAH UGX USD UYU UZS VED VES VND VUV WST XAF XCD XCG XOF XPF YER ZAR "
    "ZMW ZWG"
)
CURRENCY_CODES: Final = frozenset(_ISO_4217.split())
"""Every ISO 4217 currency in use (P18.22); fund, metal and test codes (``XAU``, ``XXX``) are none."""
_CURRENCY_SIGNS: Final = "".join(
    sign for sign in map(chr, range(0x20000)) if unicodedata.category(sign) == "Sc"
)
"""Every Unicode currency symbol (``$``, ``€``, ``₦``, ``₫``, ``฿``…), not a hand-kept few (P18.22)."""
_NEAR: Final = 3
"""A number at most this many words from a metric word is a figure ("ROAS was 1.4": two words apart)."""
_MAX_LISTED: Final = 5
_MAX_QUOTE: Final = 160

_DATE: Final = re.compile(r"(?<![\w.])\d{4}-\d{2}-\d{2}(?![\w.])")
_VERSION: Final = re.compile(r"(?<![\w.])v?\d+(?:\.\d+){2,}(?![\w.])", re.IGNORECASE)
_BACKTICK: Final = "`"
"""Inline code delimiters are dropped, never the span: a figure in code is still a figure (P18.21)."""
_ID_NOUNS: Final = (
    "app account customer campaign adgroup ad group keyword creative project product property org"
    " organization team client advertiser publisher developer merchant unit build id"
)
"""Words that name what a bare-digit code span identifies ("app `123456789`", "account #`555`")."""
_CODE_ID: Final = re.compile(
    rf"(?P<noun>\b(?:{'|'.join(_ID_NOUNS.split())})s?(?:[ \t]+id)?)[ \t]*[:#]?[ \t]*"
    r"(?P<tick>`+)[ \t]*\d+[ \t]*(?P=tick)(?!`)",
    re.IGNORECASE,
)
"""A code span of bare digits right after the noun it identifies (``app `123456789` ``) is an ID (P18 r1).

It is read as the words ``<noun> id``, so the words around it keep their distance to a metric word. Without
such a noun the digits are a number like any other: ``Installs yesterday: `1200` `` is a figure (P18.23)."""
_LIST_NUMBER: Final = re.compile(r"^(?:[ \t]*(?:>|[-*+](?=[ \t])))*[ \t]*\d{1,9}[.)](?=\s|$)")
"""An ordered Markdown list number ("1. ", "2) ", also quoted or nested) holds no value (P18.19).

Quote markers and bullets come in any order before it ("- > 1. ", "> - > 3. ", P18.25); a bullet is
followed by a space, so "-1." stays a signed number."""
_NUMBER: Final = rf"[{re.escape(_CURRENCY_SIGNS)}]?(?:\d[\d.,]*\d|\d)%?[kmb]?"
_IS_NUMBER: Final = re.compile(_NUMBER, re.IGNORECASE)
_SIGN: Final = rf"[{re.escape(_CURRENCY_SIGNS)}]"
_TOKEN: Final = re.compile(
    # A number, a word or a lone currency sign; a word joined by "-" or "_" ("meta-us-installs-2025-10",
    # "q_81f2") is one ID. A sign after or apart from its amount ("50,000₫", "$ 120") is its own token
    # (P18.24).
    rf"{_NUMBER}(?![^\W_]|[-_][^\W_])|[^\W_]+(?:[-_][^\W_]+)*|{_SIGN}",
    re.IGNORECASE,
)
_AS_OF: Final = re.compile(r"\bas of (\d{4}-\d{2}-\d{2})\b", re.IGNORECASE)
_SOURCE: Final = re.compile(r"\bsql:[^\W_][\w-]*|\bowner said\b|\brepo:[^\W_]", re.IGNORECASE)
"""``sql:`` names a query id and ``repo:`` a repository; a bare or punctuation-only reference is no source."""
_UI: Final = re.compile(r"\S UI\b")
"""``<source> UI`` is case-sensitive: "ui" in running text is not a source."""


class MemoryFigureError(MemoryStoreError):
    """A body line holds a figure without its date and source; nothing was written."""

    code = "memory_figure"

    def __init__(self, lines: Sequence[tuple[int, str]]) -> None:
        listed = "; ".join(f'line {n}: "{_quote(text)}"' for n, text in lines[:_MAX_LISTED])
        more = f" (and {len(lines) - _MAX_LISTED} more)" if len(lines) > _MAX_LISTED else ""
        super().__init__(
            f"memory_figure: refused, a figure without its date and source in body {listed}{more}. Add"
            ' "(as of YYYY-MM-DD, <source>)" with sql:<query_id>, owner said, <source> UI or'
            " repo:<owner/name>:<path>, or rephrase without the figure: memory explains, SQL answers."
        )
        self.lines = tuple(lines)


def _quote(text: str) -> str:
    text = text.strip()
    return text if len(text) <= _MAX_QUOTE else text[: _MAX_QUOTE - 1] + "…"


def _is_number(token: str) -> bool:
    return _IS_NUMBER.fullmatch(token) is not None


def _is_currency(token: str) -> bool:
    """An ISO 4217 code or a lone currency sign next to a number ("500 AED", "50,000₫", "$ 120")."""
    return token in CURRENCY_CODES or (len(token) == 1 and token in _CURRENCY_SIGNS)


def _is_metric(token: str) -> bool:
    word = token.lower()
    singular = word[:-1] if word.endswith("s") else word
    return word in METRIC_WORDS or word + "s" in METRIC_WORDS or singular in METRIC_WORDS


def _is_figure(line: str) -> bool:
    unlisted = _CODE_ID.sub(r" \g<noun> id ", _LIST_NUMBER.sub(" ", line))
    plain = _VERSION.sub(" ", _DATE.sub(" ", unlisted.replace(_BACKTICK, " ")))
    tokens = _TOKEN.findall(plain)
    numbers = [i for i, t in enumerate(tokens) if _is_number(t)]
    if not numbers:
        return False
    for i in numbers:
        if tokens[i][0] in _CURRENCY_SIGNS:
            return True
        if any(0 <= j < len(tokens) and _is_currency(tokens[j]) for j in (i - 1, i + 1)):
            return True
    metrics = [i for i, t in enumerate(tokens) if _is_metric(t)]
    return any(abs(i - j) <= _NEAR for i in numbers for j in metrics)


def _is_calendar_date(text: str) -> bool:
    try:
        date.fromisoformat(text)
    except ValueError:
        return False
    return True


def _tagged(line: str) -> bool:
    dated = any(_is_calendar_date(m.group(1)) for m in _AS_OF.finditer(line))
    return dated and bool(_SOURCE.search(line) or _UI.search(line))


def find_figures(body: str) -> list[tuple[int, str]]:
    """Every body line (1-based number, text) that holds a figure without its date and source."""
    return [
        (number, line)
        for number, line in enumerate(body.split("\n"), start=1)
        if _is_figure(line) and not _tagged(line)
    ]


def check_figures(content: NoteContent) -> None:
    """Refuse a note whose body holds a figure without ``as of YYYY-MM-DD`` and a source."""
    lines = find_figures(content.body)
    if lines:
        raise MemoryFigureError(lines)
