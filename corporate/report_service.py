"""Corporate HR reporting, Competency Fit Score, and CSV export service (Task 3.3)."""

from __future__ import annotations

import csv
import io
from collections import defaultdict
from decimal import Decimal

from django.db.models import Q
from django.utils import timezone

from attempts.diagnostics import _item_max_score
from attempts.export_service import _format_local_dt, _sanitize_csv_cell
from attempts.models import Attempt, AttemptResponse
from exams.models import AssessmentItemSnapshot

from .models import (
    AssessmentInvitation,
    CandidateApplication,
    JobRequisition,
    RecruitmentStage,
    RequisitionCompetencyTarget,
)

HR_REPORT_GOVERNANCE_DISCLAIMER = (
    'Hasil asesmen CBT dan Competency Fit Score bersifat indikatif sebagai bahan pertimbangan awal. '
    'Keputusan seleksi, promosi, atau rekrutmen wajib ditinjau dan diputuskan oleh manusia '
    '(human-in-the-loop). Tahapan wawancara, uji praktik, kesehatan, dan penilaian non-CBT '
    'lainnya tidak digantikan oleh CBT.'
)

NON_CBT_STAGE_TYPES = frozenset({
    RecruitmentStage.StageType.INTERVIEW,
    RecruitmentStage.StageType.PRACTICAL,
    RecruitmentStage.StageType.PORTFOLIO,
})

FIT_BAND_LABELS = {
    'HIGH_FIT': 'Tinggi (Indikatif)',
    'MODERATE_FIT': 'Cukup (Indikatif)',
    'NEEDS_REVIEW': 'Perlu Peninjauan HR',
    'INSUFFICIENT_DATA': 'Data Asesmen Belum Cukup',
}

COMPLETED_ATTEMPT_STATUSES = frozenset({
    Attempt.Status.SUBMITTED,
    Attempt.Status.EXPIRED,
})


def _resolve_competency_targets(requisition: JobRequisition) -> list[dict]:
    """Return ordered competency targets for a requisition, with fallback to M2M competencies."""
    explicit_targets = list(
        RequisitionCompetencyTarget.objects
        .filter(requisition=requisition)
        .select_related('competency')
        .order_by('-weight', 'competency__name', 'id')
    )
    if explicit_targets:
        return [
            {
                'target_id': target.id,
                'competency_id': target.competency_id,
                'competency_code': target.competency.code,
                'competency_name': target.competency.name,
                'target_percentage': float(target.target_percentage),
                'weight': float(target.weight),
                'is_mandatory': target.is_mandatory,
                'notes': target.notes,
                'source': 'competency_target',
            }
            for target in explicit_targets
        ]

    fallback_comps = list(requisition.target_competencies.all().order_by('name', 'id'))
    return [
        {
            'target_id': None,
            'competency_id': comp.id,
            'competency_code': comp.code,
            'competency_name': comp.name,
            'target_percentage': 70.0,
            'weight': 1.0,
            'is_mandatory': False,
            'notes': '',
            'source': 'requisition_m2m_fallback',
        }
        for comp in fallback_comps
    ]


def _effective_invitation_status(inv: AssessmentInvitation, *, now) -> str:
    if (
        inv.attempt_id
        and inv.attempt is not None
        and inv.attempt.status in COMPLETED_ATTEMPT_STATUSES
    ):
        return AssessmentInvitation.Status.COMPLETED
    if (
        inv.status in {AssessmentInvitation.Status.PENDING, AssessmentInvitation.Status.OPENED}
        and inv.is_expired(now=now)
    ):
        return AssessmentInvitation.Status.EXPIRED
    return inv.status


