"""Learning Gain analytics (Pre-Test vs Post-Test), CSV export & InternalCertificate service (Task 3.5)."""

from __future__ import annotations

import csv
import io
from decimal import Decimal

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from attempts.export_service import _format_local_dt, _sanitize_csv_cell

from .models import (
    INTERNAL_CERTIFICATE_DEFAULT_DISCLAIMER,
    InternalCertificate,
    TrainingEnrollment,
    TrainingProgram,
)
from .services import TrainingError, build_enrollment_progress_map


def _participant_display_name(user) -> str:
    profile = getattr(user, 'profile', None)
    if profile and profile.full_name:
        return profile.full_name
    return user.get_full_name().strip() or user.username


def _compute_normalized_gain_pct(pre_pct: float | None, post_pct: float | None) -> float | None:
    """Compute Hake's normalized learning gain percentage: (post - pre) / (100 - pre) * 100."""
    if pre_pct is None or post_pct is None:
        return None
    denom = 100.0 - pre_pct
    if denom <= 0.0:
        return None
    return round(((post_pct - pre_pct) / denom) * 100.0, 1)


def evaluate_certificate_eligibility(
    program: TrainingProgram,
    progress: dict,
) -> tuple[bool, list[str]]:
    """Determine whether an enrollment meets completion requirements for an internal certificate."""
    reasons: list[str] = []
    post_info = progress.get('post_test')

    if program.post_test_exam_id:
        if not post_info or post_info.get('percentage') is None:
            reasons.append('Post-test program belum diselesaikan.')
        elif post_info.get('meets_threshold') is not True:
            reasons.append(
                f'Skor post-test ({post_info["percentage"]:.1f}%) belum mencapai '
                f'ambang ketuntasan ({float(program.passing_percentage):.1f}%).'
            )

    completed_req = int(progress.get('completed_required_modules', 0))
    total_req = int(progress.get('total_required_cbt_modules', 0))
    if total_req > 0 and completed_req < total_req:
        reasons.append(
            f'Modul CBT wajib belum seluruhnya tuntas ({completed_req}/{total_req}).'
        )

    return len(reasons) == 0, reasons


