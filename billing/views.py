from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from config.permissions import IsAdminRole, is_admin_user

from .models import Order, TryoutPackage
from .serializers import (
    AdminOrderActionInputSerializer,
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
    submit_manual_transfer_confirmation,
)


class PackageListAPIView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(
        parameters=[
            OpenApiParameter(name='category', type=str, required=False),
            OpenApiParameter(name='search', type=str, required=False),
            OpenApiParameter(name='pricing', type=str, required=False, description='free | paid'),
        ],
        responses={200: TryoutPackageSerializer(many=True)},
    )
    def get(self, request):
        qs = (
            TryoutPackage.objects.filter(is_active=True)
            .select_related('category')
            .prefetch_related('exams', 'exams__category')
        )

        category = request.query_params.get('category', '').strip()
        if category:
            qs = qs.filter(Q(category__code__iexact=category) | Q(category__name__icontains=category))

        search = request.query_params.get('search', '').strip()
        if search:
            qs = qs.filter(
                Q(title__icontains=search)
                | Q(subtitle__icontains=search)
                | Q(description__icontains=search)
                | Q(code__icontains=search)
            )

        pricing = request.query_params.get('pricing', '').strip().lower()
        if pricing == 'free':
            qs = qs.filter(price_idr=0)
        elif pricing == 'paid':
            qs = qs.filter(price_idr__gt=0)

        serializer = TryoutPackageSerializer(qs, many=True, context={'request': request})
        return Response(serializer.data)


class PackageDetailAPIView(APIView):
    permission_classes = [AllowAny]

    @extend_schema(responses={200: TryoutPackageSerializer})
    def get(self, request, slug):
        package = get_object_or_404(
            TryoutPackage.objects.filter(is_active=True)
            .select_related('category')
            .prefetch_related('exams', 'exams__category'),
            slug=slug,
        )
        serializer = TryoutPackageSerializer(package, context={'request': request})
        return Response(serializer.data)


class VoucherValidateAPIView(APIView):
    permission_classes = [IsAuthenticated]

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


class OrderListCreateAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        parameters=[
            OpenApiParameter(
                name='scope',
                type=str,
                required=False,
                description='Set scope=all (Admin only) to list all orders.',
            ),
            OpenApiParameter(name='status', type=str, required=False),
        ],
        responses={200: OrderSerializer(many=True)},
    )
    def get(self, request):
        qs = Order.objects.select_related('user', 'package', 'voucher', 'approved_by').prefetch_related(
            'package__exams'
        )
        scope = request.query_params.get('scope', '').strip().lower()
        if scope == 'all' and is_admin_user(request.user):
            pass
        else:
            qs = qs.filter(user=request.user)

        order_status = request.query_params.get('status', '').strip().upper()
        if order_status:
            qs = qs.filter(status=order_status)

        return Response(OrderSerializer(qs[:100], many=True).data)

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