def _invitation_sort_priority(inv: AssessmentInvitation, *, now) -> tuple:
    """Rank invitations for the same (application, stage) so the most authoritative comes first."""
    eff_status = _effective_invitation_status(inv, now=now)
    att = inv.attempt if inv.attempt_id else None
    has_completed = bool(att is not None and att.status in COMPLETED_ATTEMPT_STATUSES)
    has_in_progress = bool(att is not None and att.status == Attempt.Status.IN_PROGRESS)
    score_summary = getattr(att, 'score_summary', None) if att is not None else None
    pct = float(score_summary.percentage) if score_summary is not None else -1.0

    if has_completed:
        tier = 4
    elif has_in_progress:
        tier = 3
    elif eff_status in {AssessmentInvitation.Status.OPENED, AssessmentInvitation.Status.PENDING}:
        tier = 2
    elif eff_status == AssessmentInvitation.Status.EXPIRED:
        tier = 1
    else:
        tier = 0

    finished_ts = att.finished_at.timestamp() if (att and att.finished_at) else 0.0
    created_ts = inv.created_at.timestamp() if inv.created_at else 0.0
    return (tier, pct, finished_ts, created_ts, inv.id)


def _select_best_invitations(
    invitations: list[AssessmentInvitation],
    *,
    now,
) -> dict[tuple[int, int], AssessmentInvitation]:
    best: dict[tuple[int, int], AssessmentInvitation] = {}
    for inv in invitations:
        key = (inv.application_id, inv.stage_id)
        current = best.get(key)
        if current is None or _invitation_sort_priority(inv, now=now) > _invitation_sort_priority(
            current, now=now
        ):
            best[key] = inv
    return best


def _compute_attempt_competency_stats(
    completed_attempts: list[Attempt],
) -> dict[int, dict[int, tuple[Decimal, Decimal]]]:
    """Batch-compute {attempt_id: {competency_id: (total_score, max_score)}} in O(1) SQL queries."""
    valid_attempts = [
        att for att in completed_attempts if att.assessment_revision_id is not None
    ]
    if not valid_attempts:
        return {}

    attempt_ids = [att.id for att in valid_attempts]
    revision_ids = list({att.assessment_revision_id for att in valid_attempts})

    items_by_revision: dict[int, list[AssessmentItemSnapshot]] = defaultdict(list)
    for item in (
        AssessmentItemSnapshot.objects
        .filter(revision_id__in=revision_ids)
        .select_related('question_version')
        .prefetch_related('options', 'question_version__competencies')
        .order_by('revision_id', 'question_order')
    ):
        items_by_revision[item.revision_id].append(item)

    responses_by_key: dict[tuple[int, int], AttemptResponse] = {
        (resp.attempt_id, resp.item_id): resp
        for resp in AttemptResponse.objects.filter(attempt_id__in=attempt_ids)
    }

    stats_by_attempt: dict[int, dict[int, tuple[Decimal, Decimal]]] = {}
    for att in valid_attempts:
        comp_totals: dict[int, list[Decimal]] = {}
        for item in items_by_revision.get(att.assessment_revision_id, []):
            qv = getattr(item, 'question_version', None)
            if qv is None:
                continue
            item_max = _item_max_score(item)
            resp = responses_by_key.get((att.id, item.id))
            item_score = resp.score if resp is not None else Decimal('0')
            for comp in qv.competencies.all():
                bucket = comp_totals.get(comp.id)
                if bucket is None:
                    comp_totals[comp.id] = [item_score, item_max]
                else:
                    bucket[0] += item_score
                    bucket[1] += item_max
        stats_by_attempt[att.id] = {
            comp_id: (vals[0], vals[1]) for comp_id, vals in comp_totals.items()
        }
    return stats_by_attempt


