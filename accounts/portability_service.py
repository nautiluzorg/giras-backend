"""UU No. 27 Tahun 2022 (UU PDP) personal data portability export service."""

from __future__ import annotations

from django.utils import timezone

from accounts.audit import record_audit_log
from accounts.models import AuditLog, ParticipantProfile
from attempts.models import Attempt
from billing.models import Order, UserSubscription
from organizations.models import OrganizationMember
from readiness.models import ParticipantReadinessEntry
from training.models import InternalCertificate


def build_personal_data_export(user, *, ip_address: str | None = None) -> dict:
    """Compile a structured JSON export of the authenticated user's personal data (no secrets)."""
    profile = ParticipantProfile.objects.filter(user=user).select_related(
        'education_level', 'target_exam_category'
    ).first()

    org_memberships = list(
        OrganizationMember.objects
        .filter(user=user)
        .select_related('organization', 'branch')
        .order_by('id')
    )
    attempts = list(
        Attempt.objects
        .filter(participant=user)
        .select_related('exam', 'score_summary')
        .prefetch_related('dimension_profiles')
        .order_by('-started_at')
    )
    orders = list(
        Order.objects
        .filter(user=user)
        .select_related('package')
        .order_by('-created_at')
    )
    subscriptions = list(
        UserSubscription.objects
        .filter(user=user)
        .select_related('plan')
        .order_by('-created_at')
    )
    readiness_entries = list(
        ParticipantReadinessEntry.objects
        .filter(participant=user)
        .select_related('metric', 'metric__track')
        .order_by('-recorded_date')
    )
    certificates = list(
        InternalCertificate.objects
        .filter(enrollment__user=user)
        .select_related('organization', 'program')
        .order_by('-issued_at')
    )

    payload = {
        'export_metadata': {
            'exported_at': timezone.now().isoformat(),
            'regulation_reference': 'UU No. 27 Tahun 2022 tentang Pelindungan Data Pribadi (Hak Portabilitas Data)',
            'user_id': user.id,
        },
        'account': {
            'username': user.username,
            'email': user.email,
            'first_name': user.first_name,
            'last_name': user.last_name,
            'date_joined': user.date_joined.isoformat() if user.date_joined else None,
            'last_login': user.last_login.isoformat() if user.last_login else None,
        },
        'profile': (
            {
                'full_name': profile.full_name,
                'avatar_url': profile.avatar_url or None,
                'phone_number': profile.phone_number,
                'target_assessment': profile.target_assessment,
                'education_level': profile.education_level.code if profile.education_level_id else None,
                'target_exam_category': (
                    profile.target_exam_category.code if profile.target_exam_category_id else None
                ),
                'institution_name': profile.institution_name,
                'province': profile.province,
                'city': profile.city,
                'allow_public_ranking': profile.allow_public_ranking,
                'email_verified_at': (
                    profile.email_verified_at.isoformat() if profile.email_verified_at else None
                ),
                'privacy_consent_accepted_at': (
                    profile.privacy_consent_accepted_at.isoformat()
                    if profile.privacy_consent_accepted_at
                    else None
                ),
                'privacy_policy_version': profile.privacy_policy_version,
            }
            if profile
            else None
        ),
        'organization_memberships': [
            {
                'organization_code': m.organization.code,
                'organization_name': m.organization.name,
                'branch_name': m.branch.name if m.branch_id else None,
                'role': m.role,
                'member_number': m.member_number,
                'is_active': m.is_active,
                'joined_at': m.joined_at.isoformat() if m.joined_at else None,
            }
            for m in org_memberships
        ],
        'attempts': [
            {
                'attempt_id': a.id,
                'exam_title': a.exam.title,
                'status': a.status,
                'started_at': a.started_at.isoformat() if a.started_at else None,
                'finished_at': a.finished_at.isoformat() if a.finished_at else None,
                'score': (
                    {
                        'total_score': str(a.score_summary.total_score),
                        'max_score': str(a.score_summary.max_score),
                        'percentage': str(a.score_summary.percentage),
                        'scaled_score': (
                            str(a.score_summary.scaled_score)
                            if a.score_summary.scaled_score is not None
                            else None
                        ),
                        'is_passed': a.score_summary.is_passed,
                    }
                    if hasattr(a, 'score_summary')
                    else None
                ),
                'dimension_profiles': [
                    {
                        'code': dp.dimension_code_snapshot,
                        'name': dp.dimension_name_snapshot,
                        'percentage': str(dp.percentage),
                        'band_label': dp.band_label,
                    }
                    for dp in a.dimension_profiles.all()
                ],
            }
            for a in attempts
        ],
        'orders': [
            {
                'invoice_number': o.invoice_number,
                'package_title': o.package.title,
                'status': o.status,
                'total_idr': o.total_idr,
                'payment_provider': o.payment_provider,
                'paid_at': o.paid_at.isoformat() if o.paid_at else None,
                'created_at': o.created_at.isoformat(),
            }
            for o in orders
        ],
        'b2c_subscriptions': [
            {
                'invoice_number': s.invoice_number,
                'plan_code': s.plan.code,
                'plan_name': s.plan.name,
                'status': s.status,
                'total_idr': s.total_idr,
                'starts_at': s.starts_at.isoformat() if s.starts_at else None,
                'ends_at': s.ends_at.isoformat() if s.ends_at else None,
            }
            for s in subscriptions
        ],
        'readiness_entries': [
            {
                'track_slug': e.metric.track.slug,
                'metric_code': e.metric.code,
                'recorded_date': e.recorded_date.isoformat(),
                'period_label': e.period_label,
                'numeric_value': str(e.numeric_value) if e.numeric_value is not None else None,
                'is_completed': e.is_completed,
                'notes': e.notes,
            }
            for e in readiness_entries
        ],
        'internal_certificates': [
            {
                'certificate_code': c.certificate_code,
                'organization_name': c.organization.name,
                'program_title': c.program_title_snapshot,
                'status': c.status,
                'is_official_certification': False,
                'issued_at': c.issued_at.isoformat(),
            }
            for c in certificates
        ],
    }

    record_audit_log(
        actor=user,
        action=AuditLog.Action.PERSONAL_DATA_EXPORTED,
        target_type='User',
        target_id=str(user.id),
        summary=f'Peserta {user.username} mengekspor salinan data pribadi (UU PDP)',
        ip_address=ip_address,
    )
    return payload
