from __future__ import annotations

import secrets
from datetime import timedelta

from django.db import transaction
from django.db.models import F
from django.utils import timezone
from rest_framework.exceptions import PermissionDenied, ValidationError

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from config.permissions import is_admin_user
from exams.models import ExamEnrollment

from .models import Order, PaymentWebhookEvent, TryoutPackage, Voucher
from .providers import MidtransSnapProvider, PaymentProviderError, get_active_payment_provider


def _generate_invoice_number() -> str:
    date_part = timezone.localtime().strftime('%Y%m%d')
    random_part = secrets.token_hex(3).upper()
    return f'INV-{date_part}-{random_part}'


def compute_voucher_discount(voucher: Voucher, package: TryoutPackage) -> tuple[int, int]:
    """Return (discount_idr, final_total_idr) for a validated voucher & package."""
    subtotal = package.price_idr
    if subtotal == 0:
        return 0, 0

    if voucher.discount_type == Voucher.DiscountType.FREE_ACCESS:
        return subtotal, 0

    if voucher.discount_type == Voucher.DiscountType.PERCENT:
        pct = min(100, max(0, voucher.discount_value))
        discount = (subtotal * pct) // 100
        return discount, max(0, subtotal - discount)

    # FIXED_IDR
    discount = min(subtotal, voucher.discount_value)
    return discount, max(0, subtotal - discount)


def validate_voucher_for_package(code: str, package: TryoutPackage, *, lock: bool = False) -> Voucher:
    normalized = code.strip().upper()
    if not normalized:
        raise ValidationError({'voucher_code': 'Kode voucher wajib diisi.'})

    qs = Voucher.objects.select_for_update() if lock else Voucher.objects
    voucher = qs.filter(code=normalized).first()
    if voucher is None or not voucher.is_active:
        raise ValidationError({'voucher_code': 'Kode voucher tidak ditemukan atau sudah tidak aktif.'})

    if not voucher.is_within_validity():
        raise ValidationError({'voucher_code': 'Kode voucher belum berlaku atau sudah kedaluwarsa.'})

    if voucher.package_id and voucher.package_id != package.id:
        raise ValidationError({'voucher_code': 'Kode voucher tidak berlaku untuk paket ini.'})

    if voucher.max_uses > 0 and voucher.used_count >= voucher.max_uses:
        raise ValidationError({'voucher_code': 'Kuota pemakaian kode voucher sudah habis.'})

    return voucher


def preview_voucher(*, code: str, package: TryoutPackage) -> dict:
    voucher = validate_voucher_for_package(code, package, lock=False)
    discount_idr, total_idr = compute_voucher_discount(voucher, package)
    return {
        'code': voucher.code,
        'description': voucher.description,
        'discount_type': voucher.discount_type,
        'discount_value': voucher.discount_value,
        'subtotal_idr': package.price_idr,
        'discount_idr': discount_idr,
        'total_idr': total_idr,
    }


@transaction.atomic
def grant_package_access(order: Order) -> int:
    """Create or extend active ExamEnrollment rows for all exams included in the order's package."""
    now = timezone.now()
    duration_days = order.package.duration_days
    target_expiry = now + timedelta(days=duration_days) if duration_days > 0 else None

    granted = 0
    for exam in order.package.exams.filter(is_active=True):
        enrollment, created = ExamEnrollment.objects.select_for_update().get_or_create(
            exam=exam,
            user=order.user,
            defaults={
                'status': ExamEnrollment.Status.ACTIVE,
                'expires_at': target_expiry,
            },
        )
        if not created:
            enrollment.status = ExamEnrollment.Status.ACTIVE
            if target_expiry is None:
                enrollment.expires_at = None
            elif enrollment.expires_at is None or target_expiry > enrollment.expires_at:
                enrollment.expires_at = target_expiry
            enrollment.save(update_fields=['status', 'expires_at'])
        granted += 1
    return granted