def _evaluate_candidate_competencies(
    competency_targets: list[dict],
    completed_attempts: list[Attempt],
    stats_by_attempt: dict[int, dict[int, tuple[Decimal, Decimal]]],
) -> tuple[list[dict], float | None, bool | None, str, int]:
    """Aggregate candidate competency percentages across completed attempts and compute fit score."""
    agg_by_comp: dict[int, list[Decimal]] = {}
    for att in completed_attempts:
        for comp_id, (score_val, max_val) in stats_by_attempt.get(att.id, {}).items():
            bucket = agg_by_comp.get(comp_id)
            if bucket is None:
                agg_by_comp[comp_id] = [score_val, max_val]
            else:
                bucket[0] += score_val
                bucket[1] += max_val

    competency_scores: list[dict] = []
    weighted_sum = 0.0
    weight_total = 0.0
    evaluated_count = 0

    for target in competency_targets:
        comp_id = target['competency_id']
        target_pct = target['target_percentage']
        weight = target['weight']
        totals = agg_by_comp.get(comp_id)

        if totals is not None and totals[1] > Decimal('0'):
            raw_pct = max(Decimal('0'), (totals[0] / totals[1]) * Decimal('100'))
            achieved_pct = round(float(raw_pct), 1)
            gap_pct = round(achieved_pct - target_pct, 1)
            if target_pct > 0:
                fit_ratio = round(min(100.0, (achieved_pct / target_pct) * 100.0), 1)
            else:
                fit_ratio = 100.0
            meets_target = achieved_pct >= target_pct
            weighted_sum += fit_ratio * weight
            weight_total += weight
            evaluated_count += 1
        else:
            achieved_pct = None
            gap_pct = None
            fit_ratio = None
            meets_target = None

        competency_scores.append({
            'competency_id': comp_id,
            'competency_code': target['competency_code'],
            'competency_name': target['competency_name'],
            'target_percentage': target_pct,
            'weight': weight,
            'is_mandatory': target['is_mandatory'],
            'achieved_percentage': achieved_pct,
            'gap_percentage': gap_pct,
            'fit_ratio': fit_ratio,
            'meets_target': meets_target,
        })

    competency_fit_score = (
        round(weighted_sum / weight_total, 1) if weight_total > 0 else None
    )

    mandatory_items = [item for item in competency_scores if item['is_mandatory']]
    if not mandatory_items:
        mandatory_met: bool | None = None
    elif all(item['meets_target'] is None for item in mandatory_items):
        mandatory_met = None
    else:
        mandatory_met = all(item['meets_target'] is True for item in mandatory_items)

    if competency_fit_score is None:
        fit_band = 'INSUFFICIENT_DATA'
    elif competency_fit_score >= 85.0 and mandatory_met is not False:
        fit_band = 'HIGH_FIT'
    elif competency_fit_score >= 65.0 and mandatory_met is not False:
        fit_band = 'MODERATE_FIT'
    else:
        fit_band = 'NEEDS_REVIEW'

    return (
        competency_scores,
        competency_fit_score,
        mandatory_met,
        fit_band,
        evaluated_count,
    )


