"""Lightweight exam proctoring & integrity audit service."""

from __future__ import annotations

from collections import Counter

from django.contrib.auth import get_user_model
from django.db import transaction

from exams.models import Exam

from .models import Attempt, AttemptProctoringEvent
from .services import submit_attempt

User = get_user_model()


def extract_client_ip(request) -> str | None:
    forwarded = request.META.get('HTTP_X_FORWARDED_FOR', '').strip()
    if forwarded:
        first_ip = forwarded.split(',')[0].strip()
        if first_ip:
            return first_ip
    remote = request.META.get('REMOTE_ADDR', '').strip()
    return remote or None


def _maybe_auto_submit(attempt: Attempt) -> bool:
    exam = attempt.exam
    if (
        attempt.status == Attempt.Status.IN_PROGRESS
        and exam.max_violations > 0
        and exam.auto_submit_on_violation
        and attempt.violation_count >= exam.max_violations
    ):
        submit_attempt(attempt)
        return True
    return False


@transaction.atomic
def record_proctoring_event(
    *,
    attempt: Attempt,
    event_type: str,
    client_session_id: str = '',
    metadata: dict | None = None,
    ip_address: str | None = None,
    user_agent: str = '',
) -> dict:
    locked = Attempt.objects.select_for_update().select_related('exam').get(pk=attempt.pk)
    clean_session = (client_session_id or '').strip()[:80]
    clean_ua = (user_agent or '')[:300]

    if locked.status != Attempt.Status.IN_PROGRESS:
        return {
            'event': None,
            'violation_count': locked.violation_count,
            'max_violations': locked.exam.max_violations,
            'auto_submitted': False,
            'attempt_status': locked.status,
            'session_conflict': False,
        }

    session_conflict = False
    if clean_session:
        if not locked.active_session_id:
            locked.active_session_id = clean_session
            locked.save(update_fields=['active_session_id'])
        elif locked.active_session_id != clean_session:
            session_conflict = True
            previous_session = locked.active_session_id
            locked.active_session_id = clean_session
            locked.violation_count += 1
            locked.save(update_fields=['active_session_id', 'violation_count'])
            AttemptProctoringEvent.objects.create(
                attempt=locked,
                event_type=AttemptProctoringEvent.EventType.MULTIPLE_SESSION,
                is_violation=True,
                client_session_id=clean_session,
                ip_address=ip_address,
                user_agent=clean_ua,
                metadata={'previous_session_id': previous_session},
            )

    is_violation = event_type in AttemptProctoringEvent.VIOLATION_TYPES
    event = AttemptProctoringEvent.objects.create(
        attempt=locked,
        event_type=event_type,
        is_violation=is_violation,
        client_session_id=clean_session,
        ip_address=ip_address,
        user_agent=clean_ua,
        metadata=metadata or {},
    )
    if is_violation:
        locked.violation_count += 1
        locked.save(update_fields=['violation_count'])

    auto_submitted = _maybe_auto_submit(locked)
    if auto_submitted:
        locked.refresh_from_db(fields=['status'])

    return {
        'event': event,
        'violation_count': locked.violation_count,
        'max_violations': locked.exam.max_violations,
        'auto_submitted': auto_submitted,
        'attempt_status': locked.status,
        'session_conflict': session_conflict,
    }


def build_exam_proctoring_summary(*, exam: Exam) -> list[dict]:
    attempts = list(
        Attempt.objects.filter(exam=exam)
        .select_related('score_summary')
        .prefetch_related('proctoring_events')
        .order_by('-violation_count', '-started_at')[:200]
    )
    participant_ids = {a.participant_id for a in attempts if a.participant_id}
    users_by_id = {
        u.id: u
        for u in User.objects.filter(id__in=participant_ids).select_related('profile')
    }

    summary = []
    for attempt in attempts:
        user = users_by_id.get(attempt.participant_id)
        profile = getattr(user, 'profile', None) if user else None
        score = getattr(attempt, 'score_summary', None)
        events = list(attempt.proctoring_events.all())
        counts = Counter(e.event_type for e in events if e.is_violation)
        last_event_at = events[0].occurred_at if events else None

        summary.append({
            'attempt_id': attempt.id,
            'participant_id': attempt.participant_id,
            'username': user.username if user else f'Peserta #{attempt.participant_id}',
            'full_name': profile.full_name if profile and profile.full_name else '',
            'institution_name': profile.institution_name if profile else '',
            'status': attempt.status,
            'violation_count': attempt.violation_count,
            'event_breakdown': dict(counts),
            'percentage': str(score.percentage) if score is not None else None,
            'last_event_at': last_event_at,
            'started_at': attempt.started_at,
            'finished_at': attempt.finished_at,
        })
    return summary
