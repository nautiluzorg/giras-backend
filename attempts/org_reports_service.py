"""Institutional academic reporting, internal rankings, and CSV exports (Task 2.6)."""

from __future__ import annotations

import csv
import io
from collections import defaultdict

from exams.models import AssessmentSectionSnapshot, ExamSession
from organizations.models import Organization, OrganizationMember

from .diagnostics import build_diagnostics_for_attempts
from .export_service import _format_local_dt, _sanitize_csv_cell
from .models import Attempt


def _base_org_completed_attempts(
    organization: Organization,
    *,
    exam_id: int | None = None,
    session_id: int | None = None,
    class_group_id: int | None = None,
    branch_id: int | None = None,
) -> list[Attempt]:
    qs = (
        Attempt.objects
        .filter(
            organization=organization,
            status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
        )
        .select_related(
            'exam',
            'exam_session',
            'assessment_revision',
            'participant',
            'participant__profile',
            'class_group',
            'class_group__branch',
            'score_summary',
        )
        .order_by('-finished_at', '-id')
    )
    if exam_id is not None:
        qs = qs.filter(exam_id=exam_id)
    if session_id is not None:
        qs = qs.filter(exam_session_id=session_id)
    if class_group_id is not None:
        qs = qs.filter(class_group_id=class_group_id)
    if branch_id is not None:
        qs = qs.filter(class_group__branch_id=branch_id)
    return list(qs)


def _display_name(user) -> str:
    if user is None:
        return ''
    profile = getattr(user, 'profile', None)
    if profile and profile.full_name:
        return profile.full_name
    return user.get_full_name().strip() or user.username


def _member_map_for_org(organization: Organization) -> dict[int, OrganizationMember]:
    return {
        m.user_id: m
        for m in OrganizationMember.objects
        .filter(organization=organization)
        .select_related('branch')
    }


def _aggregate_pct_group(attempts: list[Attempt]) -> dict:
    scored = [
        att for att in attempts if getattr(att, 'score_summary', None) is not None
    ]
    pcts = [float(att.score_summary.percentage) for att in scored]
    pass_checked = [att for att in scored if att.score_summary.is_passed is not None]
    passed = sum(1 for att in pass_checked if att.score_summary.is_passed is True)
    unique_pids = {att.participant_id for att in attempts if att.participant_id}
    return {
        'attempt_count': len(attempts),
        'participant_count': len(unique_pids),
        'avg_percentage': round(sum(pcts) / len(pcts), 2) if pcts else 0.0,
        'highest_percentage': round(max(pcts), 2) if pcts else 0.0,
        'lowest_percentage': round(min(pcts), 2) if pcts else 0.0,
        'pass_rate_percentage': (
            round((passed / len(pass_checked)) * 100.0, 2) if pass_checked else None
        ),
    }


def build_org_academic_report(
    organization: Organization,
    *,
    exam_id: int | None = None,
    session_id: int | None = None,
    class_group_id: int | None = None,
    branch_id: int | None = None,
) -> dict:
    """Build organization academic summary broken down by class, branch, subject, topic, competency."""
    attempts = _base_org_completed_attempts(
        organization,
        exam_id=exam_id,
        session_id=session_id,
        class_group_id=class_group_id,
        branch_id=branch_id,
    )
    members_by_user = _member_map_for_org(organization)

    overview = _aggregate_pct_group(attempts)

    # Breakdown by ClassGroup
    class_buckets: dict[int, list[Attempt]] = defaultdict(list)
    class_meta: dict[int, dict] = {}
    for att in attempts:
        if att.class_group_id and att.class_group is not None:
            class_buckets[att.class_group_id].append(att)
            if att.class_group_id not in class_meta:
                class_meta[att.class_group_id] = {
                    'class_group_id': att.class_group_id,
                    'class_group_code': att.class_group.code,
                    'class_group_name': att.class_group.name,
                    'academic_year': att.class_group.academic_year,
                    'branch_id': att.class_group.branch_id,
                    'branch_name': (
                        att.class_group.branch.name if att.class_group.branch_id else None
                    ),
                }

    by_class_group = [
        {**class_meta[cg_id], **_aggregate_pct_group(cg_attempts)}
        for cg_id, cg_attempts in class_buckets.items()
    ]
    by_class_group.sort(key=lambda r: (-r['avg_percentage'], r['class_group_name']))

    # Breakdown by OrganizationBranch (class branch takes precedence, else member branch)
    branch_buckets: dict[int, list[Attempt]] = defaultdict(list)
    branch_meta: dict[int, dict] = {}
    for att in attempts:
        branch_obj = None
        if att.class_group_id and att.class_group is not None and att.class_group.branch_id:
            branch_obj = att.class_group.branch
        elif att.participant_id in members_by_user and members_by_user[att.participant_id].branch_id:
            branch_obj = members_by_user[att.participant_id].branch
        if branch_obj is not None:
            branch_buckets[branch_obj.id].append(att)
            if branch_obj.id not in branch_meta:
                branch_meta[branch_obj.id] = {
                    'branch_id': branch_obj.id,
                    'branch_code': branch_obj.code,
                    'branch_name': branch_obj.name,
                }

    by_branch = [
        {**branch_meta[b_id], **_aggregate_pct_group(b_attempts)}
        for b_id, b_attempts in branch_buckets.items()
    ]
    by_branch.sort(key=lambda r: (-r['avg_percentage'], r['branch_name']))

    diagnostics = build_diagnostics_for_attempts(attempts)
    return {
        'organization_id': organization.id,
        'organization_code': organization.code,
        'organization_name': organization.name,
        'overview': overview,
        'by_class_group': by_class_group,
        'by_branch': by_branch,
        **diagnostics,
    }


