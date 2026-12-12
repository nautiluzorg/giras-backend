"""Per-section server timer and LINEAR_LOCKED_SECTION navigation service."""

from __future__ import annotations

from datetime import timedelta

from django.db import transaction
from django.utils import timezone

from exams.models import AssessmentItemSnapshot, Exam

from .models import Attempt, AttemptSectionProgress


class SectionNavigationError(Exception):
    pass


def _compute_section_expiry(attempt: Attempt, section_duration_minutes: int | None, started_at):
    if section_duration_minutes and section_duration_minutes > 0:
        sec_exp = started_at + timedelta(minutes=section_duration_minutes)
        if attempt.expires_at is not None:
            return min(sec_exp, attempt.expires_at)
        return sec_exp
    return attempt.expires_at


def is_linear_locked_attempt(attempt: Attempt) -> bool:
    revision = attempt.assessment_revision
    if revision is not None and revision.navigation_mode_snapshot == Exam.NavigationMode.LINEAR_LOCKED_SECTION:
        return True
    if attempt.exam_id and attempt.exam.navigation_mode == Exam.NavigationMode.LINEAR_LOCKED_SECTION:
        return True
    return False


def initialize_attempt_section_progress(attempt: Attempt, *, now=None) -> list[AttemptSectionProgress]:
    """Create initial AttemptSectionProgress rows for a LINEAR_LOCKED_SECTION attempt."""
    if not attempt.assessment_revision_id or not is_linear_locked_attempt(attempt):
        return []

    sections = list(attempt.assessment_revision.sections.order_by('section_order'))
    if not sections:
        return []

    current_time = now or attempt.started_at or timezone.now()
    rows: list[AttemptSectionProgress] = []
    for index, section in enumerate(sections):
        if index == 0:
            rows.append(
                AttemptSectionProgress(
                    attempt=attempt,
                    section=section,
                    status=AttemptSectionProgress.Status.ACTIVE,
                    started_at=current_time,
                    expires_at=_compute_section_expiry(attempt, section.duration_minutes, current_time),
                )
            )
        else:
            rows.append(
                AttemptSectionProgress(
                    attempt=attempt,
                    section=section,
                    status=AttemptSectionProgress.Status.LOCKED,
                )
            )
    AttemptSectionProgress.objects.bulk_create(rows)
    return list(
        attempt.section_progresses
        .select_related('section')
        .order_by('section__section_order')
    )


def sync_attempt_section_progress(attempt: Attempt, *, now=None) -> list[AttemptSectionProgress]:
    """Auto-expire overdue ACTIVE sections and unlock the next section cleanly."""
    if not is_linear_locked_attempt(attempt):
        return []

    progresses = list(
        attempt.section_progresses
        .select_related('section')
        .order_by('section__section_order')
    )
    if not progresses:
        return []

    if attempt.status != Attempt.Status.IN_PROGRESS:
        return progresses

    current_time = now or timezone.now()
    to_update: list[AttemptSectionProgress] = []

    idx = 0
    while idx < len(progresses):
        prog = progresses[idx]
        if (
            prog.status == AttemptSectionProgress.Status.ACTIVE
            and prog.expires_at is not None
            and current_time >= prog.expires_at
        ):
            prog.status = AttemptSectionProgress.Status.EXPIRED
            prog.completed_at = prog.expires_at
            to_update.append(prog)

            # Unlock the next LOCKED section starting from when the previous expired
            if idx + 1 < len(progresses):
                nxt = progresses[idx + 1]
                if nxt.status == AttemptSectionProgress.Status.LOCKED:
                    nxt.status = AttemptSectionProgress.Status.ACTIVE
                    nxt.started_at = prog.expires_at
                    nxt.expires_at = _compute_section_expiry(
                        attempt,
                        nxt.section.duration_minutes,
                        nxt.started_at,
                    )
                    to_update.append(nxt)
        idx += 1

    if to_update:
        AttemptSectionProgress.objects.bulk_update(
            to_update,
            fields=['status', 'started_at', 'expires_at', 'completed_at'],
        )
    return progresses


