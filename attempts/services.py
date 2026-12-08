import random
from collections import defaultdict
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from math import sqrt

from django.db import transaction
from django.utils import timezone

from config.cache_utils import invalidate_exam_leaderboard_cache
from config.permissions import is_admin_user
from exams.models import (
    AssessmentItemSnapshot,
    AssessmentOptionSnapshot,
    Exam,
    ExamEnrollment,
)
from exams.services import get_active_revision

from .models import (
    AssessmentAnalysisRun,
    Attempt,
    AttemptItemOrder,
    AttemptResponse,
    AttemptScore,
    AttemptSectionScore,
    DistractorStatistic,
    ItemStatistic,
    ReliabilityStatistic,
)

SCORE_QUANT = Decimal('0.001')
PERCENT_QUANT = Decimal('0.001')
STAT_QUANT = Decimal('0.00001')


class AttemptError(ValueError):
    """Base error for attempt lifecycle operations."""


class AttemptStateError(AttemptError):
    """Raised when an operation is invalid for the current attempt state."""


class AttemptForbiddenError(AttemptError):
    """Raised when a participant does not have active enrollment for a restricted exam."""


class AttemptExpiredError(AttemptStateError):
    """Raised when an attempt has passed its expiration deadline."""


class AttemptValidationError(AttemptError):
    """Raised when response input does not match the attempt's snapshot."""


def _quantize_stat(value: Decimal | float | None) -> Decimal | None:
    if value is None:
        return None
    decimal_value = value if isinstance(value, Decimal) else Decimal(str(value))
    return decimal_value.quantize(STAT_QUANT, rounding=ROUND_HALF_UP)


def _create_attempt_item_orders(attempt: Attempt, exam: Exam, *, seed: int | None = None):
    if not exam.shuffle_questions and not exam.shuffle_options:
        return

    items = list(
        attempt.assessment_revision.items
        .select_related('section')
        .prefetch_related('options')
        .order_by('section__section_order', 'question_order')
    )
    if not items:
        return

    rng = random.Random(seed if seed is not None else attempt.pk)

    if exam.shuffle_questions:
        grouped = defaultdict(list)
        section_order_keys = []
        for item in items:
            key = item.section_id
            if key not in grouped:
                section_order_keys.append(key)
            grouped[key].append(item)

        ordered_items = []
        for key in section_order_keys:
            group_items = grouped[key]
            rng.shuffle(group_items)
            ordered_items.extend(group_items)
    else:
        ordered_items = items

    order_rows = []
    for display_order, item in enumerate(ordered_items, start=1):
        opt_ids = [opt.id for opt in item.options.all().order_by('option_order')]
        if exam.shuffle_options and len(opt_ids) > 1:
            rng.shuffle(opt_ids)
        order_rows.append(
            AttemptItemOrder(
                attempt=attempt,
                item=item,
                display_order=display_order,
                option_order_ids=opt_ids,
            )
        )
    AttemptItemOrder.objects.bulk_create(order_rows)


