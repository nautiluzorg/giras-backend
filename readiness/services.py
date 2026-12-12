"""O(1) SQL readiness summary & trend computation for Non-CBT trackers."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from .models import ParticipantReadinessEntry, ReadinessMetricDefinition, ReadinessTrack


def _compute_target_progress_pct(
    latest: Decimal | None,
    target: Decimal | None,
    *,
    higher_is_better: bool,
) -> float | None:
    if latest is None or target is None or target <= 0:
        return None
    if higher_is_better:
        pct = float((latest / target) * Decimal('100'))
    else:
        if latest <= 0:
            pct = 100.0
        else:
            pct = float((target / latest) * Decimal('100'))
    return round(max(0.0, min(150.0, pct)), 2)


def build_participant_readiness_summary(user, track: ReadinessTrack) -> dict:
    """Build non-CBT progress summary, checklist completion, and trend history in 2 SQL queries."""
    metrics = list(
        track.metrics.filter(is_active=True).order_by('display_order', 'id')
    )
    metric_ids = [m.id for m in metrics]

    entries_by_metric: dict[int, list[ParticipantReadinessEntry]] = defaultdict(list)
    if metric_ids:
        all_entries = (
            ParticipantReadinessEntry.objects
            .filter(participant=user, metric_id__in=metric_ids)
            .order_by('recorded_date', 'id')
        )
        for entry in all_entries:
            entries_by_metric[entry.metric_id].append(entry)

    checklist_total = 0
    checklist_completed = 0
    numeric_total = 0
    numeric_on_target = 0
    grade_values: list[float] = []
    metric_summaries = []

    for metric in metrics:
        entries = entries_by_metric.get(metric.id, [])
        entry_count = len(entries)
        latest_entry = entries[-1] if entries else None

        if metric.metric_type == ReadinessMetricDefinition.MetricType.CHECKLIST:
            checklist_total += 1
            completed = bool(latest_entry and latest_entry.is_completed)
            if completed:
                checklist_completed += 1
            metric_summaries.append({
                'metric_id': metric.id,
                'code': metric.code,
                'name': metric.name,
                'metric_type': metric.metric_type,
                'unit': metric.unit,
                'target_value': None,
                'higher_is_better': metric.higher_is_better,
                'guidance': metric.guidance,
                'entry_count': entry_count,
                'is_completed': completed,
                'latest_value': None,
                'first_value': None,
                'best_value': None,
                'delta_from_first': None,
                'target_progress_pct': 100.0 if completed else 0.0,
                'latest_recorded_date': (
                    latest_entry.recorded_date.isoformat() if latest_entry else None
                ),
                'history': [
                    {
                        'id': e.id,
                        'recorded_date': e.recorded_date.isoformat(),
                        'period_label': e.period_label,
                        'numeric_value': None,
                        'is_completed': e.is_completed,
                        'notes': e.notes,
                    }
                    for e in entries[-12:]
                ],
            })
            continue

        numeric_entries = [e for e in entries if e.numeric_value is not None]
        latest_val = numeric_entries[-1].numeric_value if numeric_entries else None
        first_val = numeric_entries[0].numeric_value if numeric_entries else None
        if numeric_entries:
            vals = [e.numeric_value for e in numeric_entries]
            best_val = max(vals) if metric.higher_is_better else min(vals)
            delta = (latest_val - first_val) if (latest_val is not None and first_val is not None) else None
        else:
            best_val = None
            delta = None

        progress_pct = _compute_target_progress_pct(
            latest_val,
            metric.target_value,
            higher_is_better=metric.higher_is_better,
        )

        if metric.metric_type == ReadinessMetricDefinition.MetricType.GRADE_AVG:
            if latest_val is not None:
                grade_values.append(float(latest_val))
        else:
            numeric_total += 1
            if progress_pct is not None and progress_pct >= 100.0:
                numeric_on_target += 1

        metric_summaries.append({
            'metric_id': metric.id,
            'code': metric.code,
            'name': metric.name,
            'metric_type': metric.metric_type,
            'unit': metric.unit,
            'target_value': str(metric.target_value) if metric.target_value is not None else None,
            'higher_is_better': metric.higher_is_better,
            'guidance': metric.guidance,
            'entry_count': entry_count,
            'is_completed': None,
            'latest_value': str(latest_val) if latest_val is not None else None,
            'first_value': str(first_val) if first_val is not None else None,
            'best_value': str(best_val) if best_val is not None else None,
            'delta_from_first': str(delta) if delta is not None else None,
            'target_progress_pct': progress_pct,
            'latest_recorded_date': (
                numeric_entries[-1].recorded_date.isoformat() if numeric_entries else None
            ),
            'history': [
                {
                    'id': e.id,
                    'recorded_date': e.recorded_date.isoformat(),
                    'period_label': e.period_label,
                    'numeric_value': str(e.numeric_value) if e.numeric_value is not None else None,
                    'is_completed': e.is_completed,
                    'notes': e.notes,
                }
                for e in entries[-12:]
            ],
        })

    checklist_pct = (
        round((checklist_completed / checklist_total) * 100.0, 2)
        if checklist_total > 0
        else None
    )
    grade_avg_mean = (
        round(sum(grade_values) / len(grade_values), 2)
        if grade_values
        else None
    )

    return {
        'track_id': track.id,
        'slug': track.slug,
        'title': track.title,
        'category_type': track.category_type,
        'category_type_label': track.get_category_type_display(),
        'is_cbt_replacement': False,
        'effective_disclaimer': track.get_effective_disclaimer(),
        'checklist_total': checklist_total,
        'checklist_completed': checklist_completed,
        'checklist_pct': checklist_pct,
        'numeric_total': numeric_total,
        'numeric_on_target': numeric_on_target,
        'grade_avg_mean': grade_avg_mean,
        'metrics': metric_summaries,
    }
