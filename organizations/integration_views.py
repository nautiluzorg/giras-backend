"""ORG_ADMIN REST API views for Organization API Keys & Signed Webhooks."""

from __future__ import annotations

import secrets

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from organizations.integration_service import (
    create_org_api_key,
    deliver_webhook_event,
    revoke_org_api_key,
    validate_webhook_events,
    validate_webhook_target_url,
)
from organizations.models import (
    Organization,
    OrganizationAPIKey,
    OrganizationWebhookEndpoint,
    WebhookDeliveryLog,
)
from organizations.permissions import IsOrgAdmin


class OrganizationAPIKeySerializer(serializers.ModelSerializer):
    created_by_username = serializers.CharField(
        source='created_by.username',
        read_only=True,
        default=None,
    )

    class Meta:
        model = OrganizationAPIKey
        fields = [
            'id',
            'organization',
            'name',
            'key_prefix',
            'scopes',
            'is_active',
            'expires_at',
            'last_used_at',
            'revoked_at',
            'created_by_username',
            'created_at',
        ]
        read_only_fields = fields


class OrganizationAPIKeyCreateInputSerializer(serializers.Serializer):
    name = serializers.CharField(max_length=120)
    scopes = serializers.ListField(
        child=serializers.CharField(max_length=60),
        required=False,
        default=list,
    )
    expires_at = serializers.DateTimeField(required=False, allow_null=True)


class OrganizationAPIKeyCreatedResponseSerializer(OrganizationAPIKeySerializer):
    plain_key = serializers.CharField(read_only=True)

    class Meta(OrganizationAPIKeySerializer.Meta):
        fields = [*OrganizationAPIKeySerializer.Meta.fields, 'plain_key']


class OrganizationWebhookSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrganizationWebhookEndpoint
        fields = [
            'id',
            'organization',
            'name',
            'target_url',
            'events',
            'is_active',
            'last_delivered_at',
            'last_status_code',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'organization',
            'last_delivered_at',
            'last_status_code',
            'created_at',
            'updated_at',
        ]

    def validate_target_url(self, value: str) -> str:
        return validate_webhook_target_url(value)

    def validate_events(self, value: list[str]) -> list[str]:
        return validate_webhook_events(value)


class OrganizationWebhookCreatedResponseSerializer(OrganizationWebhookSerializer):
    signing_secret = serializers.CharField(read_only=True)

    class Meta(OrganizationWebhookSerializer.Meta):
        fields = [*OrganizationWebhookSerializer.Meta.fields, 'signing_secret']


class WebhookDeliveryLogSerializer(serializers.ModelSerializer):
    class Meta:
        model = WebhookDeliveryLog
        fields = [
            'id',
            'endpoint',
            'event_type',
            'signature',
            'status',
            'http_status_code',
            'response_excerpt',
            'error_message',
            'created_at',
        ]
        read_only_fields = fields


class WebhookTestPingInputSerializer(serializers.Serializer):
    dry_run = serializers.BooleanField(required=False, default=True)


PaginatedWebhookDeliveryLogSerializer = paginated_serializer_class(
    WebhookDeliveryLogSerializer,
    'PaginatedWebhookDeliveryLog',
)


class OrgAPIKeyListCreateAPIView(APIView):
    permission_classes = [IsOrgAdmin]

    @extend_schema(
        operation_id='org_api_keys_list',
        responses=OrganizationAPIKeySerializer(many=True),
    )
    def get(self, request, org_id: int):
        org = get_object_or_404(Organization, pk=org_id, is_active=True)
        keys = OrganizationAPIKey.objects.filter(organization=org).select_related('created_by')
        return Response(OrganizationAPIKeySerializer(keys, many=True).data)

    @extend_schema(
        request=OrganizationAPIKeyCreateInputSerializer,
        responses={201: OrganizationAPIKeyCreatedResponseSerializer},
    )
    def post(self, request, org_id: int):
        org = get_object_or_404(Organization, pk=org_id, is_active=True)
        serializer = OrganizationAPIKeyCreateInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validated = serializer.validated_data
        api_key, plain_key = create_org_api_key(
            organization=org,
            name=validated['name'],
            scopes=validated.get('scopes'),
            expires_at=validated.get('expires_at'),
            actor=request.user,
        )
        data = OrganizationAPIKeySerializer(api_key).data
        data['plain_key'] = plain_key
        return Response(data, status=status.HTTP_201_CREATED)


class OrgAPIKeyRevokeAPIView(APIView):
    permission_classes = [IsOrgAdmin]

    @extend_schema(request=None, responses=OrganizationAPIKeySerializer)
    def post(self, request, org_id: int, key_id: int):
        org = get_object_or_404(Organization, pk=org_id, is_active=True)
        api_key = get_object_or_404(OrganizationAPIKey, pk=key_id, organization=org)
        updated = revoke_org_api_key(api_key, actor=request.user)
        return Response(OrganizationAPIKeySerializer(updated).data)


