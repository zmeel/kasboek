"""Health check used by Docker."""

from fastapi import APIRouter
from fastapi.responses import JSONResponse
from sqlalchemy import text
from sqlalchemy.exc import SQLAlchemyError

from app.web.dependencies import DbSession

router = APIRouter()

HTTP_SERVICE_UNAVAILABLE = 503


@router.get("/health")
def health(session: DbSession) -> JSONResponse:
    """Report whether the application can reach its database."""
    try:
        session.execute(text("SELECT 1"))
    except SQLAlchemyError:
        return JSONResponse({"status": "error"}, status_code=HTTP_SERVICE_UNAVAILABLE)
    return JSONResponse({"status": "ok"})
