"""Admin operational services: batch B2B school voucher generator & executive analytics."""

from __future__ import annotations

import secrets
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.db import transaction
from django.db.models import Avg, Count, Q, Sum
from rest_framework.exceptions import ValidationError

from accounts.models import ParticipantProfile
from attempts.models import Attempt, AttemptScore
from exams.models import Exam

from .models import Order, TryoutPackage, Voucher

User = get_user_model()


@transaction.atomic
def generate_voucher_batch(
    *,
    prefix: str,
    quantity: int,
    discount_type: str,
    discount_value: int,
    package: TryoutPackage | None,
    max_uses_per_code: int,
    valid_until=None,
    description: str = '',
    created_by=None,
) -> list[Voucher]:
    clean_prefix = ''.join(ch for ch in prefix.upper() if ch.isalnum() or ch in ('-', '_')).strip('-_')
    if not clean_prefix:
        raise ValidationError({'prefix': 'Prefix kode voucher wajib mengandung huruf atau angka.'})
    if quantity < 1 or quantity > 500:
        raise ValidationError({'quantity': 'Jumlah kode per batch harus antara 1 sampai 500.'})

    generated_codes: set[str] = set()
    existing_codes = set(
        Voucher.objects.filter(code__startswith=f'{clean_prefix}-').values_list('code', flat=True)
    )

    attempts = 0
    max_attempts = quantity * 10
    while len(generated_codes) < quantity and attempts < max_attempts:
        attempts += 1
        suffix = secrets.token_hex(3).upper()
        candidate = f'{clean_prefix}-{suffix}'[:50]
        if candidate not in existing_codes and candidate not in generated_codes:
            generated_codes.add(candidate)

    vouchers = [
        Voucher(
            code=code,
            description=description.strip() or f'Batch {clean_prefix}',
            discount_type=discount_type,
            discount_value=100 if discount_type == Voucher.DiscountType.FREE_ACCESS else discount_value,
            package=package,
            max_uses=max_uses_per_code,
            valid_until=valid_until,
            is_active=True,
            created_by=created_by,
        )
        for code in sorted(generated_codes)
    ]
    return Voucher.objects.bulk_create(vouchers)


def build_admin_analytics() -> dict:
    # 1. Users & Participant Profiles
    total_users = User.objects.filter(is_active=True).count()
    profiles_qs = ParticipantProfile.objects.filter(user__is_active=True)
    participants_count = profiles_qs.count()
    verified_emails_count = profiles_qs.filter(email_verified=True).count()

    by_target = list(
        profiles_qs.values('target_assessment')
        .annotate(count=Count('id'))
        .order_by('-count')
    )
    top_provinces = [
        {'province': row['province'], 'count': row['count']}
        for row in (
            profiles_qs.exclude(province='')
            .values('province')
            .annotate(count=Count('id'))
            .order_by('-count')[:10]
        )
    ]

    # 2. Revenue & Orders
    paid_orders = Order.objects.filter(status=Order.Status.PAID)
    paid_orders_count = paid_orders.filter(total_idr__gt=0).count()
    free_activations_count = paid_orders.filter(total_idr=0).count()
    pending_orders_count = Order.objects.filter(status=Order.Status.PENDING_PAYMENT).count()
    total_revenue_idr = paid_orders.aggregate(total=Sum('total_idr'))['total'] or 0

    # 3. Assessments & Proctoring Integrity
    active_exams_count = Exam.objects.filter(is_active=True).count()
    total_attempts = Attempt.objects.count()
    completed_attempts = Attempt.objects.filter(
        status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED]
    ).count()
    flagged_attempts_count = Attempt.objects.filter(violation_count__gt=0).count()

    score_agg = AttemptScore.objects.aggregate(
        avg_pct=Avg('percentage'),
        passed_count=Count('id', filter=Q(is_passed=True)),
        graded_pass_total=Count('id', filter=Q(is_passed__isnull=False)),
    )
    avg_percentage = round(float(score_agg['avg_pct'] or Decimal('0')), 2)
    graded_total = score_agg['graded_pass_total'] or 0
    pass_rate_percentage = (
        round((score_agg['passed_count'] / graded_total) * 100, 2) if graded_total > 0 else None
    )

    top_exams = [
        {
            'exam_id': row.id,
            'title': row.title,
            'attempt_count': row.attempt_count,
            'avg_percentage': round(float(row.avg_pct), 2) if row.avg_pct is not None else None,
        }
        for row in (
            Exam.objects.filter(is_active=True)
            .annotate(
                attempt_count=Count('attempts'),
                avg_pct=Avg('attempts__score_summary__percentage'),
            )
            .order_by('-attempt_count', 'id')[:8]
        )
    ]

    return {
        'users': {
            'total_users': total_users,
            'participants_count': participants_count,
            'verified_emails_count': verified_emails_count,
            'by_target_assessment': [
                {'target': row['target_assessment'], 'count': row['count']} for row in by_target
            ],
            'top_provinces': top_provinces,
        },
        'revenue': {
            'total_revenue_idr': total_revenue_idr,
            'paid_orders_count': paid_orders_count,
            'pending_orders_count': pending_orders_count,
            'free_activations_count': free_activations_count,
        },
        'assessments': {
            'active_exams_count': active_exams_count,
            'total_attempts': total_attempts,
            'completed_attempts': completed_attempts,
            'avg_percentage': avg_percentage,
            'pass_rate_percentage': pass_rate_percentage,
            'flagged_attempts_count': flagged_attempts_count,
            'top_exams': top_exams,
        },
    }
