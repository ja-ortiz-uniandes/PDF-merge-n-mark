"""`pdfmerge --update` picks the right steps for each kind of install.

Nothing here runs git or uv, or touches the network.
"""

from __future__ import annotations

import io
import subprocess
import sys
from pathlib import Path
from typing import Any

import pytest

import merge_pdf
from pdf_combine import self_update

WHEEL = (
    "https://github.com/ja-ortiz-uniandes/PDF-merge-n-mark/releases/download/"
    "v9.0.0/pdf_merge_n_mark-9.0.0-py3-none-any.whl"
)


class Install:
    """A pretend installation that records the commands an update would run."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch) -> None:
        self.commands: list[list[str]] = []
        self.windows: list[list[str]] = []
        self.failing: str | None = None
        self.after = "9.0.0"
        self.branch = "main"
        self.changes = ""
        self._patch = monkeypatch
        monkeypatch.setattr(sys, "platform", "linux")
        monkeypatch.setattr(self_update, "program", lambda name: name)
        monkeypatch.setattr(self_update, "_version_on_disk", lambda: self.after)
        monkeypatch.setattr(
            self_update, "_hand_over_to_new_window", self.windows.append
        )
        monkeypatch.setattr(subprocess, "run", self._run)
        self.set(version="1.4.0", latest="v9.0.0", source=None, tool=True)

    def _run(self, command: list[str], **_: Any) -> subprocess.CompletedProcess[str]:
        if "branch" in command:
            return subprocess.CompletedProcess(command, 0, self.branch, "")
        if "status" in command:
            return subprocess.CompletedProcess(command, 0, self.changes, "")
        self.commands.append(command)
        code = int(command[0] == self.failing)
        return subprocess.CompletedProcess(command, code, "", "it broke")

    def set(
        self, *, version: str, latest: str, source: Path | None, tool: bool
    ) -> None:
        self._patch.setattr(self_update, "installed_version", lambda: version)
        self._patch.setattr(self_update, "fetch_latest_tag", lambda: latest)
        self._patch.setattr(self_update, "source_folder", lambda: source)
        self._patch.setattr(self_update, "_is_uv_tool", lambda: tool)


@pytest.fixture
def install(monkeypatch: pytest.MonkeyPatch, tmp_path: Path) -> Install:
    # Settings and caches must never touch the real user's folders.
    for variable in ("LOCALAPPDATA", "XDG_CONFIG_HOME", "XDG_CACHE_HOME"):
        monkeypatch.setenv(variable, str(tmp_path / "user"))
    return Install(monkeypatch)


@pytest.fixture
def checkout(tmp_path: Path) -> Path:
    (tmp_path / ".git").mkdir()
    return tmp_path


def test_regular_install_gets_the_release_wheel(
    install: Install, capsys: pytest.CaptureFixture[str]
):
    merge_pdf.main(["--update"])
    assert install.commands == [["uv", "tool", "install", "--force", WHEEL]]
    out = capsys.readouterr().out
    assert "from 1.4.0 to 9.0.0" in out and "Updated pdfmerge to 9.0.0" in out


def test_project_folder_gets_the_release_before_upgrading(install: Install, checkout: Path):
    install.set(version="1.4.0", latest="v9.0.0", source=checkout, tool=True)
    merge_pdf.main(["--update"])
    assert install.commands == [
        ["git", "-C", str(checkout), "fetch", "origin"],
        ["git", "-C", str(checkout), "merge", "--ff-only", "v9.0.0"],
        ["uv", "tool", "upgrade", "pdf-merge-n-mark"],
    ]


def test_running_from_a_checkout_only_downloads(install: Install, checkout: Path):
    install.set(version="unknown", latest="v9.0.0", source=checkout, tool=False)
    merge_pdf.main(["--update"])
    assert [c[0] for c in install.commands] == ["git", "git"]


def test_failed_download_installs_nothing(install: Install, checkout: Path):
    install.set(version="1.4.0", latest="v9.0.0", source=checkout, tool=True)
    install.failing = "git"
    with pytest.raises(ValueError, match="Could not download"):
        merge_pdf.main(["--update"])
    assert [c[0] for c in install.commands] == ["git"]


def test_folder_without_git_is_explained(install: Install, tmp_path: Path):
    install.set(version="1.4.0", latest="v9.0.0", source=tmp_path, tool=True)
    with pytest.raises(ValueError, match="not a git checkout"):
        merge_pdf.main(["--update"])
    assert install.commands == []


def test_already_current_does_nothing(
    install: Install, capsys: pytest.CaptureFixture[str]
):
    install.set(version="9.0.0", latest="v9.0.0", source=None, tool=True)
    merge_pdf.main(["--update"])
    assert install.commands == []
    assert "already the latest" in capsys.readouterr().out


def test_other_installers_are_not_touched(install: Install):
    install.set(version="1.4.0", latest="v9.0.0", source=None, tool=False)
    with pytest.raises(ValueError, match="not installed with uv"):
        merge_pdf.main(["--update"])
    assert install.commands == []


def test_update_that_changes_nothing_is_reported(install: Install):
    install.after = "1.4.0"
    with pytest.raises(ValueError, match="still at 1.4.0"):
        merge_pdf.main(["--update"])


def test_offline_is_reported(install: Install, monkeypatch: pytest.MonkeyPatch):
    def offline() -> str:
        raise OSError("no network")

    monkeypatch.setattr(self_update, "fetch_latest_tag", offline)
    with pytest.raises(ValueError, match="Could not check GitHub.*no network"):
        merge_pdf.main(["--update"])


def test_windows_hands_over_to_a_new_window(
    install: Install, monkeypatch: pytest.MonkeyPatch
):
    """The running program is locked there, so uv must not run inside it."""
    monkeypatch.setattr(sys, "platform", "win32")
    merge_pdf.main(["--update"])
    assert install.commands == []
    assert install.windows == [["uv", "tool", "install", "--force", WHEEL]]


def test_update_must_be_used_alone(install: Install):
    with pytest.raises(ValueError, match="cannot be combined"):
        merge_pdf.main(["--update", "A.pdf"])
    assert install.commands == []


def test_powershell_script_quotes_its_arguments():
    script = self_update._powershell_script([r"C:\It's here\uv.exe", "tool"], 42)
    assert r"& 'C:\It''s here\uv.exe' 'tool';" in script
    assert "Wait-Process -Id 42" in script


@pytest.mark.parametrize("argv, checks", [(["--update"], 0), (["--auto-update", "off"], 0), (["--version"], 1)])
def test_no_update_notice_right_after_updating(
    install: Install,
    monkeypatch: pytest.MonkeyPatch,
    argv: list[str],
    checks: int,
):
    calls: list[int] = []
    monkeypatch.setattr(merge_pdf, "notify_if_outdated", lambda **k: calls.append(1))
    monkeypatch.setattr(sys, "argv", ["pdfmerge", *argv])
    try:
        merge_pdf.cli()
    except SystemExit:
        pass
    assert len(calls) == checks


# --- automatic updates ----------------------------------------------------


def run_auto(latest: str = "v9.0.0") -> tuple[bool, str]:
    stream = io.StringIO()
    return self_update.auto_update(latest, "1.4.0", stream), stream.getvalue()


def test_automatic_by_default(install: Install):
    handled, text = run_auto()
    assert handled
    assert install.commands == [["uv", "tool", "install", "--force", WHEEL]]
    assert "Updated pdfmerge to 9.0.0" in text
    assert "pdfmerge --auto-update off" in text, "says how to turn it off"


def test_can_be_turned_off_and_on_again(
    install: Install, capsys: pytest.CaptureFixture[str]
):
    merge_pdf.main(["--auto-update", "off"])
    assert "are off" in capsys.readouterr().out
    assert run_auto() == (False, "")
    assert install.commands == []

    merge_pdf.main(["--auto-update", "on"])
    assert run_auto()[0]


def test_auto_updates_an_unmodified_project_folder(install: Install, checkout: Path):
    install.set(version="1.4.0", latest="v9.0.0", source=checkout, tool=True)
    assert run_auto()[0]
    assert [c[0] for c in install.commands] == ["git", "git", "uv"]


@pytest.mark.parametrize(
    "branch, changes", [("main", " M merge_pdf.py"), ("my-feature", ""), ("", "")]
)
def test_auto_leaves_a_folder_being_worked_in_alone(
    install: Install, checkout: Path, branch: str, changes: str
):
    install.set(version="1.4.0", latest="v9.0.0", source=checkout, tool=True)
    install.branch, install.changes = branch, changes
    assert run_auto() == (False, "")
    assert install.commands == []


def test_auto_skips_copies_run_from_a_checkout(install: Install, checkout: Path):
    install.set(version="1.4.0", latest="v9.0.0", source=checkout, tool=False)
    assert run_auto() == (False, "")
    assert install.commands == []


def test_failed_auto_update_is_not_repeated_for_the_same_release(install: Install):
    install.failing = "uv"
    handled, text = run_auto()
    assert not handled and "did not work" in text and "it broke" in text
    assert run_auto() == (False, "")
    assert len(install.commands) == 1

    install.failing = None
    install.after = "9.0.1"
    assert run_auto("v9.0.1")[0], "a later release is tried again"


def test_cancelled_auto_update_does_not_raise(
    install: Install, monkeypatch: pytest.MonkeyPatch
):
    def interrupt(*args: Any, **kwargs: Any) -> None:
        raise KeyboardInterrupt

    monkeypatch.setattr(self_update, "_install", interrupt)
    handled, text = run_auto()
    assert not handled and "cancelled" in text
