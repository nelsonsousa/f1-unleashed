"""Page."""
from __future__ import annotations

from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LAParams, LTCurve
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage

from app.services import _pdfminer_nextobject_patch


def _color_repr(c):
    if c is None:
        return None
    if isinstance(c, (int, float)):
        return round(float(c), 4)
    if isinstance(c, (list, tuple)):
        return tuple(round(float(x), 4) for x in c)
    return str(c)


def collect_geometry(container) -> list[dict]:
    out: list[dict] = []

    def walk(obj):
        if isinstance(obj, LTCurve):
            fill = bool(obj.fill)
            stroke = bool(obj.stroke)
            non_stroking_color = _color_repr(obj.non_stroking_color)
            stroking_color = _color_repr(obj.stroking_color)
            colour = non_stroking_color if fill else (stroking_color if stroke else None)
            out.append({
                "type": type(obj).__name__,
                "bbox": [round(v, 3) for v in obj.bbox],
                "pts": [(round(x, 3), round(y, 3)) for x, y in obj.pts],
                "fill": fill,
                "stroke": stroke,
                "non_stroking_color": non_stroking_color,
                "stroking_color": stroking_color,
                "colour": colour,
                "linewidth": obj.linewidth,
            })
        if hasattr(obj, "__iter__"):
            for child in obj:
                walk(child)

    walk(container)
    return out


def read_page_geometry(pdf_path: str, page_index: int) -> list[dict]:
    with open(pdf_path, "rb") as fh:
        for index, page in enumerate(PDFPage.get_pages(fh)):
            if index != page_index:
                continue
            rm = PDFResourceManager()
            device = PDFPageAggregator(rm, laparams=LAParams())
            PDFPageInterpreter(rm, device).process_page(page)
            return collect_geometry(device.get_result())
    raise ValueError(f"page {page_index} not found in {pdf_path}")
