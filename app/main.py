from contextlib import asynccontextmanager
from http import HTTPStatus

from httpx2 import AsyncClient
from fastapi import APIRouter, Depends, FastAPI, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.auth import require_api_key
from app.incidents import ack_routes, incident_routes
from app.intake import intake_routes
from app.rules import rules_routes
from app.status import status_routes


@asynccontextmanager
async def lifespan(app: FastAPI):
    async with AsyncClient(timeout=3) as db_http, AsyncClient(timeout=3) as alert_http:
        app.state.supabase_http = db_http
        app.state.alert_http = alert_http
        yield


app = FastAPI(title="Sniff", openapi_url=None, docs_url=None, redoc_url=None, lifespan=lifespan)
protected_routes = APIRouter(dependencies=[Depends(require_api_key)])


@app.exception_handler(HTTPException)
async def http_error(_: Request, exc: HTTPException) -> JSONResponse:
    try:
        status = HTTPStatus(exc.status_code)
        code, message = status.name.lower(), status.phrase
    except ValueError:
        code, message = "http_error", "Request failed."
    if isinstance(exc.detail, str):
        message = exc.detail
    return JSONResponse(
        {"code": code, "message": message}, status_code=exc.status_code, headers=exc.headers
    )


@app.exception_handler(RequestValidationError)
async def validation_error(_: Request, _exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        {"code": "validation_error", "message": "Request validation failed."}, status_code=422
    )


@app.exception_handler(Exception)
async def unexpected_error(_: Request, _exc: Exception) -> JSONResponse:
    return JSONResponse(
        {"code": "internal_error", "message": "Internal server error."}, status_code=500
    )


@app.get("/health")
async def health() -> dict[str, str]:
    return {"status": "ok"}


@protected_routes.get("/openapi.json", include_in_schema=False)
async def openapi_schema() -> JSONResponse:
    return JSONResponse(app.openapi(), headers={"Cache-Control": "no-store"})


protected_routes.include_router(intake_routes)
protected_routes.include_router(rules_routes)
protected_routes.include_router(incident_routes)
app.include_router(protected_routes)
app.include_router(ack_routes)
app.include_router(status_routes)