def build_program_learning_gain_report(
    program: TrainingProgram,
    *,
    class_group_id: int | None = None,
    enrollment_status: str | None = None,
    search: str | None = None,
) -> dict:
    """Compute Pre-Test vs Post-Test Learning Gain analytics and certificate eligibility in O(1) SQL."""
    qs = (
        TrainingEnrollment.objects
        .filter(organization_id=program.organization_id, program=program)
        .select_related(
            'user',
            'user__profile',
            'class_group',
            'program',
            'program__pre_test_exam',
            'program__post_test_exam',
        )
        .order_by('-enrolled_at', '-id')
    )
    if class_group_id is not None:
        qs = qs.filter(class_group_id=class_group_id)
    if enrollment_status:
        qs = qs.filter(status=enrollment_status.strip().upper())
    if search:
        term = search.strip()
        if term:
            qs = qs.filter(
                Q(user__username__icontains=term)
                | Q(user__email__icontains=term)
                | Q(user__profile__full_name__icontains=term)
                | Q(participant_level__icontains=term)
            )

    enrollments = list(qs)
    progress_map = build_enrollment_progress_map(enrollments)

    active_certs_by_enr: dict[int, InternalCertificate] = {
        cert.enrollment_id: cert
        for cert in InternalCertificate.objects.filter(
            program=program,
            status=InternalCertificate.Status.ACTIVE,
        ).order_by('-issued_at', '-id')
    }

    pre_scores: list[float] = []
    post_scores: list[float] = []
    abs_gains: list[float] = []
    norm_gains: list[float] = []
    improved_count = 0
    passed_post_count = 0
    certs_issued_count = 0

    participants: list[dict] = []
    for enr in enrollments:
        prog_info = progress_map.get(enr.id, {})
        pre_info = prog_info.get('pre_test')
        post_info = prog_info.get('post_test')

        pre_pct = pre_info['percentage'] if pre_info else None
        post_pct = post_info['percentage'] if post_info else None
        abs_gain = prog_info.get('score_delta_percentage')
        norm_gain = _compute_normalized_gain_pct(pre_pct, post_pct)
        passed_post = post_info['meets_threshold'] if post_info else None

        eligible, reasons = evaluate_certificate_eligibility(program, prog_info)
        active_cert = active_certs_by_enr.get(enr.id)

        if pre_pct is not None:
            pre_scores.append(pre_pct)
        if post_pct is not None:
            post_scores.append(post_pct)
        if abs_gain is not None:
            abs_gains.append(abs_gain)
            if abs_gain > 0:
                improved_count += 1
        if norm_gain is not None:
            norm_gains.append(norm_gain)
        if passed_post is True:
            passed_post_count += 1
        if active_cert is not None:
            certs_issued_count += 1

        participants.append({
            'enrollment_id': enr.id,
            'user_id': enr.user_id,
            'username': enr.user.username,
            'full_name': _participant_display_name(enr.user),
            'email': enr.user.email,
            'class_group_name': enr.class_group.name if enr.class_group_id else None,
            'participant_level': enr.participant_level,
            'enrollment_status': enr.status,
            'enrollment_status_label': enr.get_status_display(),
            'pre_test_percentage': pre_pct,
            'post_test_percentage': post_pct,
            'absolute_gain': abs_gain,
            'normalized_gain_percentage': norm_gain,
            'passed_post_test': passed_post,
            'completed_required_modules': int(prog_info.get('completed_required_modules', 0)),
            'total_required_cbt_modules': int(prog_info.get('total_required_cbt_modules', 0)),
            'certificate_eligible': eligible,
            'ineligibility_reasons': reasons,
            'active_certificate_id': active_cert.id if active_cert else None,
            'active_certificate_code': active_cert.certificate_code if active_cert else None,
        })

    # Sort by post_test_percentage desc, then absolute_gain desc
    participants.sort(
        key=lambda r: (
            r['post_test_percentage'] is None,
            -(r['post_test_percentage'] or 0.0),
            r['absolute_gain'] is None,
            -(r['absolute_gain'] or 0.0),
            r['enrollment_id'],
        )
    )

    pass_rate = (
        round((passed_post_count / len(post_scores)) * 100.0, 1)
        if post_scores
        else None
    )

    return {
        'program': {
            'id': program.id,
            'code': program.code,
            'title': program.title,
            'category_label': program.category_label,
            'level_label': program.level_label,
            'status': program.status,
            'status_label': program.get_status_display(),
            'passing_percentage': float(program.passing_percentage),
            'has_pre_test': bool(program.pre_test_exam_id),
            'has_post_test': bool(program.post_test_exam_id),
        },
        'summary': {
            'total_enrollments': len(participants),
            'pre_test_completed_count': len(pre_scores),
            'post_test_completed_count': len(post_scores),
            'paired_count': len(abs_gains),
            'average_pre_test_percentage': (
                round(sum(pre_scores) / len(pre_scores), 1) if pre_scores else None
            ),
            'average_post_test_percentage': (
                round(sum(post_scores) / len(post_scores), 1) if post_scores else None
            ),
            'average_absolute_gain': (
                round(sum(abs_gains) / len(abs_gains), 1) if abs_gains else None
            ),
            'average_normalized_gain_percentage': (
                round(sum(norm_gains) / len(norm_gains), 1) if norm_gains else None
            ),
            'improved_count': improved_count,
            'passed_post_test_count': passed_post_count,
            'pass_rate_percentage': pass_rate,
            'certificates_issued_count': certs_issued_count,
        },
        'participants': participants,
        'disclaimer': INTERNAL_CERTIFICATE_DEFAULT_DISCLAIMER,
    }


