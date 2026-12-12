from django.db import transaction
from django.db.models import Max

from profiling.services import (
    ProfilingValidationError,
    clone_version_dimension_weights,
    sync_option_dimension_weights,
)

from ..models import (
    AssessmentCategory,
    CognitiveLevel,
    Competency,
    ContentVisibility,
    EducationLevel,
    KnowledgeDimension,
    LearningIndicator,
    LearningObjective,
    Question,
    QuestionAsset,
    QuestionAuditLog,
    QuestionBank,
    QuestionBankItem,
    QuestionSource,
    QuestionStatusHistory,
    QuestionStimulus,
    QuestionVersion,
    QuestionVersionOption,
    Subject,
    Subtopic,
    Tag,
    Topic,
)
from .ai_generation import AIGenerationValidationError, normalize_question_payload
from .review import QuestionWorkflowStateError


class QuestionAuthoringError(ValueError):
    """Raised when manual authoring or versioning input is invalid."""


EDITABLE_WORKFLOW_STATUSES = {
    QuestionVersion.WorkflowStatus.DRAFT,
    QuestionVersion.WorkflowStatus.REVISION_REQUIRED,
}


def _resolve_metadata(data: dict) -> dict:
    mapping = {
        'category': (AssessmentCategory, 'category_id'),
        'education_level': (EducationLevel, 'education_level_id'),
        'subject': (Subject, 'subject_id'),
        'topic': (Topic, 'topic_id'),
        'subtopic': (Subtopic, 'subtopic_id'),
        'cognitive_level': (CognitiveLevel, 'cognitive_level_id'),
        'knowledge_dimension': (KnowledgeDimension, 'knowledge_dimension_id'),
        'source': (QuestionSource, 'source_id'),
    }
    resolved = {}
    for field_name, (model_cls, input_key) in mapping.items():
        if input_key in data:
            obj_id = data.get(input_key)
            if obj_id is None:
                resolved[field_name] = None
            else:
                obj = model_cls.objects.filter(pk=obj_id).first()
                if obj is None:
                    raise QuestionAuthoringError(f'{input_key} ({obj_id}) tidak ditemukan.')
                resolved[field_name] = obj
    return resolved


def _resolve_m2m_metadata(data: dict) -> dict:
    mapping = {
        'competencies': (Competency, 'competency_ids'),
        'learning_objectives': (LearningObjective, 'learning_objective_ids'),
        'learning_indicators': (LearningIndicator, 'learning_indicator_ids'),
        'tags': (Tag, 'tag_ids'),
    }
    resolved = {}
    for field_name, (model_cls, input_key) in mapping.items():
        if input_key in data:
            raw_ids = data.get(input_key) or []
            unique_ids = list(dict.fromkeys(raw_ids))
            objects = list(model_cls.objects.filter(pk__in=unique_ids))
            if len(objects) != len(unique_ids):
                found_ids = {obj.pk for obj in objects}
                missing = [item_id for item_id in unique_ids if item_id not in found_ids]
                raise QuestionAuthoringError(f'{input_key} tidak ditemukan: {missing}.')
            resolved[field_name] = objects
    return resolved


