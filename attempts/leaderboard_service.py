"""SQL-optimized leaderboard queries (O(limit) Python memory for high-scale tryouts)."""

from __future__ import annotations

from datetime import datetime
from datetime import timezone as dt_timezone

from django.db.models import Max, Min

from .models import Attempt

_MAX_DT = datetime(9999, 12, 31, 23, 59, 59, tzinfo=dt_timezone.utc)


def _scored_attempts_qs(exam_id: int):
    return Attempt.objects.filter(
        exam_id=exam_id,
        status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
        score_summary__isnull=False,
    )


def _attempt_rank_key(attempt: Attempt):
    return (
        -attempt.score_summary.total_score,
        attempt.finished_at or _MAX_DT,
        attempt.id,
    )


def get_exam_top_leaderboard_attempts(
    exam_id: int,
    *,
    limit: int = 50,
    include_anonymous: bool = True,
) -> list[Attempt]:
    """Return top `limit` best-attempt-per-participant rows using SQL aggregation."""
    base_qs = _scored_attempts_qs(exam_id)

    # 1. SQL GROUP BY selects only the top `limit` participants (with boundary-tie handling)
    top_groups = list(
        base_qs.filter(participant_id__isnull=False)
        .values('participant_id')
        .annotate(
            best_score=Max('score_summary__total_score'),
            earliest_finish=Min('finished_at'),
        )
        .order_by('-best_score', 'earliest_finish', 'participant_id')[:limit]
    )

    candidate_pids = {row['participant_id'] for row in top_groups}

    # Include any extra participants tied exactly at the cutoff score so tie-breaking is 100% exact
    if len(top_groups) == limit and top_groups:
        cutoff_score = top_groups[-1]['best_score']
        tied_pids = (
            base_qs.filter(participant_id__isnull=False)
            .values('participant_id')
            .annotate(best_score=Max('score_summary__total_score'))
            .filter(best_score=cutoff_score)
            .values_list('participant_id', flat=True)[: limit * 2]
        )
        candidate_pids.update(tied_pids)

    best_attempts: list[Attempt] = []
    if candidate_pids:
        seen_pids: set[int] = set()
        for attempt in (
            base_qs.filter(participant_id__in=candidate_pids)
            .select_related('score_summary', 'participant', 'participant__profile')
            .order_by('-score_summary__total_score', 'finished_at', 'id')
        ):
            if attempt.participant_id in seen_pids:
                continue
            seen_pids.add(attempt.participant_id)
            best_attempts.append(attempt)

    if include_anonymous:
        anon_attempts = list(
            base_qs.filter(participant_id__isnull=True)
            .select_related('score_summary')
            .order_by('-score_summary__total_score', 'finished_at', 'id')[:limit]
        )
        best_attempts.extend(anon_attempts)

    best_attempts.sort(key=_attempt_rank_key)
    return best_attempts[:limit]


def get_participant_exam_rank(exam_id: int, *, user_id: int) -> tuple[int | None, int]:
    """Return (my_rank, total_participants) for an exam using SQL aggregation."""
    base_qs = _scored_attempts_qs(exam_id).filter(participant_id__isnull=False)
    total_participants = base_qs.values('participant_id').distinct().count()
    if total_participants == 0:
        return None, 0

    my_best = (
        base_qs.filter(participant_id=user_id)
        .select_related('score_summary')
        .order_by('-score_summary__total_score', 'finished_at', 'id')
        .first()
    )
    if my_best is None:
        return None, total_participants

    my_score = my_best.score_summary.total_score
    my_key = _attempt_rank_key(my_best)

    # Strictly higher best score counted in SQL
    strictly_higher = (
        base_qs.values('participant_id')
        .annotate(best_score=Max('score_summary__total_score'))
        .filter(best_score__gt=my_score)
        .count()
    )

    # Tie-breaker among participants with identical best score
    tied_pids = list(
        base_qs.exclude(participant_id=user_id)
        .values('participant_id')
        .annotate(best_score=Max('score_summary__total_score'))
        .filter(best_score=my_score)
        .values_list('participant_id', flat=True)
    )
    tied_ahead = 0
    if tied_pids:
        seen: set[int] = set()
        for att in (
            base_qs.filter(participant_id__in=tied_pids)
            .select_related('score_summary')
            .order_by('-score_summary__total_score', 'finished_at', 'id')
        ):
            if att.participant_id in seen:
                continue
            seen.add(att.participant_id)
            if _attempt_rank_key(att) < my_key:
                tied_ahead += 1

    return strictly_higher + tied_ahead + 1, total_participants
