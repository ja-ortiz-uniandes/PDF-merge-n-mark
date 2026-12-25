"""Carrying fillable form fields across a merge.

``PdfWriter.add_page`` copies the boxes a form draws on the page but not the
document-level ``/AcroForm`` that makes them a form, so a merged form used to
show its values while no longer being fillable.
"""

from __future__ import annotations

from typing import Any

from pypdf import PdfReader, PdfWriter
from pypdf.generic import (
    ArrayObject,
    BooleanObject,
    DictionaryObject,
    IndirectObject,
    NameObject,
    TextStringObject,
)


def _dictionary(value: Any) -> DictionaryObject | None:
    value = value.get_object() if value is not None else None
    return value if isinstance(value, DictionaryObject) else None


def _array(value: Any) -> ArrayObject:
    value = value.get_object() if value is not None else None
    return value if isinstance(value, ArrayObject) else ArrayObject()


def _writer_form(writer: PdfWriter) -> DictionaryObject:
    """The writer's /AcroForm, created empty when it has none."""
    root = writer.root_object
    form = _dictionary(root.get("/AcroForm"))
    if form is None:
        form = DictionaryObject({NameObject("/Fields"): ArrayObject()})
        root[NameObject("/AcroForm")] = writer._add_object(form)
    return form


def _field_names(fields: ArrayObject) -> set[str]:
    names: set[str] = set()
    for ref in fields:
        field = _dictionary(ref)
        if field is not None and "/T" in field:
            names.add(str(field["/T"]))
    return names


def _unused_name(name: str, taken: set[str]) -> str:
    n = 2
    while f"{name}_{n}" in taken:
        n += 1
    return f"{name}_{n}"


def _repair_field(ref: IndirectObject, seen: set[int]) -> bool:
    """Relink a copied field tree and clear its signatures.

    ``add_page`` leaves ``/Parent`` out of what it copies, so child fields have
    to be pointed back at their parent. Returns whether a signature was cleared:
    a signature covers the exact bytes of its original file, so it can only ever
    show up as broken in a merged one.
    """
    if ref.idnum in seen:
        return False
    seen.add(ref.idnum)
    field = _dictionary(ref)
    if field is None:
        return False

    signed = False
    if field.get("/FT") == "/Sig" and "/V" in field:
        del field["/V"]
        signed = True
    for kid_ref in _array(field.get("/Kids")):
        kid = _dictionary(kid_ref)
        if kid is None or not isinstance(kid_ref, IndirectObject):
            continue
        kid[NameObject("/Parent")] = ref
        signed = _repair_field(kid_ref, seen) or signed
    return signed


def _merge_resources(
    source: DictionaryObject, target: DictionaryObject, writer: PdfWriter
) -> None:
    """Add the source form's fonts and other resources to the target form.

    On a name clash the first definition wins. The names in practice are the
    standard ones (/Helv, /ZaDb), which mean the same font in every form.
    """
    resources = _dictionary(source.get("/DR"))
    if resources is None:
        return
    merged = _dictionary(target.get("/DR"))
    if merged is None:
        target[NameObject("/DR")] = resources.clone(writer)
        return
    for category, value in resources.items():
        entries = _dictionary(value)
        if category not in merged:
            merged[NameObject(category)] = value.clone(writer)
            continue
        existing = _dictionary(merged[category])
        if entries is None or existing is None:
            continue
        for name in entries:
            if name not in existing:
                existing[NameObject(name)] = entries.raw_get(name).clone(writer)


def import_form_fields(reader: PdfReader, writer: PdfWriter) -> list[str]:
    """Register ``reader``'s form fields in ``writer``.

    Call it after the reader's pages were added, so the boxes on those pages are
    reused instead of being copied again. A field whose name is already taken by
    an earlier input is renamed (``name`` becomes ``name_2``): fields sharing a
    name share a value, so filling in one form would fill in the other.

    Returns warnings about anything that could not be carried over.
    """
    source = _dictionary(reader.root_object.get("/AcroForm"))
    if source is None:
        return []
    fields = _array(source.get("/Fields"))
    if not fields:
        if "/XFA" in source:
            return ["its XFA form cannot be merged and will not be fillable"]
        return []

    form = _writer_form(writer)
    target_fields = _array(form.get("/Fields"))
    form[NameObject("/Fields")] = target_fields
    taken = _field_names(target_fields)
    reserved = taken | _field_names(fields)
    renamed: dict[str, str] = {}
    seen: set[int] = set()
    signed = False

    for ref in fields:
        if not isinstance(ref, IndirectObject) or _dictionary(ref) is None:
            continue
        copy_ref = ref.clone(writer)
        copy = _dictionary(copy_ref)
        if copy is None or copy_ref.idnum in seen:
            continue
        signed = _repair_field(copy_ref, seen) or signed

        name = str(copy["/T"]) if "/T" in copy else None
        if name is not None and name in taken:
            if name not in renamed:
                renamed[name] = _unused_name(name, reserved)
                reserved.add(renamed[name])
            copy[NameObject("/T")] = TextStringObject(renamed[name])
        # Form-wide text defaults would be lost, or replaced by another form's.
        for key in ("/DA", "/Q"):
            if key in source and key not in copy:
                copy[NameObject(key)] = source[key].clone(writer)
        target_fields.append(copy_ref)

    _merge_resources(source, form, writer)
    if source.get("/NeedAppearances") == True:  # noqa: E712 - BooleanObject needs ==
        form[NameObject("/NeedAppearances")] = BooleanObject(True)
    order = _array(source.get("/CO"))
    if order:
        merged_order = _array(form.get("/CO"))
        merged_order.extend(
            ref.clone(writer) for ref in order if isinstance(ref, IndirectObject)
        )
        form[NameObject("/CO")] = merged_order

    if signed:
        return ["its digital signature is no longer valid once merged and was removed"]
    return []
