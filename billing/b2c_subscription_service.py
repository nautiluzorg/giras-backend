"""B2C periodic subscription checkout, activation, and O(1) entitlement resolution."""

from __future__ import annotations

import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from config.permissions import is_admin_user
from exams.models import Exam, ExamVisibility

from .models import B2CSubscriptionPlan, Order, TryoutPackage, UserSubscription


def _generate_sub_invoice() -> str:
    stamp = timezone.localtime().strftime('%Y%m%d')
    token = secrets.token_hex(3).upper()
    return f'SUB-{stamp}-{token}'


def get_active_user_subscriptions(user, *, now=None):
    if not user or not getattr(user, 'is_authenticated', False):
        return UserSubscription.objects.none()
    now = now or timezone.now()
    return (
        UserSubscription.objects
        .filter(
            user=user,
            status=UserSubscription.Status.ACTIVE,
        )
        .filter(Q(starts_at__isnull=True) | Q(starts_at__lte=now))
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gt=now))
        .select_related('plan')
        .prefetch_related('plan__included_packages', 'plan__included_categories')
    )


def get_user_subscription_coverage(user, *, now=None) -> tuple[bool, set[int], set[int]]:
    """Return (has_all_public, covered_package_ids, covered_category_ids) in O(1) SQL."""
    active_subs = list(get_active_user_subscriptions(user, now=now))
    if not active_subs:
        return False, set(), set()

    has_all_public = False
    covered_pkg_ids: set[int] = set()
    covered_cat_ids: set[int] = set()

    for sub in active_subs:
        plan = sub.plan
        if plan.includes_all_public_packages:
            has_all_public = True
        for pkg in plan.included_packages.all():
            covered_pkg_ids.add(pkg.id)
        for cat in plan.included_categories.all():
            covered_cat_ids.add(cat.id)

    return has_all_public, covered_pkg_ids, covered_cat_ids


def user_has_active_subscription_for_exam(user, exam: Exam, *, now=None) -> bool:
    """Check if user's active B2C subscription covers a PUBLIC paid exam (never ORG_ONLY)."""
    if exam.visibility != ExamVisibility.PUBLIC:
        return False
    has_all_public, covered_pkg_ids, covered_cat_ids = get_user_subscription_coverage(
        user,
        now=now,
    )
    if has_all_public:
        return True
    if exam.category_id and exam.category_id in covered_cat_ids:
        return True
    if covered_pkg_ids and TryoutPackage.objects.filter(
        pk__in=covered_pkg_ids,
        is_active=True,
        exams=exam,
    ).exists():
        return True
    return False


@transaction.atomic
def create_user_subscription_checkout(*, user, plan: B2CSubscriptionPlan) -> UserSubscription:
    if not plan.is_active:
        raise ValidationError({'plan_id': 'Paket langganan ini sedang tidak tersedia.'})

    invoice_number = _generate_sub_invoice()
    while UserSubscription.objects.filter(invoice_number=invoice_number).exists():
        invoice_number = _generate_sub_invoice()

    now = timezone.now()
    if plan.price_idr == 0:
        sub = UserSubscription.objects.create(
            invoice_number=invoice_number,
            user=user,
            plan=plan,
            status=UserSubscription.Status.ACTIVE,
            total_idr=0,
            payment_provider=Order.PaymentProvider.FREE,
            starts_at=now,
            ends_at=now + timedelta(days=plan.duration_days),
            paid_at=now,
        )
        record_audit_log(
            actor=user,
            action=AuditLog.Action.USER_SUBSCRIPTION_ACTIVATED,
            target_type='UserSubscription',
            target_id=sub.invoice_number,
            summary=f'Langganan B2C gratis {plan.code} aktif otomatis',
            after_data={'status': sub.status, 'plan_code': plan.code, 'ends_at': str(sub.ends_at)},
        )
        return sub

    return UserSubscription.objects.create(
        invoice_number=invoice_number,
        user=user,
        plan=plan,
        status=UserSubscription.Status.PENDING_PAYMENT,
        total_idr=plan.price_idr,
        payment_provider=Order.PaymentProvider.MANUAL,
    )


