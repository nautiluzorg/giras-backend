from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.utils import timezone

from questions.models import Question, QuestionVersion

from .models import (
    AssessmentItemSnapshot,
    AssessmentOptionSnapshot,
    AssessmentRevision,
    Exam,
)


class AssessmentPublishError(ValueError):
    """Raised when an assessment revision fails publish validation."""


class AssessmentRevisionStateError(AssessmentPublishError):
    """Raised when an assessment revision is not in a publishable state."""


PUBLISHABLE_WORKFLOW_STATUSES = {
    QuestionVersion.WorkflowStatus.APPROVED,
    QuestionVersion.WorkflowStatus.PUBLISHED,
}

OBJECTIVE_TYPES = {
    Question.QuestionType.SINGLE_CHOICE,
    Question.QuestionType.MULTIPLE_CHOICE,
    Question.QuestionType.TRUE_FALSE,
}


def _default_scoring_rule(question_type: str) -> str:
    if question_type in {
        Question.QuestionType.SINGLE_CHOICE,
        Question.QuestionType.TRUE_FALSE,
    }:
        return 'SINGLE_CORRECT'
    if question_type == Question.QuestionType.MULTIPLE_CHOICE:
        return 'MULTI_SELECT'
    return 'MANUAL'


def get_active_revision(exam: Exam) -> AssessmentRevision | None:
    """Return the active published revision for an exam, with legacy fallback."""
    published = (
        AssessmentRevision.objects
        .filter(exam=exam, status=AssessmentRevision.Status.PUBLISHED)
        .order_by('-revision_number')
        .first()
    )
    if published is not None:
        return published

    return (
        AssessmentRevision.objects
        .filter(exam=exam, status=AssessmentRevision.Status.LEGACY_IMPORTED)
        .order_by('-revision_number')
        .first()
    )


def _validate_question_version_for_publish(version: QuestionVersion) -> list:
    if version.workflow_status not in PUBLISHABLE_WORKFLOW_STATUSES:
        raise AssessmentPublishError(
            f'QuestionVersion #{version.pk} berstatus {version.workflow_status} '
            'dan belum disetujui (APPROVED/PUBLISHED).'
        )

    options = list(version.options.all().order_by('order'))
    if version.question_type in OBJECTIVE_TYPES:
        if len(options) < 2:
            raise AssessmentPublishError(
                f'QuestionVersion #{version.pk} bertipe objective dan minimal memiliki 2 opsi.'
            )
        if version.question_type == Question.QuestionType.TRUE_FALSE and len(options) != 2:
            raise AssessmentPublishError(
                f'QuestionVersion #{version.pk} bertipe TRUE_FALSE harus memiliki tepat 2 opsi.'
            )

        correct_count = sum(1 for option in options if option.is_correct)
        if version.question_type in {
            Question.QuestionType.SINGLE_CHOICE,
            Question.QuestionType.TRUE_FALSE,
        } and correct_count != 1:
            raise AssessmentPublishError(
                f'QuestionVersion #{version.pk} harus memiliki tepat satu kunci jawaban benar.'
            )
        if version.question_type == Question.QuestionType.MULTIPLE_CHOICE and correct_count < 1:
            raise AssessmentPublishError(
                f'QuestionVersion #{version.pk} harus memiliki minimal satu kunci jawaban benar.'
            )

    return options


