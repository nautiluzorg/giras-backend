"""Central platform audit logging with automatic sensitive/PII redaction."""

from __future__ import annotations

from datetime import date, datetime
from decimal import Decimal
from typing import Any
from uuid import UUID

from config.middleware import (
    extract_validated_client_ip,
    get_current_client_ip,
    get_current_request_id,
    validate_ip_address,
)

from .models import AuditLog

REDACTED_VALUE = '[REDACTED]'

SENSITIVE_EXACT_KEYS = frozenset({
    'password',
    'old_password',
    'new_password',
    'token',
    'access',
    'refresh',
    'secret',
    'api_key',
    'authorization',
    'email',
    'phone_number',
    'phone',
    'cookie',
    'sessionid',
})

SENSITIVE_SUBSTRINGS = ('password', 'secret', 'token', 'api_key')


def _is_sensitive_key(key: str) -> bool:
    lowered = str(key).strip().lower()
    if lowered in SENSITIVE_EXACT_KEYS:
        return True
    return any(fragment in lowered for fragment in SENSITIVE_SUBSTRINGS)


def sanitize_audit_payload(value: Any) -> Any:
    """Recursively redact sensitive/PII keys and coerce non-JSON-native values."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, Decimal):
        return str(value)
    if isinstance(value, (datetime, date)):
        return value.isoformat()
    if isinstance(value, UUID):
        return str(value)
    if isinstance(value, dict):
        sanitized: dict[str, Any] = {}
        for key, item in value.items():
            str_key = str(key)
            if _is_sensitive_key(str_key):
                sanitized[str_key] = REDACTED_VALUE
            else:
                sanitized[str_key] = sanitize_audit_payload(item)
        return sanitized
    if isinstance(value, (list, tuple, set)):
        return [sanitize_audit_payload(item) for item in value]
    return str(value)


def _normalize_actor(actor):
    if actor is None:
        return None
    if getattr(actor, 'is_authenticated', False) and getattr(actor, 'pk', None) is not None:
        return actor
    return None


def record_audit_log(
    *,
    action: str,
    target_type: str,
    target_id: Any = '',
    actor=None,
    summary: str = '',
    before_data: dict | None = None,
    after_data: dict | None = None,
    request=None,
    ip_address: str | None = None,
    request_id: str | None = None,
) -> AuditLog:
    """Persist a sanitized platform AuditLog entry with request correlation."""
    resolved_ip = (
        validate_ip_address(ip_address)
        or extract_validated_client_ip(request)
        or get_current_client_ip()
    )

    resolved_request_id = request_id
    if resolved_request_id is None and request is not None:
        resolved_request_id = getattr(request, 'request_id', None)
    if not resolved_request_id:
        ctx_req_id = get_current_request_id()
        resolved_request_id = '' if ctx_req_id == '-' else ctx_req_id

    clean_before = sanitize_audit_payload(before_data) if before_data else {}
    clean_after = sanitize_audit_payload(after_data) if after_data else {}

    return AuditLog.objects.create(
        actor=_normalize_actor(actor),
        action=action,
        target_type=str(target_type)[:64],
        target_id=str(target_id)[:64] if target_id is not None else '',
        summary=str(summary)[:255],
        before_data=clean_before if isinstance(clean_before, dict) else {},
        after_data=clean_after if isinstance(clean_after, dict) else {},
        ip_address=resolved_ip,
        request_id=str(resolved_request_id or '')[:64],
    )
