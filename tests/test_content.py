"""Content that has to survive a merge: links, bookmark actions, form fields."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Any, Callable

import pytest
from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    DictionaryObject,
    FloatObject,
    NameObject,
    NumberObject,
    TextStringObject,
)

import merge_pdf
from conftest import find_node, link_targets, outline_tree


def edit(path: Path, change: Callable[[PdfWriter], None]) -> Path:
    writer = PdfWriter(clone_from=str(path))
    change(writer)
    with open(path, "wb") as f:
        writer.write(f)
    return path


def rect(y: int) -> ArrayObject:
    return ArrayObject([FloatObject(v) for v in (50, y, 200, y + 20)])


def add_annotation(writer: PdfWriter, entries: dict[str, Any]) -> Any:
    annot = DictionaryObject({NameObject("/Type"): NameObject("/Annot")})
    for key, value in entries.items():
        annot[NameObject(key)] = value
    ref = writer._add_object(annot)
    page = writer.pages[0]
    if "/Annots" not in page:
        page[NameObject("/Annots")] = ArrayObject()
    page["/Annots"].append(ref)  # type: ignore[attr-defined]
    return ref


def goto(target: Any) -> DictionaryObject:
    return DictionaryObject(
        {NameObject("/S"): NameObject("/GoTo"), NameObject("/D"): target}
    )


def merge_without_outline(out: Path, *files: Path) -> None:
    manifest = out.with_suffix(".json")
    manifest.write_text(
        json.dumps({"files": [{"file": str(f), "outline": False} for f in files]}),
        encoding="utf-8",
    )
    merge_pdf.main(["-m", str(manifest), "-o", str(out)])


# --- links ----------------------------------------------------------------


@pytest.mark.parametrize("outline", [True, False])
@pytest.mark.parametrize("via_action", [True, False])
def test_same_link_name_in_two_files_stays_in_its_own_file(
    tmp_path: Path, make_pdf: Callable[..., Path], outline: bool, via_action: bool
):
    """Both files define "section.1"; the second one's link used to jump into
    the first file."""

    def paper(page: int) -> Callable[[PdfWriter], None]:
        def change(writer: PdfWriter) -> None:
            writer.add_named_destination("section.1", page)
            name = TextStringObject("section.1")
            target = {"/A": goto(name)} if via_action else {"/Dest": name}
            add_annotation(
                writer,
                {"/Subtype": NameObject("/Link"), "/Rect": rect(50), **target},
            )

        return change

    a = edit(make_pdf("A", pages=3), paper(1))
    b = edit(make_pdf("B", pages=3), paper(2))
    out = tmp_path / "merged.pdf"

    if outline:
        merge_pdf.main(["-o", str(out), str(a), str(b)])
    else:
        merge_without_outline(out, a, b)

    reader = PdfReader(str(out))
    assert link_targets(reader, 0) == [1]
    assert link_targets(reader, 3) == [5]


def test_page_number_links_and_bookmarks_are_shifted(
    tmp_path: Path, make_pdf: Callable[..., Path]
):
    """[2 /Fit] means the third page of its own file, not of the merged one."""

    def change(writer: PdfWriter) -> None:
        target = ArrayObject([NumberObject(2), NameObject("/Fit")])
        add_annotation(
            writer,
            {"/Subtype": NameObject("/Link"), "/Rect": rect(50), "/Dest": target},
        )
        item = writer.add_outline_item(title="Third", page_number=0).get_object()
        assert isinstance(item, DictionaryObject)
        del item["/A"]
        item[NameObject("/Dest")] = ArrayObject([NumberObject(2), NameObject("/Fit")])

    a = make_pdf("A", pages=2)
    b = edit(make_pdf("B", pages=3), change)
    out = tmp_path / "merged.pdf"

    merge_pdf.main(["-o", str(out), str(a), str(b)])

    reader = PdfReader(str(out))
    assert link_targets(reader, 2) == [4]
    third = find_node(outline_tree(reader), "Third")
    assert third is not None and third["page"] == 4


def test_bookmarks_without_a_page_keep_what_they_do(
    tmp_path: Path, make_pdf: Callable[..., Path]
):
    """A website bookmark used to become a link to the file's first page."""

    def change(writer: PdfWriter) -> None:
        site = writer.add_outline_item(title="Site", page_number=None).get_object()
        assert isinstance(site, DictionaryObject)
        site[NameObject("/A")] = DictionaryObject(
            {
                NameObject("/S"): NameObject("/URI"),
                NameObject("/URI"): TextStringObject("https://example.com/"),
            }
        )
        writer.add_outline_item(title="Heading", page_number=None)

    a = make_pdf("A", pages=1)
    b = edit(make_pdf("B", pages=2), change)
    out = tmp_path / "merged.pdf"

    merge_pdf.main(["-o", str(out), str(a), str(b)])

    reader = PdfReader(str(out))
    raw: Any = reader.outline[2]
    site_node = raw[0].node
    assert site_node["/A"]["/URI"] == "https://example.com/"
    heading = find_node(outline_tree(reader), "Heading")
    assert heading is not None and heading["page"] is None


