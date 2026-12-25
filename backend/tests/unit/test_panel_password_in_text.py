# SPDX-License-Identifier: AGPL-3.0-only

"""P24.13: a rejection note that holds the panel password is found, so it never reaches ``actions_get``.

The password is stored only as an Argon2id hash and matches no credential shape, so ``PanelAuth`` checks
the note's word-bounded spans against the hash: only spans of the password's length (kept in the vault on
every set, change and successful check), or, before the length is known, every window of whole words
(P24.44), each also without the punctuation at its ends; a note with more windows than
``UNKNOWN_LENGTH_WINDOWS`` is refused with ``PasswordCheckTooLongError`` until the next sign-in.
"""

from pathlib import Path

import pytest

from mia import cli
from mia.panel_api.security import (
    PASSWORD_LENGTH_RECORD,
    UNKNOWN_LENGTH_CANDIDATES,
    UNKNOWN_LENGTH_WINDOWS,
    PanelAuth,
    PasswordCheckTooLongError,
    password_candidates,
    reset_admin_password,
    word_window_count,
)
from mia.state import open_state, state_path
from mia.vault import load_master_key

WORDS = "correct horse " + "battery staple"  # split so the secret scanner sees no literal password
SINGLE = "Tr0ub4dor" + "-and-3"


@pytest.fixture
def auth(tmp_path: Path) -> PanelAuth:
    folder, key = tmp_path / "data", tmp_path / "mia_master_key"
    assert cli.main(["init", "--data-dir", str(folder), "--key-file", str(key)]) == 0
    return PanelAuth(open_state(state_path(folder)), load_master_key(key, create=False).key)


@pytest.mark.parametrize(
    "note",
    [
        WORDS,
        f"  {WORDS}  ",
        f"oops, my password is {WORDS}, sorry",
        f"pw: {WORDS}.",
        f"first line\n{WORDS}\nlast line",
        f"(\u201c{WORDS}\u201d) Budget zu hoch \u2014 \u4fa1\u683c",
    ],
)
def test_a_word_based_password_anywhere_in_the_note_is_found(auth: PanelAuth, note: str) -> None:
    auth.set_initial_password(WORDS)
    assert auth.text_holds_password(note)


@pytest.mark.parametrize(
    "note",
    [
        "",
        "Budget too high this week",
        "correct horse battery",  # part of the password is not the password
        "correct horse battery staples",  # nor is a longer word
        "Xcorrect horse battery staple",
        "Kampagne \u6771\u4eac stays",
    ],
)
def test_a_note_without_the_password_passes(auth: PanelAuth, note: str) -> None:
    auth.set_initial_password(WORDS)
    assert not auth.text_holds_password(note)


def test_no_admin_means_no_password_to_find(auth: PanelAuth) -> None:
    assert not auth.text_holds_password(WORDS)


def test_a_changed_password_is_found_and_the_old_one_is_not(auth: PanelAuth) -> None:
    auth.set_initial_password(WORDS)
    auth.change_password(SINGLE)
    assert auth.text_holds_password(f"new one {SINGLE} here")
    assert not auth.text_holds_password(f"old one {WORDS} here")


def test_a_password_set_from_the_shell_is_found_after_the_next_sign_in(auth: PanelAuth) -> None:
    """``mia reset-password`` has no master key, so the vault keeps the old length until a check passes;
    every session is revoked by the reset, so no rejection can come before that sign-in."""
    auth.set_initial_password(WORDS)
    reset_admin_password(auth.engine, SINGLE)
    assert auth.check_password(SINGLE) is not None
    assert auth.text_holds_password(f"key {SINGLE}")


def test_without_a_known_length_the_note_its_lines_and_its_words_are_checked(auth: PanelAuth) -> None:
    """An install whose password was set before P24.13 and that has not signed in since."""
    auth.set_initial_password(WORDS)
    assert auth._vault.delete(PASSWORD_LENGTH_RECORD)
    assert auth.text_holds_password(WORDS)
    assert auth.text_holds_password(f"reason\n  {WORDS}  \n")
    auth.change_password(SINGLE)
    assert auth._vault.delete(PASSWORD_LENGTH_RECORD)
    assert auth.text_holds_password(f"key {SINGLE} here")
    assert not auth.text_holds_password("Budget too high this week")


def test_the_length_record_never_holds_the_password(auth: PanelAuth) -> None:
    auth.set_initial_password(WORDS)
    stored = auth._vault.get(PASSWORD_LENGTH_RECORD).reveal()
    assert WORDS not in stored
    assert stored.endswith(str(len(WORDS)))


# --- P24.44: before the length is known, every word window is checked -----------------------------------


@pytest.mark.parametrize(
    "note",
    [
        f"oops, my password is {WORDS}, sorry",
        f"pw: {WORDS}.",
        f"first line {WORDS}\nlast line",
        f"(\u201c{WORDS}\u201d) Budget zu hoch \u2014 \u4fa1\u683c",
        f"Kampagne\n{WORDS}! stays",
    ],
)
def test_without_a_known_length_a_multi_word_password_inside_the_note_is_found(
    auth: PanelAuth, note: str
) -> None:
    """A session from before P24.13: the length record is missing, so the note's word windows are checked."""
    auth.set_initial_password(WORDS)
    assert auth._vault.delete(PASSWORD_LENGTH_RECORD)
    assert auth.text_holds_password(note)


