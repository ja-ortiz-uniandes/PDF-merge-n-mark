"""Keeping each input's internal links pointing inside that input.

A link can name its target ("section.1") instead of pointing at a page. Names
are unique within one PDF but not across several: every LaTeX paper defines
``section.1``. pypdf keeps only the first definition of a name in the merged
document, so the second paper's link would jump into the first paper.

Resolving every name to its page before the pages are merged removes the
ambiguity. Bare page numbers are resolved for the same reason: ``[2 /Fit]``
would otherwise mean page 3 of the merged document.
"""

from __future__ import annotations

from typing import Any

from pypdf import PdfReader
from pypdf.generic import ArrayObject, DictionaryObject, NameObject


def _link_target_slot(annot: DictionaryObject) -> tuple[DictionaryObject, str] | None:
    """The dictionary and key holding an annotation's in-document target."""
    if "/A" in annot:
        action = annot["/A"].get_object()
        if (
            isinstance(action, DictionaryObject)
            and action.get("/S") == "/GoTo"
            and "/D" in action
        ):
            return action, "/D"
        return None
    if "/Dest" in annot:
        return annot, "/Dest"
    return None


def pin_link_targets(reader: PdfReader) -> None:
    """Rewrite named and page-number link targets as direct page references.

    Edits the reader's in-memory objects only; the file on disk is untouched.
    A name that the document does not define is left as it is.
    """
    names: dict[str, Any] | None = None
    page_count = len(reader.pages)

    for page in reader.pages:
        annots: Any = page.get("/Annots")
        annots = annots.get_object() if annots is not None else None
        if not isinstance(annots, ArrayObject):
            continue
        for ref in annots:
            annot = ref.get_object()
            if not isinstance(annot, DictionaryObject):
                continue
            slot = _link_target_slot(annot)
            if slot is None:
                continue
            holder, key = slot
            target: Any = holder[key]

            if isinstance(target, (str, bytes)):
                if names is None:
                    names = dict(reader.named_destinations)
                named = names.get(target)  # type: ignore[arg-type]
                if named is None:
                    named = names.get(str(target))
                if named is None:
                    continue
                target = named.dest_array
            elif not isinstance(target, ArrayObject) or not target:
                continue

            first: Any = target[0]
            if isinstance(first, int):
                if not 0 <= first < page_count:
                    continue
                page_ref = reader.pages[first].indirect_reference
                if page_ref is None:
                    continue
                target = ArrayObject([page_ref, *target[1:]])
            elif holder[key] is target:
                continue  # already a direct page reference

            holder[NameObject(key)] = target
