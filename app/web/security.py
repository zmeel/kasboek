"""Protection for a single-user app without login that is reachable from the home network.

Without a login, Kasboek trusts every browser that can reach it. These checks stop other
websites from using that browser against Kasboek:

- Host check: refuses requests for unknown host names (DNS rebinding).
- Origin check: refuses changes (POST and the like) that come from another site (CSRF).
- Upload size: refuses a too large request body before it is received.
- Security headers: no framing (clickjacking), no inline scripts, no MIME sniffing.
"""

from collections.abc import Awaitable, Callable
from urllib.parse import urlsplit

from fastapi import FastAPI, Request
from starlette.middleware.trustedhost import TrustedHostMiddleware
from starlette.responses import PlainTextResponse, Response

from app.config import BYTES_PER_MB, Settings

HTTP_FORBIDDEN = 403
HTTP_CONTENT_TOO_LARGE = 413
UNSAFE_METHODS = frozenset({"POST", "PUT", "PATCH", "DELETE"})
# Sec-Fetch-Site values of a request that the user made on Kasboek itself.
OWN_FETCH_SITES = frozenset({"same-origin", "none"})
# Origin of a request whose origin the browser hides (sandboxed frame, privacy settings).
HIDDEN_ORIGIN = "null"
# Room for the other form fields and the multipart framing around an upload.
UPLOAD_MARGIN_BYTES = BYTES_PER_MB
CONTENT_SECURITY_POLICY = (
    "default-src 'self'; "
    "style-src 'self' 'unsafe-inline'; "  # style="--label-color: ..." and htmx's indicator style
    "object-src 'none'; "
    "frame-ancestors 'none'; "
    "base-uri 'none'; "
    "form-action 'self'"
)
SECURITY_HEADERS = {
    "Content-Security-Policy": CONTENT_SECURITY_POLICY,
    "X-Content-Type-Options": "nosniff",
    # Not "no-referrer": with that policy Chromium sends "Origin: null" on form posts.
    "Referrer-Policy": "same-origin",
    "X-Frame-Options": "DENY",
}
CROSS_SITE_MESSAGE = "Geweigerd: dit verzoek komt niet van Kasboek zelf."
TOO_LARGE_MESSAGE = "Geweigerd: het bestand is te groot (maximaal {mb} MB)."

CallNext = Callable[[Request], Awaitable[Response]]


def install_security(app: FastAPI, settings: Settings) -> None:
    """Add the checks to the app. The host check is added last, so it runs first."""
    app.middleware("http")(guard_request)
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=list(settings.allowed_hosts))


async def guard_request(request: Request, call_next: CallNext) -> Response:
    """Refuse cross-site changes and too large bodies; add the security headers."""
    response = refusal(request) or await call_next(request)
    response.headers.update(SECURITY_HEADERS)
    return response


def refusal(request: Request) -> Response | None:
    """The response that refuses this request, or None when it may go ahead."""
    if is_cross_site_change(request):
        return PlainTextResponse(CROSS_SITE_MESSAGE, status_code=HTTP_FORBIDDEN)
    max_upload_bytes = request.app.state.settings.max_upload_bytes
    if body_size(request) > max_upload_bytes + UPLOAD_MARGIN_BYTES:
        message = TOO_LARGE_MESSAGE.format(mb=max_upload_bytes // BYTES_PER_MB)
        return PlainTextResponse(message, status_code=HTTP_CONTENT_TOO_LARGE)
    return None


def is_cross_site_change(request: Request) -> bool:
    """True for a change that does not come from a page of Kasboek itself.

    Browsers send Origin with every POST; it must name this host (and port). When Origin is
    missing or hidden ("null"), Sec-Fetch-Site decides: a header that only the browser sets.
    A request with neither (not a browser) is refused.
    """
    if request.method not in UNSAFE_METHODS:
        return False
    origin = request.headers.get("origin", HIDDEN_ORIGIN)
    if origin != HIDDEN_ORIGIN:
        return urlsplit(origin).netloc.lower() != request.headers.get("host", "").lower()
    return request.headers.get("sec-fetch-site") not in OWN_FETCH_SITES


def body_size(request: Request) -> int:
    """The announced size of the request body in bytes (0 when unknown)."""
    try:
        return int(request.headers.get("content-length", "0"))
    except ValueError:
        return 0
