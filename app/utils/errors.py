"""RFC 7807 Problem Details error helpers."""
from fastapi import Request
from fastapi.responses import JSONResponse
from app.schemas import ProblemDetail


PROBLEM_MEDIA_TYPE = "application/problem+json"


def problem_response(
    status: int,
    title: str,
    detail: str,
    request: Request | None = None,
    problem_type: str = "about:blank",
    extensions: dict | None = None,
) -> JSONResponse:
    instance = str(request.url) if request else None
    body = ProblemDetail(
        type=problem_type,
        title=title,
        status=status,
        detail=detail,
        instance=instance,
        extensions=extensions,
    )
    return JSONResponse(
        status_code=status,
        content=body.model_dump(exclude_none=True),
        media_type=PROBLEM_MEDIA_TYPE,
    )


def unauthorized(detail: str = "Invalid or missing API key", request: Request | None = None) -> JSONResponse:
    return problem_response(401, "Unauthorized", detail, request, "https://agentgate.io/errors/unauthorized")


def forbidden(detail: str = "Forbidden", request: Request | None = None) -> JSONResponse:
    return problem_response(403, "Forbidden", detail, request, "https://agentgate.io/errors/forbidden")


def rate_limited(detail: str, retry_after: int, request: Request | None = None) -> JSONResponse:
    resp = problem_response(
        429,
        "Too Many Requests",
        detail,
        request,
        "https://agentgate.io/errors/rate-limit-exceeded",
        extensions={"retry_after": retry_after},
    )
    resp.headers["Retry-After"] = str(retry_after)
    return resp


def internal_error(detail: str = "An unexpected error occurred", request: Request | None = None) -> JSONResponse:
    return problem_response(500, "Internal Server Error", detail, request, "https://agentgate.io/errors/internal")


def not_found(detail: str = "Resource not found", request: Request | None = None) -> JSONResponse:
    return problem_response(404, "Not Found", detail, request, "https://agentgate.io/errors/not-found")


def bad_request(detail: str, request: Request | None = None) -> JSONResponse:
    return problem_response(400, "Bad Request", detail, request, "https://agentgate.io/errors/bad-request")
