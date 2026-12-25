"""Manifests record the version that merged them, and keep using it."""

from __future__ import annotations

import json
import subprocess
from pathlib import Path
from typing import Any, Callable

import pytest
import yaml

import merge_pdf
from pdf_combine import pinning

YAML = """\
# My case bundle
output: "m.pdf"   # keep this comment
overwrite: true
files:
  - file: A.pdf
    label: "pdfmerge_version: 9.9.9"
  - file: B.pdf
"""


@pytest.fixture
def run(
    tmp_path: Path, make_pdf: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
) -> Callable[..., Path]:
    """Merge the manifest `text`, as version `installed`; returns the manifest."""
    make_pdf("A"), make_pdf("B")
    monkeypatch.setattr(pinning, "is_exact_release", lambda version: True)

    def _run(
        text: str | None, *options: str, installed: str = "1.5.0", name: str = "m.yml"
    ) -> Path:
        path = tmp_path / name
        if text is not None:
            path.write_bytes(text.encode("utf-8"))
        monkeypatch.setattr(merge_pdf, "installed_version", lambda: installed)
        merge_pdf.main(["-m", str(path), *options])
        return path

    return _run


@pytest.fixture
def started(monkeypatch: pytest.MonkeyPatch) -> list[tuple[str, list[str]]]:
    """Requests to merge with another version, which are not carried out."""
    calls: list[tuple[str, list[str]]] = []

    def record(version: str, arguments: list[str]) -> int:
        calls.append((version, arguments))
        return 0

    monkeypatch.setattr(pinning, "run_recorded_version", record)
    return calls


# --- recording ------------------------------------------------------------


def test_first_merge_records_the_version_and_changes_nothing_else(
    run: Callable[..., Path], capsys: pytest.CaptureFixture[str]
):
    lines = run(YAML).read_text(encoding="utf-8").splitlines(keepends=True)
    added = [line for line in lines if line.startswith("pdfmerge_version")]
    assert added == ['pdfmerge_version: "1.5.0" # added automatically\n']
    lines.remove(added[0])
    assert "".join(lines) == YAML
    assert "Recorded pdfmerge 1.5.0" in capsys.readouterr().out

    before = run(None).read_bytes()
    assert run(None).read_bytes() == before, "recorded once only"


@pytest.mark.parametrize(
    "text",
    [
        '{\n  "output": "m.pdf",\n  "files": [{"file": "A.pdf"}, {"file": "B.pdf"}]\n}\n',
        '{"output": "m.pdf", "files": [{"file": "A.pdf"}, {"file": "B.pdf"}]}',
        '{\n\t"output": "m.pdf",\n\t"files": [{"file": "A.pdf"}, {"file": "B.pdf"}]\n}',
    ],
)
def test_json_manifest(run: Callable[..., Path], text: str):
    after = run(text, name="m.json").read_text(encoding="utf-8")
    assert json.loads(after) == {**json.loads(text), "pdfmerge_version": "1.5.0"}
    assert after.replace('"pdfmerge_version": "1.5.0",', "").split() == text.split()


@pytest.mark.parametrize(
    "text",
    [
        "---\noutput: m.pdf\nfiles:\n- file: A.pdf\n- file: B.pdf\n",
        "\n\n  output: m.pdf\n  files:\n  - file: A.pdf\n  - file: B.pdf\n",
        "{output: m.pdf, files: [{file: A.pdf}, {file: B.pdf}]}\n",
        "# Año\r\noutput: m.pdf\r\nfiles:\r\n- file: A.pdf\r\n- file: B.pdf\r\n",
        "\ufeffoutput: m.pdf\nfiles:\n- file: A.pdf\n- file: B.pdf\n",
    ],
    ids=["document-marker", "indented", "flow", "crlf", "bom"],
)
def test_yaml_layouts(run: Callable[..., Path], text: str):
    after = run(text).read_bytes().decode("utf-8")
    before = yaml.safe_load(text)
    assert yaml.safe_load(after) == {**before, "pdfmerge_version": "1.5.0"}
    assert after.startswith("\ufeff") == text.startswith("\ufeff")
    assert after.count("\r\n") == (after.count("\n") if "\r\n" in text else 0)


def test_failed_merge_records_nothing(run: Callable[..., Path], tmp_path: Path):
    text = "output: m.pdf\nfiles:\n- file: A.pdf\n- file: missing.pdf\n"
    with pytest.raises(FileNotFoundError):
        run(text)
    assert (tmp_path / "m.yml").read_text(encoding="utf-8") == text


def test_plain_list_is_left_alone_with_a_warning(
    run: Callable[..., Path], tmp_path: Path, capsys: pytest.CaptureFixture[str]
):
    text = "- file: A.pdf\n- file: B.pdf\n"
    path = run(text, "-o", str(tmp_path / "m.pdf"))
    assert path.read_text(encoding="utf-8") == text
    assert "plain list" in capsys.readouterr().err


