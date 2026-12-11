from django.contrib import admin

from .models import (
    Order,
    OrganizationSubscription,
    PaymentWebhookEvent,
    SubscriptionPlan,
    TryoutPackage,
    Voucher,
)


@admin.register(TryoutPackage)
class TryoutPackageAdmin(admin.ModelAdmin):
    list_display = (
        'code',
        'title',
        'category',
        'education_level',
        'exam_type',
        'assessment_status',
        'price_idr',
        'duration_days',
        'is_active',
        'is_featured',
        'display_order',
    )
    list_filter = (
        'is_active',
        'is_featured',
        'assessment_status',
        'market_category',
        'education_level',
        'exam_type',
        'category',
    )
    search_fields = ('code', 'slug', 'title')
    prepopulated_fields = {'slug': ('title',)}
    filter_horizontal = ('exams',)


@admin.register(Voucher)
class VoucherAdmin(admin.ModelAdmin):
    list_display = (
        'code',
        'discount_type',
        'discount_value',
        'package',
        'used_count',
        'max_uses',
        'is_active',
        'valid_until',
    )
    list_filter = ('discount_type', 'is_active', 'package')
    search_fields = ('code', 'description')


@admin.register(Order)
class OrderAdmin(admin.ModelAdmin):
    list_display = (
        'invoice_number',
        'user',
        'package',
        'total_idr',
        'payment_provider',
        'status',
        'paid_at',
        'created_at',
    )
    list_filter = ('status', 'payment_provider', 'created_at')
    search_fields = ('invoice_number', 'user__username', 'user__email', 'payment_reference')
    readonly_fields = ('invoice_number', 'created_at', 'updated_at')


@admin.register(PaymentWebhookEvent)
class PaymentWebhookEventAdmin(admin.ModelAdmin):
    list_display = ('id', 'provider', 'event_id', 'order', 'signature_valid', 'processed', 'received_at')
    list_filter = ('provider', 'signature_valid', 'processed')
    readonly_fields = ('provider', 'event_id', 'order', 'payload', 'signature_valid', 'processed', 'received_at')


@admin.register(SubscriptionPlan)
class SubscriptionPlanAdmin(admin.ModelAdmin):
    list_display = (
        'code',
        'name',
        'billing_cycle',
        'price_idr',
        'max_active_participants',
        'max_staff_admins',
        'max_exams',
        'can_use_platform_bank',
        'is_active',
    )
    list_filter = ('billing_cycle', 'can_use_platform_bank', 'is_active')
    search_fields = ('code', 'name')


@admin.register(OrganizationSubscription)
class OrganizationSubscriptionAdmin(admin.ModelAdmin):
    list_display = (
        'organization',
        'plan',
        'status',
        'starts_at',
        'ends_at',
        'seat_limit_override',
        'created_at',
    )
    list_filter = ('status', 'plan')
    search_fields = ('organization__code', 'organization__name', 'plan__code')
