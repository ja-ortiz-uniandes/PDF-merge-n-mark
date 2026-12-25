"""Protecting files on disk, and rejecting input instead of misreading it."""

from __future__ import annotations

import io
import json
import os
import sys
from pathlib import Path
from typing import Any, Callable

import pytest
from pypdf import PdfReader, PdfWriter

import merge_pdf
from conftest import link_targets, outline_tree, page_texts, titles
from pdf_combine import fonts


def write_manifest(path: Path, data: Any) -> Path:
    path.write_text(json.dumps(data), encoding="utf-8")
    return path


# --- output file ----------------------------------------------------------


def test_output_may_not_be_an_input_under_another_name(
    tmp_path: Path, make_pdf: Callable[..., Path]
):
    """Hard links stand in for A.pdf / a.PDF, which are one file only on
    case-insensitive disks."""
    a, b = make_pdf("A"), make_pdf("B")
    alias = tmp_path / "alias.pdf"
    os.link(a, alias)
    before = a.read_bytes()

    with pytest.raises(ValueError, match="different from all input paths"):
        merge_pdf.main(["-f", "-o", str(alias), str(a), str(b)])
    assert a.read_bytes() == before


def test_output_differing_only_in_case_does_not_overwrite_the_input(
    tmp_path: Path, make_pdf: Callable[..., Path]
):
    a, b = make_pdf("A"), make_pdf("B")
    if not (tmp_path / "a.PDF").exists():
        pytest.skip("case-sensitive disk")
    before = a.read_bytes()

    with pytest.raises(ValueError, match="different from all input paths"):
        merge_pdf.main(["-f", "-o", str(tmp_path / "a.PDF"), str(a), str(b)])
    assert a.read_bytes() == before


def test_failed_write_keeps_the_previous_output(
    tmp_path: Path, make_pdf: Callable[..., Path], monkeypatch: pytest.MonkeyPatch
):
    a, b, out = make_pdf("A"), make_pdf("B"), make_pdf("old", pages=5)
    before = out.read_bytes()
    listing = sorted(tmp_path.iterdir())
    real_write = PdfWriter.write

    def disk_full(self: PdfWriter, stream: Any) -> Any:
        if isinstance(stream, io.BytesIO):
            return real_write(self, stream)
        stream.write(b"%PDF-1.3 partial")
        raise OSError(28, "No space left on device")

    monkeypatch.setattr(PdfWriter, "write", disk_full)
    with pytest.raises(OSError, match="No space left"):
        merge_pdf.main(["-f", "-o", str(out), str(a), str(b)])

    assert out.read_bytes() == before
    assert sorted(tmp_path.iterdir()) == listing, "no temporary file left behind"


@pytest.mark.skipif(sys.platform == "win32", reason="POSIX permissions")
def test_replacing_a_file_keeps_its_permissions(
    tmp_path: Path, make_pdf: Callable[..., Path]
):
    a, b, out = make_pdf("A"), make_pdf("B"), make_pdf("old")
    out.chmod(0o640)
    merge_pdf.main(["-f", "-o", str(out), str(a), str(b)])
    assert out.stat().st_mode & 0o777 == 0o640


# --- inputs ---------------------------------------------------------------


@pytest.mark.parametrize("algorithm", ["RC4-128", "AES-128", "AES-256"])
def test_encrypted_input(
    tmp_path: Path, make_pdf: Callable[..., Path], algorithm: str
):
    """Files that open without a password merge; the others say what is wrong."""
    a, b = make_pdf("A"), make_pdf("B")

    def lock(name: str, password: str) -> str:
        writer = PdfWriter(clone_from=str(a))
        writer.encrypt(password, "owner", algorithm=algorithm)
        path = tmp_path / name
        writer.write(str(path))
        return str(path)

    out = tmp_path / "merged.pdf"
    merge_pdf.main(["-o", str(out), lock("open.pdf", ""), str(b)])
    assert "A page 1" in page_texts(PdfReader(str(out)))[0]

    with pytest.raises(ValueError, match="requires a password.*locked.pdf"):
        merge_pdf.main(["-f", "-o", str(out), lock("locked.pdf", "secret"), str(b)])


def test_pdf_without_pages_is_rejected(tmp_path: Path, make_pdf: Callable[..., Path]):
    empty = make_pdf("Empty", pages=1)
    PdfWriter().write(str(empty))
    with pytest.raises(ValueError, match="no pages.*Empty.pdf"):
        merge_pdf.main(
            ["-o", str(tmp_path / "merged.pdf"), str(make_pdf("B")), str(empty)]
        )


# --- manifest -------------------------------------------------------------


