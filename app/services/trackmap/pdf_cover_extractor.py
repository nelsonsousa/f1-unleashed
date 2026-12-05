"""Pdf cover extractor."""

from __future__ import annotations

import argparse
import logging
import re
from dataclasses import dataclass

from app import parse_alerts
from app.services.circuit_map_match import is_circuit_map_label
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage
from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LTChar

logger = logging.getLogger(__name__)

Y_TOLERANCE = 1.0
LINE_Y_TOLERANCE = 1.5

_TITLE_SEPARATOR = re.compile(r"-(?=\s)|(?<=\s)-")


@dataclass
class Char:
    text: str
    x0: float
    y0: float
    x1: float
    y1: float


class _CharCollectorDevice(PDFPageAggregator):
    def __init__(self, rsrcmgr, **kw):
        super().__init__(rsrcmgr, laparams=None, **kw)
        self.chars: list[Char] = []

    def render_char(self, matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate):
        container = self.cur_item
        before = len(container._objs)
        adv = super().render_char(matrix, font, fontsize, scaling, rise, cid, ncs, graphicstate)
        for obj in container._objs[before:]:
            if isinstance(obj, LTChar):
                x0, y0, x1, y1 = (float(v) for v in obj.bbox)
                self.chars.append(Char(obj.get_text(), x0, y0, x1, y1))
        return adv


def iter_page_chars(pdf_path: str):
    """Iter page chars."""
    with open(pdf_path, "rb") as fh:
        for index, page in enumerate(PDFPage.get_pages(fh)):
            rm = PDFResourceManager()
            dev = _CharCollectorDevice(rm)
            PDFPageInterpreter(rm, dev).process_page(page)
            yield index, page, dev.chars


def extract_page_chars(pdf_path: str) -> list[list[Char]]:
    """Extract page chars."""
    return [chars for _, _, chars in iter_page_chars(pdf_path)]


def _cluster_by_x0(chars: list[Char]) -> str:
    return "".join(c.text for c in sorted(chars, key=lambda c: c.x0))


def extract_cover_title_subtitle(chars: list[Char]) -> tuple[str, str]:
    if not chars:
        raise ValueError("no characters on cover page")

    tallest = max(chars, key=lambda c: c.y1 - c.y0)
    title_chars = [c for c in chars if abs(c.y0 - tallest.y0) <= Y_TOLERANCE]
    title_y0 = tallest.y0
    title = _cluster_by_x0(title_chars)

    below = [c for c in chars if c.y0 < title_y0 - Y_TOLERANCE]
    if not below:
        raise ValueError("no characters found below the title band")

    subtitle_y1 = max(c.y1 for c in below)
    subtitle_chars = [c for c in below if abs(c.y1 - subtitle_y1) <= Y_TOLERANCE]
    subtitle = _cluster_by_x0(subtitle_chars)

    return title, subtitle


def group_lines(chars: list[Char], tolerance: float = LINE_Y_TOLERANCE) -> list[str]:
    """Group lines."""
    if not chars:
        return []

    remaining = sorted(chars, key=lambda c: -c.y0)
    lines: list[list[Char]] = []
    for c in remaining:
        placed = False
        for line in lines:
            if abs(line[0].y0 - c.y0) <= tolerance:
                line.append(c)
                placed = True
                break
        if not placed:
            lines.append([c])

    return [_cluster_by_x0(line) for line in lines]


def find_circuit_map_page(pages: list[list[Char]]) -> int | None:
    """Find circuit map page."""
    for index, chars in enumerate(pages):
        if any(is_circuit_map_label(line) for line in group_lines(chars)):
            return index
    return None


def _title_bands(chars: list[Char]) -> list[list[Char]]:
    bands: list[tuple[float, float, list[Char]]] = []
    for c in sorted(chars, key=lambda c: -c.y0):
        centre = (c.y0 + c.y1) / 2
        for index, (low, high, members) in enumerate(bands):
            if low <= centre <= high:
                members.append(c)
                bands[index] = (min(low, c.y0), max(high, c.y1), members)
                break
        else:
            bands.append((c.y0, c.y1, [c]))
    return [members for _, _, members in bands]


def extract_circuit_map_title(chars: list[Char]) -> tuple[str, str] | tuple[str, None]:
    """Extract circuit map title."""
    if not chars:
        raise ValueError("no characters found on circuit-map page")

    bands = [_cluster_by_x0(band) for band in _title_bands(chars)]
    for title_line in bands:
        match = _TITLE_SEPARATOR.search(title_line)
        if match:
            return title_line[: match.start()].strip(), title_line[match.end():].strip()

    parse_alerts.report("circuit_map_title", f"title has no name/location separator: {bands[0]!r}",
                        log=logger)
    return bands[0], None


def run(pdf_path: str) -> None:
    pages = extract_page_chars(pdf_path)
    print(f"pages: {len(pages)}")

    title, subtitle = extract_cover_title_subtitle(pages[0])
    print(f"cover title:    {title!r}")
    print(f"cover subtitle: {subtitle!r}")

    page_index = find_circuit_map_page(pages)
    if page_index is None:
        print("circuit-map page: NOT FOUND (no page's second line reads 'Circuit map')")
        return

    print(f"circuit-map page: {page_index}")
    name, location = extract_circuit_map_title(pages[page_index])
    print(f"circuit-map official name: {name!r}")
    print(f"circuit-map location:      {location!r}")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("pdf_path")
    args = parser.parse_args()
    run(args.pdf_path)


if __name__ == "__main__":
    main()
