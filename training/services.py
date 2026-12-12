"""Training program enrollment & O(1) batch attempt-progress sync services (Task 3.4)."""

from __future__ import annotations

from collections import defaultdict

from django.db import transaction

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from attempts.models import Attempt
from organizations.models import ClassGroup, ClassGroupMember, OrganizationMember

from .models import TrainingEnrollment, TrainingModule, TrainingProgram

COMPLETED_ATTEMPT_STATUSES = frozenset({
    Attempt.Status.SUBMITTED,
    Attempt.Status.EXPIRED,
})


class TrainingError(ValueError):
    """Raised when a training domain operation fails validation."""


def _attempt_rank_key(att: Attempt) -> tuple:
    is_completed = att.status in COMPLETED_ATTEMPT_STATUSES
    score_summary = getattr(att, 'score_summary', None)
    pct = float(score_summary.percentage) if score_summary is not None else -1.0
    ts = (
        att.finished_at.timestamp()
        if att.finished_at
        else (att.started_at.timestamp() if att.started_at else 0.0)
    )
    return (1 if is_completed else 0, pct, ts, att.id)


def _exam_progress_payload(exam, attempt: Attempt | None, *, passing_pct: float | None = None):
    if exam is None:
        return None
    score_summary = getattr(attempt, 'score_summary', None) if attempt is not None else None
    is_completed = bool(attempt is not None and attempt.status in COMPLETED_ATTEMPT_STATUSES)
    total_score = (
        round(float(score_summary.total_score), 2)
        if is_completed and score_summary is not None
        else None
    )
    max_score = (
        round(float(score_summary.max_score), 2)
        if is_completed and score_summary is not None
        else None
    )
    percentage = (
        round(float(score_summary.percentage), 1)
        if is_completed and score_summary is not None
        else None
    )
    meets_threshold = None
    if percentage is not None:
        if passing_pct is not None:
            meets_threshold = percentage >= passing_pct
        elif score_summary is not None:
            meets_threshold = score_summary.is_passed

    return {
        'exam_id': exam.id,
        'exam_title': exam.title,
        'assessment_status': exam.assessment_status,
        'assessment_status_label': exam.get_assessment_status_display(),
        'effective_disclaimer': exam.get_effective_disclaimer(),
        'attempt_id': attempt.id if attempt is not None else None,
        'attempt_status': attempt.status if attempt is not None else None,
        'total_score': total_score,
        'max_score': max_score,
        'percentage': percentage,
        'meets_threshold': meets_threshold,
        'finished_at': attempt.finished_at if attempt is not None else None,
    }


@transaction.atomic
def enroll_participants(
    program: TrainingProgram,
    *,
    user_ids: list[int] | None = None,
    class_group: ClassGroup | None = None,
    participant_level: str = '',
    notes: str = '',
    actor=None,
    request=None,
) -> dict:
    """Enroll individual organization members and/or an entire ClassGroup into a TrainingProgram."""
    ordered_user_ids: list[int] = []
    seen_ids: set[int] = set()

    if class_group is not None:
        if class_group.organization_id != program.organization_id:
            raise TrainingError('Kelas/batch harus berasal dari organisasi yang sama.')
        cg_user_ids = list(
            ClassGroupMember.objects
            .filter(
                class_group=class_group,
                is_active=True,
                member__is_active=True,
                member__organization_id=program.organization_id,
            )
            .values_list('member__user_id', flat=True)
        )
        for uid in cg_user_ids:
            if uid not in seen_ids:
                seen_ids.add(uid)
                ordered_user_ids.append(uid)

    for uid in user_ids or []:
        if uid not in seen_ids:
            seen_ids.add(uid)
            ordered_user_ids.append(uid)

    if not ordered_user_ids:
        raise TrainingError(
            'Minimal satu peserta (user_ids) atau kelas/batch (class_group) berisi anggota aktif wajib dipilih.'
        )

    active_member_user_ids = set(
        OrganizationMember.objects
        .filter(
            organization_id=program.organization_id,
            user_id__in=ordered_user_ids,
            is_active=True,
        )
        .values_list('user_id', flat=True)
    )
    non_members = [uid for uid in ordered_user_ids if uid not in active_member_user_ids]
    if non_members:
        raise TrainingError(
            f'Peserta berikut bukan anggota aktif organisasi ini: {non_members}.'
        )

    existing_user_ids = set(
        TrainingEnrollment.objects
        .filter(program=program, user_id__in=ordered_user_ids)
        .values_list('user_id', flat=True)
    )

    created_enrollments: list[TrainingEnrollment] = []
    skipped_count = 0
    level_clean = (participant_level or '').strip()[:80]
    notes_clean = (notes or '').strip()

    for uid in ordered_user_ids:
        if uid in existing_user_ids:
            skipped_count += 1
            continue
        enrollment = TrainingEnrollment.objects.create(
            organization=program.organization,
            program=program,
            user_id=uid,
            class_group=class_group,
            participant_level=level_clean,
            notes=notes_clean,
            enrolled_by=actor,
        )
        created_enrollments.append(enrollment)

    if created_enrollments:
        record_audit_log(
            actor=actor,
            action=AuditLog.Action.TRAINING_ENROLLMENT_CREATED,
            target_type='TrainingProgram',
            target_id=program.pk,
            summary=(
                f'{len(created_enrollments)} peserta didaftarkan ke program '
                f'{program.code} ({program.organization.code})'
            ),
            after_data={
                'organization_id': program.organization_id,
                'program_id': program.pk,
                'class_group_id': class_group.id if class_group else None,
                'created_count': len(created_enrollments),
                'skipped_count': skipped_count,
                'user_ids': [e.user_id for e in created_enrollments],
            },
            request=request,
        )

    return {
        'created': created_enrollments,
        'created_count': len(created_enrollments),
        'skipped_count': skipped_count,
    }