@transaction.atomic
def start_attempt(
    exam: Exam,
    *,
    participant_id: int | None = None,
    user=None,
    seed: int | None = None,
) -> Attempt:
    """Create an IN_PROGRESS attempt bound to the exam's active revision with policy checks."""
    now = timezone.now()
    if exam.available_from and now < exam.available_from:
        raise AttemptStateError('Ujian belum dibuka sesuai jadwal.')
    if exam.available_until and now > exam.available_until:
        raise AttemptStateError('Periode pengerjaan ujian sudah ditutup.')

    if not exam.is_free and user is not None and not is_admin_user(user):
        enrollment = ExamEnrollment.objects.filter(
            exam=exam,
            user=user,
            status=ExamEnrollment.Status.ACTIVE,
        ).first()
        if enrollment is None or (enrollment.expires_at and now > enrollment.expires_at):
            raise AttemptForbiddenError(
                'Anda belum terdaftar atau tidak memiliki akses aktif untuk tryout ini.'
            )

    if exam.max_attempts > 0 and participant_id is not None:
        existing_count = Attempt.objects.filter(
            exam=exam,
            participant_id=participant_id,
        ).count()
        if existing_count >= exam.max_attempts:
            raise AttemptStateError(
                f'Batas maksimal percobaan ({exam.max_attempts}x) untuk ujian ini telah tercapai.'
            )

    revision = get_active_revision(exam)
    if revision is None:
        raise AttemptStateError('Exam belum memiliki revision yang dipublish.')

    attempt = Attempt.objects.create(
        exam=exam,
        assessment_revision=revision,
        participant_id=participant_id,
    )
    attempt.expires_at = attempt.started_at + timedelta(minutes=exam.duration)
    attempt.save(update_fields=['expires_at'])
    _create_attempt_item_orders(attempt, exam, seed=seed)
    return attempt


def _expire_locked_attempt(locked_attempt: Attempt) -> Attempt:
    locked_attempt.status = Attempt.Status.EXPIRED
    locked_attempt.finished_at = locked_attempt.expires_at or timezone.now()
    locked_attempt.save(update_fields=['status', 'finished_at'])
    if locked_attempt.assessment_revision_id:
        score_attempt(locked_attempt)
    return locked_attempt


def sync_attempt_expiration(attempt: Attempt) -> Attempt:
    """Transition an IN_PROGRESS attempt to EXPIRED if its deadline has passed."""
    if attempt.status != Attempt.Status.IN_PROGRESS or not attempt.is_expired():
        return attempt

    with transaction.atomic():
        locked_attempt = Attempt.objects.select_for_update().get(pk=attempt.pk)
        if locked_attempt.status == Attempt.Status.IN_PROGRESS and locked_attempt.is_expired():
            return _expire_locked_attempt(locked_attempt)
        return locked_attempt


def save_attempt_response(
    attempt: Attempt,
    *,
    item_id: int,
    selected_option_id: int | None = None,
    selected_option_ids: list[int] | None = None,
    answer_text: str = '',
) -> AttemptResponse:
    """Save or update a participant response against an active attempt snapshot."""
    expired = False

    with transaction.atomic():
        locked_attempt = Attempt.objects.select_for_update().get(pk=attempt.pk)
        if not locked_attempt.assessment_revision_id:
            raise AttemptStateError('Attempt belum memiliki assessment revision.')

        if locked_attempt.status != Attempt.Status.IN_PROGRESS:
            raise AttemptStateError('Attempt sudah disubmit atau kedaluwarsa.')

        if locked_attempt.is_expired():
            _expire_locked_attempt(locked_attempt)
            expired = True
        else:
            item = AssessmentItemSnapshot.objects.filter(
                pk=item_id,
                revision_id=locked_attempt.assessment_revision_id,
            ).first()
            if item is None:
                raise AttemptValidationError(
                    'Item soal tidak ditemukan pada revision attempt ini.'
                )

            selected_option = None
            multi_options = None

            if item.question_type_snapshot == 'MULTIPLE_CHOICE':
                if selected_option_ids is not None:
                    unique_ids = list(dict.fromkeys(selected_option_ids))
                    found_options = list(
                        AssessmentOptionSnapshot.objects.filter(
                            pk__in=unique_ids,
                            item_id=item.id,
                        )
                    )
                    if len(found_options) != len(unique_ids):
                        raise AttemptValidationError(
                            'Satu atau lebih opsi jawaban tidak valid untuk item soal ini.'
                        )
                    multi_options = found_options
                elif selected_option_id is not None:
                    option = AssessmentOptionSnapshot.objects.filter(
                        pk=selected_option_id,
                        item_id=item.id,
                    ).first()
                    if option is None:
                        raise AttemptValidationError(
                            'Opsi jawaban tidak valid untuk item soal ini.'
                        )
                    multi_options = [option]
                else:
                    multi_options = []
            else:
                if selected_option_id is not None:
                    selected_option = AssessmentOptionSnapshot.objects.filter(
                        pk=selected_option_id,
                        item_id=item.id,
                    ).first()
                    if selected_option is None:
                        raise AttemptValidationError(
                            'Opsi jawaban tidak valid untuk item soal ini.'
                        )

            response, _ = AttemptResponse.objects.update_or_create(
                attempt=locked_attempt,
                item=item,
                defaults={
                    'selected_option': selected_option,
                    'answer_text': answer_text or '',
                },
            )
            if multi_options is not None:
                response.selected_options.set(multi_options)
            else:
                response.selected_options.clear()

    if expired:
        raise AttemptExpiredError('Waktu pengerjaan ujian telah habis.')

    return response