@transaction.atomic
def create_order(*, user, package: TryoutPackage, voucher_code: str = '') -> Order:
    if not package.is_active:
        raise ValidationError({'package_id': 'Paket ini sedang tidak tersedia.'})

    voucher = None
    subtotal_idr = package.price_idr
    discount_idr = 0
    total_idr = subtotal_idr

    if voucher_code.strip():
        voucher = validate_voucher_for_package(voucher_code, package, lock=True)
        discount_idr, total_idr = compute_voucher_discount(voucher, package)

    invoice_number = _generate_invoice_number()
    while Order.objects.filter(invoice_number=invoice_number).exists():
        invoice_number = _generate_invoice_number()

    if total_idr == 0:
        order = Order.objects.create(
            invoice_number=invoice_number,
            user=user,
            package=package,
            voucher=voucher,
            status=Order.Status.PAID,
            subtotal_idr=subtotal_idr,
            discount_idr=discount_idr,
            total_idr=0,
            payment_provider=Order.PaymentProvider.FREE,
            paid_at=timezone.now(),
            payment_instructions={
                'mode': 'FREE_ACTIVATION',
                'message': 'Paket langsung aktif tanpa pembayaran.',
            },
        )
        if voucher is not None:
            Voucher.objects.filter(pk=voucher.pk).update(used_count=F('used_count') + 1)
        grant_package_access(order)
        return order

    provider = get_active_payment_provider()
    order = Order.objects.create(
        invoice_number=invoice_number,
        user=user,
        package=package,
        voucher=voucher,
        status=Order.Status.PENDING_PAYMENT,
        subtotal_idr=subtotal_idr,
        discount_idr=discount_idr,
        total_idr=total_idr,
        payment_provider=provider.provider_code,
        expires_at=timezone.now() + timedelta(hours=24),
    )

    try:
        payment_data = provider.create_payment(order)
    except PaymentProviderError as exc:
        raise ValidationError({'detail': str(exc)}) from exc

    order.payment_url = payment_data.get('payment_url', '')
    order.payment_reference = payment_data.get('payment_reference', '')
    order.payment_instructions = payment_data.get('payment_instructions', {})
    order.save(update_fields=['payment_url', 'payment_reference', 'payment_instructions', 'updated_at'])

    if voucher is not None:
        Voucher.objects.filter(pk=voucher.pk).update(used_count=F('used_count') + 1)

    return order


@transaction.atomic
def redeem_access_code(*, user, code: str, package_id: int | None = None) -> Order:
    """Direct 1-step redeem for FREE_ACCESS school/bimbel vouchers."""
    normalized = code.strip().upper()
    if not normalized:
        raise ValidationError({'code': 'Kode akses wajib diisi.'})

    voucher = Voucher.objects.select_for_update().select_related('package').filter(code=normalized).first()
    if voucher is None or not voucher.is_active:
        raise ValidationError({'code': 'Kode akses tidak ditemukan atau tidak aktif.'})
    if not voucher.is_within_validity():
        raise ValidationError({'code': 'Kode akses sudah kedaluwarsa atau belum berlaku.'})
    if voucher.discount_type != Voucher.DiscountType.FREE_ACCESS:
        raise ValidationError(
            {'code': 'Kode ini adalah voucher diskon. Gunakan pada halaman checkout paket.'}
        )
    if voucher.max_uses > 0 and voucher.used_count >= voucher.max_uses:
        raise ValidationError({'code': 'Kuota pemakaian kode akses sudah habis.'})

    package = voucher.package
    if package is None:
        if not package_id:
            raise ValidationError(
                {'package_id': 'Pilih paket yang ingin diklaim dengan kode akses ini.'}
            )
        package = TryoutPackage.objects.filter(pk=package_id, is_active=True).first()
        if package is None:
            raise ValidationError({'package_id': 'Paket tidak ditemukan atau tidak aktif.'})
    elif package_id and package.id != package_id:
        raise ValidationError({'code': 'Kode akses ini khusus untuk paket lain.'})

    return create_order(user=user, package=package, voucher_code=voucher.code)


