"""Choosing a font that can draw a Table of Contents entry.

The PDF standard fonts only cover Western European text; anything else comes out
as black boxes. A title Helvetica cannot draw is set in a font installed on this
computer instead, embedded as a subset holding just the characters used.
"""

from __future__ import annotations

import os
from functools import lru_cache
from pathlib import Path
from typing import Iterable

from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.cidfonts import UnicodeCIDFont
from reportlab.pdfbase.ttfonts import TTFont

DEFAULT_FONT = "Helvetica"

_WINDOWS_FONTS = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
_MAC_FONTS = Path("/System/Library/Fonts/Supplemental")
_LINUX_FONTS = Path("/usr/share/fonts")

# Tried in order, so the plainer fonts come first. Files that do not exist are
# skipped, which is what lets one list serve every platform.
FONT_FILES: tuple[Path, ...] = (
    _WINDOWS_FONTS / "arial.ttf",
    _WINDOWS_FONTS / "segoeui.ttf",
    _WINDOWS_FONTS / "msyh.ttc",
    _WINDOWS_FONTS / "msgothic.ttc",
    _WINDOWS_FONTS / "YuGothR.ttc",
    _WINDOWS_FONTS / "malgun.ttf",
    _WINDOWS_FONTS / "simsun.ttc",
    _WINDOWS_FONTS / "seguisym.ttf",
    _MAC_FONTS / "Arial.ttf",
    _MAC_FONTS / "Arial Unicode.ttf",
    Path("/Library/Fonts/Arial Unicode.ttf"),
    _LINUX_FONTS / "truetype/dejavu/DejaVuSans.ttf",
    _LINUX_FONTS / "dejavu-sans-fonts/DejaVuSans.ttf",
    _LINUX_FONTS / "TTF/DejaVuSans.ttf",
    _LINUX_FONTS / "truetype/liberation/LiberationSans-Regular.ttf",
    _LINUX_FONTS / "truetype/droid/DroidSansFallbackFull.ttf",
    _LINUX_FONTS / "truetype/wqy/wqy-microhei.ttc",
    _LINUX_FONTS / "truetype/wqy/wqy-zenhei.ttc",
)


@lru_cache(maxsize=None)
def _load(path: Path) -> TTFont | None:
    if not path.is_file():
        return None
    try:
        font = TTFont(f"ToC-{path.stem}", str(path))
        pdfmetrics.registerFont(font)
    except Exception:
        return None  # a format reportlab cannot embed: try the next font
    return font


def _in_ranges(char: str, ranges: Iterable[tuple[int, int]]) -> bool:
    return any(low <= ord(char) <= high for low, high in ranges)


_HANGUL = ((0x1100, 0x11FF), (0x3130, 0x318F), (0xAC00, 0xD7A3))
_KANA = ((0x3040, 0x30FF),)
_HAN = ((0x3400, 0x4DBF), (0x4E00, 0x9FFF))
_SHARED = ((0x20, 0x7E), (0x2026, 0x2026), (0x3000, 0x303F), (0xFF01, 0xFF5E))


def _east_asian_font(text: str) -> str | None:
    """A standard East Asian font for `text`, or None if it is another script.

    These are not embedded: the PDF viewer supplies the shapes. That makes them
    the fallback for when no installed font covers the text.
    """
    if not all(_in_ranges(c, (*_HANGUL, *_KANA, *_HAN, *_SHARED)) for c in text):
        return None
    if any(_in_ranges(c, _HANGUL) for c in text):
        name = "HYSMyeongJo-Medium"
    elif any(_in_ranges(c, _KANA) for c in text):
        name = "HeiseiMin-W3"
    else:
        name = "STSong-Light"
    if name not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(UnicodeCIDFont(name))
    return name


def font_for(text: str) -> str | None:
    """Name of a registered font that can draw all of `text`, or None."""
    try:
        text.encode("cp1252")
        return DEFAULT_FONT
    except UnicodeEncodeError:
        pass
    # Titles are shortened with an ellipsis when too long, so it must be covered.
    needed = {ord(c) for c in text + "…"}
    for path in FONT_FILES:
        font = _load(path)
        if font is not None and needed <= font.face.charToGlyph.keys():
            return str(font.fontName)
    return _east_asian_font(text)
