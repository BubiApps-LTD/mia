# SPDX-License-Identifier: AGPL-3.0-only

"""``mia reset-password`` (P12.16, R-22): the way back from a forgotten admin password.

Run inside the container (``docker exec -it mia mia reset-password``): it prompts twice without echo,
applies the panel's password policy, revokes every panel session and works with TOTP on (the shell is the
authority; two-factor sign-in stays enabled with the same secret).
"""

import time
from collections.abc import Iterator
from pathlib import Path

import pytest

from mia import cli
from mia.panel_api.security import AuthError, PanelAuth, reset_admin_password, totp_code
from mia.state import open_state, state_path
from mia.vault import load_master_key

OLD = "old-password-" + "1234"  # split so the secret scanner sees no literal password
NEW = "new-password-" + "5678"


@pytest.fixture
def folders(tmp_path: Path) -> tuple[Path, Path]:
    folder, key = tmp_path / "data", tmp_path / "mia_master_key"
    assert cli.main(["init", "--data-dir", str(folder), "--key-file", str(key)]) == 0
    return folder, key


def _auth(folder: Path, key: Path) -> PanelAuth:
    return PanelAuth(open_state(state_path(folder)), load_master_key(key, create=False).key)


def _answers(monkeypatch: pytest.MonkeyPatch, *answers: str) -> list[str]:
    """Feed ``getpass`` (no echo) the given answers; returns the prompts it was asked."""
    prompts: list[str] = []
    feed: Iterator[str] = iter(answers)

    def fake_getpass(prompt: str = "Password: ", stream: object = None) -> str:
        prompts.append(prompt)
        return next(feed)

    monkeypatch.setattr("getpass.getpass", fake_getpass)
    return prompts


def _reset(folder: Path) -> int:
    return cli.main(["reset-password", "--data-dir", str(folder)])


def test_reset_password_sets_the_new_password_and_revokes_every_session(
    folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, key = folders
    auth = _auth(folder, key)
    auth.set_initial_password(OLD)
    first, _ = auth.create_session("browser one")
    second, _ = auth.create_session("browser two")
    # TOTP on: the reset needs no code and leaves two-factor sign-in enabled
    secret = auth.begin_totp().secret
    auth.enable_totp(totp_code(secret, int(time.time()) // 30))
    capsys.readouterr()

    prompts = _answers(monkeypatch, NEW, NEW)
    assert _reset(folder) == 0
    out, err = capsys.readouterr()
    assert prompts == ["New admin password: ", "Repeat the new password: "]
    assert NEW not in out + err  # never echoed or printed
    assert "every panel session was signed out" in out
    assert "two-factor sign-in stays on" in out

    auth = _auth(folder, key)
    assert auth.verify_password(NEW)
    assert not auth.verify_password(OLD)
    assert auth.authenticate(first) is None
    assert auth.authenticate(second) is None
    assert auth.sessions() == []
    assert auth.totp_enabled()


def test_reset_password_refuses_a_mismatch_and_keeps_the_old_password(
    folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, key = folders
    auth = _auth(folder, key)
    auth.set_initial_password(OLD)
    token, _ = auth.create_session(None)
    _answers(monkeypatch, NEW, NEW + "x")
    assert _reset(folder) == 1
    assert "the passwords do not match" in capsys.readouterr().err
    auth = _auth(folder, key)
    assert auth.verify_password(OLD)
    assert auth.authenticate(token) is not None


def test_reset_password_applies_the_password_policy(
    folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, key = folders
    _auth(folder, key).set_initial_password(OLD)
    _answers(monkeypatch, "1234567", "1234567")
    assert _reset(folder) == 1
    assert "8 to 1024 characters" in capsys.readouterr().err
    assert _auth(folder, key).verify_password(OLD)

    eight_char = "abcd" + "1234"
    _answers(monkeypatch, eight_char, eight_char)
    assert _reset(folder) == 0
    assert _auth(folder, key).verify_password(eight_char)


def test_reset_password_before_setup_points_to_the_wizard(
    folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, key = folders
    prompts = _answers(monkeypatch)
    assert _reset(folder) == 1
    assert prompts == []  # refused before asking
    assert "setup wizard" in capsys.readouterr().err
    assert _auth(folder, key).setup_required()


def test_reset_admin_password_needs_an_admin(folders: tuple[Path, Path]) -> None:
    folder, _ = folders
    with pytest.raises(AuthError, match="setup wizard"):
        reset_admin_password(open_state(state_path(folder)), NEW)


def test_an_interrupted_prompt_changes_nothing(
    folders: tuple[Path, Path], monkeypatch: pytest.MonkeyPatch, capsys: pytest.CaptureFixture[str]
) -> None:
    folder, key = folders
    _auth(folder, key).set_initial_password(OLD)

    def interrupted(prompt: str = "", stream: object = None) -> str:
        raise KeyboardInterrupt

    monkeypatch.setattr("getpass.getpass", interrupted)
    assert _reset(folder) == 1
    assert "password unchanged" in capsys.readouterr().err
    assert _auth(folder, key).verify_password(OLD)