@pytest.mark.parametrize(
    "change",
    [
        {"overwrite": "true"},
        {"toc": "false"},
        {"toc": {"enabled": "false"}},
        {"toc": {"outline": 1}},
        {"files": [{"file": "A.pdf", "toc": "false"}, {"file": "B.pdf"}]},
        {"files": [{"file": "A.pdf", "outline": "no"}, {"file": "B.pdf"}]},
        {"files": [{"file": "A.pdf", "pre_toc": "false"}, {"file": "B.pdf"}]},
        {"files": [{"file": "A.pdf", "toc_exclude": "false"}, {"file": "B.pdf"}]},
    ],
)
def test_quoted_booleans_are_rejected(
    tmp_path: Path, make_pdf: Callable[..., Path], change: dict[str, Any]
):
    make_pdf("A"), make_pdf("B")
    base = {"output": "m.pdf", "files": [{"file": "A.pdf"}, {"file": "B.pdf"}]}
    manifest = write_manifest(tmp_path / "m.json", {**base, **change})
    with pytest.raises(ValueError, match="must be true or false"):
        merge_pdf.main(["-m", str(manifest)])
    assert not (tmp_path / "m.pdf").exists()


@pytest.mark.parametrize("name", ["m.json", "m.yml"])
def test_manifest_saved_with_a_byte_order_mark(
    tmp_path: Path, make_pdf: Callable[..., Path], name: str
):
    make_pdf("A"), make_pdf("B")
    text = json.dumps({"output": "m.pdf", "files": [{"file": "A.pdf"}, {"file": "B.pdf"}]})
    (tmp_path / name).write_text(text, encoding="utf-8-sig")
    merge_pdf.main(["-m", str(tmp_path / name)])
    assert (tmp_path / "m.pdf").exists()


def test_command_line_can_turn_manifest_options_off(
    tmp_path: Path, make_pdf: Callable[..., Path]
):
    make_pdf("A"), make_pdf("B")
    out = tmp_path / "m.pdf"
    manifest = str(
        write_manifest(
            tmp_path / "m.json",
            {
                "output": "m.pdf",
                "overwrite": True,
                "toc": {"outline": True},
                "files": [{"file": "A.pdf"}, {"file": "B.pdf"}],
            },
        )
    )

    merge_pdf.main(["-m", manifest])
    assert titles(outline_tree(PdfReader(str(out)))) == ["Table of Contents", "A", "B"]
    merge_pdf.main(["-m", manifest, "--no-toc-outline"])
    assert titles(outline_tree(PdfReader(str(out)))) == ["A", "B"]
    assert len(PdfReader(str(out)).pages) == 3
    merge_pdf.main(["-m", manifest, "--no-toc"])
    assert len(PdfReader(str(out)).pages) == 2
    with pytest.raises(FileExistsError):
        merge_pdf.main(["-m", manifest, "--no-force"])


def test_toc_outline_without_a_toc_warns(
    tmp_path: Path, make_pdf: Callable[..., Path], capsys: pytest.CaptureFixture[str]
):
    out = str(tmp_path / "m.pdf")
    files = [str(make_pdf("A")), str(make_pdf("B"))]
    merge_pdf.main(["-o", out, "--toc-outline", *files])
    assert "--toc-outline has no effect" in capsys.readouterr().err
    merge_pdf.main(["-f", "-o", out, "--toc", "--toc-outline", *files])
    assert capsys.readouterr().err == ""


# --- ToC fonts ------------------------------------------------------------


def toc_text(tmp_path: Path, make_pdf: Callable[..., Path], label: str) -> str:
    make_pdf("A"), make_pdf("B")
    manifest = write_manifest(
        tmp_path / "m.json",
        {
            "output": "m.pdf",
            "toc": True,
            "files": [{"file": "A.pdf", "label": label}, {"file": "B.pdf"}],
        },
    )
    merge_pdf.main(["-m", str(manifest)])
    reader = PdfReader(str(tmp_path / "m.pdf"))
    assert link_targets(reader, 0) == [1, 2]
    return page_texts(reader)[0]


def test_western_titles_keep_the_standard_font():
    assert fonts.font_for("Año résumé – “x” €") == "Helvetica"


def test_accents_stored_separately_are_joined(
    tmp_path: Path, make_pdf: Callable[..., Path]
):
    assert "Año" in toc_text(tmp_path, make_pdf, "An\u0303o")


@pytest.mark.parametrize("label", ["Привет", "Łódź ő", "Ελλάδα"])
def test_other_alphabets_are_drawn(
    tmp_path: Path, make_pdf: Callable[..., Path], label: str
):
    if fonts.font_for(label) is None:
        pytest.skip("no suitable font on this machine")
    assert label in toc_text(tmp_path, make_pdf, label)


@pytest.mark.parametrize("label", ["第一章 Intro", "ひらがな", "한국어"])
@pytest.mark.parametrize("installed_fonts", [True, False])
def test_east_asian_titles_are_drawn(
    tmp_path: Path,
    make_pdf: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    label: str,
    installed_fonts: bool,
):
    if not installed_fonts:
        monkeypatch.setattr(fonts, "FONT_FILES", ())
    assert label in toc_text(tmp_path, make_pdf, label)


def test_undrawable_title_warns(
    tmp_path: Path,
    make_pdf: Callable[..., Path],
    monkeypatch: pytest.MonkeyPatch,
    capsys: pytest.CaptureFixture[str],
):
    monkeypatch.setattr(fonts, "FONT_FILES", ())
    toc_text(tmp_path, make_pdf, "Привет")
    assert "will show as boxes: Привет" in capsys.readouterr().err
