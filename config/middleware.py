import contextvars
import logging
import re
import time
import uuid

from django.conf import settings

_request_id_var: contextvars.ContextVar[str] = contextvars.ContextVar('request_id', default='-')
_SAFE_REQUEST_ID_RE = re.compile(r'^[A-Za-z0-9._-]{1,64}$')

logger = logging.getLogger('giras.request')


def get_current_request_id() -> str:
    return _request_id_var.get()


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
            _request_id_var.reset(token)

        response['X-Request-ID'] = request_id
        return response