def build_program_learning_gain_csv(
    program: TrainingProgram,
    *,
    class_group_id: int | None = None,
    enrollment_status: str | None = None,
    search: str | None = None,
) -> str:
    """Export Learning Gain analytics as Excel-friendly UTF-8 BOM CSV."""
    report = build_program_learning_gain_report(
        program,
        class_group_id=class_group_id,
        enrollment_status=enrollment_status,
        search=search,
    )
    headers = [
        'No',
        'Username',
        'Nama Lengkap',
        'Email',
        'Kelas / Batch',
        'Level Peserta',
        'Status Pelatihan',
        'Pre-Test (%)',
        'Post-Test (%)',
        'Learning Gain / Delta (%)',
        'Normalized Gain (%)',
        'Lulus Ambang Post-Test',
        'Modul Wajib Tuntas',
        'Layak Sertifikat Internal',
        'Kode Sertifikat Internal',
        'Catatan Kepatuhan',
    ]

    buffer = io.StringIO()
    buffer.write('\ufeff')
    writer = csv.writer(buffer)
    writer.writerow(headers)

    for idx, row in enumerate(report['participants'], start=1):
        if row['passed_post_test'] is True:
            pass_label = 'YA'
        elif row['passed_post_test'] is False:
            pass_label = 'BELUM'
        else:
            pass_label = '-'

        writer.writerow([
            idx,
            _sanitize_csv_cell(row['username']),
            _sanitize_csv_cell(row['full_name']),
            _sanitize_csv_cell(row['email']),
            _sanitize_csv_cell(row['class_group_name'] or ''),
            _sanitize_csv_cell(row['participant_level']),
            _sanitize_csv_cell(row['enrollment_status_label']),
            f'{row["pre_test_percentage"]:.1f}' if row['pre_test_percentage'] is not None else '',
            f'{row["post_test_percentage"]:.1f}' if row['post_test_percentage'] is not None else '',
            f'{row["absolute_gain"]:+.1f}' if row['absolute_gain'] is not None else '',
            (
                f'{row["normalized_gain_percentage"]:.1f}'
                if row['normalized_gain_percentage'] is not None
                else ''
            ),
            pass_label,
            f'{row["completed_required_modules"]}/{row["total_required_cbt_modules"]}',
            'YA' if row['certificate_eligible'] else 'BELUM',
            _sanitize_csv_cell(row['active_certificate_code'] or ''),
            _sanitize_csv_cell(INTERNAL_CERTIFICATE_DEFAULT_DISCLAIMER),
        ])

    return buffer.getvalue()