@transaction.atomic
def submit_manual_transfer_confirmation(
    *,
    order: Order,
    user,
    payment_reference: str,
    customer_note: str = '',
) -> Order:
    locked = Order.objects.select_for_update().get(pk=order.pk)
    if locked.user_id != user.id:
        raise PermissionDenied('Anda tidak berhak mengubah pesanan ini.')
    if locked.status != Order.Status.PENDING_PAYMENT:
        raise ValidationError({'detail': 'Konfirmasi transfer hanya untuk pesanan yang menunggu pembayaran.'})

    locked.payment_reference = payment_reference.strip()
    locked.customer_note = customer_note.strip()
    locked.save(update_fields=['payment_reference', 'customer_note', 'updated_at'])
    return locked


@transaction.atomic
def approve_order_manually(*, order: Order, admin_user, admin_note: str = '') -> Order:
    locked = Order.objects.select_for_update().select_related('package', 'user').get(pk=order.pk)
    if locked.status == Order.Status.PAID:
        return locked
    if locked.status != Order.Status.PENDING_PAYMENT:
        raise ValidationError(
            {'detail': f'Order berstatus {locked.status} tidak dapat disetujui secara manual.'}
        )

    before_status = locked.status
    locked.status = Order.Status.PAID
    locked.paid_at = timezone.now()
    locked.approved_by = admin_user
    if admin_note.strip():
        locked.admin_note = admin_note.strip()
    locked.save(update_fields=['status', 'paid_at', 'approved_by', 'admin_note', 'updated_at'])
    grant_package_access(locked)
    record_audit_log(
        actor=admin_user,
        action=AuditLog.Action.ORDER_APPROVED,
        target_type='Order',
        target_id=locked.invoice_number,
        summary=f'Order {locked.invoice_number} disetujui secara manual',
        before_data={'status': before_status},
        after_data={
            'status': locked.status,
            'total_idr': locked.total_idr,
            'package_id': locked.package_id,
            'admin_note': locked.admin_note,
        },
    )
    return locked


@transaction.atomic
def cancel_order(*, order: Order, actor, admin_note: str = '') -> Order:
    locked = Order.objects.select_for_update().select_related('voucher').get(pk=order.pk)
    is_admin = is_admin_user(actor)
    if locked.user_id != actor.id and not is_admin:
        raise PermissionDenied('Anda tidak berhak membatalkan pesanan ini.')
    if locked.status != Order.Status.PENDING_PAYMENT:
        raise ValidationError({'detail': 'Hanya pesanan yang masih menunggu pembayaran yang dapat dibatalkan.'})

    before_status = locked.status
    locked.status = Order.Status.CANCELLED
    if admin_note.strip() and is_admin:
        locked.admin_note = admin_note.strip()
    locked.save(update_fields=['status', 'admin_note', 'updated_at'])

    if locked.voucher_id:
        voucher = Voucher.objects.select_for_update().filter(pk=locked.voucher_id).first()
        if voucher and voucher.used_count > 0:
            voucher.used_count -= 1
            voucher.save(update_fields=['used_count'])

    record_audit_log(
        actor=actor,
        action=AuditLog.Action.ORDER_CANCELLED,
        target_type='Order',
        target_id=locked.invoice_number,
        summary=f'Order {locked.invoice_number} dibatalkan',
        before_data={'status': before_status},
        after_data={
            'status': locked.status,
            'admin_note': locked.admin_note,
            'cancelled_by_admin': is_admin,
        },
    )
    return locked


