"""B2B Institutional Subscription & Quota Enforcement Service (Task 2.7)."""

from __future__ import annotations

from django.db.models import Q
from django.utils import timezone

from exams.models import Exam
from organizations.models import Organization, OrganizationMember
from organizations.permissions import ORG_STAFF_ROLES

from .models import OrganizationSubscription


class SubscriptionQuotaError(ValueError):
    """Raised when an institutional action violates active subscription limits."""


def get_active_org_subscription(
    organization: Organization,
    *,
    now=None,
) -> OrganizationSubscription | None:
    """Return the latest currently-valid ACTIVE/TRIAL subscription for an organization."""
    now = now or timezone.now()
    return (
        OrganizationSubscription.objects
        .select_related('plan')
        .filter(
            organization=organization,
            status__in=[
                OrganizationSubscription.Status.ACTIVE,
                OrganizationSubscription.Status.TRIAL,
            ],
            starts_at__lte=now,
        )
        .filter(Q(ends_at__isnull=True) | Q(ends_at__gte=now))
        .order_by('-starts_at', '-id')
        .first()
    )


def get_org_quota_status(organization: Organization, *, now=None) -> dict:
    """Compute real-time seat, staff, exam usage and entitlement flags for an organization."""
    now = now or timezone.now()
    active_sub = get_active_org_subscription(organization, now=now)
    has_any_subscription = OrganizationSubscription.objects.filter(
        organization=organization
    ).exists()

    active_participants_used = OrganizationMember.objects.filter(
        organization=organization,
        is_active=True,
        role=OrganizationMember.Role.STUDENT,
    ).count()
    active_staff_used = OrganizationMember.objects.filter(
        organization=organization,
        is_active=True,
        role__in=ORG_STAFF_ROLES,
    ).count()
    exams_used = Exam.objects.filter(
        organization=organization,
        is_active=True,
    ).count()

    if active_sub is not None:
        max_participants = active_sub.effective_max_participants
        max_staff = active_sub.effective_max_staff
        max_exams = active_sub.effective_max_exams
        storage_quota_mb = active_sub.plan.storage_quota_mb
        can_use_platform_bank = active_sub.plan.can_use_platform_bank
    else:
        settings_dict = organization.settings if isinstance(organization.settings, dict) else {}
        max_participants = 0
        max_staff = 0
        max_exams = 0
        storage_quota_mb = 0
        can_use_platform_bank = (
            False
            if has_any_subscription
            else bool(settings_dict.get('can_use_platform_bank', True))
        )

    seat_ratio = (
        round((active_participants_used / max_participants) * 100.0, 1)
        if max_participants > 0
        else 0.0
    )
    warning_threshold_reached = bool(
        (max_participants > 0 and active_participants_used / max_participants >= 0.8)
        or (max_staff > 0 and active_staff_used / max_staff >= 0.8)
        or (max_exams > 0 and exams_used / max_exams >= 0.8)
    )

    return {
        'has_active_subscription': active_sub is not None,
        'has_expired_subscription': has_any_subscription and active_sub is None,
        'active_participants_used': active_participants_used,
        'max_active_participants': max_participants,
        'active_staff_used': active_staff_used,
        'max_staff_admins': max_staff,
        'exams_used': exams_used,
        'max_exams': max_exams,
        'storage_quota_mb': storage_quota_mb,
        'can_use_platform_bank': can_use_platform_bank,
        'seat_utilization_percentage': seat_ratio,
        'warning_threshold_reached': warning_threshold_reached,
    }


def check_org_member_quota(
    organization: Organization,
    *,
    role: str,
    additional_count: int = 1,
) -> None:
    """Enforce participant/staff seat limits when the organization has a subscription record."""
    if additional_count <= 0:
        return
    has_any_subscription = OrganizationSubscription.objects.filter(
        organization=organization
    ).exists()
    if not has_any_subscription:
        return

    active_sub = get_active_org_subscription(organization)
    if active_sub is None:
        raise SubscriptionQuotaError(
            'Langganan organisasi tidak aktif atau sudah kedaluwarsa. '
            'Hubungi admin platform untuk memperpanjang langganan.'
        )

    if role == OrganizationMember.Role.STUDENT:
        limit = active_sub.effective_max_participants
        if limit > 0:
            current = OrganizationMember.objects.filter(
                organization=organization,
                is_active=True,
                role=OrganizationMember.Role.STUDENT,
            ).count()
            if current + additional_count > limit:
                raise SubscriptionQuotaError(
                    f'Kuota peserta aktif paket {active_sub.plan.name} tercapai '
                    f'({current}/{limit}). Upgrade paket atau minta penambahan kuota seat.'
                )
    elif role in ORG_STAFF_ROLES:
        limit = active_sub.effective_max_staff
        if limit > 0:
            current = OrganizationMember.objects.filter(
                organization=organization,
                is_active=True,
                role__in=ORG_STAFF_ROLES,
            ).count()
            if current + additional_count > limit:
                raise SubscriptionQuotaError(
                    f'Kuota staf/admin aktif paket {active_sub.plan.name} tercapai '
                    f'({current}/{limit}). Upgrade paket untuk menambah akun pengajar/admin.'
                )


def check_org_exam_quota(organization: Organization, *, additional_count: int = 1) -> None:
    """Enforce active exam limits when the organization has a subscription record."""
    if additional_count <= 0:
        return
    has_any_subscription = OrganizationSubscription.objects.filter(
        organization=organization
    ).exists()
    if not has_any_subscription:
        return

    active_sub = get_active_org_subscription(organization)
    if active_sub is None:
        raise SubscriptionQuotaError(
            'Langganan organisasi tidak aktif atau sudah kedaluwarsa.'
        )

    limit = active_sub.effective_max_exams
    if limit > 0:
        current = Exam.objects.filter(organization=organization, is_active=True).count()
        if current + additional_count > limit:
            raise SubscriptionQuotaError(
                f'Kuota ujian aktif paket {active_sub.plan.name} tercapai ({current}/{limit}).'
            )