# --- forms ----------------------------------------------------------------


def text_form(value: str) -> Callable[[PdfWriter], None]:
    """A form with one text field and one field split into two child boxes."""

    def change(writer: PdfWriter) -> None:
        name = add_annotation(
            writer,
            {
                "/Subtype": NameObject("/Widget"),
                "/Rect": rect(100),
                "/FT": NameObject("/Tx"),
                "/T": TextStringObject("name"),
                "/V": TextStringObject(value),
            },
        )
        kids = [
            add_annotation(
                writer,
                {
                    "/Subtype": NameObject("/Widget"),
                    "/Rect": rect(y),
                    "/T": TextStringObject(title),
                    "/V": TextStringObject(f"{value} {title}"),
                },
            )
            for y, title in ((150, "street"), (200, "city"))
        ]
        address = writer._add_object(
            DictionaryObject(
                {
                    NameObject("/FT"): NameObject("/Tx"),
                    NameObject("/T"): TextStringObject("address"),
                    NameObject("/Kids"): ArrayObject(kids),
                }
            )
        )
        for kid in kids:
            kid.get_object()[NameObject("/Parent")] = address
        writer.root_object[NameObject("/AcroForm")] = DictionaryObject(
            {
                NameObject("/Fields"): ArrayObject([name, address]),
                NameObject("/DA"): TextStringObject("/Helv 12 Tf 0 g"),
            }
        )

    return change


@pytest.mark.parametrize("outline", [True, False])
def test_form_fields_stay_fillable_and_independent(
    tmp_path: Path, make_pdf: Callable[..., Path], outline: bool
):
    a = edit(make_pdf("A"), text_form("Ann"))
    b = edit(make_pdf("B"), text_form("Bob"))
    out = tmp_path / "merged.pdf"

    if outline:
        merge_pdf.main(["-o", str(out), str(a), str(b)])
    else:
        merge_without_outline(out, a, b)

    reader = PdfReader(str(out))
    values = {k: f.get("/V") for k, f in (reader.get_fields() or {}).items()}
    assert values["name"] == "Ann"
    assert values["name_2"] == "Bob"
    assert values["address.street"] == "Ann street"
    assert values["address_2.city"] == "Bob city"

    # The registered fields are the boxes on the page, not detached copies.
    form: Any = reader.root_object["/AcroForm"]
    on_page = {ref.idnum for ref in reader.pages[1]["/Annots"]}  # type: ignore[attr-defined]
    fields = {f.get_object()["/T"]: f for f in form["/Fields"]}
    assert fields["name_2"].idnum in on_page
    kids = fields["address_2"].get_object()["/Kids"]
    assert {k.idnum for k in kids} <= on_page
    assert all(
        k.get_object().raw_get("/Parent").idnum == fields["address_2"].idnum
        for k in kids
    )
    assert fields["name_2"].get_object()["/DA"] == "/Helv 12 Tf 0 g"

    # And filling one in changes only that one.
    writer = PdfWriter(clone_from=reader)
    writer.update_page_form_field_values(writer.pages[1], {"name_2": "Changed"})
    filled = tmp_path / "filled.pdf"
    writer.write(str(filled))
    after = PdfReader(str(filled)).get_fields() or {}
    assert after["name_2"]["/V"] == "Changed"
    assert after["name"]["/V"] == "Ann"


def test_signature_is_cleared_with_a_warning(
    tmp_path: Path,
    make_pdf: Callable[..., Path],
    capsys: pytest.CaptureFixture[str],
):
    def change(writer: PdfWriter) -> None:
        ref = add_annotation(
            writer,
            {
                "/Subtype": NameObject("/Widget"),
                "/Rect": rect(100),
                "/FT": NameObject("/Sig"),
                "/T": TextStringObject("signature"),
                "/V": DictionaryObject({NameObject("/Type"): NameObject("/Sig")}),
            },
        )
        writer.root_object[NameObject("/AcroForm")] = DictionaryObject(
            {NameObject("/Fields"): ArrayObject([ref])}
        )

    a = edit(make_pdf("A"), change)
    b = make_pdf("B")
    out = tmp_path / "merged.pdf"

    merge_pdf.main(["-o", str(out), str(a), str(b)])

    err = capsys.readouterr().err
    assert err.count("A.pdf: its digital signature") == 1
    fields = PdfReader(str(out)).get_fields() or {}
    assert "/V" not in fields["signature"]


def test_files_without_forms_do_not_gain_one(
    tmp_path: Path, make_pdf: Callable[..., Path]
):
    out = tmp_path / "merged.pdf"
    merge_pdf.main(["-o", str(out), str(make_pdf("A")), str(make_pdf("B"))])
    assert "/AcroForm" not in PdfReader(str(out)).root_object
