"""Updating the installed command, on request (`--update`) or automatically.

How to update depends on how the tool was installed, which is exactly what a
user should not have to remember:

- From a project folder (`uv tool install --editable .`): the code lives in that
  folder, so the release is downloaded there first, then uv refreshes the
  dependencies.
- From GitHub or a downloaded wheel: uv installs the latest release's wheel.

Windows locks a running program and the libraries it has loaded, so there the
uv step is handed to a separate window that starts once this process has ended.

Automatic updates run after the user's work, only on a terminal, and never affect
the exit status. `pdfmerge --auto-update off` turns them off.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
import time
from importlib.metadata import PackageNotFoundError, distribution
from pathlib import Path
from typing import Any
from urllib.parse import urlsplit
from urllib.request import url2pathname

from pdf_combine.marking import installed_version
from pdf_combine.updates import (
    CHECK_INTERVAL_SECONDS,
    REPOSITORY_URL,
    _read_cache,
    _write_cache,
    cache_path,
    fetch_latest_tag,
    is_newer,
)

PACKAGE = "pdf-merge-n-mark"


def source_folder() -> Path | None:
    """The project folder this copy runs from, or None for a regular install."""
    try:
        record = distribution(PACKAGE).read_text("direct_url.json")
    except PackageNotFoundError:
        # Not installed at all: running straight from a checkout.
        return Path(__file__).resolve().parent.parent
    data: Any = json.loads(record) if record else {}
    if not data.get("dir_info", {}).get("editable"):
        return None
    return Path(url2pathname(urlsplit(data["url"]).path))


def _is_uv_tool() -> bool:
    """Whether this copy was installed with `uv tool install`."""
    return (Path(sys.prefix) / "uv-receipt.toml").is_file()


def program(name: str) -> str:
    path = shutil.which(name)
    if path is None:
        raise ValueError(f"This needs '{name}', which was not found on PATH.")
    return path


def _run(command: list[str], failure: str, *, quiet: bool = False) -> None:
    """Run a command, raising ValueError with `failure` if it does not succeed.

    `quiet` hides its output, keeps it from asking for input, and adds the last
    line it printed to the error instead.
    """
    if not quiet:
        if subprocess.run(command).returncode != 0:
            raise ValueError(f"{failure} See the message above.")
        return
    result = subprocess.run(
        command,
        stdin=subprocess.DEVNULL,
        capture_output=True,
        text=True,
        env={**os.environ, "GIT_TERMINAL_PROMPT": "0"},
    )
    if result.returncode != 0:
        lines = result.stderr.strip().splitlines()
        raise ValueError(f"{failure} {lines[-1] if lines else ''}".strip())


def wheel_url(tag: str) -> str:
    """The wheel that release.yml attaches to the release `tag`."""
    name = f"{PACKAGE.replace('-', '_')}-{tag.lstrip('vV')}-py3-none-any.whl"
    return f"{REPOSITORY_URL}/releases/download/{tag}/{name}"


def _powershell_script(command: list[str], pid: int) -> str:
    """Wait for this process to end, then run `command`.

    Retries because the launcher around this process ends a moment after it. The
    window closes by itself unless the update failed.
    """
    call = " ".join("'" + part.replace("'", "''") + "'" for part in command)
    return (
        "Write-Host 'Updating pdfmerge...'; "
        f"Wait-Process -Id {pid} -Timeout 60 -ErrorAction SilentlyContinue; "
        "foreach ($try in 1..3) { "
        f"Start-Sleep -Seconds 2; & {call}; "
        "if ($LASTEXITCODE -eq 0) { break } }; "
        "if ($LASTEXITCODE -eq 0) "
        "{ Write-Host 'pdfmerge is up to date.'; Start-Sleep -Seconds 2 } "
        "else { Write-Host 'The update failed; see the messages above.'; "
        "Read-Host 'Press Enter to close this window' }"
    )


def _hand_over_to_new_window(command: list[str]) -> None:
    subprocess.Popen(
        [
            program("powershell"),
            "-NoProfile",
            "-Command",
            _powershell_script(command, os.getpid()),
        ],
        creationflags=getattr(subprocess, "CREATE_NEW_CONSOLE", 0),
    )


def _version_on_disk() -> str:
    """The installed version as a new process sees it, after the update."""
    code = f"from importlib.metadata import version; print(version({PACKAGE!r}))"
    result = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True
    )
    return result.stdout.strip() or "unknown"


def _install(latest: str, source: Path | None, *, quiet: bool = False) -> bool:
    """Bring this installation to `latest`.

    Returns whether it is finished; False means it continues in a new window.
    """
    if source is not None:
        if not (source / ".git").exists():
            raise ValueError(
                f"pdfmerge runs from {source}, which is not a git checkout, so the "
                f"new code cannot be downloaded there. Get it from {REPOSITORY_URL}."
            )
        # Moves to the release itself, not to whatever is newest on the branch.
        for step in (["fetch", "origin"], ["merge", "--ff-only", latest]):
            _run(
                [program("git"), "-C", str(source), *step],
                f"Could not download the update into {source}. Nothing was installed.",
                quiet=quiet,
            )
        if not _is_uv_tool():
            return True  # `uv run` refreshes the environment by itself
        command = [program("uv"), "tool", "upgrade", PACKAGE]
    else:
        command = [program("uv"), "tool", "install", "--force", wheel_url(latest)]

    if sys.platform == "win32":
        _hand_over_to_new_window(command)
        return False

    _run(command, "The update could not be installed.", quiet=quiet)
    installed = _version_on_disk()
    if is_newer(latest, installed):
        raise ValueError(
            f"The update ran, but pdfmerge is still at {installed} instead of "
            f"{latest.lstrip('vV')}."
        )
    return True


def _report(finished: bool, latest: str, stream: Any = None) -> None:
    if finished:
        print(f"Updated pdfmerge to {latest.lstrip('vV')}.", file=stream)
    else:
        print("The update continues in a new window.", file=stream)


def update() -> None:
    """`--update`: update now, raising ValueError when that is not possible."""
    current = installed_version()
    try:
        latest = fetch_latest_tag()
    except Exception as e:
        raise ValueError(f"Could not check GitHub for the latest release: {e}") from e
    if latest is None:
        raise ValueError("Could not tell what the latest release is.")
    if current != "unknown" and not is_newer(latest, current):
        print(f"pdfmerge {current} is already the latest version.")
        return

    source = source_folder()
    if source is None and not _is_uv_tool():
        raise ValueError(
            "This copy was not installed with uv, so it cannot update itself. Install "
            f"pdfmerge {latest.lstrip('vV')} the same way you installed this one."
        )
    print(f"Updating pdfmerge from {current} to {latest.lstrip('vV')}...", flush=True)
    _report(_install(latest, source), latest)


# --- Automatic updates ----------------------------------------------------


def settings_path() -> Path:
    base = os.environ.get("LOCALAPPDATA") or os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) if base else Path.home() / ".config"
    return root / "pdfmerge" / "settings.json"


def auto_update_enabled() -> bool:
    """On unless the user turned it off with `--auto-update off`."""
    return _read_cache(settings_path()).get("auto_update") is not False


def set_auto_update(enabled: bool) -> None:
    path = settings_path()
    settings = {**_read_cache(path), "auto_update": enabled}
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(settings), encoding="utf-8")
    if enabled:
        print("Automatic updates are on.")
    else:
        print("Automatic updates are off. Update with: pdfmerge --update")


def _safe_to_pull_unattended(source: Path) -> bool:
    """Whether nobody is working in the project folder.

    Someone developing the tool should not have new code appear under their
    edits, so only an unmodified checkout of the main branch qualifies.
    """

    def git(*arguments: str) -> str | None:
        result = subprocess.run(
            [program("git"), "-C", str(source), *arguments],
            capture_output=True,
            text=True,
        )
        return result.stdout.strip() if result.returncode == 0 else None

    return (
        git("branch", "--show-current") == "main"
        and git("status", "--porcelain", "--untracked-files=no") == ""
    )


def _claim_attempt(latest: str) -> bool:
    """Record an automatic attempt; False if this release was tried today.

    Keeps an update that cannot succeed from being retried after every merge.
    """
    path = cache_path().with_name("auto-update.json")
    last = _read_cache(path)
    tried_at = last.get("at")
    if (
        last.get("tag") == latest
        and isinstance(tried_at, (int, float))
        and time.time() - tried_at < CHECK_INTERVAL_SECONDS
    ):
        return False
    _write_cache(path, {"tag": latest, "at": time.time()})
    return True


def auto_update(latest: str, current: str, stream: Any) -> bool:
    """Install `latest` without being asked, if that is enabled and safe.

    Runs after the user's work is done. Returns False when nothing was updated,
    in which case the caller shows the usual notice instead.
    """
    if not auto_update_enabled() or not _is_uv_tool():
        return False
    source = source_folder()
    if source is not None and not _safe_to_pull_unattended(source):
        return False
    if not _claim_attempt(latest):
        return False

    print(
        f"\nUpdating pdfmerge from {current} to {latest.lstrip('vV')}... "
        "(turn this off with: pdfmerge --auto-update off)",
        file=stream,
        flush=True,
    )
    try:
        _report(_install(latest, source, quiet=True), latest, stream)
    except KeyboardInterrupt:
        print("Update cancelled.", file=stream)
        return False
    except (ValueError, OSError) as e:
        print(f"The automatic update did not work: {e}", file=stream)
        return False
    return True