def _select_best_attempt_per_participant(attempts: list[Attempt]) -> list[Attempt]:
    best_by_user: dict[int, Attempt] = {}
    for att in attempts:
        if not att.participant_id:
            continue
        score = getattr(att, 'score_summary', None)
        if score is None:
            continue
        existing = best_by_user.get(att.participant_id)
        if existing is None:
            best_by_user[att.participant_id] = att
            continue
        ex_score = existing.score_summary
        cand_key = (
            score.total_score,
            score.percentage,
            -(att.finished_at or att.started_at).timestamp(),
        )
        ex_key = (
            ex_score.total_score,
            ex_score.percentage,
            -(existing.finished_at or existing.started_at).timestamp(),
        )
        if cand_key > ex_key:
            best_by_user[att.participant_id] = att

    best_list = list(best_by_user.values())
    best_list.sort(
        key=lambda a: (
            -a.score_summary.total_score,
            -a.score_summary.percentage,
            a.finished_at or a.started_at,
            a.id,
        )
    )
    return best_list


def build_org_ranking(
    organization: Organization,
    *,
    exam_id: int | None = None,
    session_id: int | None = None,
    class_group_id: int | None = None,
    branch_id: int | None = None,
    for_student_view: bool = False,
    current_user_id: int | None = None,
) -> list[dict]:
    """Build internal org/branch/class ranking respecting participant allow_public_ranking consent."""
    # Compute org-wide ranking first for accurate org_rank & branch_rank even when filtered
    all_attempts = _base_org_completed_attempts(
        organization,
        exam_id=exam_id,
        session_id=session_id,
    )
    members_by_user = _member_map_for_org(organization)
    best_attempts = _select_best_attempt_per_participant(all_attempts)

    branch_counters: dict[int, int] = defaultdict(int)
    class_counters: dict[int, int] = defaultdict(int)

    hide_opted_out = bool(
        isinstance(organization.settings, dict)
        and organization.settings.get('hide_opted_out_ranking', False)
    )

    entries = []
    for org_rank, att in enumerate(best_attempts, start=1):
        user = att.participant
        profile = getattr(user, 'profile', None) if user else None
        member = members_by_user.get(att.participant_id)
        score = att.score_summary

        cg_id = att.class_group_id
        cg_name = att.class_group.name if att.class_group_id and att.class_group else None

        branch_obj = None
        if att.class_group_id and att.class_group and att.class_group.branch_id:
            branch_obj = att.class_group.branch
        elif member and member.branch_id:
            branch_obj = member.branch
        b_id = branch_obj.id if branch_obj else None
        b_name = branch_obj.name if branch_obj else None

        branch_rank = None
        if b_id is not None:
            branch_counters[b_id] += 1
            branch_rank = branch_counters[b_id]

        class_rank = None
        if cg_id is not None:
            class_counters[cg_id] += 1
            class_rank = class_counters[cg_id]

        if class_group_id is not None and cg_id != class_group_id:
            continue
        if branch_id is not None and b_id != branch_id:
            continue

        allow_public = profile.allow_public_ranking if profile is not None else True
        is_self = bool(current_user_id and att.participant_id == current_user_id)
        masked = for_student_view and not allow_public and not is_self

        if masked and hide_opted_out:
            continue

        entries.append({
            'org_rank': org_rank,
            'branch_rank': branch_rank,
            'class_rank': class_rank,
            'attempt_id': att.id,
            'participant_id': None if masked else att.participant_id,
            'username': 'Peserta Anonim' if masked else (user.username if user else ''),
            'full_name': 'Peserta Anonim' if masked else _display_name(user),
            'member_code': '' if masked else (member.member_code if member else ''),
            'class_group_id': cg_id,
            'class_group_name': cg_name,
            'branch_id': b_id,
            'branch_name': b_name,
            'total_score': str(score.total_score),
            'max_score': str(score.max_score),
            'percentage': str(score.percentage),
            'is_passed': score.is_passed,
            'finished_at': att.finished_at,
            'is_anonymized': masked,
        })

    return entries