def validate_item_section_editable(attempt: Attempt, item: AssessmentItemSnapshot, *, now=None) -> None:
    """Enforce section lock when saving answers on a LINEAR_LOCKED_SECTION exam."""
    if not item.section_id or not is_linear_locked_attempt(attempt):
        return

    progresses = sync_attempt_section_progress(attempt, now=now)
    if not progresses:
        return

    target = next((p for p in progresses if p.section_id == item.section_id), None)
    if target is None:
        return

    if target.status == AttemptSectionProgress.Status.LOCKED:
        raise SectionNavigationError(
            f'Section "{target.section.name}" masih terkunci. Selesaikan section aktif terlebih dahulu.'
        )
    if target.status in {
        AttemptSectionProgress.Status.COMPLETED,
        AttemptSectionProgress.Status.EXPIRED,
    }:
        raise SectionNavigationError(
            f'Section "{target.section.name}" sudah berakhir/dikunci dan jawaban tidak dapat diubah lagi.'
        )


def serialize_attempt_section_progress(attempt: Attempt, *, now=None) -> list[dict]:
    current_time = now or timezone.now()
    progresses = list(
        attempt.section_progresses
        .select_related('section')
        .order_by('section__section_order')
    )
    results = []
    for prog in progresses:
        if prog.status == AttemptSectionProgress.Status.ACTIVE and prog.expires_at is not None:
            remaining = max(0, int((prog.expires_at - current_time).total_seconds()))
        elif prog.status == AttemptSectionProgress.Status.ACTIVE:
            remaining = None
        else:
            remaining = 0 if prog.status in {
                AttemptSectionProgress.Status.COMPLETED,
                AttemptSectionProgress.Status.EXPIRED,
            } else (
                prog.section.duration_minutes * 60 if prog.section.duration_minutes else None
            )

        results.append({
            'section_id': prog.section_id,
            'code': prog.section.code,
            'name': prog.section.name,
            'section_order': prog.section.section_order,
            'duration_minutes': prog.section.duration_minutes,
            'status': prog.status,
            'started_at': prog.started_at,
            'expires_at': prog.expires_at,
            'completed_at': prog.completed_at,
            'remaining_seconds': remaining,
        })
    return results


@transaction.atomic
def advance_attempt_section(attempt: Attempt, section_id: int) -> dict:
    """Lock the active section as COMPLETED and unlock the next section in sequence."""
    from .services import AttemptStateError, sync_attempt_expiration

    locked_attempt = (
        Attempt.objects
        .select_for_update()
        .select_related('exam', 'assessment_revision')
        .get(pk=attempt.pk)
    )
    locked_attempt = sync_attempt_expiration(locked_attempt)
    if locked_attempt.status != Attempt.Status.IN_PROGRESS:
        raise AttemptStateError('Attempt sudah disubmit atau kedaluwarsa.')

    if not is_linear_locked_attempt(locked_attempt):
        raise SectionNavigationError(
            'Ujian ini memakai mode navigasi FREE dan tidak memerlukan perpindahan section manual.'
        )

    now = timezone.now()
    progresses = sync_attempt_section_progress(locked_attempt, now=now)
    if not progresses:
        raise SectionNavigationError('Ujian ini tidak memiliki section yang dikonfigurasi.')

    target_idx = next((i for i, p in enumerate(progresses) if p.section_id == section_id), None)
    if target_idx is None:
        raise SectionNavigationError(f'Section #{section_id} tidak ditemukan pada attempt ini.')

    current = progresses[target_idx]
    if current.status != AttemptSectionProgress.Status.ACTIVE:
        raise SectionNavigationError(
            f'Section "{current.section.name}" berstatus {current.status} dan bukan section aktif saat ini.'
        )

    current.status = AttemptSectionProgress.Status.COMPLETED
    current.completed_at = now
    updated = [current]

    next_active_section_id = None
    if target_idx + 1 < len(progresses):
        nxt = progresses[target_idx + 1]
        if nxt.status == AttemptSectionProgress.Status.LOCKED:
            nxt.status = AttemptSectionProgress.Status.ACTIVE
            nxt.started_at = now
            nxt.expires_at = _compute_section_expiry(
                locked_attempt,
                nxt.section.duration_minutes,
                now,
            )
            updated.append(nxt)
            next_active_section_id = nxt.section_id

    AttemptSectionProgress.objects.bulk_update(
        updated,
        fields=['status', 'started_at', 'expires_at', 'completed_at'],
    )
    locked_attempt.last_activity_at = now
    locked_attempt.save(update_fields=['last_activity_at'])

    serialized = serialize_attempt_section_progress(locked_attempt, now=now)
    all_completed = all(
        row['status'] in {
            AttemptSectionProgress.Status.COMPLETED,
            AttemptSectionProgress.Status.EXPIRED,
        }
        for row in serialized
    )
    return {
        'attempt_id': locked_attempt.id,
        'active_section_id': next_active_section_id,
        'all_sections_completed': all_completed,
        'section_progress': serialized,
    }