@transaction.atomic
def create_manual_question(
    payload: dict,
    *,
    author=None,
    organization=None,
    visibility: str | None = None,
) -> QuestionVersion:
    """Create a new Question and its initial DRAFT QuestionVersion v1."""
    try:
        normalized = normalize_question_payload(payload)
    except AIGenerationValidationError as exc:
        raise QuestionAuthoringError(str(exc)) from exc

    metadata = _resolve_metadata(payload)
    m2m_metadata = _resolve_m2m_metadata(payload)
    question_bank_id = payload.get('question_bank_id')
    question_bank = None
    if question_bank_id is not None:
        question_bank = QuestionBank.objects.filter(pk=question_bank_id).first()
        if question_bank is None:
            raise QuestionAuthoringError(
                f'question_bank_id ({question_bank_id}) tidak ditemukan.'
            )
        if organization is not None and question_bank.organization_id != organization.id:
            raise QuestionAuthoringError(
                'question_bank_id harus berasal dari bank soal milik organisasi ini.'
            )

    raw_code = (payload.get('code') or '').strip().upper()
    if raw_code and Question.objects.filter(code=raw_code).exists():
        raise QuestionAuthoringError(f'Kode soal "{raw_code}" sudah digunakan.')

    estimated_time_seconds = payload.get('estimated_time_seconds')
    valid_until = payload.get('valid_until')
    resolved_visibility = visibility or (
        ContentVisibility.ORG_PRIVATE
        if organization is not None
        else ContentVisibility.PLATFORM_PUBLIC
    )

    stimulus_id = payload.get('stimulus_id')
    stimulus = None
    if stimulus_id is not None:
        stimulus = QuestionStimulus.objects.filter(pk=stimulus_id).first()
        if stimulus is None:
            raise QuestionAuthoringError(f'stimulus_id ({stimulus_id}) tidak ditemukan.')
        if (
            organization is not None
            and stimulus.organization_id not in {organization.id, None}
        ):
            raise QuestionAuthoringError(
                'stimulus_id tidak dapat digunakan lintas organisasi.'
            )
        if (
            organization is not None
            and stimulus.organization_id is None
            and stimulus.visibility != ContentVisibility.PLATFORM_PUBLIC
        ):
            raise QuestionAuthoringError('stimulus_id tidak tersedia untuk organisasi ini.')

    question = Question.objects.create(
        exam=None,
        code=raw_code,
        organization=organization,
        visibility=resolved_visibility,
        question_text=normalized['question_text'],
        order=1,
        question_type=normalized['question_type'],
        difficulty=normalized['difficulty'],
        language=normalized['language'],
        estimated_time_seconds=estimated_time_seconds,
        valid_until=valid_until,
        explanation=normalized['explanation'],
        is_ai_generated=False,
        author=author,
        **metadata,
    )
    for field_name, items in m2m_metadata.items():
        getattr(question, field_name).set(items)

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
        question_text=normalized['question_text'],
        media_url=payload.get('media_url', '') or '',
        stimulus=stimulus,
        explanation=normalized['explanation'],
        expected_answer_text=payload.get('expected_answer_text', '') or '',
        numerical_tolerance=payload.get('numerical_tolerance'),
        question_type=normalized['question_type'],
        difficulty=normalized['difficulty'],
        language=normalized['language'],
        estimated_time_seconds=estimated_time_seconds,
        valid_until=valid_until,
        revision_reason=payload.get('revision_reason', '') or 'Initial manual draft.',
        is_ai_generated=False,
        author=author,
        **metadata,
    )
    for field_name, items in m2m_metadata.items():
        getattr(version, field_name).set(items)
    created_options = QuestionVersionOption.objects.bulk_create([
        QuestionVersionOption(
            version=version,
            option_text=opt['option_text'],
            match_target=opt.get('match_target', '') or '',
            media_url=opt.get('media_url', '') or '',
            order=opt['order'],
            is_correct=opt['is_correct'],
            option_score=opt.get('option_score'),
        )
        for opt in normalized['options']
    ])
    try:
        sync_option_dimension_weights(
            created_options,
            normalized['options'],
            organization_id=question.organization_id,
        )
    except ProfilingValidationError as exc:
        raise QuestionAuthoringError(str(exc)) from exc

    QuestionStatusHistory.objects.create(
        version=version,
        from_status='',
        to_status=QuestionVersion.WorkflowStatus.DRAFT,
        changed_by=author,
        comment='Manual question draft created.',
    )
    QuestionAuditLog.objects.create(
        question=question,
        version=version,
        actor=author,
        action=QuestionAuditLog.Action.CREATED,
        details='Created manual QuestionVersion v1 (DRAFT).',
    )
    return version


