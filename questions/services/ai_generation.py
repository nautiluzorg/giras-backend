import math
from decimal import Decimal

from django.db import transaction
from django.utils import timezone

from ..models import (
    AIGenerationCandidate,
    AssessmentCategory,
    CognitiveLevel,
    KnowledgeDimension,
    Question,
    QuestionAuditLog,
    QuestionBank,
    QuestionBankItem,
    QuestionSource,
    QuestionStatusHistory,
    QuestionVersion,
    QuestionVersionOption,
    Subject,
    Subtopic,
    Topic,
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
    seen_option_texts = set()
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

        cleaned_option_text = option_text.strip()
        option_key = cleaned_option_text.casefold()
        if option_key in seen_option_texts:
            raise AIGenerationValidationError(
                f'Option #{index} memiliki teks duplikat: "{cleaned_option_text}".'
            )
        seen_option_texts.add(option_key)

        raw_is_correct = option.get('is_correct', False)
        if not isinstance(raw_is_correct, bool):
            raise AIGenerationValidationError(
                f'is_correct pada option #{index} harus berupa boolean (true/false).'
            )

        raw_option_score = option.get('option_score')
        normalized_option_score = None
        if raw_option_score is not None and raw_option_score != '':
            if isinstance(raw_option_score, bool) or not isinstance(
                raw_option_score,
                (int, float, Decimal),
            ):
                raise AIGenerationValidationError(
                    f'option_score pada option #{index} harus berupa angka.'
                )
            numeric_score = float(raw_option_score)
            if not math.isfinite(numeric_score):
                raise AIGenerationValidationError(
                    f'option_score pada option #{index} harus berupa angka yang valid.'
                )
            normalized_option_score = (
                int(numeric_score)
                if numeric_score.is_integer()
                else round(numeric_score, 3)
            )

        raw_dim_weights = option.get('dimension_weights')
        normalized_dim_weights = []
        if raw_dim_weights is not None:
            if not isinstance(raw_dim_weights, list):
                raise AIGenerationValidationError(
                    f'dimension_weights pada option #{index} harus berupa daftar.'
                )
            for dw in raw_dim_weights:
                if not isinstance(dw, dict) or 'dimension_id' not in dw or 'weight' not in dw:
                    raise AIGenerationValidationError(
                        f'Setiap entri dimension_weights pada option #{index} wajib menyertakan dimension_id dan weight.'
                    )
                normalized_dim_weights.append({
                    'dimension_id': int(dw['dimension_id']),
                    'weight': dw['weight'],
                })

        normalized_options.append({
            'option_text': cleaned_option_text,
            'match_target': str(option.get('match_target', '') or '').strip(),
            'media_url': str(option.get('media_url', '') or '')[:500],
            'order': index,
            'is_correct': True if question_type == Question.QuestionType.MATCHING else raw_is_correct,
            'option_score': normalized_option_score,
            'dimension_weights': normalized_dim_weights,
        })

    scored_options_count = sum(
        1 for opt in normalized_options if opt.get('option_score') is not None
    )
    if 0 < scored_options_count < len(normalized_options):
        raise AIGenerationValidationError(
            'Jika menggunakan bobot skor (option_score), seluruh opsi harus memiliki option_score.'
        )

    has_dimension_weights = any(opt.get('dimension_weights') for opt in normalized_options)
    has_weighted_options = (
        (bool(normalized_options) and scored_options_count == len(normalized_options))
        or has_dimension_weights
    )

    if question_type in OBJECTIVE_TYPES:
        if len(normalized_options) < 2:
            raise AIGenerationValidationError(
                'Soal objective minimal memiliki dua opsi.'
            )

        if question_type == Question.QuestionType.TRUE_FALSE and len(normalized_options) != 2:
            raise AIGenerationValidationError(
                'Soal true/false harus memiliki tepat dua opsi.'
            )

        if not has_weighted_options:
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

    if question_type == Question.QuestionType.MATCHING:
        if len(normalized_options) < 2:
            raise AIGenerationValidationError(
                'Soal menjodohkan (MATCHING) minimal memiliki dua pasangan.'
            )
        for opt in normalized_options:
            if not opt.get('match_target'):
                raise AIGenerationValidationError(
                    f'Pasangan #{opt["order"]} pada soal MATCHING wajib mengisi match_target.'
                )

    return {
        'question_text': question_text.strip(),
        'question_type': question_type,
        'difficulty': difficulty,
        'language': str(payload.get('language', 'id') or 'id')[:10],
        'explanation': str(payload.get('explanation', '') or ''),
        'expected_answer_text': str(payload.get('expected_answer_text', '') or '').strip(),
        'options': normalized_options,
    }


def _resolve_optional_fk(model_cls, value):
    if not value:
        return None
    return model_cls.objects.filter(pk=value).first()


def _resolve_generation_metadata(generation_run):
    context = generation_run.input_context or {}
    source_name = f'{generation_run.provider} ({generation_run.model_name or "default"})'
    source, _ = QuestionSource.objects.get_or_create(
        source_type=QuestionSource.SourceType.AI_GENERATED,
        name=source_name[:200],
    )
    return {
        'category': _resolve_optional_fk(AssessmentCategory, context.get('category_id')),
        'subject': _resolve_optional_fk(Subject, context.get('subject_id')),
        'topic': _resolve_optional_fk(Topic, context.get('topic_id')),
        'subtopic': _resolve_optional_fk(Subtopic, context.get('subtopic_id')),
        'cognitive_level': _resolve_optional_fk(CognitiveLevel, context.get('cognitive_level_id')),
        'knowledge_dimension': _resolve_optional_fk(
            KnowledgeDimension,
            context.get('knowledge_dimension_id'),
        ),
        'question_bank': _resolve_optional_fk(QuestionBank, context.get('question_bank_id')),
        'source': source,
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
    generation_run = locked_candidate.generation_run
    author = created_by or generation_run.created_by
    metadata = _resolve_generation_metadata(generation_run)
    question_bank = metadata.pop('question_bank')

    question = Question.objects.create(
        question_text=payload['question_text'],
        order=locked_candidate.candidate_number,
        question_type=payload['question_type'],
        difficulty=payload['difficulty'],
        language=payload['language'],
        explanation=payload['explanation'],
        is_ai_generated=True,
        author=author,
        **metadata,
    )
    if question_bank is not None:
        QuestionBankItem.objects.get_or_create(
            bank=question_bank,
            question=question,
            defaults={'added_by': author},
        )

    version = QuestionVersion.objects.create(
        question=question,
        version_number=1,
        workflow_status=QuestionVersion.WorkflowStatus.DRAFT,
        question_text=payload['question_text'],
        explanation=payload['explanation'],
        expected_answer_text=payload.get('expected_answer_text', ''),
        question_type=payload['question_type'],
        difficulty=payload['difficulty'],
        language=payload['language'],
        revision_reason='Generated by AI and imported for manual review.',
        is_ai_generated=True,
        author=author,
        **metadata,
    )
    QuestionVersionOption.objects.bulk_create([
        QuestionVersionOption(
            version=version,
            option_text=option['option_text'],
            media_url=option.get('media_url', ''),
            order=option['order'],
            is_correct=option['is_correct'],
            option_score=option.get('option_score'),
        )
        for option in payload['options']
    ])

    QuestionStatusHistory.objects.create(
        version=version,
        from_status='',
        to_status=QuestionVersion.WorkflowStatus.DRAFT,
        changed_by=author,
        comment=f'Imported from AI generation run #{generation_run.pk}.',
    )
    QuestionAuditLog.objects.create(
        question=question,
        version=version,
        actor=author,
        action=QuestionAuditLog.Action.IMPORTED,
        details=(
            f'AI candidate #{locked_candidate.candidate_number} '
            f'from run #{generation_run.pk} imported as DRAFT.'
        ),
    )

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
