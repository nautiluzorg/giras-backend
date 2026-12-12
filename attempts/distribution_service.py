"""Exam score distribution, quartile (Q1/Median/Q3), and histogram analytics."""

from __future__ import annotations

import math

from exams.models import Exam

from .models import Attempt, AttemptScore


def _percentile(sorted_vals: list[float], p: float) -> float | None:
    if not sorted_vals:
        return None
    if len(sorted_vals) == 1:
        return round(sorted_vals[0], 3)
    k = (len(sorted_vals) - 1) * p
    low = math.floor(k)
    high = math.ceil(k)
    if low == high:
        return round(sorted_vals[int(k)], 3)
    interp = sorted_vals[low] + (sorted_vals[high] - sorted_vals[low]) * (k - low)
    return round(interp, 3)


def build_exam_score_distribution(
    exam: Exam,
    *,
    organization_id: int | None = None,
    session_id: int | None = None,
    bin_count: int = 10,
) -> dict:
    """Compute score distribution, quartiles, and percentage histogram in O(1) SQL."""
    bin_count = max(2, min(20, int(bin_count)))

    qs = (
        AttemptScore.objects
        .filter(
            attempt__exam=exam,
            attempt__status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
        )
        .values_list('total_score', 'percentage', 'is_passed', 'scaled_score')
    )
    if organization_id is not None:
        qs = qs.filter(attempt__organization_id=organization_id)
    if session_id is not None:
        qs = qs.filter(attempt__exam_session_id=session_id)

    rows = list(qs)
    count = len(rows)

    step = 100.0 / bin_count
    histogram = [
        {
            'label': f'{int(round(i * step))}–{int(round((i + 1) * step))}%',
            'min_pct': round(i * step, 2),
            'max_pct': round((i + 1) * step, 2),
            'count': 0,
        }
        for i in range(bin_count)
    ]

    if count == 0:
        return {
            'exam_id': exam.id,
            'exam_title': exam.title,
            'attempt_count': 0,
            'pass_count': 0,
            'pass_rate_pct': None,
            'mean_score': None,
            'std_dev': None,
            'min_score': None,
            'max_score': None,
            'q1': None,
            'median': None,
            'q3': None,
            'mean_percentage': None,
            'mean_scaled_score': None,
            'histogram': histogram,
        }

    scores = sorted(float(r[0]) for r in rows)
    percentages = [float(r[1]) for r in rows]
    pass_flags = [r[2] for r in rows if r[2] is not None]
    scaled_values = [float(r[3]) for r in rows if r[3] is not None]

    mean_score = sum(scores) / count
    variance = sum((x - mean_score) ** 2 for x in scores) / count
    std_dev = math.sqrt(variance)

    pass_count = sum(1 for f in pass_flags if f)
    pass_rate = round((pass_count / len(pass_flags)) * 100.0, 2) if pass_flags else None

    for pct in percentages:
        clamped = max(0.0, min(100.0, pct))
        idx = min(bin_count - 1, int(clamped / step))
        histogram[idx]['count'] += 1

    return {
        'exam_id': exam.id,
        'exam_title': exam.title,
        'attempt_count': count,
        'pass_count': pass_count,
        'pass_rate_pct': pass_rate,
        'mean_score': round(mean_score, 3),
        'std_dev': round(std_dev, 3),
        'min_score': round(scores[0], 3),
        'max_score': round(scores[-1], 3),
        'q1': _percentile(scores, 0.25),
        'median': _percentile(scores, 0.50),
        'q3': _percentile(scores, 0.75),
        'mean_percentage': round(sum(percentages) / count, 2),
        'mean_scaled_score': (
            round(sum(scaled_values) / len(scaled_values), 3) if scaled_values else None
        ),
        'histogram': histogram,
    }
