"""Liveness endpoint used by Docker healthchecks and the Nginx upstream."""

from __future__ import annotations

from fastapi import APIRouter
from pydantic import BaseModel

from ebuilder import __version__

router = APIRouter(prefix="/health", tags=["health"])


class HealthResponse(BaseModel):
    status: str
    version: str


@router.get("/live", response_model=HealthResponse)
async def live() -> HealthResponse:
    """Report that the process is up. Deliberately touches no dependencies."""
    return HealthResponse(status="ok", version=__version__)