class OrgWebhookListCreateAPIView(APIView):
    permission_classes = [IsOrgAdmin]

    @extend_schema(
        operation_id='org_webhooks_list',
        responses=OrganizationWebhookSerializer(many=True),
    )
    def get(self, request, org_id: int):
        org = get_object_or_404(Organization, pk=org_id, is_active=True)
        endpoints = OrganizationWebhookEndpoint.objects.filter(organization=org)
        return Response(OrganizationWebhookSerializer(endpoints, many=True).data)

    @extend_schema(
        request=OrganizationWebhookSerializer,
        responses={201: OrganizationWebhookCreatedResponseSerializer},
    )
    def post(self, request, org_id: int):
        org = get_object_or_404(Organization, pk=org_id, is_active=True)
        serializer = OrganizationWebhookSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        signing_secret = f'whsec_{secrets.token_hex(24)}'
        endpoint = serializer.save(
            organization=org,
            signing_secret=signing_secret,
            created_by=request.user,
        )
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.ORG_WEBHOOK_CREATED,
            target_type='OrganizationWebhookEndpoint',
            target_id=str(endpoint.id),
            summary=f'Webhook "{endpoint.name}" dibuat untuk {org.code}',
            after_data={'target_url': endpoint.target_url, 'events': endpoint.events},
        )
        data = OrganizationWebhookSerializer(endpoint).data
        data['signing_secret'] = signing_secret
        return Response(data, status=status.HTTP_201_CREATED)


class OrgWebhookDetailAPIView(APIView):
    permission_classes = [IsOrgAdmin]

    @extend_schema(responses=OrganizationWebhookSerializer)
    def get(self, request, org_id: int, webhook_id: int):
        org = get_object_or_404(Organization, pk=org_id, is_active=True)
        endpoint = get_object_or_404(OrganizationWebhookEndpoint, pk=webhook_id, organization=org)
        return Response(OrganizationWebhookSerializer(endpoint).data)

    @extend_schema(
        request=OrganizationWebhookSerializer,
        responses=OrganizationWebhookSerializer,
    )
    def patch(self, request, org_id: int, webhook_id: int):
        org = get_object_or_404(Organization, pk=org_id, is_active=True)
        endpoint = get_object_or_404(OrganizationWebhookEndpoint, pk=webhook_id, organization=org)
        before = {'target_url': endpoint.target_url, 'is_active': endpoint.is_active}
        serializer = OrganizationWebhookSerializer(endpoint, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.ORG_WEBHOOK_UPDATED,
            target_type='OrganizationWebhookEndpoint',
            target_id=str(updated.id),
            summary=f'Webhook "{updated.name}" diperbarui',
            before_data=before,
            after_data={'target_url': updated.target_url, 'is_active': updated.is_active},
        )
        return Response(OrganizationWebhookSerializer(updated).data)

    @extend_schema(responses={204: None})
    def delete(self, request, org_id: int, webhook_id: int):
        org = get_object_or_404(Organization, pk=org_id, is_active=True)
        endpoint = get_object_or_404(OrganizationWebhookEndpoint, pk=webhook_id, organization=org)
        endpoint_id = str(endpoint.id)
        name = endpoint.name
        endpoint.delete()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.ORG_WEBHOOK_DELETED,
            target_type='OrganizationWebhookEndpoint',
            target_id=endpoint_id,
            summary=f'Webhook "{name}" dihapus',
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class OrgWebhookTestPingAPIView(APIView):
    permission_classes = [IsOrgAdmin]

    @extend_schema(
        request=WebhookTestPingInputSerializer,
        responses=WebhookDeliveryLogSerializer,
    )
    def post(self, request, org_id: int, webhook_id: int):
        org = get_object_or_404(Organization, pk=org_id, is_active=True)
        endpoint = get_object_or_404(OrganizationWebhookEndpoint, pk=webhook_id, organization=org)
        serializer = WebhookTestPingInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        log = deliver_webhook_event(
            endpoint,
            event_type='webhook.test',
            payload={'message': 'GIRAS webhook connectivity & HMAC signature test'},
            dry_run=serializer.validated_data.get('dry_run', True),
        )
        return Response(WebhookDeliveryLogSerializer(log).data, status=status.HTTP_200_OK)


class OrgWebhookDeliveryListAPIView(APIView):
    permission_classes = [IsOrgAdmin]

    @extend_schema(
        operation_id='org_webhook_deliveries_list',
        parameters=[*PAGINATION_OPENAPI_PARAMETERS],
        responses=PaginatedWebhookDeliveryLogSerializer,
    )
    def get(self, request, org_id: int, webhook_id: int):
        org = get_object_or_404(Organization, pk=org_id, is_active=True)
        endpoint = get_object_or_404(OrganizationWebhookEndpoint, pk=webhook_id, organization=org)
        qs = WebhookDeliveryLog.objects.filter(endpoint=endpoint, organization=org)
        return paginate_response(request, qs, WebhookDeliveryLogSerializer, view=self)
