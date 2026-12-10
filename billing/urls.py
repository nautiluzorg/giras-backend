from django.urls import path

from .views import (
    AdminAnalyticsAPIView,
    AdminBatchVoucherCreateAPIView,
    AdminPackageDetailAPIView,
    AdminPackageListCreateAPIView,
    AdminVoucherListCreateAPIView,
    MidtransWebhookAPIView,
    OrderApproveAPIView,
    OrderCancelAPIView,
    OrderConfirmTransferAPIView,
    OrderDetailAPIView,
    OrderListCreateAPIView,
    OrderRefundAPIView,
    PackageDetailAPIView,
    PackageListAPIView,
    VoucherRedeemAPIView,
    VoucherValidateAPIView,
)

urlpatterns = [
    path('packages/', PackageListAPIView.as_view(), name='billing-package-list'),
    path('packages/<slug:slug>/', PackageDetailAPIView.as_view(), name='billing-package-detail'),
    path('vouchers/validate/', VoucherValidateAPIView.as_view(), name='billing-voucher-validate'),
    path('vouchers/redeem/', VoucherRedeemAPIView.as_view(), name='billing-voucher-redeem'),
    path('orders/', OrderListCreateAPIView.as_view(), name='billing-order-list-create'),
    path('orders/<str:invoice_number>/', OrderDetailAPIView.as_view(), name='billing-order-detail'),
    path(
        'orders/<str:invoice_number>/confirm-transfer/',
        OrderConfirmTransferAPIView.as_view(),
        name='billing-order-confirm-transfer',
    ),
    path(
        'orders/<str:invoice_number>/cancel/',
        OrderCancelAPIView.as_view(),
        name='billing-order-cancel',
    ),
    path(
        'orders/<str:invoice_number>/approve/',
        OrderApproveAPIView.as_view(),
        name='billing-order-approve',
    ),
    path(
        'orders/<str:invoice_number>/refund/',
        OrderRefundAPIView.as_view(),
        name='billing-order-refund',
    ),
    path(
        'webhooks/midtrans/',
        MidtransWebhookAPIView.as_view(),
        name='billing-webhook-midtrans',
    ),
    path(
        'admin/packages/',
        AdminPackageListCreateAPIView.as_view(),
        name='billing-admin-package-list-create',
    ),
    path(
        'admin/packages/<int:package_id>/',
        AdminPackageDetailAPIView.as_view(),
        name='billing-admin-package-detail',
    ),
    path(
        'admin/vouchers/',
        AdminVoucherListCreateAPIView.as_view(),
        name='billing-admin-voucher-list-create',
    ),
    path(
        'admin/vouchers/batch/',
        AdminBatchVoucherCreateAPIView.as_view(),
        name='billing-admin-voucher-batch',
    ),
    path(
        'admin/analytics/',
        AdminAnalyticsAPIView.as_view(),
        name='billing-admin-analytics',
    ),
]
