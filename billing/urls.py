from django.urls import path

from .subscription_views import (
    AdminOrgSubscriptionDetailAPIView,
    AdminOrgSubscriptionListCreateAPIView,
    AdminSubscriptionPlanDetailAPIView,
    AdminSubscriptionPlanListCreateAPIView,
    PublicSubscriptionPlanListAPIView,
)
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
    # B2B Institutional Subscription Plans & Organization Subscriptions (Task 2.7)
    path(
        'subscription-plans/',
        PublicSubscriptionPlanListAPIView.as_view(),
        name='billing-subscription-plan-list',
    ),
    path(
        'admin/subscription-plans/',
        AdminSubscriptionPlanListCreateAPIView.as_view(),
        name='billing-admin-subscription-plan-list-create',
    ),
    path(
        'admin/subscription-plans/<int:plan_id>/',
        AdminSubscriptionPlanDetailAPIView.as_view(),
        name='billing-admin-subscription-plan-detail',
    ),
    path(
        'admin/org-subscriptions/',
        AdminOrgSubscriptionListCreateAPIView.as_view(),
        name='billing-admin-org-subscription-list-create',
    ),
    path(
        'admin/org-subscriptions/<int:sub_id>/',
        AdminOrgSubscriptionDetailAPIView.as_view(),
        name='billing-admin-org-subscription-detail',
    ),
]