@transaction.atomic
def submit_attempt(attempt: Attempt) -> tuple[Attempt, AttemptScore]:
    """Finalize an IN_PROGRESS attempt and compute its immutable snapshot score."""
    locked_attempt = Attempt.objects.select_for_update().get(pk=attempt.pk)
    if not locked_attempt.assessment_revision_id:
        raise AttemptStateError('Attempt belum memiliki assessment revision.')

    if locked_attempt.status != Attempt.Status.IN_PROGRESS:
        raise AttemptStateError('Attempt sudah disubmit atau kedaluwarsa.')

    now = timezone.now()
    if locked_attempt.is_expired(now=now):
        locked_attempt.status = Attempt.Status.EXPIRED
        locked_attempt.finished_at = locked_attempt.expires_at or now
    else:
        locked_attempt.status = Attempt.Status.SUBMITTED
        locked_attempt.finished_at = now

    locked_attempt.save(update_fields=['status', 'finished_at'])
    locked_attempt.responses.filter(submitted_at__isnull=True).update(
        submitted_at=locked_attempt.finished_at
    )
    score = score_attempt(locked_attempt)
    exam_id = locked_attempt.exam_id
    transaction.on_commit(lambda: invalidate_exam_leaderboard_cache(exam_id))
    return locked_attempt, score


@transaction.atomic
def grade_attempt_response(
    response: AttemptResponse,
    *,
    grader,
    score: Decimal,
    is_correct: bool | None = None,
    grading_notes: str = '',
) -> tuple[AttemptResponse, AttemptScore]:
    """Manually grade a non-objective (or overridden) response and recalculate AttemptScore."""
    if grader is None:
        raise AttemptValidationError('Grader wajib diisi.')

    locked_attempt = Attempt.objects.select_for_update().get(pk=response.attempt_id)
    if locked_attempt.status == Attempt.Status.IN_PROGRESS:
        raise AttemptStateError(
            'Attempt masih IN_PROGRESS dan belum dapat dinilai secara manual.'
        )

    locked_response = (
        AttemptResponse.objects
        .select_for_update()
        .select_related('item')
        .get(pk=response.pk, attempt_id=locked_attempt.pk)
    )
    max_weight = locked_response.item.weight
    decimal_score = Decimal(str(score)).quantize(SCORE_QUANT, rounding=ROUND_HALF_UP)
    if decimal_score < Decimal('0') or decimal_score > max_weight:
        raise AttemptValidationError(
            f'Skor harus berada antara 0 dan bobot soal ({max_weight}).'
        )

    locked_response.score = decimal_score
    locked_response.is_correct = (
        (decimal_score >= max_weight) if is_correct is None else bool(is_correct)
    )
    locked_response.graded_by = grader
    locked_response.graded_at = timezone.now()
    locked_response.grading_notes = grading_notes or ''
    locked_response.save(
        update_fields=['score', 'is_correct', 'graded_by', 'graded_at', 'grading_notes']
    )

    attempt_score = score_attempt(locked_attempt)
    exam_id = locked_attempt.exam_id
    transaction.on_commit(lambda: invalidate_exam_leaderboard_cache(exam_id))
    return locked_response, attempt_score


