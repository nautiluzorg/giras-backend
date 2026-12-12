"""Diagnostic aggregations per Subject, Topic, and Competency (Referensi Bagian 6 & 10)."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal

from exams.models import AssessmentItemSnapshot

from .models import Attempt, AttemptResponse


def _item_max_score(item: AssessmentItemSnapshot) -> Decimal:
    option_scores = [
        opt.option_score_snapshot
        for opt in item.options.all()
        if opt.option_score_snapshot is not None
    ]
    if item.scoring_rule == 'OPTION_SCORE' or option_scores:
        return max(option_scores) if option_scores else item.weight
    return item.weight


def _is_response_answered(response: AttemptResponse | None) -> bool:
    if response is None:
        return False
    if response.selected_option_id is not None:
        return True
    if response.graded_at is not None:
        return True
    if (response.answer_text or '').strip():
        return True
    if any(str(v or '').strip() for v in (response.matching_answers or {}).values()):
        return True
    return bool(list(response.selected_options.all()))


def _new_bucket(meta: dict) -> dict:
    return {
        **meta,
        'total_items': 0,
        'answered_items': 0,
        'correct_items': 0,
        'total_score': Decimal('0'),
        'max_score': Decimal('0'),
    }


def _accumulate(bucket: dict, *, item_max: Decimal, response: AttemptResponse | None) -> None:
    bucket['total_items'] += 1
    bucket['max_score'] += item_max
    if _is_response_answered(response):
        bucket['answered_items'] += 1
    if response is not None:
        if response.is_correct is True:
            bucket['correct_items'] += 1
        bucket['total_score'] += response.score


def _finalize_buckets(buckets: dict) -> list[dict]:
    results = []
    for entry in buckets.values():
        max_score = entry['max_score']
        total_score = entry['total_score']
        total_items = entry['total_items']
        correct_items = entry['correct_items']
        raw_pct = (
            max(Decimal('0'), (total_score / max_score) * Decimal('100'))
            if max_score > 0
            else Decimal('0')
        )
        accuracy_pct = (correct_items / total_items * 100.0) if total_items > 0 else 0.0

        row = {
            key: value
            for key, value in entry.items()
            if key not in {'total_score', 'max_score'}
        }
        row['total_score'] = round(float(total_score), 3)
        row['max_score'] = round(float(max_score), 3)
        row['percentage'] = round(float(raw_pct), 1)
        row['accuracy_percentage'] = round(accuracy_pct, 1)
        results.append(row)

    results.sort(key=lambda item: (item['percentage'], item['accuracy_percentage']))
    return results


def _aggregate_item_pairs(pairs) -> dict:
    subject_buckets: dict[int, dict] = {}
    topic_buckets: dict[int, dict] = {}
    competency_buckets: dict[int, dict] = {}

    for item, response in pairs:
        qv = getattr(item, 'question_version', None)
        if qv is None:
            continue
        item_max = _item_max_score(item)

        if qv.subject_id and qv.subject is not None:
            if qv.subject_id not in subject_buckets:
                subject_buckets[qv.subject_id] = _new_bucket({
                    'subject_id': qv.subject_id,
                    'subject_code': qv.subject.code,
                    'subject_name': qv.subject.name,
                })
            _accumulate(subject_buckets[qv.subject_id], item_max=item_max, response=response)

        if qv.topic_id and qv.topic is not None:
            if qv.topic_id not in topic_buckets:
                topic_buckets[qv.topic_id] = _new_bucket({
                    'topic_id': qv.topic_id,
                    'topic_name': qv.topic.name,
                    'subject_id': qv.topic.subject_id,
                    'subject_name': (
                        qv.subject.name
                        if qv.subject_id and qv.subject is not None
                        else ''
                    ),
                })
            _accumulate(topic_buckets[qv.topic_id], item_max=item_max, response=response)

        for comp in qv.competencies.all():
            if comp.id not in competency_buckets:
                competency_buckets[comp.id] = _new_bucket({
                    'competency_id': comp.id,
                    'competency_code': comp.code,
                    'competency_name': comp.name,
                })
            _accumulate(competency_buckets[comp.id], item_max=item_max, response=response)

    subject_diagnostics = _finalize_buckets(subject_buckets)
    topic_diagnostics = _finalize_buckets(topic_buckets)
    competency_diagnostics = _finalize_buckets(competency_buckets)
    return {
        'subject_diagnostics': subject_diagnostics,
        'topic_diagnostics': topic_diagnostics,
        'competency_diagnostics': competency_diagnostics,
    }


def build_attempt_diagnostics(
    items: list[AssessmentItemSnapshot],
    responses_by_item: dict[int, AttemptResponse],
) -> dict:
    """Compute subject, topic, and competency diagnostics for a single attempt."""
    pairs = [(item, responses_by_item.get(item.id)) for item in items]
    return _aggregate_item_pairs(pairs)


def build_diagnostics_for_attempts(completed_attempts: list[Attempt]) -> dict:
    """Compute cumulative subject/topic/competency diagnostics for a list of completed attempts."""
    valid_attempts = [
        att for att in completed_attempts if att.assessment_revision_id is not None
    ]
    if not valid_attempts:
        return {
            'subject_diagnostics': [],
            'topic_diagnostics': [],
            'competency_diagnostics': [],
            'weakest_topics': [],
        }

    attempt_ids = [att.id for att in valid_attempts]
    revision_ids = list({att.assessment_revision_id for att in valid_attempts})

    items_by_revision: dict[int, list[AssessmentItemSnapshot]] = defaultdict(list)
    for item in (
        AssessmentItemSnapshot.objects.filter(revision_id__in=revision_ids)
        .select_related(
            'question_version',
            'question_version__subject',
            'question_version__topic',
        )
        .prefetch_related('options', 'question_version__competencies')
        .order_by('revision_id', 'question_order')
    ):
        items_by_revision[item.revision_id].append(item)

    responses_by_key: dict[tuple[int, int], AttemptResponse] = {
        (resp.attempt_id, resp.item_id): resp
        for resp in AttemptResponse.objects.filter(attempt_id__in=attempt_ids).prefetch_related(
            'selected_options'
        )
    }

    pairs = []
    for att in valid_attempts:
        for item in items_by_revision.get(att.assessment_revision_id, []):
            pairs.append((item, responses_by_key.get((att.id, item.id))))

    diagnostics = _aggregate_item_pairs(pairs)
    diagnostics['weakest_topics'] = diagnostics['topic_diagnostics'][:3]
    return diagnostics


def build_participant_diagnostics(user_id: int) -> dict:
    """Compute cumulative subject/topic/competency diagnostics across completed attempts."""
    completed_attempts = list(
        Attempt.objects.filter(
            participant_id=user_id,
            status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
            assessment_revision__isnull=False,
        ).only('id', 'assessment_revision_id')
    )
    return build_diagnostics_for_attempts(completed_attempts)
