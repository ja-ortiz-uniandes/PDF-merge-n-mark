"""Making a manifest give the same result later: `pdfmerge_version`.

A manifest records the version that first merged it. When another version is
installed, the recorded one is fetched with `uv tool run` and does the merge, so
an update never changes what an existing manifest produces. The installed copy
is left alone.

This relies on a version number meaning one exact set of software, which is why
pyproject.toml pins the libraries that produce the output with `==`.
"""

from __future__ import annotations

import json
import os
import re
import subprocess
from pathlib import Path
from typing import Any, Sequence

import yaml  # type: ignore[import-not-found]

from pdf_combine.self_update import program, source_folder, wheel_url
from pdf_combine.updates import OPT_OUT_ENV, is_newer

KEY = "pdfmerge_version"
LATEST = "latest"  # opts a manifest out: always use the installed version
FIRST_SUPPORTED = "1.4.0"
# Set for the recorded version's process, so it can never start another one.
PINNED_RUN_ENV = "PDFMERGE_PINNED_RUN"


def read_version(manifest: dict[str, Any]) -> str | None:
    """The version a manifest records, or None when it has none."""
    if KEY not in manifest:
        return None
    value = manifest[KEY]
    # Checked strictly because the value becomes part of a download address.
    if value != LATEST and not (
        isinstance(value, str) and re.fullmatch(r"\d+\.\d+\.\d+", value, re.ASCII)
    ):
        raise ValueError(
            f"'{KEY}' must be a full version such as \"{FIRST_SUPPORTED}\", or "
            f'"{LATEST}", got {value!r}.'
        )
    if value != LATEST and is_newer(FIRST_SUPPORTED, value):
        raise ValueError(
            f"'{KEY}' must be {FIRST_SUPPORTED} or later: older versions cannot be "
            f"reproduced. Got {value}."
        )
    return str(value)


def _parse(text: str, is_json: bool) -> Any:
    return json.loads(text) if is_json else yaml.safe_load(text)


def _insert(text: str, version: str, is_json: bool) -> str:
    """`text` with the version added as its first key."""
    if not is_json:
        root = yaml.compose(text)
        if not root.flow_style:
            start, indent = root.start_mark.index, " " * root.start_mark.column
            newline = "\r\n" if "\r\n" in text else "\n"
            line = f'{KEY}: "{version}" # added automatically{newline}{indent}'
            return text[:start] + line + text[start:]
        start = root.start_mark.index
    else:
        start = text.index("{")
    # { "a": 1 } or the same spread over lines: reuse the spacing after the brace.
    space = re.match(r"\s*", text[start + 1 :])
    gap = space.group() if space else ""
    return f'{text[: start + 1]}{gap}"{KEY}": "{version}",{text[start + 1 :]}'


def with_version(text: str, version: str, *, is_json: bool) -> str:
    """The manifest `text` recording `version`, otherwise unchanged.

    Edits the text rather than writing the data back out, which would lose
    comments and layout. The result is parsed again to prove that nothing but
    the version differs; ValueError means it could not be done safely.
    """
    before = _parse(text, is_json)
    if KEY in before:
        pattern = rf"""(["']?{KEY}["']?\s*:\s*)(["']?)[\w.]+\2"""
        after = re.sub(pattern, rf'\g<1>"{version}"', text, count=1)
    else:
        after = _insert(text, version, is_json)
    try:
        unchanged = _parse(after, is_json) == {**before, KEY: version}
    except (ValueError, yaml.YAMLError):
        unchanged = False
    if not unchanged:
        raise ValueError(f'add this line to it yourself: {KEY}: "{version}"')
    return after


def is_exact_release(version: str) -> bool:
    """Whether the running code is what was released as `version`.

    Only a project folder can differ, by having edits or commits of its own.
    """
    source = source_folder()
    if source is None or not (source / ".git").exists():
        return True

    def git(*arguments: str) -> str | None:
        result = subprocess.run(
            [program("git"), "-C", str(source), *arguments],
            capture_output=True,
            text=True,
        )
        return result.stdout.strip() if result.returncode == 0 else None

    return (
        git("status", "--porcelain", "--untracked-files=no") == ""
        and git("rev-parse", "HEAD") == git("rev-parse", f"v{version}^{{commit}}")
    )


def run_recorded_version(version: str, arguments: Sequence[str]) -> int:
    """Run the merge with `version` instead of this one; returns its exit status."""
    if os.environ.get(PINNED_RUN_ENV):
        raise ValueError(
            f"pdfmerge {version} was requested, but a different version was started."
        )
    command = [
        *(program("uv"), "tool", "run", "--quiet"),
        *("--from", wheel_url(f"v{version}"), "pdfmerge"),
        *arguments,
    ]
    environment = {**os.environ, PINNED_RUN_ENV: "1", OPT_OUT_ENV: "1"}
    return subprocess.run(command, env=environment).returncode


def file_encoding(raw: bytes) -> str:
    """The encoding that reads and rewrites a manifest, keeping a Windows BOM."""
    return "utf-8-sig" if raw.startswith(b"\xef\xbb\xbf") else "utf-8"


def updated_manifest(path: Path, version: str) -> bytes:
    """The bytes of the manifest at `path` once it records `version`."""
    raw = path.read_bytes()
    encoding = file_encoding(raw)
    text = with_version(
        raw.decode(encoding), version, is_json=path.suffix.lower() == ".json"
    )
    return text.encode(encoding)