def _parse_item_specs(item_specs):
    if not item_specs:
        raise AssessmentPublishError(
            'Revision membutuhkan minimal satu soal untuk dipublish.'
        )

    parsed = []
    seen_version_ids = set()
    version_ids_to_fetch = []

    for index, raw_spec in enumerate(item_specs, start=1):
        if isinstance(raw_spec, QuestionVersion):
            version_id = raw_spec.pk
            weight = Decimal('1')
            scoring_rule = None
        elif isinstance(raw_spec, dict):
            qv = raw_spec.get('question_version')
            if isinstance(qv, QuestionVersion):
                version_id = qv.pk
            else:
                version_id = raw_spec.get('question_version_id')
            if not version_id:
                raise AssessmentPublishError(
                    f'Item #{index} wajib menyertakan question_version atau question_version_id.'
                )
            try:
                weight = Decimal(str(raw_spec.get('weight', '1')))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise AssessmentPublishError(
                    f'Bobot (weight) pada item #{index} tidak valid.'
                ) from exc
            if weight <= 0:
                raise AssessmentPublishError(
                    f'Bobot (weight) pada item #{index} harus lebih besar dari 0.'
                )
            scoring_rule = raw_spec.get('scoring_rule')
        else:
            raise AssessmentPublishError(
                f'Format item #{index} tidak dikenali.'
            )

        if version_id in seen_version_ids:
            raise AssessmentPublishError(
                f'QuestionVersion #{version_id} duplikat di dalam revision yang sama.'
            )
        seen_version_ids.add(version_id)
        version_ids_to_fetch.append(version_id)
        parsed.append({
            'version_id': version_id,
            'weight': weight,
            'scoring_rule': scoring_rule,
        })

    versions_by_id = {
        version.pk: version
        for version in QuestionVersion.objects.filter(
            pk__in=version_ids_to_fetch
        ).prefetch_related('options')
    }

    missing_ids = [vid for vid in version_ids_to_fetch if vid not in versions_by_id]
    if missing_ids:
        raise AssessmentPublishError(
            f'QuestionVersion tidak ditemukan: {missing_ids}.'
        )

    for entry in parsed:
        entry['version'] = versions_by_id[entry['version_id']]

    return parsed


@transaction.atomic
def publish_assessment_revision(
    revision: AssessmentRevision,
    item_specs=None,
    *,
    retire_previous: bool = True,
) -> AssessmentRevision:
    """Freeze approved QuestionVersions into immutable snapshots and publish the revision."""
    locked_exam = Exam.objects.select_for_update().get(pk=revision.exam_id)
    locked_revision = (
        AssessmentRevision.objects
        .select_for_update()
        .get(pk=revision.pk)
    )

    if locked_revision.status != AssessmentRevision.Status.DRAFT:
        raise AssessmentRevisionStateError(
            f'Assessment revision berstatus {locked_revision.status} tidak dapat dipublish ulang.'
        )

    if item_specs is not None:
        if locked_revision.items.exists():
            raise AssessmentPublishError(
                'Revision sudah memiliki snapshot item. Publish tanpa item_specs atau buat revision baru.'
            )

        parsed_specs = _parse_item_specs(item_specs)
        for order, spec in enumerate(parsed_specs, start=1):
            version = spec['version']
            options = _validate_question_version_for_publish(version)
            scoring_rule = spec['scoring_rule'] or _default_scoring_rule(version.question_type)

            item_snapshot = AssessmentItemSnapshot.objects.create(
                revision=locked_revision,
                question_version=version,
                question_order=order,
                weight=spec['weight'],
                scoring_rule=scoring_rule,
                question_type_snapshot=version.question_type,
                question_text_snapshot=version.question_text,
                explanation_snapshot=version.explanation,
            )
            AssessmentOptionSnapshot.objects.bulk_create([
                AssessmentOptionSnapshot(
                    item=item_snapshot,
                    source_option=option,
                    option_text_snapshot=option.option_text,
                    option_order=option.order,
                    is_correct_snapshot=option.is_correct,
                )
                for option in options
            ])
    else:
        existing_items = list(
            locked_revision.items
            .select_related('question_version')
            .prefetch_related('options', 'question_version__options')
            .order_by('question_order')
        )
        if not existing_items:
            raise AssessmentPublishError(
                'Revision membutuhkan minimal satu soal untuk dipublish.'
            )

        for item in existing_items:
            _validate_question_version_for_publish(item.question_version)
            if item.question_type_snapshot in OBJECTIVE_TYPES and item.options.count() < 2:
                raise AssessmentPublishError(
                    f'Snapshot item #{item.question_order} bertipe objective minimal memiliki 2 opsi.'
                )

    if retire_previous:
        (
            AssessmentRevision.objects
            .filter(
                exam=locked_exam,
                status=AssessmentRevision.Status.PUBLISHED,
            )
            .exclude(pk=locked_revision.pk)
            .update(status=AssessmentRevision.Status.RETIRED)
        )

    locked_revision.status = AssessmentRevision.Status.PUBLISHED
    locked_revision.published_at = timezone.now()
    locked_revision.save(update_fields=['status', 'published_at'])
    return locked_revision
