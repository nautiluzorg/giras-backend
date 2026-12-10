import contextvars
import ipaddress
import logging
import re
import time
import uuid

from django.conf import settings

_request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar('request_id', default='-')
_client_ip_var: contextvars.ContextVar[str | None] = contextvars.ContextVar(
    'client_ip',
    default=None,
)
_SAFE_REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9._-]{1,64}$')

logger = logging.getLogger('giras.request')


def get_current_request_id() -> str:
    return _request_id_var.get()


def get_current_client_ip() -> str | None:
    return _client_ip_var.get()


def validate_ip_address(value: str | None) -> str | None:
    """Return normalized IP string if valid IPv4/IPv6, otherwise None."""
    if not value:
        return None
    cleaned = str(value).strip()
    if not cleaned:
        return None
    try:
        return str(ipaddress.ip_address(cleaned))
    except ValueError:
        return None


def extract_validated_client_ip(request) -> str | None:
    """Extract and validate client IP from X-Forwarded-For or REMOTE_ADDR."""
    if request is None:
        return None
    meta = getattr(request, 'META', None) or {}
    forwarded = (meta.get('HTTP_X_FORWARDED_FOR') or '').strip()
    if forwarded:
        first_ip = forwarded.split(',')[0].strip()
        valid_forwarded = validate_ip_address(first_ip)
        if valid_forwarded:
            return valid_forwarded
    return validate_ip_address(meta.get('REMOTE_ADDR'))


class RequestIDLogFilter(logging.Filter):
    """Inject the active request_id into every structured log record."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_current_request_id()
        return True


class RequestIDAndTimingMiddleware:
    """Attach a correlation X-Request-ID to every request/response and log slow requests."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        incoming = (request.META.get('HTTP_X_REQUEST_ID') or '').strip()
        if incoming and _SAFE_REQUEST_ID_RE.match(incoming):
            request_id = incoming
        else:
            request_id = f'req-{uuid.uuid4().hex[:12]}'

        request.request_id = request_id
        token = _request_id_var.set(request_id)
        ip_token = _client_ip_var.set(extract_validated_client_ip(request))
        started = time.perf_counter()
        try:
            response = self.get_response(request)
        finally:
            duration_ms = round((time.perf_counter() - started) * 1000, 1)
            threshold_ms = float(getattr(settings, 'SLOW_REQUEST_THRESHOLD_MS', 1000))
            if duration_ms >= threshold_ms:
                user_id = getattr(getattr(request, 'user', None), 'id', None)
                logger.warning(
                    'slow_request method=%s path=%s duration_ms=%s user_id=%s',
                    request.method,
                    request.path,
                    duration_ms,
                    user_id,
                )
            _client_ip_var.reset(ip_token)
            _request_id_var.reset(token)

        response['X-Request-ID'] = request_id
        return response