@transaction.atomic
def update_question_version(
    version: QuestionVersion,
    payload: dict,
    *,
    actor=None,
) -> QuestionVersion:
    """Update content/options/metadata of a DRAFT or REVISION_REQUIRED version."""
    locked = (
        QuestionVersion.objects
        .select_for_update()
        .select_related('question')
        .prefetch_related('options')
        .get(pk=version.pk)
    )
    if locked.workflow_status not in EDITABLE_WORKFLOW_STATUSES:
        raise QuestionWorkflowStateError(
            f'QuestionVersion berstatus {locked.workflow_status} tidak dapat diedit. '
            'Buat versi baru jika soal sudah dipublish.'
        )

    existing_options = [
        {
            'option_text': opt.option_text,
            'match_target': opt.match_target,
            'media_url': opt.media_url,
            'is_correct': opt.is_correct,
            'option_score': opt.option_score,
        }
        for opt in locked.options.all().order_by('order')
    ]
    raw_options = payload['options'] if 'options' in payload else existing_options
    merged_payload = {
        'question_text': payload.get('question_text', locked.question_text),
        'question_type': payload.get('question_type', locked.question_type),
        'difficulty': payload.get('difficulty', locked.difficulty),
        'language': payload.get('language', locked.language),
        'explanation': payload.get('explanation', locked.explanation),
        'options': raw_options,
    }
    try:
        normalized = normalize_question_payload(merged_payload)
    except AIGenerationValidationError as exc:
        raise QuestionAuthoringError(str(exc)) from exc

    metadata = _resolve_metadata(payload)
    m2m_metadata = _resolve_m2m_metadata(payload)

    if 'stimulus_id' in payload:
        stimulus_id = payload['stimulus_id']
        if stimulus_id is None:
            locked.stimulus = None
        else:
            stimulus = QuestionStimulus.objects.filter(pk=stimulus_id).first()
            if stimulus is None:
                raise QuestionAuthoringError(f'stimulus_id ({stimulus_id}) tidak ditemukan.')
            locked.stimulus = stimulus

    locked.question_text = normalized['question_text']
    locked.question_type = normalized['question_type']
    locked.difficulty = normalized['difficulty']
    locked.language = normalized['language']
    locked.explanation = normalized['explanation']
    if 'media_url' in payload:
        locked.media_url = payload['media_url'] or ''
    if 'expected_answer_text' in payload:
        locked.expected_answer_text = payload['expected_answer_text'] or ''
    if 'numerical_tolerance' in payload:
        locked.numerical_tolerance = payload['numerical_tolerance']
    if 'estimated_time_seconds' in payload:
        locked.estimated_time_seconds = payload['estimated_time_seconds']
    if 'valid_until' in payload:
        locked.valid_until = payload['valid_until']
    if 'revision_reason' in payload:
        locked.revision_reason = payload['revision_reason'] or ''
    for field_name, value in metadata.items():
        setattr(locked, field_name, value)
    locked.save()

    for field_name, items in m2m_metadata.items():
        getattr(locked, field_name).set(items)

    if 'options' in payload:
        if locked.assessment_snapshots.exists():
            raise QuestionWorkflowStateError(
                'Opsi tidak dapat diubah karena versi ini sudah direferensikan snapshot.'
            )
        locked.options.all().delete()
        created_options = QuestionVersionOption.objects.bulk_create([
            QuestionVersionOption(
                version=locked,
                option_text=opt['option_text'],
                match_target=opt.get('match_target', '') or '',
                media_url=opt.get('media_url', '') or '',
                order=opt['order'],
                is_correct=opt['is_correct'],
                option_score=opt.get('option_score'),
            )
            for opt in normalized['options']
        ])
        try:
            sync_option_dimension_weights(
                created_options,
                normalized['options'],
                organization_id=locked.question.organization_id,
            )
        except ProfilingValidationError as exc:
            raise QuestionAuthoringError(str(exc)) from exc

    QuestionAuditLog.objects.create(
        question=locked.question,
        version=locked,
        actor=actor,
        action=QuestionAuditLog.Action.UPDATED,
        details=f'Updated QuestionVersion v{locked.version_number}.',
    )
    return locked


