"""Process."""

from fastapi import APIRouter, HTTPException

from app.processing.headless import headless

router = APIRouter(prefix="/livetiming")


@router.post("/process/{session_name:path}")
async def start_processing(session_name: str):
    try:
        return headless.start(session_name)
    except ValueError as e:
        raise HTTPException(404, str(e))
    except RuntimeError as e:
        raise HTTPException(409, str(e))


@router.get("/process/{session_name:path}")
async def processing_status(session_name: str):
    return headless.status(session_name)