def _item_max_score(item: AssessmentItemSnapshot) -> Decimal:
    option_scores = [
        opt.option_score_snapshot
        for opt in item.options.all()
        if opt.option_score_snapshot is not None
    ]
    if item.scoring_rule == 'OPTION_SCORE' or option_scores:
        return max(option_scores) if option_scores else item.weight
    return item.weight


def _evaluate_text_response(item: AssessmentItemSnapshot, answer_text: str) -> bool | None:
    expected = (item.expected_answer_snapshot or '').strip()
    given = (answer_text or '').strip()
    if not expected or not given:
        return None

    if item.question_type_snapshot == 'NUMERICAL':
        try:
            given_val = Decimal(given.replace(',', '.'))
            expected_val = Decimal(expected.replace(',', '.'))
        except InvalidOperation:
            return False
        tolerance = item.numerical_tolerance_snapshot or Decimal('0')
        return abs(given_val - expected_val) <= tolerance

    if item.question_type_snapshot == 'SHORT_ANSWER':
        acceptable = {part.strip().casefold() for part in expected.split('|') if part.strip()}
        return given.casefold() in acceptable

    return None


def score_attempt(attempt: Attempt) -> AttemptScore:
    """Score responses (standard, TKP option_score, multi-select, exact/numerical, manual) & sections."""
    if not attempt.assessment_revision_id:
        raise ValueError('Attempt belum memiliki assessment revision.')

    items = list(
        attempt.assessment_revision.items
        .select_related('section')
        .prefetch_related('options')
        .order_by('question_order')
    )
    sections = list(attempt.assessment_revision.sections.order_by('section_order'))
    responses = {
        response.item_id: response
        for response in attempt.responses.select_related('selected_option').prefetch_related(
            'selected_options'
        )
    }

    total_score = Decimal('0')
    max_score = Decimal('0')
    section_totals: dict[int, Decimal] = defaultdict(lambda: Decimal('0'))
    section_maxes: dict[int, Decimal] = defaultdict(lambda: Decimal('0'))
    now = timezone.now()
    responses_to_update = []

    with transaction.atomic():
        for item in items:
            item_max = _item_max_score(item)
            max_score += item_max
            if item.section_id:
                section_maxes[item.section_id] += item_max

            response = responses.get(item.id)
            if response is None:
                continue

            if response.graded_at is not None:
                total_score += response.score
                if item.section_id:
                    section_totals[item.section_id] += response.score
                continue

            if item.question_type_snapshot == 'MULTIPLE_CHOICE':
                chosen_options = list(response.selected_options.all())
                if any(opt.item_id != item.id for opt in chosen_options):
                    raise ValueError('Jawaban memilih opsi dari item assessment yang berbeda.')
                if not chosen_options:
                    continue

                correct_ids = {opt.id for opt in item.options.all() if opt.is_correct_snapshot}
                chosen_ids = {opt.id for opt in chosen_options}
                exact_match = chosen_ids == correct_ids

                if item.scoring_rule == 'MULTI_SELECT_PARTIAL' and correct_ids:
                    hits = len(chosen_ids & correct_ids)
                    wrong = len(chosen_ids - correct_ids)
                    ratio = max(Decimal('0'), Decimal(hits - wrong) / Decimal(len(correct_ids)))
                    response.score = (item.weight * ratio).quantize(
                        SCORE_QUANT, rounding=ROUND_HALF_UP
                    )
                    response.is_correct = exact_match
                else:
                    response.is_correct = exact_match
                    response.score = item.weight if exact_match else Decimal('0')

                response.submitted_at = response.submitted_at or now
                responses_to_update.append(response)
                total_score += response.score
                if item.section_id:
                    section_totals[item.section_id] += response.score
                continue

            selected_option = response.selected_option
            if selected_option is not None and selected_option.item_id != item.id:
                raise ValueError('Jawaban memilih opsi dari item assessment yang berbeda.')

            if selected_option is not None:
                if selected_option.option_score_snapshot is not None:
                    response.score = selected_option.option_score_snapshot
                    response.is_correct = selected_option.option_score_snapshot >= item_max
                else:
                    response.is_correct = selected_option.is_correct_snapshot
                    response.score = item.weight if response.is_correct else Decimal('0')

                response.submitted_at = response.submitted_at or now
                responses_to_update.append(response)
                total_score += response.score
                if item.section_id:
                    section_totals[item.section_id] += response.score
                continue

            # Auto-grade SHORT_ANSWER / NUMERICAL when expected answer is defined
            text_correct = _evaluate_text_response(item, response.answer_text)
            if text_correct is not None:
                response.is_correct = text_correct
                response.score = item.weight if text_correct else Decimal('0')
                response.submitted_at = response.submitted_at or now
                responses_to_update.append(response)
                total_score += response.score
                if item.section_id:
                    section_totals[item.section_id] += response.score

        if responses_to_update:
            AttemptResponse.objects.bulk_update(
                responses_to_update,
                fields=['is_correct', 'score', 'submitted_at'],
            )

        section_pass_flags = []
        for section in sections:
            sec_total = section_totals[section.id]
            sec_max = section_maxes[section.id]
            sec_pct = (
                (sec_total / sec_max * Decimal('100')).quantize(
                    PERCENT_QUANT, rounding=ROUND_HALF_UP
                )
                if sec_max
                else Decimal('0')
            )
            sec_passed = (
                (sec_total >= section.passing_score)
                if section.passing_score is not None
                else None
            )
            if sec_passed is not None:
                section_pass_flags.append(sec_passed)

            AttemptSectionScore.objects.update_or_create(
                attempt=attempt,
                section=section,
                defaults={
                    'total_score': sec_total,
                    'max_score': sec_max,
                    'percentage': sec_pct,
                    'passing_score': section.passing_score,
                    'is_passed': sec_passed,
                },
            )

        exam_passing = attempt.exam.passing_score
        if section_pass_flags and not all(section_pass_flags):
            overall_passed = False
        elif exam_passing is not None:
            overall_passed = total_score >= exam_passing
        elif section_pass_flags:
            overall_passed = True
        else:
            overall_passed = None

        raw_percentage = (
            (total_score / max_score * Decimal('100')) if max_score else Decimal('0')
        )
        percentage = raw_percentage.quantize(PERCENT_QUANT, rounding=ROUND_HALF_UP)

        return AttemptScore.objects.update_or_create(
            attempt=attempt,
            defaults={
                'total_score': total_score,
                'max_score': max_score,
                'percentage': percentage,
                'is_passed': overall_passed,
            },
        )[0]


