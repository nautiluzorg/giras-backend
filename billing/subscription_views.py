"""B2B Institutional Subscription Plans & Quota Status API Views (Task 2.7)."""

from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import IsAdminRole, is_admin_user
from organizations.models import Organization
from organizations.permissions import IsOrgStaff

from .models import OrganizationSubscription, SubscriptionPlan
from .subscription_service import get_active_org_subscription, get_org_quota_status


class SubscriptionPlanSerializer(serializers.ModelSerializer):
    billing_cycle_label = serializers.CharField(
        source='get_billing_cycle_display',
        read_only=True,
    )

    class Meta:
        model = SubscriptionPlan
        fields = [
            'id',
            'code',
            'name',
            'description',
            'billing_cycle',
            'billing_cycle_label',
            'price_idr',
            'max_active_participants',
            'max_staff_admins',
            'max_exams',
            'storage_quota_mb',
            'can_use_platform_bank',
            'features',
            'is_active',
            'display_order',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'billing_cycle_label', 'created_at', 'updated_at']


class OrganizationSubscriptionSerializer(serializers.ModelSerializer):
    organization_code = serializers.CharField(source='organization.code', read_only=True)
    organization_name = serializers.CharField(source='organization.name', read_only=True)
    plan_detail = SubscriptionPlanSerializer(source='plan', read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    effective_max_participants = serializers.IntegerField(read_only=True)
    effective_max_staff = serializers.IntegerField(read_only=True)
    effective_max_exams = serializers.IntegerField(read_only=True)
    is_currently_valid = serializers.SerializerMethodField()

    class Meta:
        model = OrganizationSubscription
        fields = [
            'id',
            'organization',
            'organization_code',
            'organization_name',
            'plan',
            'plan_detail',
            'status',
            'status_label',
            'starts_at',
            'ends_at',
            'seat_limit_override',
            'staff_limit_override',
            'exam_limit_override',
            'effective_max_participants',
            'effective_max_staff',
            'effective_max_exams',
            'is_currently_valid',
            'notes',
            'created_by',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'organization_code',
            'organization_name',
            'plan_detail',
            'status_label',
            'effective_max_participants',
            'effective_max_staff',
            'effective_max_exams',
            'is_currently_valid',
            'created_by',
            'created_at',
            'updated_at',
        ]

    def get_is_currently_valid(self, obj: OrganizationSubscription) -> bool:
        return obj.is_currently_valid()


class OrganizationSubscriptionWriteSerializer(serializers.ModelSerializer):
    class Meta:
        model = OrganizationSubscription
        fields = [
            'organization',
            'plan',
            'status',
            'starts_at',
            'ends_at',
            'seat_limit_override',
            'staff_limit_override',
            'exam_limit_override',
            'notes',
        ]

    def validate(self, attrs):
        starts_at = attrs.get('starts_at', getattr(self.instance, 'starts_at', None))
        ends_at = attrs.get('ends_at', getattr(self.instance, 'ends_at', None))
        if starts_at is not None and ends_at is not None and ends_at <= starts_at:
            raise serializers.ValidationError(
                {'ends_at': 'Waktu berakhir langganan harus lebih lambat dari waktu mulai.'}
            )
        return attrs


class OrgQuotaStatusSerializer(serializers.Serializer):
    has_active_subscription = serializers.BooleanField()
    has_expired_subscription = serializers.BooleanField()
    active_participants_used = serializers.IntegerField()
    max_active_participants = serializers.IntegerField()
    active_staff_used = serializers.IntegerField()
    max_staff_admins = serializers.IntegerField()
    exams_used = serializers.IntegerField()
    max_exams = serializers.IntegerField()
    storage_quota_mb = serializers.IntegerField()
    can_use_platform_bank = serializers.BooleanField()
    seat_utilization_percentage = serializers.FloatField()
    warning_threshold_reached = serializers.BooleanField()


class OrgSubscriptionStatusResponseSerializer(serializers.Serializer):
    active_subscription = OrganizationSubscriptionSerializer(allow_null=True)
    quota_status = OrgQuotaStatusSerializer()
    history = OrganizationSubscriptionSerializer(many=True)


PaginatedAdminOrgSubscriptionSerializer = paginated_serializer_class(
    OrganizationSubscriptionSerializer,
    'PaginatedAdminOrgSubscriptionList',
)


def _plan_snapshot(plan: SubscriptionPlan) -> dict:
    return {
        'code': plan.code,
        'name': plan.name,
        'billing_cycle': plan.billing_cycle,
        'price_idr': plan.price_idr,
        'max_active_participants': plan.max_active_participants,
        'max_staff_admins': plan.max_staff_admins,
        'max_exams': plan.max_exams,
        'storage_quota_mb': plan.storage_quota_mb,
        'can_use_platform_bank': plan.can_use_platform_bank,
        'is_active': plan.is_active,
    }


def _subscription_snapshot(sub: OrganizationSubscription) -> dict:
    return {
        'organization_id': sub.organization_id,
        'plan_id': sub.plan_id,
        'plan_code': sub.plan.code,
        'status': sub.status,
        'starts_at': sub.starts_at.isoformat() if sub.starts_at else None,
        'ends_at': sub.ends_at.isoformat() if sub.ends_at else None,
        'seat_limit_override': sub.seat_limit_override,
        'staff_limit_override': sub.staff_limit_override,
        'exam_limit_override': sub.exam_limit_override,
    }


def _get_org_or_404(request, org_id: int) -> Organization:
    qs = Organization.objects.all()
    if not is_admin_user(request.user):
        qs = qs.filter(is_active=True)
    return get_object_or_404(qs, pk=org_id)


class PublicSubscriptionPlanListAPIView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        operation_id='billing_subscription_plans_list',
        responses={200: SubscriptionPlanSerializer(many=True)},
    )
    def get(self, request):
        plans = SubscriptionPlan.objects.filter(is_active=True).order_by(
            'display_order', 'price_idr', 'id'
        )
        return Response(SubscriptionPlanSerializer(plans, many=True).data)


class AdminSubscriptionPlanListCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='billing_admin_subscription_plans_list',
        parameters=[
            OpenApiParameter(name='is_active', type=str, required=False),
        ],
        responses={200: SubscriptionPlanSerializer(many=True)},
    )
    def get(self, request):
        qs = SubscriptionPlan.objects.all().order_by('display_order', 'price_idr', 'id')
        is_active = (request.query_params.get('is_active') or '').strip().lower()
        if is_active in {'true', '1', 'yes'}:
            qs = qs.filter(is_active=True)
        elif is_active in {'false', '0', 'no'}:
            qs = qs.filter(is_active=False)
        return Response(SubscriptionPlanSerializer(qs, many=True).data)

    @extend_schema(
        operation_id='billing_admin_subscription_plans_create',
        request=SubscriptionPlanSerializer,
        responses={201: SubscriptionPlanSerializer},
    )
    def post(self, request):
        serializer = SubscriptionPlanSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        plan = serializer.save()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.SUBSCRIPTION_PLAN_CREATED,
            target_type='SubscriptionPlan',
            target_id=plan.pk,
            summary=f'Paket langganan B2B dibuat: {plan.code} ({plan.name})',
            after_data=_plan_snapshot(plan),
            request=request,
        )
        return Response(
            SubscriptionPlanSerializer(plan).data,
            status=status.HTTP_201_CREATED,
        )


class AdminSubscriptionPlanDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='billing_admin_subscription_plans_detail',
        responses={200: SubscriptionPlanSerializer},
    )
    def get(self, request, plan_id: int):
        plan = get_object_or_404(SubscriptionPlan, pk=plan_id)
        return Response(SubscriptionPlanSerializer(plan).data)

    @extend_schema(
        operation_id='billing_admin_subscription_plans_update',
        request=SubscriptionPlanSerializer,
        responses={200: SubscriptionPlanSerializer},
    )
    def patch(self, request, plan_id: int):
        plan = get_object_or_404(SubscriptionPlan, pk=plan_id)
        before_data = _plan_snapshot(plan)
        serializer = SubscriptionPlanSerializer(plan, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        plan = serializer.save()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.SUBSCRIPTION_PLAN_UPDATED,
            target_type='SubscriptionPlan',
            target_id=plan.pk,
            summary=f'Paket langganan B2B diperbarui: {plan.code}',
            before_data=before_data,
            after_data=_plan_snapshot(plan),
            request=request,
        )
        return Response(SubscriptionPlanSerializer(plan).data)


class AdminOrgSubscriptionListCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='billing_admin_org_subscriptions_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='organization_id', type=int, required=False),
            OpenApiParameter(name='status', type=str, required=False),
        ],
        responses={200: PaginatedAdminOrgSubscriptionSerializer},
    )
    def get(self, request):
        qs = OrganizationSubscription.objects.select_related('organization', 'plan').order_by(
            '-starts_at', '-id'
        )
        org_id = (request.query_params.get('organization_id') or '').strip()
        if org_id.isdigit():
            qs = qs.filter(organization_id=int(org_id))
        sub_status = (request.query_params.get('status') or '').strip().upper()
        if sub_status:
            qs = qs.filter(status=sub_status)
        return paginate_response(request, qs, OrganizationSubscriptionSerializer)

    @extend_schema(
        operation_id='billing_admin_org_subscriptions_create',
        request=OrganizationSubscriptionWriteSerializer,
        responses={201: OrganizationSubscriptionSerializer},
    )
    def post(self, request):
        serializer = OrganizationSubscriptionWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        sub = serializer.save(created_by=request.user)
        sub = OrganizationSubscription.objects.select_related('organization', 'plan').get(pk=sub.pk)
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.ORG_SUBSCRIPTION_CREATED,
            target_type='OrganizationSubscription',
            target_id=sub.pk,
            summary=(
                f'Langganan organisasi dibuat: {sub.organization.code} -> '
                f'{sub.plan.code} ({sub.status})'
            ),
            after_data=_subscription_snapshot(sub),
            request=request,
        )
        return Response(
            OrganizationSubscriptionSerializer(sub).data,
            status=status.HTTP_201_CREATED,
        )


class AdminOrgSubscriptionDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='billing_admin_org_subscriptions_detail',
        responses={200: OrganizationSubscriptionSerializer},
    )
    def get(self, request, sub_id: int):
        sub = get_object_or_404(
            OrganizationSubscription.objects.select_related('organization', 'plan'),
            pk=sub_id,
        )
        return Response(OrganizationSubscriptionSerializer(sub).data)

    @extend_schema(
        operation_id='billing_admin_org_subscriptions_update',
        request=OrganizationSubscriptionWriteSerializer,
        responses={200: OrganizationSubscriptionSerializer},
    )
    def patch(self, request, sub_id: int):
        sub = get_object_or_404(
            OrganizationSubscription.objects.select_related('organization', 'plan'),
            pk=sub_id,
        )
        before_data = _subscription_snapshot(sub)
        serializer = OrganizationSubscriptionWriteSerializer(sub, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        sub = serializer.save()
        sub = OrganizationSubscription.objects.select_related('organization', 'plan').get(pk=sub.pk)
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.ORG_SUBSCRIPTION_UPDATED,
            target_type='OrganizationSubscription',
            target_id=sub.pk,
            summary=(
                f'Langganan organisasi diperbarui: {sub.organization.code} -> '
                f'{sub.plan.code} ({sub.status})'
            ),
            before_data=before_data,
            after_data=_subscription_snapshot(sub),
            request=request,
        )
        return Response(OrganizationSubscriptionSerializer(sub).data)


class OrgSubscriptionStatusAPIView(APIView):
    permission_classes = [IsOrgStaff]

    @extend_schema(
        operation_id='org_subscription_status',
        responses={200: OrgSubscriptionStatusResponseSerializer},
    )
    def get(self, request, org_id: int):
        org = _get_org_or_404(request, org_id)
        active_sub = get_active_org_subscription(org)
        quota_status = get_org_quota_status(org)
        history = list(
            OrganizationSubscription.objects
            .select_related('organization', 'plan')
            .filter(organization=org)
            .order_by('-starts_at', '-id')[:20]
        )
        payload = {
            'active_subscription': (
                OrganizationSubscriptionSerializer(active_sub).data
                if active_sub is not None
                else None
            ),
            'quota_status': quota_status,
            'history': OrganizationSubscriptionSerializer(history, many=True).data,
        }
        return Response(payload)
