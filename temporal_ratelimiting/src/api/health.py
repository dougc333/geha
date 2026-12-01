from datetime import datetime, timezone
from fastapi import APIRouter, Request

router = APIRouter(prefix="/api", tags=["system"])

@router.get("/health")
def health(request: Request) -> dict:
    return {"service":"temporal-crawler-2","status":"ok","started_at":request.app.state.started_at,
            "checked_at":datetime.now(timezone.utc)}
