"""Excel-friendly CSV export service for exam participant score recaps."""

from __future__ import annotations

import csv
import io

from django.contrib.auth import get_user_model
from django.utils import timezone

from exams.models import AssessmentSectionSnapshot, Exam

from .models import Attempt

User = get_user_model()


def _sanitize_csv_cell(value) -> str:
    """Prevent spreadsheet formula injection when opened in Microsoft Excel."""
    if value is None:
        return ''
    text = str(value)
    if text and text[0] in ('=', '+', '-', '@'):
        return f"'{text}"
    return text


def _format_local_dt(dt) -> str:
    if not dt:
        return ''
    return timezone.localtime(dt).strftime('%Y-%m-%d %H:%M:%S')


def build_exam_scores_csv(*, exam: Exam, revision_id: int | None = None) -> str:
    """Generate a UTF-8 BOM CSV recap of all finished attempts for an exam."""
    attempts_qs = (
        Attempt.objects.filter(
            exam=exam,
            status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
        )
        .select_related('score_summary', 'assessment_revision')
        .prefetch_related('section_scores__section')
    )
    if revision_id:
        attempts_qs = attempts_qs.filter(assessment_revision_id=revision_id)

    attempts = list(attempts_qs)
    attempts.sort(
        key=lambda a: (
            -(a.score_summary.total_score if hasattr(a, 'score_summary') else 0),
            -(a.score_summary.percentage if hasattr(a, 'score_summary') else 0),
            a.finished_at or a.started_at,
        )
    )

    participant_ids = {a.participant_id for a in attempts if a.participant_id}
    users_by_id = {
        u.id: u
        for u in User.objects.filter(id__in=participant_ids).select_related('profile')
    }

    # Collect ordered subtest section codes across the relevant revisions
    revision_ids = {a.assessment_revision_id for a in attempts if a.assessment_revision_id}
    section_codes: list[str] = []
    seen_codes: set[str] = set()
    for code in (
        AssessmentSectionSnapshot.objects.filter(revision_id__in=revision_ids)
        .order_by('section_order', 'code')
        .values_list('code', flat=True)
    ):
        if code not in seen_codes:
            seen_codes.add(code)
            section_codes.append(code)

    headers = [
        'Peringkat',
        'Attempt ID',
        'Username',
        'Nama Lengkap',
        'Email',
        'Instansi / Sekolah',
        'Provinsi',
        'Kota',
        'Status',
        'Waktu Mulai',
        'Waktu Selesai',
        'Total Skor',
        'Skor Maks',
        'Persentase (%)',
        'Status Kelulusan',
        'Pelanggaran Integritas',
        *[f'Skor {code}' for code in section_codes],
    ]

    buffer = io.StringIO()
    buffer.write('\ufeff')
    writer = csv.writer(buffer)
    writer.writerow(headers)

    for rank, attempt in enumerate(attempts, start=1):
        user = users_by_id.get(attempt.participant_id)
        profile = getattr(user, 'profile', None) if user else None
        score = getattr(attempt, 'score_summary', None)

        section_map = {
            sec.section.code: f'{sec.total_score:.2f}'
            for sec in attempt.section_scores.all()
        }

        if score is None:
            passed_label = '-'
            total_score = ''
            max_score = ''
            percentage = ''
        else:
            if score.is_passed is True:
                passed_label = 'LULUS'
            elif score.is_passed is False:
                passed_label = 'BELUM LULUS'
            else:
                passed_label = '-'
            total_score = f'{score.total_score:.2f}'
            max_score = f'{score.max_score:.2f}'
            percentage = f'{score.percentage:.2f}'

        row = [
            rank,
            attempt.id,
            _sanitize_csv_cell(user.username if user else f'Peserta #{attempt.participant_id}'),
            _sanitize_csv_cell(profile.full_name if profile and profile.full_name else ''),
            _sanitize_csv_cell(user.email if user else ''),
            _sanitize_csv_cell(profile.institution_name if profile else ''),
            _sanitize_csv_cell(profile.province if profile else ''),
            _sanitize_csv_cell(profile.city if profile else ''),
            attempt.status,
            _format_local_dt(attempt.started_at),
            _format_local_dt(attempt.finished_at),
            total_score,
            max_score,
            percentage,
            passed_label,
            attempt.violation_count,
            *[section_map.get(code, '') for code in section_codes],
        ]
        writer.writerow(row)

    return buffer.getvalue()