def build_requisition_hr_report(
    requisition: JobRequisition,
    *,
    candidate_status: str | None = None,
    stage_id: int | None = None,
    fit_band: str | None = None,
    search: str | None = None,
    sort_by: str = 'competency_fit_score',
) -> dict:
    """Build HR candidate comparison report with per-stage scores and Competency Fit Score."""
    now = timezone.now()
    stages = list(
        requisition.stages.select_related('exam').order_by('stage_order', 'id')
    )
    competency_targets = _resolve_competency_targets(requisition)

    apps_qs = (
        CandidateApplication.objects
        .filter(organization_id=requisition.organization_id, requisition=requisition)
        .select_related('user', 'current_stage')
        .order_by('-applied_at', '-id')
    )
    if candidate_status:
        apps_qs = apps_qs.filter(status=candidate_status.strip().upper())
    if stage_id is not None:
        apps_qs = apps_qs.filter(current_stage_id=stage_id)
    if search:
        term = search.strip()
        if term:
            apps_qs = apps_qs.filter(
                Q(full_name__icontains=term)
                | Q(email__icontains=term)
                | Q(candidate_code__icontains=term)
                | Q(phone_number__icontains=term)
            )

    applications = list(apps_qs)
    app_ids = [app.id for app in applications]

    invitations = (
        list(
            AssessmentInvitation.objects
            .filter(
                organization_id=requisition.organization_id,
                application_id__in=app_ids,
            )
            .select_related(
                'stage',
                'exam',
                'attempt',
                'attempt__score_summary',
            )
        )
        if app_ids
        else []
    )

    best_inv_map = _select_best_invitations(invitations, now=now)

    completed_attempts_by_app: dict[int, list[Attempt]] = defaultdict(list)
    unique_completed_attempts: dict[int, Attempt] = {}
    for (app_id, _stage_id), inv in best_inv_map.items():
        if (
            inv.attempt_id
            and inv.attempt is not None
            and inv.attempt.status in COMPLETED_ATTEMPT_STATUSES
        ):
            if inv.attempt_id not in {a.id for a in completed_attempts_by_app[app_id]}:
                completed_attempts_by_app[app_id].append(inv.attempt)
            unique_completed_attempts[inv.attempt_id] = inv.attempt

    stats_by_attempt = _compute_attempt_competency_stats(
        list(unique_completed_attempts.values())
    )

    cbt_stages = [s for s in stages if s.stage_type not in NON_CBT_STAGE_TYPES]
    non_cbt_stages = [s for s in stages if s.stage_type in NON_CBT_STAGE_TYPES]

    candidate_rows: list[dict] = []
    for app in applications:
        stage_results: list[dict] = []
        completed_pcts: list[float] = []
        completed_cbt_stages = 0
        total_violations = 0

        for stage in stages:
            is_non_cbt = stage.stage_type in NON_CBT_STAGE_TYPES
            inv = best_inv_map.get((app.id, stage.id))
            att = inv.attempt if (inv and inv.attempt_id) else None
            score_summary = getattr(att, 'score_summary', None) if att is not None else None
            inv_status = _effective_invitation_status(inv, now=now) if inv else None

            total_score = None
            max_score = None
            percentage = None
            meets_threshold = None
            violation_count = 0
            finished_at = None

            if att is not None:
                violation_count = att.violation_count
                total_violations += violation_count
                finished_at = att.finished_at
                if att.status in COMPLETED_ATTEMPT_STATUSES and score_summary is not None:
                    total_score = round(float(score_summary.total_score), 2)
                    max_score = round(float(score_summary.max_score), 2)
                    percentage = round(float(score_summary.percentage), 1)
                    if stage.min_passing_percentage is not None:
                        meets_threshold = percentage >= float(stage.min_passing_percentage)
                    else:
                        meets_threshold = score_summary.is_passed
                    if not is_non_cbt:
                        completed_cbt_stages += 1
                        completed_pcts.append(percentage)

            stage_results.append({
                'stage_id': stage.id,
                'stage_order': stage.stage_order,
                'stage_name': stage.name,
                'stage_type': stage.stage_type,
                'stage_type_label': stage.get_stage_type_display(),
                'is_non_cbt': is_non_cbt,
                'min_passing_percentage': (
                    float(stage.min_passing_percentage)
                    if stage.min_passing_percentage is not None
                    else None
                ),
                'invitation_id': inv.id if inv else None,
                'invitation_status': inv_status,
                'attempt_id': att.id if att else None,
                'attempt_status': att.status if att else None,
                'total_score': total_score,
                'max_score': max_score,
                'percentage': percentage,
                'meets_stage_threshold': meets_threshold,
                'violation_count': violation_count,
                'finished_at': finished_at,
                'non_cbt_note': (
                    'Tahapan non-CBT dievaluasi oleh tim HR/penilai di luar mesin CBT.'
                    if is_non_cbt
                    else ''
                ),
            })

        avg_cbt_pct = (
            round(sum(completed_pcts) / len(completed_pcts), 1)
            if completed_pcts
            else None
        )

        (
            competency_scores,
            competency_fit_score,
            mandatory_met,
            computed_fit_band,
            evaluated_comp_count,
        ) = _evaluate_candidate_competencies(
            competency_targets,
            completed_attempts_by_app.get(app.id, []),
            stats_by_attempt,
        )

        candidate_rows.append({
            'application_id': app.id,
            'candidate_code': app.candidate_code,
            'full_name': app.full_name,
            'email': app.email,
            'phone_number': app.phone_number,
            'source': app.source,
            'status': app.status,
            'status_label': app.get_status_display(),
            'current_stage_id': app.current_stage_id,
            'current_stage_name': app.current_stage.name if app.current_stage_id else None,
            'applied_at': app.applied_at,
            'completed_cbt_stages': completed_cbt_stages,
            'total_cbt_stages': len(cbt_stages),
            'average_cbt_percentage': avg_cbt_pct,
            'total_violations': total_violations,
            'competency_fit_score': competency_fit_score,
            'evaluated_competency_count': evaluated_comp_count,
            'total_competency_targets': len(competency_targets),
            'mandatory_competencies_met': mandatory_met,
            'fit_band': computed_fit_band,
            'fit_band_label': FIT_BAND_LABELS[computed_fit_band],
            'stage_results': stage_results,
            'competency_scores': competency_scores,
            'hr_notes': app.hr_notes,
        })

    if fit_band:
        band_filter = fit_band.strip().upper()
        candidate_rows = [row for row in candidate_rows if row['fit_band'] == band_filter]

    normalized_sort = (sort_by or 'competency_fit_score').strip().lower()
    if normalized_sort == 'average_cbt_percentage':
        candidate_rows.sort(
            key=lambda r: (
                r['average_cbt_percentage'] is None,
                -(r['average_cbt_percentage'] or 0.0),
                r['competency_fit_score'] is None,
                -(r['competency_fit_score'] or 0.0),
                r['application_id'],
            )
        )
    elif normalized_sort == 'applied_at':
        candidate_rows.sort(
            key=lambda r: (
                -(r['applied_at'].timestamp() if r['applied_at'] else 0.0),
                -r['application_id'],
            )
        )
    elif normalized_sort == 'full_name':
        candidate_rows.sort(key=lambda r: (r['full_name'].lower(), r['application_id']))
    else:
        candidate_rows.sort(
            key=lambda r: (
                r['competency_fit_score'] is None,
                -(r['competency_fit_score'] or 0.0),
                r['average_cbt_percentage'] is None,
                -(r['average_cbt_percentage'] or 0.0),
                r['application_id'],
            )
        )

    for rank_idx, row in enumerate(candidate_rows, start=1):
        row['indicative_rank'] = rank_idx

    by_status: dict[str, int] = defaultdict(int)
    by_fit_band: dict[str, int] = defaultdict(int)
    cbt_avgs: list[float] = []
    fit_scores: list[float] = []
    completed_any_cbt_count = 0

    for row in candidate_rows:
        by_status[row['status']] += 1
        by_fit_band[row['fit_band']] += 1
        if row['completed_cbt_stages'] > 0:
            completed_any_cbt_count += 1
        if row['average_cbt_percentage'] is not None:
            cbt_avgs.append(row['average_cbt_percentage'])
        if row['competency_fit_score'] is not None:
            fit_scores.append(row['competency_fit_score'])

    return {
        'requisition': {
            'id': requisition.id,
            'code': requisition.code,
            'title': requisition.title,
            'department': requisition.department,
            'employment_type': requisition.employment_type,
            'employment_type_label': requisition.get_employment_type_display(),
            'status': requisition.status,
            'status_label': requisition.get_status_display(),
            'target_headcount': requisition.target_headcount,
        },
        'summary': {
            'total_candidates': len(candidate_rows),
            'by_status': dict(by_status),
            'by_fit_band': dict(by_fit_band),
            'completed_any_cbt_count': completed_any_cbt_count,
            'average_cbt_percentage': (
                round(sum(cbt_avgs) / len(cbt_avgs), 1) if cbt_avgs else None
            ),
            'average_competency_fit_score': (
                round(sum(fit_scores) / len(fit_scores), 1) if fit_scores else None
            ),
            'total_stages': len(stages),
            'cbt_stages_count': len(cbt_stages),
            'non_cbt_stages_count': len(non_cbt_stages),
        },
        'stages': [
            {
                'stage_id': s.id,
                'stage_order': s.stage_order,
                'name': s.name,
                'stage_type': s.stage_type,
                'stage_type_label': s.get_stage_type_display(),
                'is_non_cbt': s.stage_type in NON_CBT_STAGE_TYPES,
                'min_passing_percentage': (
                    float(s.min_passing_percentage)
                    if s.min_passing_percentage is not None
                    else None
                ),
            }
            for s in stages
        ],
        'competency_targets': competency_targets,
        'candidates': candidate_rows,
        'governance_disclaimer': HR_REPORT_GOVERNANCE_DISCLAIMER,
    }


