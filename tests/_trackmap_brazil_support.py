"""Trackmap brazil support."""
from __future__ import annotations

import copy
import functools
from pathlib import Path

import pytest

REFERENCE_DIR = Path("/workspace/docs/reference/FIA/tracks/2026")
BRAZIL_PDF = REFERENCE_DIR / "2026-brazil-gp-circuit-map-doc7.pdf"
BRAZIL_DATA_GLOB = "fia_doc_2026_Brazilian_Grand_Prix_*.pdf"
AUSTRALIA_PDF = REFERENCE_DIR / "2026-australian-gp-circuit-map-doc5.pdf"


def brazil_pdf() -> Path:
    if BRAZIL_PDF.exists():
        return BRAZIL_PDF
    found = sorted(Path("/workspace/data").glob(BRAZIL_DATA_GLOB))
    if found:
        return found[0]
    pytest.skip(f"Brazil circuit-map PDF not found at {BRAZIL_PDF} or /workspace/data/{BRAZIL_DATA_GLOB}")


def australia_pdf() -> Path:
    if not AUSTRALIA_PDF.exists():
        pytest.skip(f"reference PDF missing: {AUSTRALIA_PDF}")
    return AUSTRALIA_PDF


@functools.cache
def _early_states(pdf: str):
    """Early states."""
    from app.services.trackmap.page_object_extractor import (
        extract_full_circuit_map_page,
    )
    from app.services.trackmap_pure import build_track_map as b

    page = extract_full_circuit_map_page(pdf)
    state = b.initial_state(page)
    for stage in b.STAGES[:2]:
        state = stage(state)
    return state


def state_before_legend(pdf) -> dict:
    return copy.deepcopy(_early_states(str(pdf)))


@functools.cache
def _staged(pdf: str):
    """Staged."""
    from app.services.trackmap.page_object_extractor import (
        extract_full_circuit_map_page,
    )
    from app.services.trackmap_pure import build_track_map as b

    page = extract_full_circuit_map_page(pdf)
    state = b.initial_state(page)
    before = {}
    for stage in b.STAGES:
        before[stage.__name__] = state
        state = stage(state)
    return before, state["trackObject"], page


def state_before(pdf, stage_name: str) -> dict:
    return copy.deepcopy(_staged(str(pdf))[0][stage_name])


def track_object(pdf) -> dict:
    return _staged(str(pdf))[1]


@functools.cache
def build(pdf: str):
    from app.services.trackmap_pure import build_track_map as b

    to, page = _staged(pdf)[1], _staged(pdf)[2]
    svg, metadata, _ = b.assemble(to, pdf, page.page_index)
    return svg, metadata


def string(text, bbox, colour, **extra):
    return {"text": text, "bbox": list(bbox), "color": colour, **extra}


def circle_centerline(radius=100.0, n=360, cx=300.0, cy=300.0):
    import math
    return {"points": [{"x": cx + radius * math.cos(2 * math.pi * i / n),
                        "y": cy + radius * math.sin(2 * math.pi * i / n)} for i in range(n)]}