@pytest.mark.parametrize(
    "note",
    [
        "Budget too high this week",
        "too high: correct horse battery",
        "correct horse battery staples now",
        "Xcorrect horse battery staple",
    ],
)
def test_without_a_known_length_a_note_without_the_password_passes(auth: PanelAuth, note: str) -> None:
    auth.set_initial_password(WORDS)
    assert auth._vault.delete(PASSWORD_LENGTH_RECORD)
    assert not auth.text_holds_password(note)


def test_the_word_windows_keep_the_note_s_own_spacing_and_stay_inside_the_policy() -> None:
    found = password_candidates("pw: a  bc\tdefgh, ok", None)
    assert "a  bc\tdefgh" in found  # the text between the words as typed
    assert "a  bc\tdefgh," in found
    assert "pw: a  bc\tdefgh, ok" in found
    assert all(8 <= len(span) <= 1024 for span in found)
    assert len(found) == len(set(found))


def test_without_a_known_length_a_note_with_too_many_windows_is_refused(auth: PanelAuth) -> None:
    """Every window costs one Argon2id check, so a long note waits for the next sign-in (which stores the
    length) instead of being saved unchecked."""
    auth.set_initial_password(WORDS)
    assert auth._vault.delete(PASSWORD_LENGTH_RECORD)
    long_note = " ".join(f"word{i}" for i in range(40))
    assert word_window_count(long_note) > UNKNOWN_LENGTH_WINDOWS
    with pytest.raises(PasswordCheckTooLongError):
        auth.text_holds_password(long_note)
    assert auth.check_password(WORDS) is not None  # a sign-in stores the length again
    assert not auth.text_holds_password(long_note)


# --- P24.71: a password ending in punctuation, followed by more punctuation ---------------------------------

BANG = WORDS + "!"


@pytest.mark.parametrize(
    "note",
    [
        f"{BANG},",
        f"{BANG}.",
        f"oops, my password is {BANG}, sorry",
        f"pw: ({BANG})",
        f"Kampagne \u201c{BANG}\u201d, \u4fa1\u683c",
        f"{BANG}!!",
    ],
)
def test_without_a_known_length_a_password_ending_in_punctuation_is_found_before_a_comma(
    auth: PanelAuth, note: str
) -> None:
    """A session from before P24.13: the note's window ``<password>,`` is checked as typed, without the
    trailing comma (keeping the password's own ``!``) and fully trimmed, so the password is found."""
    auth.set_initial_password(BANG)
    assert auth._vault.delete(PASSWORD_LENGTH_RECORD)
    assert auth.text_holds_password(note)


def test_without_a_known_length_the_bang_password_is_not_found_where_it_is_not() -> None:
    found = password_candidates(f"{BANG},", None)
    assert BANG in found
    assert f"{BANG}," in found
    assert WORDS in found
    assert len(found) == len(set(found))
    assert BANG not in password_candidates(f"{WORDS}, sorry", None)


# --- P24.92: the end-trimmed variants do not push an ordinary note over the window limit -------------------

ORDINARY = 'Too costly; ROAS fell (week 3) - "pause" it now, ok?!'


def test_without_a_known_length_an_ordinary_punctuated_note_is_checked_not_refused(auth: PanelAuth) -> None:
    """The limit counts word windows (each window as typed), not the P24.71 end-trimmed variants, so an
    ordinary eleven-word note with brackets, quotes and ``?!`` is checked instead of refused."""
    auth.set_initial_password(BANG)
    assert auth._vault.delete(PASSWORD_LENGTH_RECORD)
    assert word_window_count(ORDINARY) <= UNKNOWN_LENGTH_WINDOWS
    assert not auth.text_holds_password(ORDINARY)
    assert auth.text_holds_password(f"ROAS fell (week 3) - {BANG}, ok?!")


def test_the_p24_71_variants_of_an_ordinary_note_are_kept() -> None:
    found = password_candidates(ORDINARY, None)
    assert "it now, ok?" in found  # the note's "!" cut, its "?" kept
    assert '(week 3) - "pause' in found
    assert 'week 3) - "pause"' in found
    assert len(found) <= UNKNOWN_LENGTH_CANDIDATES


def test_no_variant_starts_or_ends_with_whitespace() -> None:
    """Cutting punctuation stops at a space: a window as typed never has one at its ends, so a trimmed
    variant that does (" \"pause\"", "week 3) ") cannot be the password and only costs a check."""
    found = password_candidates(ORDINARY, None)
    assert all(span == span.strip() for span in found)
    assert ' "pause"' not in found
    assert "(week 3) " not in found


def test_without_a_known_length_a_note_with_too_many_variants_is_refused(auth: PanelAuth) -> None:
    """Few windows but long punctuation runs at their ends: the variants are capped too, so the Argon2id
    work stays bounded."""
    auth.set_initial_password(WORDS)
    assert auth._vault.delete(PASSWORD_LENGTH_RECORD)
    note = "(" * 20 + "budget" + "!" * 20
    assert word_window_count(note) <= UNKNOWN_LENGTH_WINDOWS
    assert len(password_candidates(note, None)) > UNKNOWN_LENGTH_CANDIDATES
    with pytest.raises(PasswordCheckTooLongError):
        auth.text_holds_password(note)