@transaction.atomic
def create_new_question_version(
    question: Question,
    *,
    source_version: QuestionVersion | None = None,
    author=None,
    revision_reason: str = '',
) -> QuestionVersion:
    """Clone an existing QuestionVersion into the next version number in DRAFT."""
    locked_question = Question.objects.select_for_update().get(pk=question.pk)
    if source_version is None:
        base = (
            locked_question.versions
            .prefetch_related(
                'options__dimension_weights',
                'assets',
                'competencies',
                'learning_objectives',
                'learning_indicators',
                'tags',
            )
            .order_by('-version_number')
            .first()
        )
    else:
        if source_version.question_id != locked_question.pk:
            raise QuestionAuthoringError('source_version bukan milik question ini.')
        base = (
            QuestionVersion.objects
            .prefetch_related(
                'options__dimension_weights',
                'assets',
                'competencies',
                'learning_objectives',
                'learning_indicators',
                'tags',
            )
            .get(pk=source_version.pk)
        )

    if base is None:
        raise QuestionAuthoringError('Question belum memiliki versi awal untuk dikloning.')

    max_num = (
        locked_question.versions.aggregate(max_v=Max('version_number')).get('max_v') or 0
    )
    new_version = QuestionVersion.objects.create(
        question=locked_question,
        version_number=max_num + 1,
        workflow_status=QuestionVersion.WorkflowStatus.DRAFT,
        question_text=base.question_text,
        media_url=base.media_url,
        stimulus=base.stimulus,
        explanation=base.explanation,
        expected_answer_text=base.expected_answer_text,
        numerical_tolerance=base.numerical_tolerance,
        question_type=base.question_type,
        difficulty=base.difficulty,
        language=base.language,
        estimated_time_seconds=base.estimated_time_seconds,
        valid_until=base.valid_until,
        revision_reason=revision_reason or f'New version branched from v{base.version_number}.',
        is_ai_generated=base.is_ai_generated,
        category=base.category,
        education_level=base.education_level,
        subject=base.subject,
        topic=base.topic,
        subtopic=base.subtopic,
        cognitive_level=base.cognitive_level,
        knowledge_dimension=base.knowledge_dimension,
        source=base.source,
        author=author or base.author,
    )
    new_version.competencies.set(base.competencies.all())
    new_version.learning_objectives.set(base.learning_objectives.all())
    new_version.learning_indicators.set(base.learning_indicators.all())
    new_version.tags.set(base.tags.all())

    source_options = list(base.options.all().order_by('order'))
    cloned_options = QuestionVersionOption.objects.bulk_create([
        QuestionVersionOption(
            version=new_version,
            option_text=opt.option_text,
            match_target=opt.match_target,
            media_url=opt.media_url,
            order=opt.order,
            is_correct=opt.is_correct,
            option_score=opt.option_score,
        )
        for opt in source_options
    ])
    clone_version_dimension_weights(source_options, cloned_options)

    base_assets = list(base.assets.all().order_by('display_order', 'id'))
    if base_assets:
        QuestionAsset.objects.bulk_create([
            QuestionAsset(
                organization=asset.organization,
                visibility=asset.visibility,
                question_version=new_version,
                asset_type=asset.asset_type,
                title=asset.title,
                file_url=asset.file_url,
                storage_path=asset.storage_path,
                mime_type=asset.mime_type,
                file_size_bytes=asset.file_size_bytes,
                duration_seconds=asset.duration_seconds,
                max_plays=asset.max_plays,
                display_order=asset.display_order,
                rights_owner=asset.rights_owner,
                license_type=asset.license_type,
                uploaded_by=author or asset.uploaded_by,
            )
            for asset in base_assets
        ])

    QuestionStatusHistory.objects.create(
        version=new_version,
        from_status='',
        to_status=QuestionVersion.WorkflowStatus.DRAFT,
        changed_by=author,
        comment=new_version.revision_reason,
    )
    QuestionAuditLog.objects.create(
        question=locked_question,
        version=new_version,
        actor=author,
        action=QuestionAuditLog.Action.CREATED,
        details=f'Branched v{new_version.version_number} from v{base.version_number}.',
    )
    return new_version
