"""Track map validator."""

import re
import time
from dataclasses import dataclass
from pathlib import Path

from app.services import _pdfminer_nextobject_patch
from app.services.circuit_map_match import is_circuit_map_label
from pdfminer.converter import PDFPageAggregator
from pdfminer.layout import LAParams, LTContainer, LTTextLine
from pdfminer.pdfinterp import PDFPageInterpreter, PDFResourceManager
from pdfminer.pdfpage import PDFPage

REJECT_NO_MAP_PAGE = "no_circuit_map_page_found"

_MAP_PAGE_SCAN_TIMEOUT_S = 60.0
_MAP_PAGE_SCAN_MAX_PAGES = 50

_GRAND_PRIX_RE = re.compile(r"^(.*?grand\s*prix)\b", re.IGNORECASE)


def truncate_to_grand_prix(name: str) -> str:
    """Truncate to grand prix."""
    m = _GRAND_PRIX_RE.search(name or "")
    return m.group(1) if m else name


@dataclass
class ValidationResult:
    ok: bool
    page: int | None = None
    reason: str | None = None
    detail: str = ""

    def as_dict(self) -> dict:
        return {"ok": self.ok, "page": self.page, "reason": self.reason,
                "detail": self.detail}


def _iter_line_texts(item) -> "list[str]":
    if isinstance(item, LTTextLine):
        return [item.get_text()]
    if isinstance(item, LTContainer):
        out = []
        for child in item:
            out.extend(_iter_line_texts(child))
        return out
    return []


def _find_map_page(pdf_path: str) -> int | None:
    started = time.monotonic()
    rm = PDFResourceManager()
    with open(pdf_path, "rb") as fh:
        for i, page in enumerate(PDFPage.get_pages(fh)):
            if i >= _MAP_PAGE_SCAN_MAX_PAGES:
                return None
            if time.monotonic() - started > _MAP_PAGE_SCAN_TIMEOUT_S:
                return None
            dev = PDFPageAggregator(rm, laparams=LAParams(all_texts=True))
            PDFPageInterpreter(rm, dev).process_page(page)
            if any(is_circuit_map_label(t) for t in _iter_line_texts(dev.get_result())):
                return i
    return None


def validate_track_map_pdf(pdf_path: str | Path) -> ValidationResult:
    page = _find_map_page(str(pdf_path))
    if page is None:
        return ValidationResult(
            ok=False, reason=REJECT_NO_MAP_PAGE,
            detail="no line reading 'circuit map' in the PDF's own text")
    return ValidationResult(ok=True, page=page, detail=f"track map found on page {page}")