def build_org_student_report(
    organization: Organization,
    *,
    student_user_id: int,
    exam_id: int | None = None,
) -> dict:
    """Build detailed academic progress & diagnostics report for a single student in an organization."""
    member = (
        OrganizationMember.objects
        .select_related('user', 'user__profile', 'branch')
        .filter(organization=organization, user_id=student_user_id)
        .first()
    )
    qs = (
        Attempt.objects
        .filter(
            organization=organization,
            participant_id=student_user_id,
            status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
        )
        .select_related('exam', 'exam_session', 'class_group', 'score_summary')
        .order_by('-finished_at', '-id')
    )
    if exam_id is not None:
        qs = qs.filter(exam_id=exam_id)

    attempts = list(qs)
    diagnostics = build_diagnostics_for_attempts(attempts)
    overview = _aggregate_pct_group(attempts)

    history = []
    for att in attempts:
        score = getattr(att, 'score_summary', None)
        history.append({
            'attempt_id': att.id,
            'exam_id': att.exam_id,
            'exam_title': att.exam.title,
            'session_id': att.exam_session_id,
            'session_code': att.exam_session.code if att.exam_session_id else None,
            'class_group_name': att.class_group.name if att.class_group_id else None,
            'status': att.status,
            'total_score': str(score.total_score) if score else None,
            'max_score': str(score.max_score) if score else None,
            'percentage': str(score.percentage) if score else None,
            'is_passed': score.is_passed if score else None,
            'started_at': att.started_at,
            'finished_at': att.finished_at,
        })

    user = member.user if member else None
    return {
        'organization_id': organization.id,
        'student_user_id': student_user_id,
        'username': user.username if user else '',
        'full_name': _display_name(user),
        'member_code': member.member_code if member else '',
        'branch_name': member.branch.name if (member and member.branch_id) else None,
        'overview': overview,
        'history': history,
        **diagnostics,
    }


def build_org_session_scores_csv(
    organization: Organization,
    *,
    session: ExamSession,
    class_group_id: int | None = None,
) -> str:
    """Generate Excel-ready UTF-8 BOM CSV score recap for an institutional ExamSession."""
    ranking = build_org_ranking(
        organization,
        session_id=session.id,
        class_group_id=class_group_id,
        for_student_view=False,
    )
    attempt_ids = [row['attempt_id'] for row in ranking]
    attempts_by_id = {
        att.id: att
        for att in Attempt.objects
        .filter(id__in=attempt_ids)
        .select_related('score_summary')
        .prefetch_related('section_scores__section')
    }

    revision_ids = {
        att.assessment_revision_id
        for att in attempts_by_id.values()
        if att.assessment_revision_id
    }
    section_codes: list[str] = []
    seen_codes: set[str] = set()
    for code in (
        AssessmentSectionSnapshot.objects
        .filter(revision_id__in=revision_ids)
        .order_by('section_order', 'code')
        .values_list('code', flat=True)
    ):
        if code not in seen_codes:
            seen_codes.add(code)
            section_codes.append(code)

    headers = [
        'Peringkat Organisasi',
        'Peringkat Kelas',
        'NIS / Kode Anggota',
        'Username',
        'Nama Lengkap',
        'Cabang',
        'Kelas / Batch',
        'Kode Sesi',
        'Status Attempt',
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

    for row in ranking:
        att = attempts_by_id.get(row['attempt_id'])
        section_map = (
            {sec.section.code: f'{sec.total_score:.2f}' for sec in att.section_scores.all()}
            if att is not None
            else {}
        )
        passed_label = (
            'LULUS'
            if row['is_passed'] is True
            else ('BELUM LULUS' if row['is_passed'] is False else '-')
        )
        writer.writerow([
            row['org_rank'],
            row['class_rank'] or '',
            _sanitize_csv_cell(row['member_code']),
            _sanitize_csv_cell(row['username']),
            _sanitize_csv_cell(row['full_name']),
            _sanitize_csv_cell(row['branch_name'] or ''),
            _sanitize_csv_cell(row['class_group_name'] or ''),
            _sanitize_csv_cell(session.code),
            att.status if att else '',
            _format_local_dt(att.started_at) if att else '',
            _format_local_dt(att.finished_at) if att else '',
            row['total_score'],
            row['max_score'],
            row['percentage'],
            passed_label,
            att.violation_count if att else 0,
            *[section_map.get(code, '') for code in section_codes],
        ])

    return buffer.getvalue()