def build_requisition_hr_report_csv(
    requisition: JobRequisition,
    *,
    candidate_status: str | None = None,
    stage_id: int | None = None,
    fit_band: str | None = None,
    search: str | None = None,
    sort_by: str = 'competency_fit_score',
) -> str:
    """Export HR candidate comparison report as Excel-friendly UTF-8 BOM CSV."""
    report = build_requisition_hr_report(
        requisition,
        candidate_status=candidate_status,
        stage_id=stage_id,
        fit_band=fit_band,
        search=search,
        sort_by=sort_by,
    )

    stages = report['stages']
    targets = report['competency_targets']

    headers = [
        'Peringkat Indikatif',
        'Kode Kandidat',
        'Nama Lengkap',
        'Email',
        'Telepon',
        'Sumber',
        'Status Pipeline',
        'Tahap Saat Ini',
        'Tanggal Melamar',
        'Tahap CBT Selesai',
        'Rata-rata CBT (%)',
        'Competency Fit Score (%)',
        'Kompetensi Wajib Terpenuhi',
        'Indikasi Fit (Bukan Keputusan Akhir)',
        'Total Pelanggaran Integritas',
        *[
            f'Tahap {s["stage_order"]}: {_sanitize_csv_cell(s["name"])} '
            f'({"Non-CBT" if s["is_non_cbt"] else "%"})'
            for s in stages
        ],
        *[
            f'Kompetensi {_sanitize_csv_cell(t["competency_code"])} '
            f'(Target {t["target_percentage"]:.0f}%) (%)'
            for t in targets
        ],
        'Catatan HR',
        'Catatan Tata Kelola',
    ]

    buffer = io.StringIO()
    buffer.write('\ufeff')
    writer = csv.writer(buffer)
    writer.writerow(headers)

    for row in report['candidates']:
        stage_map = {sr['stage_id']: sr for sr in row['stage_results']}
        comp_map = {cs['competency_id']: cs for cs in row['competency_scores']}

        if row['mandatory_competencies_met'] is True:
            mandatory_label = 'YA'
        elif row['mandatory_competencies_met'] is False:
            mandatory_label = 'TIDAK'
        else:
            mandatory_label = '-'

        stage_cells = []
        for s in stages:
            sr = stage_map.get(s['stage_id'])
            if not sr:
                stage_cells.append('')
            elif sr['is_non_cbt']:
                stage_cells.append('Non-CBT (Evaluasi HR)')
            elif sr['percentage'] is not None:
                stage_cells.append(f'{sr["percentage"]:.1f}')
            elif sr['invitation_status']:
                stage_cells.append(sr['invitation_status'])
            else:
                stage_cells.append('-')

        comp_cells = []
        for t in targets:
            cs = comp_map.get(t['competency_id'])
            if cs and cs['achieved_percentage'] is not None:
                comp_cells.append(f'{cs["achieved_percentage"]:.1f}')
            else:
                comp_cells.append('-')

        writer.writerow([
            row['indicative_rank'],
            _sanitize_csv_cell(row['candidate_code']),
            _sanitize_csv_cell(row['full_name']),
            _sanitize_csv_cell(row['email']),
            _sanitize_csv_cell(row['phone_number']),
            _sanitize_csv_cell(row['source']),
            _sanitize_csv_cell(row['status_label']),
            _sanitize_csv_cell(row['current_stage_name'] or ''),
            _format_local_dt(row['applied_at']),
            f'{row["completed_cbt_stages"]}/{row["total_cbt_stages"]}',
            f'{row["average_cbt_percentage"]:.1f}' if row['average_cbt_percentage'] is not None else '',
            f'{row["competency_fit_score"]:.1f}' if row['competency_fit_score'] is not None else '',
            mandatory_label,
            _sanitize_csv_cell(row['fit_band_label']),
            row['total_violations'],
            *stage_cells,
            *comp_cells,
            _sanitize_csv_cell(row['hr_notes']),
            _sanitize_csv_cell(HR_REPORT_GOVERNANCE_DISCLAIMER),
        ])

    return buffer.getvalue()