def test_unwritable_manifest_is_only_a_warning(
    run: Callable[..., Path],
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    def refuse(*args: Any) -> bytes:
        raise PermissionError("read-only")

    monkeypatch.setattr(pinning, "updated_manifest", refuse)
    run(YAML)
    assert (tmp_path / "m.pdf").exists()
    assert "could not record" in capsys.readouterr().err


def test_written_manifest_includes_the_version(
    tmp_path: Path, make_pdf: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
):
    make_pdf("A"), make_pdf("B")
    monkeypatch.setattr(merge_pdf, "installed_version", lambda: "1.5.0")
    merge_pdf.main(["--here", str(tmp_path), "--write-manifest"])
    data = yaml.safe_load((tmp_path / "manifest.yml").read_text(encoding="utf-8"))
    assert data["pdfmerge_version"] == "1.5.0"


# --- using the recorded version -------------------------------------------


@pytest.mark.parametrize("installed", ["1.6.0", "1.4.0", "unknown"])
def test_another_recorded_version_does_the_merge(
    run: Callable[..., Path],
    started: list[tuple[str, list[str]]],
    tmp_path: Path,
    installed: str,
):
    text = 'pdfmerge_version: "1.5.0"\n' + YAML
    path = run(text, "--toc", installed=installed)
    assert started == [("1.5.0", ["-m", str(path), "--toc"])]
    assert path.read_text(encoding="utf-8") == text
    assert not (tmp_path / "m.pdf").exists(), "this version must not merge as well"


def test_its_failure_is_passed_on(
    run: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
):
    monkeypatch.setattr(pinning, "run_recorded_version", lambda *a: 3)
    with pytest.raises(SystemExit) as excinfo:
        run('pdfmerge_version: "1.4.0"\n' + YAML)
    assert excinfo.value.code == 3


@pytest.mark.parametrize("value", ["1.4.0", "'1.4.0'", '"1.4.0"  # old'])
def test_upgrade_manifest_moves_to_the_installed_version(
    run: Callable[..., Path],
    started: list[tuple[str, list[str]]],
    tmp_path: Path,
    value: str,
):
    path = run(f"pdfmerge_version: {value}\n" + YAML, "--upgrade-manifest")
    assert started == []
    assert (tmp_path / "m.pdf").exists()
    after = path.read_text(encoding="utf-8")
    assert after.startswith('pdfmerge_version: "1.5.0"')
    assert after.endswith(YAML), "the label that looks like a version is untouched"


def test_latest_always_uses_the_installed_version(
    run: Callable[..., Path], started: list[tuple[str, list[str]]], tmp_path: Path
):
    text = "pdfmerge_version: latest\n" + YAML
    path = run(text)
    assert started == [] and (tmp_path / "m.pdf").exists()
    assert path.read_text(encoding="utf-8") == text


@pytest.mark.parametrize(
    "value", ["1.5", "null", '"v1.5.0"', "[1]", '"1.5.0/../../evil"', '"1.3.0"']
)
def test_bad_versions_are_rejected(
    run: Callable[..., Path], started: list[tuple[str, list[str]]], value: str
):
    with pytest.raises(ValueError, match="'pdfmerge_version' must be"):
        run(f"pdfmerge_version: {value}\n" + YAML)
    assert started == []


def test_upgrade_manifest_needs_a_manifest(make_pdf: Callable[..., Path]):
    with pytest.raises(ValueError, match="only available together with -m"):
        merge_pdf.main(["--upgrade-manifest", str(make_pdf("A")), str(make_pdf("B"))])


def test_recorded_version_is_started_through_uv(monkeypatch: pytest.MonkeyPatch):
    seen: dict[str, Any] = {}

    def fake(command: list[str], env: dict[str, str]) -> Any:
        seen.update(command=command, env=env)
        return subprocess.CompletedProcess(command, 0)

    monkeypatch.setattr(pinning, "program", lambda name: name)
    monkeypatch.setattr(subprocess, "run", fake)
    assert pinning.run_recorded_version("1.4.0", ["-m", "m.yml"]) == 0
    assert seen["command"][:4] == ["uv", "tool", "run", "--quiet"]
    assert seen["command"][5].endswith("/v1.4.0/pdf_merge_n_mark-1.4.0-py3-none-any.whl")
    assert seen["command"][6:] == ["pdfmerge", "-m", "m.yml"]
    assert seen["env"]["PDFMERGE_NO_UPDATE_CHECK"] == "1"

    # A version started this way never starts another one.
    monkeypatch.setenv(pinning.PINNED_RUN_ENV, "1")
    with pytest.raises(ValueError, match="different version was started"):
        pinning.run_recorded_version("1.4.0", [])


def test_output_libraries_are_pinned_exactly():
    """A version number only means one result if these cannot vary under it."""
    import tomllib

    project = tomllib.loads(
        (Path(__file__).parent.parent / "pyproject.toml").read_text(encoding="utf-8")
    )
    for library in ("pypdf", "pyyaml", "reportlab"):
        (entry,) = [
            d for d in project["project"]["dependencies"] if d.startswith(library)
        ]
        assert "==" in entry, f"{library} must be pinned with =="


def test_same_manifest_gives_the_same_bytes(run: Callable[..., Path], tmp_path: Path):
    run(YAML, "--toc")
    first = (tmp_path / "m.pdf").read_bytes()
    run(None, "--toc")
    assert (tmp_path / "m.pdf").read_bytes() == first