@transaction.atomic
def refund_order(
    *,
    order: Order,
    admin_user,
    admin_note: str = '',
    revoke_access: bool = True,
) -> Order:
    """Transition a PAID order to REFUNDED and safely revoke unshared exam enrollments."""
    locked = (
        Order.objects
        .select_for_update()
        .select_related('package', 'user')
        .prefetch_related('package__exams')
        .get(pk=order.pk)
    )
    if locked.status != Order.Status.PAID:
        raise ValidationError(
            {'detail': f'Hanya order berstatus PAID yang dapat direfund (saat ini: {locked.status}).'}
        )

    before_status = locked.status
    locked.status = Order.Status.REFUNDED
    if admin_note.strip():
        locked.admin_note = admin_note.strip()
    locked.save(update_fields=['status', 'admin_note', 'updated_at'])

    revoked_exam_ids: list[int] = []
    if revoke_access:
        package_exam_ids = set(locked.package.exams.values_list('id', flat=True))
        if package_exam_ids:
            other_paid_exam_ids = set(
                Order.objects.filter(
                    user=locked.user,
                    status=Order.Status.PAID,
                )
                .exclude(pk=locked.pk)
                .values_list('package__exams__id', flat=True)
            )
            to_revoke = package_exam_ids - other_paid_exam_ids
            if to_revoke:
                ExamEnrollment.objects.filter(
                    user=locked.user,
                    exam_id__in=to_revoke,
                    status=ExamEnrollment.Status.ACTIVE,
                ).update(status=ExamEnrollment.Status.REVOKED)
                revoked_exam_ids = sorted(to_revoke)

    record_audit_log(
        actor=admin_user,
        action=AuditLog.Action.ORDER_REFUNDED,
        target_type='Order',
        target_id=locked.invoice_number,
        summary=f'Order {locked.invoice_number} direfund',
        before_data={'status': before_status},
        after_data={
            'status': locked.status,
            'total_idr': locked.total_idr,
            'admin_note': locked.admin_note,
            'revoke_access': revoke_access,
            'revoked_exam_ids': revoked_exam_ids,
        },
    )
    return locked


@transaction.atomic
def handle_midtrans_webhook(payload: dict) -> tuple[bool, Order | None]:
    """Verify signature, log webhook event, and idempotently update Order status."""
    provider = MidtransSnapProvider()
    signature_valid = provider.verify_webhook_signature(payload)

    invoice_number = str(payload.get('order_id', '')).strip()
    order = (
        Order.objects.select_for_update().select_related('package', 'user', 'voucher')
        .filter(invoice_number=invoice_number)
        .first()
        if invoice_number
        else None
    )

    event = PaymentWebhookEvent.objects.create(
        provider=Order.PaymentProvider.MIDTRANS,
        event_id=str(payload.get('transaction_id', ''))[:120],
        order=order,
        payload=payload,
        signature_valid=signature_valid,
        processed=False,
    )

    if not signature_valid or order is None:
        return signature_valid, order

    tx_status = str(payload.get('transaction_status', '')).lower()
    fraud_status = str(payload.get('fraud_status', 'accept')).lower()

    if tx_status in {'settlement', 'capture'} and fraud_status == 'accept':
        if order.status != Order.Status.PAID:
            order.status = Order.Status.PAID
            order.paid_at = timezone.now()
            order.payment_reference = str(payload.get('transaction_id', ''))[:120]
            order.save(update_fields=['status', 'paid_at', 'payment_reference', 'updated_at'])
            grant_package_access(order)
    elif tx_status in {'expire', 'cancel', 'deny'}:
        if order.status == Order.Status.PENDING_PAYMENT:
            order.status = (
                Order.Status.EXPIRED if tx_status == 'expire' else Order.Status.CANCELLED
            )
            order.save(update_fields=['status', 'updated_at'])
            if order.voucher_id:
                voucher = Voucher.objects.select_for_update().filter(pk=order.voucher_id).first()
                if voucher and voucher.used_count > 0:
                    voucher.used_count -= 1
                    voucher.save(update_fields=['used_count'])

    event.processed = True
    event.save(update_fields=['processed'])
    return True, order
