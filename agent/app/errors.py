"""API error type and exception handlers. Error bodies never echo submitted values."""

from __future__ import annotations

import logging
from typing import Any

from fastapi import Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import ValidationError
from starlette.exceptions import HTTPException as StarletteHTTPException

logger = logging.getLogger(__name__)


class ApiError(Exception):
    def __init__(
        self,
        status_code: int,
        code: str,
        message: str,
        details: list[dict[str, str]] | None = None,
    ) -> None:
        super().__init__(code)
        self.status_code = status_code
        self.code = code
        self.message = message
        self.details = details


def error_body(code: str, message: str, details: list[dict[str, str]] | None = None) -> dict[str, Any]:
    body: dict[str, Any] = {"code": code, "message": message}
    if details:
        body["details"] = details
    return {"error": body}


def _loc_to_field(loc: tuple[Any, ...] | list[Any]) -> str:
    out = ""
    for part in loc:
        if isinstance(part, int):
            out += f"[{part}]"
        else:
            out += ("." if out else "") + str(part)
    return out


def details_from_errors(errors: list[Any]) -> list[dict[str, str]]:
    details: list[dict[str, str]] = []
    for err in errors[:50]:
        loc = [p for p in err.get("loc", ()) if p not in ("body",)]
        msg = str(err.get("msg", "invalid"))
        for prefix in ("Value error, ", "Assertion failed, "):
            msg = msg.removeprefix(prefix)
        details.append({"field": _loc_to_field(loc), "issue": msg[:200]})
    return details


def details_from_validation_error(exc: ValidationError) -> list[dict[str, str]]:
    return details_from_errors(list(exc.errors(include_input=False, include_url=False, include_context=False)))


async def api_error_handler(_: Request, exc: ApiError) -> JSONResponse:
    headers = {"Retry-After": "30"} if exc.status_code in (429, 503) else None
    return JSONResponse(
        error_body(exc.code, exc.message, exc.details), status_code=exc.status_code, headers=headers
    )


async def request_validation_handler(_: Request, exc: RequestValidationError) -> JSONResponse:
    return JSONResponse(
        error_body("VALIDATION_ERROR", "Request validation failed", details_from_errors(list(exc.errors()))),
        status_code=400,
    )


async def http_exception_handler(_: Request, exc: StarletteHTTPException) -> JSONResponse:
    if exc.status_code == 404:
        return JSONResponse(error_body("NOT_FOUND", "Not found"), status_code=404)
    if exc.status_code == 405:
        return JSONResponse(error_body("VALIDATION_ERROR", "Method not allowed"), status_code=405)
    return JSONResponse(error_body("INTERNAL_ERROR", "Request failed"), status_code=exc.status_code)


async def unhandled_exception_handler(_: Request, exc: Exception) -> JSONResponse:
    logger.error("unhandled_exception", exc_info=(type(exc), exc, None), extra={"event": "unhandled"})
    return JSONResponse(error_body("INTERNAL_ERROR", "Internal error"), status_code=500)
