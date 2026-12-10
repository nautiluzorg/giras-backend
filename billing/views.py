from django.core.cache import cache
from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from config.cache_utils import (
    get_public_catalog_cache_key,
    invalidate_public_catalog_cache,
)
from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import IsAdminRole, is_admin_user
from config.throttles import VoucherRateThrottle

from .admin_services import build_admin_analytics, generate_voucher_batch
from .models import Order, TryoutPackage, Voucher
from .serializers import (
    AdminAnalyticsResponseSerializer,
    AdminBatchVoucherInputSerializer,
    AdminBatchVoucherResponseSerializer,
    AdminOrderActionInputSerializer,
    AdminOrderRefundInputSerializer,
    AdminTryoutPackageWriteSerializer,
    AdminVoucherSerializer,
    ConfirmTransferInputSerializer,
    CreateOrderInputSerializer,
    MidtransWebhookResponseSerializer,
    OrderSerializer,
    RedeemCodeInputSerializer,
    TryoutPackageSerializer,
    VoucherPreviewSerializer,
    VoucherValidateInputSerializer,
)
from .services import (
    approve_order_manually,
    cancel_order,
    create_order,
    handle_midtrans_webhook,
    preview_voucher,
    redeem_access_code,
    refund_order,
    submit_manual_transfer_confirmation,
)


class PackageListAPIView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        operation_id='billing_packages_list',
        parameters=[
            OpenApiParameter(name='category', type=str, required=False),
            OpenApiParameter(name='market_category', type=str, required=False),
            OpenApiParameter(name='education_level', type=str, required=False),
            OpenApiParameter(name='exam_type', type=str, required=False),
            OpenApiParameter(name='search', type=str, required=False),
            OpenApiParameter(name='pricing', type=str, required=False, description='free | paid'),
        ],
        responses={200: TryoutPackageSerializer(many=True)},
    )
    def get(self, request):
        category = request.query_params.get('category', '').strip()
        market_category = request.query_params.get('market_category', '').strip()
        education_level = request.query_params.get('education_level', '').strip()
        exam_type = request.query_params.get('exam_type', '').strip()
        search = request.query_params.get('search', '').strip()
        pricing = request.query_params.get('pricing', '').strip().lower()

        is_anonymous = not (request.user and request.user.is_authenticated)
        cache_key = (
            get_public_catalog_cache_key(
                category,
                search,
                pricing,
                market_category=market_category,
                education_level=education_level,
                exam_type=exam_type,
            )
            if is_anonymous
            else None
        )
        if cache_key:
            cached = cache.get(cache_key)
            if cached is not None:
                return Response(cached)

        qs = (
            TryoutPackage.objects.filter(is_active=True)
            .select_related('category', 'market_category', 'education_level', 'exam_type')
            .prefetch_related('exams', 'exams__category')
        )

        if category:
            qs = qs.filter(Q(category__code__iexact=category) | Q(category__name__icontains=category))

        if market_category:
            qs = qs.filter(
                Q(market_category__code__iexact=market_category)
                | Q(market_category__name__icontains=market_category)
            )

        if education_level:
            qs = qs.filter(
                Q(education_level__code__iexact=education_level)
                | Q(education_level__name__icontains=education_level)
            )

        if exam_type:
            qs = qs.filter(
                Q(exam_type__code__iexact=exam_type) | Q(exam_type__name__icontains=exam_type)
            )

        if search:
            qs = qs.filter(
                Q(title__icontains=search)
                | Q(subtitle__icontains=search)
                | Q(description__icontains=search)
                | Q(code__icontains=search)
            )

        if pricing == 'free':
            qs = qs.filter(price_idr=0)
        elif pricing == 'paid':
            qs = qs.filter(price_idr__gt=0)

        serializer = TryoutPackageSerializer(qs, many=True, context={'request': request})
        data = serializer.data
        if cache_key:
            cache.set(cache_key, data, timeout=120)
        return Response(data)


class PackageDetailAPIView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(responses={200: TryoutPackageSerializer})
    def get(self, request, slug):
        package = get_object_or_404(
            TryoutPackage.objects.filter(is_active=True)
            .select_related('category', 'market_category', 'education_level', 'exam_type')
            .prefetch_related('exams', 'exams__category'),
            slug=slug,
        )
        serializer = TryoutPackageSerializer(package, context={'request': request})
        return Response(serializer.data)


class VoucherValidateAPIView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [VoucherRateThrottle]

    @extend_schema(
        request=VoucherValidateInputSerializer,
        responses={200: VoucherPreviewSerializer},
    )
    def post(self, request):
        serializer = VoucherValidateInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        package = get_object_or_404(
            TryoutPackage.objects.filter(is_active=True),
            pk=serializer.validated_data['package_id'],
        )
        result = preview_voucher(code=serializer.validated_data['code'], package=package)
        return Response(VoucherPreviewSerializer(result).data)