def calculate_ctt_analysis(analysis_run: AssessmentAnalysisRun) -> AssessmentAnalysisRun:
    """Calculate CTT counts, item/distractor stats, and reliability (KR-20 or Cronbach's Alpha)."""
    analysis_run.status = AssessmentAnalysisRun.Status.RUNNING
    analysis_run.error_message = ''
    analysis_run.save(update_fields=['status', 'error_message'])

    try:
        attempts = list(
            analysis_run.attempts.filter(
                status=Attempt.Status.SUBMITTED,
                assessment_revision=analysis_run.revision,
            )
            .select_related('score_summary')
            .order_by('id')
        )
        if not attempts:
            raise ValueError('Analysis membutuhkan minimal satu attempt submitted.')

        total_scores = {}
        for attempt in attempts:
            try:
                score_summary = attempt.score_summary
            except AttemptScore.DoesNotExist:
                score_summary = score_attempt(attempt)
            total_scores[attempt.id] = float(score_summary.total_score)

        items = list(
            analysis_run.revision.items.prefetch_related('options').order_by('question_order')
        )
        response_rows = list(
            AttemptResponse.objects.filter(
                attempt__in=attempts,
                item__in=items,
            )
            .select_related('selected_option')
            .prefetch_related('selected_options')
        )
        responses_by_item = defaultdict(list)
        responses_by_attempt = defaultdict(dict)
        for response in response_rows:
            responses_by_item[response.item_id].append(response)
            responses_by_attempt[response.attempt_id][response.item_id] = response

        with transaction.atomic():
            analysis_run.sample_size = len(attempts)

            for item in items:
                evaluated = [
                    response
                    for response in responses_by_item[item.id]
                    if response.is_correct is not None
                ]
                correct = sum(1 for response in evaluated if response.is_correct)
                incorrect = len(evaluated) - correct
                omitted = len(attempts) - len(evaluated)
                facility = (
                    _quantize_stat(Decimal(correct) / Decimal(len(evaluated)))
                    if evaluated
                    else None
                )
                point_biserial = _quantize_stat(
                    _calculate_point_biserial(
                        evaluated,
                        total_scores,
                        item.weight,
                    )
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
                    else:
                        for opt in response.selected_options.all():
                            option_counts[opt.id] += 1

                for option in item.options.all():
                    selection_count = option_counts[option.id]
                    selection_rate = (
                        _quantize_stat(Decimal(selection_count) / Decimal(len(evaluated)))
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

            use_cronbach = _requires_cronbach_alpha(items, response_rows)
            if use_cronbach:
                method = 'CRONBACH_ALPHA'
                reliability = _quantize_stat(
                    _calculate_cronbach_alpha(items, attempts, responses_by_attempt)
                )
            else:
                method = 'KR-20'
                reliability = _quantize_stat(
                    _calculate_kr20(items, attempts, responses_by_attempt)
                )

            ReliabilityStatistic.objects.update_or_create(
                analysis_run=analysis_run,
                defaults={
                    'method': method,
                    'coefficient': reliability,
                    'item_count': len(items),
                    'response_count': len(attempts),
                },
            )

            analysis_run.status = AssessmentAnalysisRun.Status.COMPLETED
            analysis_run.completed_at = timezone.now()
            analysis_run.save(update_fields=['sample_size', 'status', 'completed_at'])
    except Exception as exc:
        analysis_run.status = AssessmentAnalysisRun.Status.FAILED
        analysis_run.error_message = str(exc)
        analysis_run.save(update_fields=['status', 'error_message'])
        raise

    return analysis_run


def _requires_cronbach_alpha(items, response_rows) -> bool:
    if len({item.weight for item in items}) > 1:
        return True
    for item in items:
        if item.scoring_rule == 'OPTION_SCORE':
            return True
    for response in response_rows:
        if response.graded_at is not None:
            return True
    return False


def _calculate_point_biserial(responses, total_scores, item_weight):
    if len(responses) < 2:
        return None

    values = [
        total_scores[response.attempt_id] - float(response.score)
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


def _calculate_cronbach_alpha(items, attempts, responses_by_attempt):
    if len(items) < 2 or len(attempts) < 2:
        return None

    matrix = []
    totals = []
    for attempt in attempts:
        row = []
        for item in items:
            response = responses_by_attempt[attempt.id].get(item.id)
            row.append(float(response.score) if response else 0.0)
        matrix.append(row)
        totals.append(sum(row))

    n = len(totals)
    mean_total = sum(totals) / n
    variance_total = sum((t - mean_total) ** 2 for t in totals) / n
    if variance_total == 0:
        return None

    item_variance_sum = 0.0
    for idx in range(len(items)):
        col = [row[idx] for row in matrix]
        col_mean = sum(col) / n
        item_variance_sum += sum((v - col_mean) ** 2 for v in col) / n

    k = len(items)
    return Decimal(str((k / (k - 1)) * (1 - item_variance_sum / variance_total)))