@transaction.atomic
def issue_internal_certificates(
    program: TrainingProgram,
    *,
    enrollment_ids: list[int],
    signatory_name: str = '',
    signatory_title: str = '',
    disclaimer_text: str = '',
    force: bool = False,
    actor=None,
    request=None,
) -> dict:
    """Issue non-official internal certificates for one or more TrainingEnrollments."""
    unique_ids = list(dict.fromkeys(enrollment_ids))
    if not unique_ids:
        raise TrainingError('Minimal satu enrollment_id wajib dipilih.')

    enrollments = list(
        TrainingEnrollment.objects
        .filter(
            id__in=unique_ids,
            organization_id=program.organization_id,
            program=program,
        )
        .select_related(
            'user',
            'user__profile',
            'organization',
            'program',
            'program__pre_test_exam',
            'program__post_test_exam',
        )
    )
    enr_by_id = {e.id: e for e in enrollments}
    missing = [eid for eid in unique_ids if eid not in enr_by_id]
    if missing:
        raise TrainingError(f'Enrollment berikut tidak ditemukan pada program ini: {missing}.')

    progress_map = build_enrollment_progress_map(enrollments)
    existing_active = set(
        InternalCertificate.objects
        .filter(
            enrollment_id__in=unique_ids,
            status=InternalCertificate.Status.ACTIVE,
        )
        .values_list('enrollment_id', flat=True)
    )

    now = timezone.now()
    issued: list[InternalCertificate] = []
    skipped_count = 0
    errors: list[dict] = []

    sig_name = (signatory_name or '').strip()[:150]
    sig_title = (signatory_title or '').strip()[:150]
    disc_text = (disclaimer_text or '').strip() or INTERNAL_CERTIFICATE_DEFAULT_DISCLAIMER

    for eid in unique_ids:
        enr = enr_by_id[eid]
        if eid in existing_active:
            skipped_count += 1
            continue

        prog_info = progress_map.get(eid, {})
        eligible, reasons = evaluate_certificate_eligibility(program, prog_info)
        if not eligible and not force:
            errors.append({
                'enrollment_id': eid,
                'message': ' '.join(reasons),
            })
            continue

        pre_info = prog_info.get('pre_test')
        post_info = prog_info.get('post_test')
        pre_pct = pre_info['percentage'] if pre_info else None
        post_pct = post_info['percentage'] if post_info else None
        delta_pct = prog_info.get('score_delta_percentage')

        cert = InternalCertificate.objects.create(
            organization=program.organization,
            program=program,
            enrollment=enr,
            user=enr.user,
            recipient_name=_participant_display_name(enr.user),
            organization_name=program.organization.name,
            program_code=program.code,
            program_title=program.title,
            category_label=program.category_label,
            level_label=enr.participant_level or program.level_label,
            pre_test_percentage=(
                Decimal(str(pre_pct)) if pre_pct is not None else None
            ),
            post_test_percentage=(
                Decimal(str(post_pct)) if post_pct is not None else None
            ),
            learning_gain_delta=(
                Decimal(str(delta_pct)) if delta_pct is not None else None
            ),
            signatory_name=sig_name,
            signatory_title=sig_title,
            disclaimer_text=disc_text,
            issued_by=actor,
            issued_at=now,
        )

        if enr.status != TrainingEnrollment.Status.COMPLETED:
            enr.status = TrainingEnrollment.Status.COMPLETED
            if enr.completed_at is None:
                enr.completed_at = now
            enr.save(update_fields=['status', 'completed_at', 'updated_at'])

        record_audit_log(
            actor=actor,
            action=AuditLog.Action.CERTIFICATE_ISSUED,
            target_type='InternalCertificate',
            target_id=cert.pk,
            summary=(
                f'Sertifikat internal {cert.certificate_code} diterbitkan untuk '
                f'enrollment #{enr.pk} ({program.code})'
            ),
            after_data={
                'organization_id': program.organization_id,
                'program_id': program.id,
                'enrollment_id': enr.id,
                'certificate_code': cert.certificate_code,
                'forced_override': bool(force and not eligible),
            },
            request=request,
        )
        issued.append(cert)

    if not issued and errors:
        raise TrainingError(errors[0]['message'])

    return {
        'issued_count': len(issued),
        'skipped_count': skipped_count,
        'failed_count': len(errors),
        'certificates': issued,
        'errors': errors,
    }


@transaction.atomic
def revoke_internal_certificate(
    certificate: InternalCertificate,
    *,
    reason: str = '',
    actor=None,
    request=None,
) -> InternalCertificate:
    if certificate.status == InternalCertificate.Status.REVOKED:
        raise TrainingError('Sertifikat internal ini sudah berstatus dicabut (REVOKED).')

    now = timezone.now()
    certificate.status = InternalCertificate.Status.REVOKED
    certificate.revoked_at = now
    certificate.revoked_reason = (reason or '').strip()
    certificate.save(update_fields=['status', 'revoked_at', 'revoked_reason', 'updated_at'])

    record_audit_log(
        actor=actor,
        action=AuditLog.Action.CERTIFICATE_REVOKED,
        target_type='InternalCertificate',
        target_id=certificate.pk,
        summary=f'Sertifikat internal {certificate.certificate_code} dicabut',
        before_data={'status': InternalCertificate.Status.ACTIVE},
        after_data={
            'status': certificate.status,
            'revoked_at': _format_local_dt(now),
            'reason': certificate.revoked_reason,
        },
        request=request,
    )
    return certificate