class VoucherRedeemAPIView(APIView):
    permission_classes = [IsAuthenticated]
    throttle_classes = [VoucherRateThrottle]

    @extend_schema(
        request=RedeemCodeInputSerializer,
        responses={201: OrderSerializer},
    )
    def post(self, request):
        serializer = RedeemCodeInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        order = redeem_access_code(
            user=request.user,
            code=serializer.validated_data['code'],
            package_id=serializer.validated_data.get('package_id'),
        )
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


PaginatedOrderSerializer = paginated_serializer_class(OrderSerializer, 'PaginatedOrderList')


class OrderListCreateAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id='billing_orders_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(
                name='scope',
                type=str,
                required=False,
                description='Set scope=all (Admin only) to list all orders.',
            ),
            OpenApiParameter(name='status', type=str, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedOrderSerializer},
    )
    def get(self, request):
        qs = (
            Order.objects.select_related('user', 'package', 'voucher', 'approved_by')
            .prefetch_related('package__exams')
            .order_by('-created_at', '-id')
        )
        scope = request.query_params.get('scope', '').strip().lower()
        if scope == 'all' and is_admin_user(request.user):
            pass
        else:
            qs = qs.filter(user=request.user)

        order_status = request.query_params.get('status', '').strip().upper()
        if order_status:
            qs = qs.filter(status=order_status)

        search = request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(
                Q(invoice_number__icontains=search)
                | Q(user__username__icontains=search)
                | Q(user__email__icontains=search)
                | Q(package__title__icontains=search)
                | Q(payment_reference__icontains=search)
            )

        return paginate_response(request, qs, OrderSerializer, view=self)

    @extend_schema(
        request=CreateOrderInputSerializer,
        responses={201: OrderSerializer},
    )
    def post(self, request):
        serializer = CreateOrderInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        package = get_object_or_404(
            TryoutPackage.objects.filter(is_active=True),
            pk=serializer.validated_data['package_id'],
        )
        order = create_order(
            user=request.user,
            package=package,
            voucher_code=serializer.validated_data.get('voucher_code', ''),
        )
        return Response(OrderSerializer(order).data, status=status.HTTP_201_CREATED)


class OrderDetailAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses={200: OrderSerializer})
    def get(self, request, invoice_number):
        qs = Order.objects.select_related('user', 'package', 'voucher', 'approved_by').prefetch_related(
            'package__exams'
        )
        if not is_admin_user(request.user):
            qs = qs.filter(user=request.user)
        order = get_object_or_404(qs, invoice_number=invoice_number)
        return Response(OrderSerializer(order).data)


class OrderConfirmTransferAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=ConfirmTransferInputSerializer,
        responses={200: OrderSerializer},
    )
    def post(self, request, invoice_number):
        order = get_object_or_404(Order, invoice_number=invoice_number)
        serializer = ConfirmTransferInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        updated = submit_manual_transfer_confirmation(
            order=order,
            user=request.user,
            payment_reference=serializer.validated_data['payment_reference'],
            customer_note=serializer.validated_data.get('customer_note', ''),
        )
        return Response(OrderSerializer(updated).data)


class OrderCancelAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        request=AdminOrderActionInputSerializer,
        responses={200: OrderSerializer},
    )
    def post(self, request, invoice_number):
        order = get_object_or_404(Order, invoice_number=invoice_number)
        serializer = AdminOrderActionInputSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        updated = cancel_order(
            order=order,
            actor=request.user,
            admin_note=serializer.validated_data.get('admin_note', ''),
        )
        return Response(OrderSerializer(updated).data)


class OrderApproveAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        request=AdminOrderActionInputSerializer,
        responses={200: OrderSerializer},
    )
    def post(self, request, invoice_number):
        order = get_object_or_404(Order, invoice_number=invoice_number)
        serializer = AdminOrderActionInputSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        updated = approve_order_manually(
            order=order,
            admin_user=request.user,
            admin_note=serializer.validated_data.get('admin_note', ''),
        )
        return Response(OrderSerializer(updated).data)


class OrderRefundAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        request=AdminOrderRefundInputSerializer,
        responses={200: OrderSerializer},
    )
    def post(self, request, invoice_number):
        order = get_object_or_404(Order, invoice_number=invoice_number)
        serializer = AdminOrderRefundInputSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)
        updated = refund_order(
            order=order,
            admin_user=request.user,
            admin_note=serializer.validated_data.get('admin_note', ''),
            revoke_access=serializer.validated_data.get('revoke_access', True),
        )
        return Response(OrderSerializer(updated).data)


