from collections import defaultdict
from decimal import Decimal
from math import sqrt

from django.db import transaction
from django.utils import timezone

from .models import (
    AssessmentAnalysisRun,
    Attempt,
    AttemptResponse,
    AttemptScore,
    DistractorStatistic,
    ItemStatistic,
    ReliabilityStatistic,
)


def score_attempt(attempt: Attempt) -> AttemptScore:
    """Score objective responses against immutable assessment snapshots."""
    if not attempt.assessment_revision_id:
        raise ValueError('Attempt belum memiliki assessment revision.')

    items = list(
        attempt.assessment_revision.items.prefetch_related('options').order_by('question_order')
    )
    responses = {
        response.item_id: response
        for response in attempt.responses.select_related('selected_option')
    }

    total_score = Decimal('0')
    max_score = sum((item.weight for item in items), Decimal('0'))

    with transaction.atomic():
        for item in items:
            response = responses.get(item.id)
            if response is None:
                continue

            selected_option = response.selected_option
            if selected_option is not None and selected_option.item_id != item.id:
                raise ValueError('Jawaban memilih opsi dari item assessment yang berbeda.')

            if selected_option is None:
                # Non-objective response types require a future rubric/manual
                # grading workflow. Do not fabricate correctness or score.
                continue

            response.is_correct = selected_option.is_correct_snapshot
            response.score = item.weight if response.is_correct else Decimal('0')
            response.submitted_at = response.submitted_at or timezone.now()
            response.save(update_fields=['is_correct', 'score', 'submitted_at', 'answered_at'])
            total_score += response.score

        percentage = (total_score / max_score * Decimal('100')) if max_score else Decimal('0')
        return AttemptScore.objects.update_or_create(
            attempt=attempt,
            defaults={
                'total_score': total_score,
                'max_score': max_score,
                'percentage': percentage,
            },
        )[0]


def calculate_ctt_analysis(analysis_run: AssessmentAnalysisRun) -> AssessmentAnalysisRun:
    """Calculate CTT counts and objective statistics from selected attempts.

    Responses without an evaluated correctness value are excluded from valid
    response statistics. No statistic is generated when the required sample
    or variance is unavailable.
    """
    attempts = list(
        analysis_run.attempts.filter(
            status=Attempt.Status.SUBMITTED,
            assessment_revision=analysis_run.revision,
        ).order_by('id')
    )
    if not attempts:
        raise ValueError('Analysis membutuhkan minimal satu attempt submitted.')

    items = list(
        analysis_run.revision.items.prefetch_related('options').order_by('question_order')
    )
    response_rows = list(
        AttemptResponse.objects.filter(
            attempt__in=attempts,
            item__in=items,
        ).select_related('selected_option')
    )
    responses_by_item = defaultdict(list)
    responses_by_attempt = defaultdict(dict)
    for response in response_rows:
        responses_by_item[response.item_id].append(response)
        responses_by_attempt[response.attempt_id][response.item_id] = response

    total_scores = {}
    for attempt in attempts:
        total_scores[attempt.id] = float(score_attempt(attempt).total_score)

    for response in response_rows:
        response.refresh_from_db(fields=['is_correct', 'score'])

    with transaction.atomic():
        analysis_run.sample_size = len(attempts)
        analysis_run.status = AssessmentAnalysisRun.Status.RUNNING
        analysis_run.save(update_fields=['sample_size', 'status'])

        for item in items:
            evaluated = [
                response
                for response in responses_by_item[item.id]
                if response.is_correct is not None
            ]
            correct = sum(1 for response in evaluated if response.is_correct)
            incorrect = len(evaluated) - correct
            omitted = len(attempts) - len(evaluated)
            facility = Decimal(correct) / Decimal(len(evaluated)) if evaluated else None
            point_biserial = _calculate_point_biserial(
                evaluated,
                total_scores,
                item.weight,
            )

            ItemStatistic.objects.update_or_create(
                analysis_run=analysis_run,
                item=item,
                defaults={
                    'valid_responses': len(evaluated),
                    'correct_responses': correct,
                    'incorrect_responses': incorrect,
                    'omitted_responses': omitted,
                    'facility_index': facility,
                    'point_biserial': point_biserial,
                },
            )

            option_counts = defaultdict(int)
            for response in evaluated:
                if response.selected_option_id:
                    option_counts[response.selected_option_id] += 1

            for option in item.options.all():
                selection_count = option_counts[option.id]
                selection_rate = (
                    Decimal(selection_count) / Decimal(len(evaluated))
                    if evaluated
                    else None
                )
                DistractorStatistic.objects.update_or_create(
                    analysis_run=analysis_run,
                    option=option,
                    defaults={
                        'selection_count': selection_count,
                        'selection_rate': selection_rate,
                        'is_effective': None,
                    },
                )

        reliability = _calculate_kr20(items, attempts, responses_by_attempt)
        ReliabilityStatistic.objects.update_or_create(
            analysis_run=analysis_run,
            defaults={
                'method': 'KR-20',
                'coefficient': reliability,
                'item_count': len(items),
                'response_count': len(attempts),
            },
        )

        analysis_run.status = AssessmentAnalysisRun.Status.COMPLETED
        analysis_run.completed_at = timezone.now()
        analysis_run.save(update_fields=['status', 'completed_at'])

    return analysis_run


def _calculate_point_biserial(responses, total_scores, item_weight):
    if len(responses) < 2:
        return None

    values = [
        total_scores[response.attempt_id] - (float(item_weight) if response.is_correct else 0)
        for response in responses
    ]
    if len(set(values)) < 2:
        return None

    correct_values = [value for response, value in zip(responses, values) if response.is_correct]
    incorrect_values = [value for response, value in zip(responses, values) if not response.is_correct]
    if not correct_values or not incorrect_values:
        return None

    mean_correct = sum(correct_values) / len(correct_values)
    mean_incorrect = sum(incorrect_values) / len(incorrect_values)
    mean = sum(values) / len(values)
    variance = sum((value - mean) ** 2 for value in values) / len(values)
    standard_deviation = sqrt(variance)
    if standard_deviation == 0:
        return None

    p = len(correct_values) / len(values)
    q = 1 - p
    return Decimal(str((mean_correct - mean_incorrect) / standard_deviation * sqrt(p * q)))


def _calculate_kr20(items, attempts, responses_by_attempt):
    if len(items) < 2 or len(attempts) < 2:
        return None

    item_scores = []
    total_scores = []
    for attempt in attempts:
        scores = []
        for item in items:
            response = responses_by_attempt[attempt.id].get(item.id)
            scores.append(1 if response and response.is_correct else 0)
        item_scores.append(scores)
        total_scores.append(sum(scores))

    mean_total = sum(total_scores) / len(total_scores)
    variance_total = sum((score - mean_total) ** 2 for score in total_scores) / len(total_scores)
    if variance_total == 0:
        return None

    pq_sum = 0
    for index in range(len(items)):
        p = sum(row[index] for row in item_scores) / len(item_scores)
        pq_sum += p * (1 - p)

    item_count = len(items)
    return Decimal(str((item_count / (item_count - 1)) * (1 - pq_sum / variance_total)))