def build_enrollment_progress_map(
    enrollments: list[TrainingEnrollment],
    *,
    persist_attempt_links: bool = True,
) -> dict[int, dict]:
    """Batch-resolve pre-test, post-test, and module exam progress in O(1) SQL queries."""
    if not enrollments:
        return {}

    program_ids = list({e.program_id for e in enrollments})
    user_ids = list({e.user_id for e in enrollments})

    modules_by_program: dict[int, list[TrainingModule]] = defaultdict(list)
    exam_ids: set[int] = set()

    for e in enrollments:
        if e.program.pre_test_exam_id:
            exam_ids.add(e.program.pre_test_exam_id)
        if e.program.post_test_exam_id:
            exam_ids.add(e.program.post_test_exam_id)

    for mod in (
        TrainingModule.objects
        .filter(program_id__in=program_ids)
        .select_related('exam')
        .order_by('program_id', 'module_order', 'id')
    ):
        modules_by_program[mod.program_id].append(mod)
        if mod.exam_id:
            exam_ids.add(mod.exam_id)

    best_attempts: dict[tuple[int, int], Attempt] = {}
    if exam_ids and user_ids:
        attempts = (
            Attempt.objects
            .filter(participant_id__in=user_ids, exam_id__in=exam_ids)
            .select_related('score_summary')
        )
        for att in attempts:
            key = (att.participant_id, att.exam_id)
            current = best_attempts.get(key)
            if current is None or _attempt_rank_key(att) > _attempt_rank_key(current):
                best_attempts[key] = att

    to_update: list[TrainingEnrollment] = []
    progress_map: dict[int, dict] = {}

    for enrollment in enrollments:
        program = enrollment.program
        passing_pct = float(program.passing_percentage)

        pre_att = (
            best_attempts.get((enrollment.user_id, program.pre_test_exam_id))
            if program.pre_test_exam_id
            else None
        )
        post_att = (
            best_attempts.get((enrollment.user_id, program.post_test_exam_id))
            if program.post_test_exam_id
            else None
        )

        # Keep explicit pre/post attempt FK links synced when completed attempts exist
        if persist_attempt_links:
            dirty = False
            if (
                pre_att is not None
                and pre_att.status in COMPLETED_ATTEMPT_STATUSES
                and enrollment.pre_test_attempt_id != pre_att.id
            ):
                enrollment.pre_test_attempt_id = pre_att.id
                dirty = True
            if (
                post_att is not None
                and post_att.status in COMPLETED_ATTEMPT_STATUSES
                and enrollment.post_test_attempt_id != post_att.id
            ):
                enrollment.post_test_attempt_id = post_att.id
                dirty = True
            if dirty:
                to_update.append(enrollment)

        pre_payload = _exam_progress_payload(program.pre_test_exam, pre_att)
        post_payload = _exam_progress_payload(
            program.post_test_exam,
            post_att,
            passing_pct=passing_pct,
        )

        module_progress_list: list[dict] = []
        completed_required_modules = 0
        total_required_cbt_modules = 0

        for mod in modules_by_program.get(program.id, []):
            is_non_cbt = mod.module_type in {
                TrainingModule.ModuleType.LESSON,
                TrainingModule.ModuleType.PRACTICAL_EVAL,
            }
            mod_att = (
                best_attempts.get((enrollment.user_id, mod.exam_id))
                if mod.exam_id
                else None
            )
            mod_passing = (
                float(mod.min_passing_percentage)
                if mod.min_passing_percentage is not None
                else None
            )
            mod_exam_info = _exam_progress_payload(
                mod.exam,
                mod_att,
                passing_pct=mod_passing,
            )
            if mod.is_required and mod.exam_id:
                total_required_cbt_modules += 1
                if mod_exam_info and mod_exam_info['percentage'] is not None:
                    if mod_exam_info['meets_threshold'] is not False:
                        completed_required_modules += 1

            module_progress_list.append({
                'module_id': mod.id,
                'module_order': mod.module_order,
                'title': mod.title,
                'module_type': mod.module_type,
                'module_type_label': mod.get_module_type_display(),
                'is_required': mod.is_required,
                'is_non_cbt': is_non_cbt,
                'min_passing_percentage': mod_passing,
                'exam': mod_exam_info,
            })

        pre_pct = pre_payload['percentage'] if pre_payload else None
        post_pct = post_payload['percentage'] if post_payload else None
        score_delta = (
            round(post_pct - pre_pct, 1)
            if pre_pct is not None and post_pct is not None
            else None
        )

        progress_map[enrollment.id] = {
            'pre_test': pre_payload,
            'post_test': post_payload,
            'score_delta_percentage': score_delta,
            'completed_required_modules': completed_required_modules,
            'total_required_cbt_modules': total_required_cbt_modules,
            'modules': module_progress_list,
        }

    if persist_attempt_links and to_update:
        TrainingEnrollment.objects.bulk_update(
            to_update,
            ['pre_test_attempt', 'post_test_attempt'],
        )

    return progress_map
