"""REST API views & serializers for B2C Periodic Subscriptions."""

from __future__ import annotations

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
from config.permissions import IsAdminRole, IsParticipantOrAdmin
from questions.models import AssessmentCategory

from .b2c_subscription_service import (
    activate_user_subscription,
    cancel_user_subscription,
    confirm_user_subscription_transfer,
    create_user_subscription_checkout,
)
from .models import B2CSubscriptionPlan, TryoutPackage, UserSubscription


class B2CSubscriptionPlanSerializer(serializers.ModelSerializer):
    billing_cycle_label = serializers.CharField(source='get_billing_cycle_display', read_only=True)
    included_package_ids = serializers.PrimaryKeyRelatedField(
        source='included_packages',
        queryset=TryoutPackage.objects.all(),
        many=True,
        required=False,
    )
    included_category_ids = serializers.PrimaryKeyRelatedField(
        source='included_categories',
        queryset=AssessmentCategory.objects.all(),
        many=True,
        required=False,
    )

    class Meta:
        model = B2CSubscriptionPlan
        fields = [
            'id',
            'code',
            'slug',
            'name',
            'description',
            'billing_cycle',
            'billing_cycle_label',
            'duration_days',
            'price_idr',
            'original_price_idr',
            'highlights',
            'includes_all_public_packages',
            'included_package_ids',
            'included_category_ids',
            'is_active',
            'is_featured',
            'display_order',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'billing_cycle_label', 'created_at', 'updated_at']


class UserSubscriptionSerializer(serializers.ModelSerializer):
    plan_code = serializers.CharField(source='plan.code', read_only=True)
    plan_name = serializers.CharField(source='plan.name', read_only=True)
    billing_cycle = serializers.CharField(source='plan.billing_cycle', read_only=True)
    status_label = serializers.CharField(source='get_status_display', read_only=True)
    username = serializers.CharField(source='user.username', read_only=True)
    is_currently_active = serializers.SerializerMethodField()

    class Meta:
        model = UserSubscription
        fields = [
            'id',
            'invoice_number',
            'user',
            'username',
            'plan',
            'plan_code',
            'plan_name',
            'billing_cycle',
            'status',
            'status_label',
            'is_currently_active',
            'total_idr',
            'payment_provider',
            'payment_reference',
            'customer_note',
            'admin_note',
            'starts_at',
            'ends_at',
            'paid_at',
            'created_at',
            'updated_at',
        ]
        read_only_fields = fields

    def get_is_currently_active(self, obj: UserSubscription) -> bool:
        return obj.is_currently_active()


class UserSubscriptionCheckoutInputSerializer(serializers.Serializer):
    plan_id = serializers.IntegerField(min_value=1)


class UserSubscriptionTransferInputSerializer(serializers.Serializer):
    payment_reference = serializers.CharField(max_length=120)
    customer_note = serializers.CharField(required=False, allow_blank=True, default='')


class UserSubscriptionAdminActionInputSerializer(serializers.Serializer):
    admin_note = serializers.CharField(required=False, allow_blank=True, default='')


PaginatedUserSubscriptionSerializer = paginated_serializer_class(
    UserSubscriptionSerializer,
    'PaginatedUserSubscription',
)


class PublicB2CPlanListAPIView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        operation_id='billing_b2c_plans_list',
        responses=B2CSubscriptionPlanSerializer(many=True),
    )
    def get(self, request):
        plans = (
            B2CSubscriptionPlan.objects
            .filter(is_active=True)
            .prefetch_related('included_packages', 'included_categories')
            .order_by('display_order', 'price_idr')
        )
        return Response(B2CSubscriptionPlanSerializer(plans, many=True).data)


class MyUserSubscriptionListCreateAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(
        operation_id='billing_my_subscriptions_list',
        parameters=[*PAGINATION_OPENAPI_PARAMETERS],
        responses=PaginatedUserSubscriptionSerializer,
    )
    def get(self, request):
        qs = (
            UserSubscription.objects
            .filter(user=request.user)
            .select_related('plan', 'user')
            .order_by('-created_at', '-id')
        )
        return paginate_response(request, qs, UserSubscriptionSerializer, view=self)

    @extend_schema(
        request=UserSubscriptionCheckoutInputSerializer,
        responses={201: UserSubscriptionSerializer},
    )
    def post(self, request):
        serializer = UserSubscriptionCheckoutInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        plan = get_object_or_404(B2CSubscriptionPlan, pk=serializer.validated_data['plan_id'])
        sub = create_user_subscription_checkout(user=request.user, plan=plan)
        return Response(UserSubscriptionSerializer(sub).data, status=status.HTTP_201_CREATED)


class MyUserSubscriptionConfirmTransferAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(
        request=UserSubscriptionTransferInputSerializer,
        responses=UserSubscriptionSerializer,
    )
    def post(self, request, invoice_number: str):
        sub = get_object_or_404(
            UserSubscription.objects.select_related('plan', 'user'),
            invoice_number=invoice_number,
        )
        serializer = UserSubscriptionTransferInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = confirm_user_subscription_transfer(
            subscription=sub,
            user=request.user,
            payment_reference=serializer.validated_data['payment_reference'],
            customer_note=serializer.validated_data.get('customer_note', ''),
        )
        return Response(UserSubscriptionSerializer(updated).data)


class MyUserSubscriptionCancelAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(
        request=UserSubscriptionAdminActionInputSerializer,
        responses=UserSubscriptionSerializer,
    )
    def post(self, request, invoice_number: str):
        sub = get_object_or_404(
            UserSubscription.objects.select_related('plan', 'user'),
            invoice_number=invoice_number,
        )
        serializer = UserSubscriptionAdminActionInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = cancel_user_subscription(
            subscription=sub,
            actor=request.user,
            admin_note=serializer.validated_data.get('admin_note', ''),
        )
        return Response(UserSubscriptionSerializer(updated).data)


class AdminB2CPlanListCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='billing_admin_b2c_plans_list',
        responses=B2CSubscriptionPlanSerializer(many=True),
    )
    def get(self, request):
        plans = B2CSubscriptionPlan.objects.prefetch_related(
            'included_packages', 'included_categories'
        ).order_by('display_order', 'price_idr')
        return Response(B2CSubscriptionPlanSerializer(plans, many=True).data)

    @extend_schema(
        request=B2CSubscriptionPlanSerializer,
        responses={201: B2CSubscriptionPlanSerializer},
    )
    def post(self, request):
        serializer = B2CSubscriptionPlanSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        plan = serializer.save()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.B2C_PLAN_CREATED,
            target_type='B2CSubscriptionPlan',
            target_id=str(plan.id),
            summary=f'Plan langganan B2C {plan.code} dibuat',
            after_data={'code': plan.code, 'price_idr': plan.price_idr},
        )
        return Response(B2CSubscriptionPlanSerializer(plan).data, status=status.HTTP_201_CREATED)


class AdminB2CPlanDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(responses=B2CSubscriptionPlanSerializer)
    def get(self, request, plan_id: int):
        plan = get_object_or_404(
            B2CSubscriptionPlan.objects.prefetch_related('included_packages', 'included_categories'),
            pk=plan_id,
        )
        return Response(B2CSubscriptionPlanSerializer(plan).data)

    @extend_schema(
        request=B2CSubscriptionPlanSerializer,
        responses=B2CSubscriptionPlanSerializer,
    )
    def patch(self, request, plan_id: int):
        plan = get_object_or_404(B2CSubscriptionPlan, pk=plan_id)
        before = {'price_idr': plan.price_idr, 'is_active': plan.is_active}
        serializer = B2CSubscriptionPlanSerializer(plan, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.B2C_PLAN_UPDATED,
            target_type='B2CSubscriptionPlan',
            target_id=str(updated.id),
            summary=f'Plan langganan B2C {updated.code} diperbarui',
            before_data=before,
            after_data={'price_idr': updated.price_idr, 'is_active': updated.is_active},
        )
        return Response(B2CSubscriptionPlanSerializer(updated).data)


class AdminUserSubscriptionListAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='billing_admin_user_subscriptions_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='status', type=str, required=False),
        ],
        responses=PaginatedUserSubscriptionSerializer,
    )
    def get(self, request):
        qs = UserSubscription.objects.select_related('plan', 'user').order_by('-created_at', '-id')
        st = request.query_params.get('status', '').strip().upper()
        if st:
            qs = qs.filter(status=st)
        return paginate_response(request, qs, UserSubscriptionSerializer, view=self)


class AdminUserSubscriptionActivateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        request=UserSubscriptionAdminActionInputSerializer,
        responses=UserSubscriptionSerializer,
    )
    def post(self, request, invoice_number: str):
        sub = get_object_or_404(
            UserSubscription.objects.select_related('plan', 'user'),
            invoice_number=invoice_number,
        )
        serializer = UserSubscriptionAdminActionInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = activate_user_subscription(
            subscription=sub,
            admin_user=request.user,
            admin_note=serializer.validated_data.get('admin_note', ''),
        )
        return Response(UserSubscriptionSerializer(updated).data)