@transaction.atomic
def confirm_user_subscription_transfer(
    *,
    subscription: UserSubscription,
    user,
    payment_reference: str,
    customer_note: str = '',
) -> UserSubscription:
    locked = UserSubscription.objects.select_for_update().get(pk=subscription.pk)
    if locked.user_id != user.id:
        raise PermissionDenied('Anda tidak berhak mengubah langganan ini.')
    if locked.status != UserSubscription.Status.PENDING_PAYMENT:
        raise ValidationError(
            {'detail': 'Konfirmasi transfer hanya berlaku untuk langganan menunggu pembayaran.'}
        )
    locked.payment_reference = payment_reference.strip()
    locked.customer_note = customer_note.strip()
    locked.save(update_fields=['payment_reference', 'customer_note', 'updated_at'])
    return locked


@transaction.atomic
def activate_user_subscription(
    *,
    subscription: UserSubscription,
    admin_user,
    admin_note: str = '',
) -> UserSubscription:
    locked = (
        UserSubscription.objects
        .select_for_update()
        .select_related('plan', 'user')
        .get(pk=subscription.pk)
    )
    if locked.status == UserSubscription.Status.ACTIVE:
        return locked
    if locked.status != UserSubscription.Status.PENDING_PAYMENT:
        raise ValidationError(
            {'detail': f'Langganan berstatus {locked.status} tidak dapat diaktifkan.'}
        )

    now = timezone.now()
    # If user already has an active subscription for the same plan, extend seamlessly from its ends_at
    existing_active = (
        UserSubscription.objects
        .filter(
            user=locked.user,
            plan=locked.plan,
            status=UserSubscription.Status.ACTIVE,
            ends_at__gt=now,
        )
        .order_by('-ends_at')
        .first()
    )
    start_anchor = existing_active.ends_at if existing_active and existing_active.ends_at else now
    before_status = locked.status

    locked.status = UserSubscription.Status.ACTIVE
    locked.starts_at = now
    locked.ends_at = start_anchor + timedelta(days=locked.plan.duration_days)
    locked.paid_at = now
    locked.approved_by = admin_user
    if admin_note.strip():
        locked.admin_note = admin_note.strip()
    locked.save(
        update_fields=[
            'status',
            'starts_at',
            'ends_at',
            'paid_at',
            'approved_by',
            'admin_note',
            'updated_at',
        ]
    )

    record_audit_log(
        actor=admin_user,
        action=AuditLog.Action.USER_SUBSCRIPTION_ACTIVATED,
        target_type='UserSubscription',
        target_id=locked.invoice_number,
        summary=f'Langganan B2C {locked.invoice_number} ({locked.plan.code}) diaktifkan',
        before_data={'status': before_status},
        after_data={
            'status': locked.status,
            'plan_code': locked.plan.code,
            'ends_at': locked.ends_at.isoformat() if locked.ends_at else None,
        },
    )
    return locked


@transaction.atomic
def cancel_user_subscription(
    *,
    subscription: UserSubscription,
    actor,
    admin_note: str = '',
) -> UserSubscription:
    locked = UserSubscription.objects.select_for_update().get(pk=subscription.pk)
    is_admin = is_admin_user(actor)
    if locked.user_id != actor.id and not is_admin:
        raise PermissionDenied('Anda tidak berhak membatalkan langganan ini.')
    if locked.status not in {
        UserSubscription.Status.PENDING_PAYMENT,
        UserSubscription.Status.ACTIVE,
    }:
        raise ValidationError(
            {'detail': f'Langganan berstatus {locked.status} tidak dapat dibatalkan.'}
        )
    if locked.status == UserSubscription.Status.ACTIVE and not is_admin:
        raise PermissionDenied('Pembatalan langganan aktif memerlukan persetujuan admin.')

    before_status = locked.status
    locked.status = UserSubscription.Status.CANCELLED
    if admin_note.strip() and is_admin:
        locked.admin_note = admin_note.strip()
    locked.save(update_fields=['status', 'admin_note', 'updated_at'])

    record_audit_log(
        actor=actor,
        action=AuditLog.Action.USER_SUBSCRIPTION_CANCELLED,
        target_type='UserSubscription',
        target_id=locked.invoice_number,
        summary=f'Langganan B2C {locked.invoice_number} dibatalkan',
        before_data={'status': before_status},
        after_data={'status': locked.status},
    )
    return locked
