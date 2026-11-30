"""Liveness endpoint."""

from fastapi import APIRouter

from crm import __version__

router = APIRouter(tags=["health"])


@router.get("/health")
async def health() -> dict[str, str]:
    # A database check is added in #4.
    return {"status": "ok", "version": __version__}
