from django.db import transaction
from django.utils import timezone

from ..models import (
    AIGenerationCandidate,
    Question,
    QuestionVersion,
    QuestionVersionOption,
)


class AIGenerationValidationError(ValueError):
    """Raised when an AI candidate does not match the internal question schema."""


OBJECTIVE_TYPES = {
    Question.QuestionType.SINGLE_CHOICE,
    Question.QuestionType.MULTIPLE_CHOICE,
    Question.QuestionType.TRUE_FALSE,
}


def normalize_question_payload(payload):
    """Validate and normalize the provider-neutral AI question contract."""
    if not isinstance(payload, dict):
        raise AIGenerationValidationError('Payload kandidat harus berupa object.')

    question_text = payload.get('question_text')
    if not isinstance(question_text, str) or not question_text.strip():
        raise AIGenerationValidationError('question_text wajib diisi.')

    question_type = payload.get(
        'question_type',
        Question.QuestionType.SINGLE_CHOICE,
    )
    if question_type not in Question.QuestionType.values:
        raise AIGenerationValidationError(
            f'question_type tidak dikenal: {question_type}.'
        )

    difficulty = payload.get('difficulty', '') or ''
    if difficulty and difficulty not in Question.Difficulty.values:
        raise AIGenerationValidationError(
            f'difficulty tidak dikenal: {difficulty}.'
        )

    options = payload.get('options', []) or []
    if not isinstance(options, list):
        raise AIGenerationValidationError('options harus berupa list.')

    normalized_options = []
    for index, option in enumerate(options, start=1):
        if not isinstance(option, dict):
            raise AIGenerationValidationError(
                f'Option #{index} harus berupa object.'
            )

        option_text = option.get('option_text')
        if not isinstance(option_text, str) or not option_text.strip():
            raise AIGenerationValidationError(
                f'option_text pada option #{index} wajib diisi.'
            )

        normalized_options.append({
            'option_text': option_text.strip(),
            'order': index,
            'is_correct': bool(option.get('is_correct', False)),
        })

    if question_type in OBJECTIVE_TYPES:
        if len(normalized_options) < 2:
            raise AIGenerationValidationError(
                'Soal objective minimal memiliki dua opsi.'
            )

        correct_count = sum(
            option['is_correct'] for option in normalized_options
        )
        if question_type in {
            Question.QuestionType.SINGLE_CHOICE,
            Question.QuestionType.TRUE_FALSE,
        } and correct_count != 1:
            raise AIGenerationValidationError(
                'Single choice dan true/false harus memiliki tepat satu jawaban benar.'
            )

        if question_type == Question.QuestionType.MULTIPLE_CHOICE and correct_count < 1:
            raise AIGenerationValidationError(
                'Multiple choice harus memiliki minimal satu jawaban benar.'
            )

    return {
        'question_text': question_text.strip(),
        'question_type': question_type,
        'difficulty': difficulty,
        'language': str(payload.get('language', 'id') or 'id')[:10],
        'explanation': str(payload.get('explanation', '') or ''),
        'options': normalized_options,
    }


@transaction.atomic
def validate_generation_candidate(candidate: AIGenerationCandidate):
    """Validate a raw candidate and persist its normalized representation."""
    try:
        normalized = normalize_question_payload(candidate.raw_payload)
    except AIGenerationValidationError as exc:
        candidate.status = AIGenerationCandidate.Status.REJECTED
        candidate.normalized_payload = {}
        candidate.validation_errors = [str(exc)]
        candidate.save(update_fields=[
            'status',
            'normalized_payload',
            'validation_errors',
            'updated_at',
        ])
        return candidate

    candidate.status = AIGenerationCandidate.Status.VALIDATED
    candidate.normalized_payload = normalized
    candidate.validation_errors = []
    candidate.save(update_fields=[
        'status',
        'normalized_payload',
        'validation_errors',
        'updated_at',
    ])
    return candidate


@transaction.atomic
def import_candidate_as_draft(
    candidate: AIGenerationCandidate,
    *,
    created_by=None,
):
    """Create a Question and QuestionVersion in DRAFT from a valid candidate.

    The operation is idempotent: an already imported candidate returns its
    existing QuestionVersion instead of creating a duplicate question.
    """
    locked_candidate = (
        AIGenerationCandidate.objects
        .select_for_update()
        .select_related('generation_run')
        .get(pk=candidate.pk)
    )

    if locked_candidate.question_version_id:
        return locked_candidate.question_version

    if locked_candidate.status != AIGenerationCandidate.Status.VALIDATED:
        validate_generation_candidate(locked_candidate)
        locked_candidate.refresh_from_db()

    if locked_candidate.status != AIGenerationCandidate.Status.VALIDATED:
        errors = '; '.join(locked_candidate.validation_errors)
        raise AIGenerationValidationError(
            f'Kandidat tidak valid dan tidak dapat diimport: {errors}'
        )

    payload = locked_candidate.normalized_payload
    author = created_by or locked_candidate.generation_run.created_by
    question = Question.objects.create(
        question_text=payload['question_text'],
        order=locked_candidate.candidate_number,
        question_type=payload['question_type'],
        difficulty=payload['difficulty'],
        language=payload['language'],
        explanation=payload['explanation'],
        is_ai_generated=True,
        author=author,
    )
    version = QuestionVersion.objects.create(
        question=question,
        version_number=1,
        workflow_status=QuestionVersion.WorkflowStatus.DRAFT,
        question_text=payload['question_text'],
        explanation=payload['explanation'],
        question_type=payload['question_type'],
        difficulty=payload['difficulty'],
        language=payload['language'],
        revision_reason='Generated by AI and imported for manual review.',
        is_ai_generated=True,
        author=author,
    )
    QuestionVersionOption.objects.bulk_create([
        QuestionVersionOption(
            version=version,
            option_text=option['option_text'],
            order=option['order'],
            is_correct=option['is_correct'],
        )
        for option in payload['options']
    ])

    locked_candidate.question_version = version
    locked_candidate.status = AIGenerationCandidate.Status.IMPORTED
    locked_candidate.imported_at = timezone.now()
    locked_candidate.save(update_fields=[
        'question_version',
        'status',
        'imported_at',
        'updated_at',
    ])
    return version
