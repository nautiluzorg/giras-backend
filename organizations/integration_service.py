"""Organization API Key management, SSRF-protected webhooks, and HMAC-SHA256 signing."""

from __future__ import annotations

import hashlib
import hmac
import ipaddress
import json
import secrets
import socket
import urllib.error
import urllib.request
from urllib.parse import urlparse

from django.db import transaction
from django.utils import timezone
from rest_framework.exceptions import ValidationError

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from config.tasks import dispatch_background_task

from .models import (
    Organization,
    OrganizationAPIKey,
    OrganizationWebhookEndpoint,
    WebhookDeliveryLog,
)

ALLOWED_API_KEY_SCOPES = (
    'results:read',
    'candidates:read',
    'trainings:read',
    'webhooks:manage',
)
ALLOWED_WEBHOOK_EVENTS = (
    'attempt.submitted',
    'certificate.issued',
    'invitation.completed',
    'webhook.test',
)
BLOCKED_HOSTNAMES = {'localhost', 'localhost.localdomain', 'metadata.google.internal'}


def _is_forbidden_ip(ip_obj) -> bool:
    return (
        ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_webhook_target_url(url: str) -> str:
    """Strict SSRF guard: HTTPS-only, blocks localhost, internal TLDs, and non-public IPs."""
    cleaned = (url or '').strip()
    parsed = urlparse(cleaned)
    if parsed.scheme != 'https':
        raise ValidationError(
            {'target_url': 'Webhook target_url wajib menggunakan protokol HTTPS.'}
        )
    hostname = (parsed.hostname or '').strip().lower()
    if not hostname:
        raise ValidationError({'target_url': 'Hostname webhook tidak valid.'})
    if (
        hostname in BLOCKED_HOSTNAMES
        or hostname.endswith('.local')
        or hostname.endswith('.internal')
        or hostname.endswith('.localhost')
    ):
        raise ValidationError(
            {'target_url': 'Hostname internal/lokal tidak diperbolehkan demi pencegahan SSRF.'}
        )

    # Reject literal private/loopback/link-local/metadata IP addresses
    try:
        ip_literal = ipaddress.ip_address(hostname)
    except ValueError:
        ip_literal = None

    if ip_literal is not None:
        if _is_forbidden_ip(ip_literal):
            raise ValidationError(
                {'target_url': 'Alamat IP privat/loopback/metadata tidak diperbolehkan.'}
            )
        return cleaned

    # Best-effort DNS resolution check to prevent DNS-based SSRF to private ranges
    try:
        addr_info = socket.getaddrinfo(hostname, parsed.port or 443, type=socket.SOCK_STREAM)
        for entry in addr_info:
            resolved_ip = ipaddress.ip_address(entry[4][0])
            if _is_forbidden_ip(resolved_ip):
                raise ValidationError(
                    {'target_url': 'Target webhook mengarah ke alamat IP internal yang dilarang.'}
                )
    except socket.gaierror:
        # Unresolvable hostnames in offline/test environments are allowed past DNS check
        # as long as hostname is syntactically public and HTTPS; actual delivery handles failures.
        pass

    return cleaned


def validate_api_key_scopes(scopes: list[str] | None) -> list[str]:
    if not scopes:
        return ['results:read']
    cleaned = []
    for raw in scopes:
        scope = str(raw).strip()
        if scope not in ALLOWED_API_KEY_SCOPES:
            raise ValidationError(
                {
                    'scopes': (
                        f'Scope "{scope}" tidak dikenal. '
                        f'Pilihan: {", ".join(ALLOWED_API_KEY_SCOPES)}.'
                    )
                }
            )
        if scope not in cleaned:
            cleaned.append(scope)
    return cleaned


def validate_webhook_events(events: list[str] | None) -> list[str]:
    if not events:
        return ['attempt.submitted']
    cleaned = []
    for raw in events:
        ev = str(raw).strip()
        if ev not in ALLOWED_WEBHOOK_EVENTS:
            raise ValidationError(
                {
                    'events': (
                        f'Event "{ev}" tidak dikenal. '
                        f'Pilihan: {", ".join(ALLOWED_WEBHOOK_EVENTS)}.'
                    )
                }
            )
        if ev not in cleaned:
            cleaned.append(ev)
    return cleaned


@transaction.atomic
def create_org_api_key(
    *,
    organization: Organization,
    name: str,
    scopes: list[str] | None = None,
    expires_at=None,
    actor=None,
) -> tuple[OrganizationAPIKey, str]:
    """Create a hashed OrganizationAPIKey and return (instance, plaintext_key_shown_once)."""
    cleaned_scopes = validate_api_key_scopes(scopes)
    raw_key = f'grs_live_{secrets.token_urlsafe(32)}'
    key_prefix = raw_key[:16]
    key_hash = hashlib.sha256(raw_key.encode('utf-8')).hexdigest()

    api_key = OrganizationAPIKey.objects.create(
        organization=organization,
        name=name.strip(),
        key_prefix=key_prefix,
        key_hash=key_hash,
        scopes=cleaned_scopes,
        expires_at=expires_at,
        created_by=actor,
    )
    record_audit_log(
        actor=actor,
        action=AuditLog.Action.ORG_API_KEY_CREATED,
        target_type='OrganizationAPIKey',
        target_id=str(api_key.id),
        summary=f'API Key "{api_key.name}" ({api_key.key_prefix}***) dibuat untuk {organization.code}',
        after_data={
            'organization_id': organization.id,
            'key_prefix': api_key.key_prefix,
            'scopes': cleaned_scopes,
        },
    )
    return api_key, raw_key


def verify_org_api_key(raw_key: str) -> OrganizationAPIKey | None:
    """Verify a raw API key via SHA-256 hash and check active/non-expired/org status."""
    cleaned = (raw_key or '').strip()
    if not cleaned:
        return None
    digest = hashlib.sha256(cleaned.encode('utf-8')).hexdigest()
    api_key = (
        OrganizationAPIKey.objects
        .select_related('organization')
        .filter(
            key_hash=digest,
            is_active=True,
            revoked_at__isnull=True,
            organization__is_active=True,
        )
        .first()
    )
    if api_key is None:
        return None
    now = timezone.now()
    if api_key.expires_at and now > api_key.expires_at:
        return None
    OrganizationAPIKey.objects.filter(pk=api_key.pk).update(last_used_at=now)
    return api_key


@transaction.atomic
def revoke_org_api_key(api_key: OrganizationAPIKey, *, actor=None) -> OrganizationAPIKey:
    now = timezone.now()
    api_key.is_active = False
    api_key.revoked_at = now
    api_key.save(update_fields=['is_active', 'revoked_at'])
    record_audit_log(
        actor=actor,
        action=AuditLog.Action.ORG_API_KEY_REVOKED,
        target_type='OrganizationAPIKey',
        target_id=str(api_key.id),
        summary=f'API Key "{api_key.name}" ({api_key.key_prefix}***) dicabut',
        before_data={'is_active': True},
        after_data={'is_active': False, 'revoked_at': now.isoformat()},
    )
    return api_key


def compute_webhook_signature(secret: str, timestamp: str, body_bytes: bytes) -> str:
    signed_payload = f'{timestamp}.'.encode('utf-8') + body_bytes
    digest = hmac.new(secret.encode('utf-8'), signed_payload, hashlib.sha256).hexdigest()
    return f'sha256={digest}'


def deliver_webhook_event(
    endpoint: OrganizationWebhookEndpoint,
    *,
    event_type: str,
    payload: dict,
    dry_run: bool = False,
) -> WebhookDeliveryLog:
    """Sign and deliver an outbound webhook payload (or dry-run sign without network I/O)."""
    validate_webhook_target_url(endpoint.target_url)

    timestamp = str(int(timezone.now().timestamp()))
    envelope = {
        'event': event_type,
        'organization_id': endpoint.organization_id,
        'timestamp': timestamp,
        'data': payload,
    }
    body_bytes = json.dumps(envelope, separators=(',', ':'), sort_keys=True).encode('utf-8')
    signature = compute_webhook_signature(endpoint.signing_secret, timestamp, body_bytes)

    if dry_run:
        return WebhookDeliveryLog.objects.create(
            endpoint=endpoint,
            organization=endpoint.organization,
            event_type=event_type,
            payload=envelope,
            signature=signature,
            status=WebhookDeliveryLog.Status.SUCCESS,
            http_status_code=200,
            response_excerpt='DRY_RUN_SIGNED_OK',
        )

    req = urllib.request.Request(
        endpoint.target_url,
        data=body_bytes,
        method='POST',
        headers={
            'Content-Type': 'application/json',
            'User-Agent': 'GIRAS-Webhooks/1.0',
            'X-GIRAS-Event': event_type,
            'X-GIRAS-Timestamp': timestamp,
            'X-GIRAS-Signature': signature,
        },
    )
    now = timezone.now()
    http_code = None
    excerpt = ''
    err_msg = ''
    delivery_status = WebhookDeliveryLog.Status.FAILED

    try:
        with urllib.request.urlopen(req, timeout=5) as resp:  # noqa: S310 (URL validated HTTPS + SSRF)
            http_code = getattr(resp, 'status', 200)
            excerpt = resp.read(500).decode('utf-8', errors='replace')
            if 200 <= http_code < 300:
                delivery_status = WebhookDeliveryLog.Status.SUCCESS
    except urllib.error.HTTPError as exc:
        http_code = exc.code
        err_msg = str(exc)[:300]
    except Exception as exc:  # noqa: BLE001
        err_msg = str(exc)[:300]

    log = WebhookDeliveryLog.objects.create(
        endpoint=endpoint,
        organization=endpoint.organization,
        event_type=event_type,
        payload=envelope,
        signature=signature,
        status=delivery_status,
        http_status_code=http_code,
        response_excerpt=excerpt,
        error_message=err_msg,
    )
    OrganizationWebhookEndpoint.objects.filter(pk=endpoint.pk).update(
        last_delivered_at=now,
        last_status_code=http_code,
    )
    return log


def dispatch_org_webhook_event(organization_id: int | None, event_type: str, payload: dict) -> None:
    if not organization_id:
        return
    endpoints = list(
        OrganizationWebhookEndpoint.objects.filter(
            organization_id=organization_id,
            is_active=True,
        )
    )
    for ep in endpoints:
        if event_type in (ep.events or []):
            dispatch_background_task(
                deliver_webhook_event,
                ep,
                event_type=event_type,
                payload=payload,
            )