class MidtransWebhookAPIView(APIView):
    permission_classes = [AllowAny]
    authentication_classes = []

    @extend_schema(
        request=dict,
        responses={200: MidtransWebhookResponseSerializer, 403: MidtransWebhookResponseSerializer},
    )
    def post(self, request):
        signature_valid, _order = handle_midtrans_webhook(request.data or {})
        if not signature_valid:
            return Response(
                {'detail': 'Invalid Midtrans webhook signature.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response({'detail': 'Webhook processed.'}, status=status.HTTP_200_OK)


PaginatedAdminPackageSerializer = paginated_serializer_class(
    TryoutPackageSerializer,
    'PaginatedAdminPackageList',
)


def _package_audit_snapshot(package: TryoutPackage) -> dict:
    return {
        'code': package.code,
        'slug': package.slug,
        'title': package.title,
        'price_idr': package.price_idr,
        'is_active': package.is_active,
        'is_featured': package.is_featured,
        'assessment_status': package.assessment_status,
        'duration_days': package.duration_days,
    }


class AdminPackageListCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='billing_admin_packages_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedAdminPackageSerializer},
    )
    def get(self, request):
        qs = (
            TryoutPackage.objects.all()
            .select_related('category', 'market_category', 'education_level', 'exam_type')
            .prefetch_related('exams', 'exams__category')
            .order_by('-created_at', '-id')
        )
        search = request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(
                Q(title__icontains=search)
                | Q(code__icontains=search)
                | Q(slug__icontains=search)
            )
        return paginate_response(
            request,
            qs,
            TryoutPackageSerializer,
            serializer_context={'request': request},
            view=self,
        )

    @extend_schema(
        request=AdminTryoutPackageWriteSerializer,
        responses={201: TryoutPackageSerializer},
    )
    def post(self, request):
        serializer = AdminTryoutPackageWriteSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        package = serializer.save()
        invalidate_public_catalog_cache()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.PACKAGE_CREATED,
            target_type='TryoutPackage',
            target_id=package.pk,
            summary=f'Paket {package.code} ({package.title}) dibuat',
            after_data=_package_audit_snapshot(package),
            request=request,
        )
        return Response(
            TryoutPackageSerializer(package, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class AdminPackageDetailAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        request=AdminTryoutPackageWriteSerializer,
        responses={200: TryoutPackageSerializer},
    )
    def patch(self, request, package_id):
        package = get_object_or_404(TryoutPackage, pk=package_id)
        before_data = _package_audit_snapshot(package)
        serializer = AdminTryoutPackageWriteSerializer(package, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        invalidate_public_catalog_cache()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.PACKAGE_UPDATED,
            target_type='TryoutPackage',
            target_id=updated.pk,
            summary=f'Paket {updated.code} ({updated.title}) diperbarui',
            before_data=before_data,
            after_data=_package_audit_snapshot(updated),
            request=request,
        )
        return Response(TryoutPackageSerializer(updated, context={'request': request}).data)


PaginatedAdminVoucherSerializer = paginated_serializer_class(
    AdminVoucherSerializer,
    'PaginatedAdminVoucherList',
)


class AdminVoucherListCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        operation_id='billing_admin_vouchers_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedAdminVoucherSerializer},
    )
    def get(self, request):
        qs = Voucher.objects.select_related('package').order_by('-created_at', '-id')
        search = request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(
                Q(code__icontains=search)
                | Q(description__icontains=search)
                | Q(package__title__icontains=search)
            )
        return paginate_response(request, qs, AdminVoucherSerializer, view=self)

    @extend_schema(
        request=AdminVoucherSerializer,
        responses={201: AdminVoucherSerializer},
    )
    def post(self, request):
        serializer = AdminVoucherSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        voucher = serializer.save(created_by=request.user)
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.VOUCHER_CREATED,
            target_type='Voucher',
            target_id=voucher.code,
            summary=f'Voucher {voucher.code} dibuat',
            after_data={
                'code': voucher.code,
                'discount_type': voucher.discount_type,
                'discount_value': voucher.discount_value,
                'max_uses': voucher.max_uses,
                'package_id': voucher.package_id,
                'is_active': voucher.is_active,
            },
            request=request,
        )
        return Response(AdminVoucherSerializer(voucher).data, status=status.HTTP_201_CREATED)


class AdminBatchVoucherCreateAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        request=AdminBatchVoucherInputSerializer,
        responses={201: AdminBatchVoucherResponseSerializer},
    )
    def post(self, request):
        serializer = AdminBatchVoucherInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        package = None
        if data.get('package_id'):
            package = get_object_or_404(TryoutPackage, pk=data['package_id'])
        created = generate_voucher_batch(
            prefix=data['prefix'],
            quantity=data['quantity'],
            discount_type=data['discount_type'],
            discount_value=data['discount_value'],
            package=package,
            max_uses_per_code=data['max_uses_per_code'],
            valid_until=data.get('valid_until'),
            description=data.get('description', ''),
            created_by=request.user,
        )
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.VOUCHER_BATCH_CREATED,
            target_type='VoucherBatch',
            target_id=data['prefix'],
            summary=f'Batch {len(created)} voucher dengan prefix {data["prefix"]} dibuat',
            after_data={
                'prefix': data['prefix'],
                'created_count': len(created),
                'discount_type': data['discount_type'],
                'discount_value': data['discount_value'],
                'max_uses_per_code': data['max_uses_per_code'],
                'package_id': package.pk if package else None,
            },
            request=request,
        )
        return Response(
            AdminBatchVoucherResponseSerializer({
                'created_count': len(created),
                'vouchers': created,
            }).data,
            status=status.HTTP_201_CREATED,
        )


class AdminAnalyticsAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(responses={200: AdminAnalyticsResponseSerializer})
    def get(self, request):
        return Response(AdminAnalyticsResponseSerializer(build_admin_analytics()).data)
