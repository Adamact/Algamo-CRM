"""HTTP API: one router module per area, all mounted under /api."""

from fastapi import APIRouter

from crm.api import health

api_router = APIRouter()
api_router.include_router(health.router)
