import random
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Max
from django.utils import timezone

from profiling.services import serialize_option_dimension_weights
from questions.models import ContentVisibility, Question, QuestionVersion
from questions.services.tenant import (
    filter_accessible_question_versions,
    organization_can_use_platform_bank,
)

from .models import (
    AssessmentAssetSnapshot,
    AssessmentBlueprint,
    AssessmentItemSnapshot,
    AssessmentOptionSnapshot,
    AssessmentRevision,
    AssessmentSectionSnapshot,
    AssessmentStimulusSnapshot,
    BlueprintRule,
    Exam,
)


class AssessmentPublishError(ValueError):
    """Raised when an assessment revision fails publish validation."""


class AssessmentRevisionStateError(AssessmentPublishError):
    """Raised when an assessment revision is not in a publishable state."""


class BlueprintGenerationError(AssessmentPublishError):
    """Raised when a blueprint cannot produce a complete draft revision."""


PUBLISHABLE_WORKFLOW_STATUSES = {
    QuestionVersion.WorkflowStatus.APPROVED,
    QuestionVersion.WorkflowStatus.PUBLISHED,
}

OBJECTIVE_TYPES = {
    Question.QuestionType.SINGLE_CHOICE,
    Question.QuestionType.MULTIPLE_CHOICE,
    Question.QuestionType.TRUE_FALSE,
}


def _has_weighted_options(options: list) -> bool:
    return bool(options) and all(option.option_score is not None for option in options)


def _default_scoring_rule(version: QuestionVersion, options: list, section=None) -> str:
    if (
        section is not None
        and section.scoring_method == AssessmentSectionSnapshot.ScoringMethod.OPTION_SCORE
    ) or _has_weighted_options(options):
        return 'OPTION_SCORE'
    if version.question_type in {
        Question.QuestionType.SINGLE_CHOICE,
        Question.QuestionType.TRUE_FALSE,
    }:
        return 'SINGLE_CORRECT'
    if version.question_type == Question.QuestionType.MULTIPLE_CHOICE:
        return 'MULTI_SELECT'
    if version.question_type == Question.QuestionType.MATCHING:
        return 'MATCHING_PARTIAL'
    if version.question_type == Question.QuestionType.SHORT_ANSWER and version.expected_answer_text:
        return 'EXACT_TEXT'
    if version.question_type == Question.QuestionType.NUMERICAL and version.expected_answer_text:
        return 'NUMERICAL_TOLERANCE'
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


def _validate_question_version_tenant_access(version: QuestionVersion, exam: Exam):
    q_org_id = version.question.organization_id
    q_vis = version.question.visibility
    if exam.organization_id is None:
        if q_org_id is not None:
            raise AssessmentPublishError(
                f'QuestionVersion #{version.pk} milik organisasi privat dan tidak dapat '
                'dimasukkan ke ujian publik platform.'
            )
        return

    if q_org_id == exam.organization_id:
        return

    if (
        q_org_id is None
        and q_vis == ContentVisibility.PLATFORM_PUBLIC
        and organization_can_use_platform_bank(exam.organization)
    ):
        return

    raise AssessmentPublishError(
        f'QuestionVersion #{version.pk} tidak dapat diakses oleh organisasi pemilik ujian ini.'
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

        if _has_weighted_options(options) or any(opt.dimension_weights.exists() for opt in options):
            return options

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

    if version.question_type == Question.QuestionType.MATCHING:
        if len(options) < 2:
            raise AssessmentPublishError(
                f'QuestionVersion #{version.pk} bertipe MATCHING minimal memiliki 2 pasangan.'
            )
        if any(not (option.match_target or '').strip() for option in options):
            raise AssessmentPublishError(
                f'QuestionVersion #{version.pk} bertipe MATCHING wajib memiliki match_target di setiap pasangan.'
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
            section_code = None
            penalty_per_wrong = None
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
            raw_penalty = raw_spec.get('penalty_per_wrong')
            if raw_penalty is not None and raw_penalty != '':
                try:
                    penalty_per_wrong = Decimal(str(raw_penalty))
                except (InvalidOperation, TypeError, ValueError) as exc:
                    raise AssessmentPublishError(
                        f'penalty_per_wrong pada item #{index} tidak valid.'
                    ) from exc
                if penalty_per_wrong < 0:
                    raise AssessmentPublishError(
                        f'penalty_per_wrong pada item #{index} tidak boleh negatif.'
                    )
            else:
                penalty_per_wrong = None
            scoring_rule = raw_spec.get('scoring_rule')
            section_code = raw_spec.get('section_code') or None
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
            'penalty_per_wrong': penalty_per_wrong,
            'scoring_rule': scoring_rule,
            'section_code': section_code,
        })

    versions_by_id = {
        version.pk: version
        for version in QuestionVersion.objects.filter(
            pk__in=version_ids_to_fetch
        )
        .select_related('stimulus')
        .prefetch_related('options__dimension_weights__dimension', 'assets', 'stimulus__assets')
    }

    missing_ids = [vid for vid in version_ids_to_fetch if vid not in versions_by_id]
    if missing_ids:
        raise AssessmentPublishError(
            f'QuestionVersion tidak ditemukan: {missing_ids}.'
        )

    for entry in parsed:
        entry['version'] = versions_by_id[entry['version_id']]

    return parsed


def _create_sections_for_revision(locked_revision, section_specs) -> dict[str, AssessmentSectionSnapshot]:
    sections_by_code = {}
    if not section_specs:
        return sections_by_code

    for order, spec in enumerate(section_specs, start=1):
        code = str(spec.get('code', '')).strip()
        name = str(spec.get('name', '')).strip()
        if not code or not name:
            raise AssessmentPublishError(
                f'Section #{order} wajib menyertakan code dan name.'
            )
        if code in sections_by_code:
            raise AssessmentPublishError(f'Section code "{code}" duplikat.')

        passing_score = spec.get('passing_score')
        if passing_score is not None and passing_score != '':
            try:
                passing_score = Decimal(str(passing_score))
            except (InvalidOperation, ValueError) as exc:
                raise AssessmentPublishError(
                    f'passing_score pada section {code} tidak valid.'
                ) from exc
        else:
            passing_score = None

        scoring_method = spec.get(
            'scoring_method',
            AssessmentSectionSnapshot.ScoringMethod.STANDARD,
        )
        if scoring_method not in AssessmentSectionSnapshot.ScoringMethod.values:
            raise AssessmentPublishError(
                f'scoring_method tidak dikenal pada section {code}: {scoring_method}.'
            )

        raw_section_penalty = spec.get('penalty_per_wrong', Decimal('0'))
        if raw_section_penalty is not None and raw_section_penalty != '':
            try:
                section_penalty = Decimal(str(raw_section_penalty))
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise AssessmentPublishError(
                    f'penalty_per_wrong pada section {code} tidak valid.'
                ) from exc
            if section_penalty < 0:
                raise AssessmentPublishError(
                    f'penalty_per_wrong pada section {code} tidak boleh negatif.'
                )
        else:
            section_penalty = Decimal('0')

        section = AssessmentSectionSnapshot.objects.create(
            revision=locked_revision,
            code=code,
            name=name,
            section_order=order,
            duration_minutes=spec.get('duration_minutes'),
            passing_score=passing_score,
            scoring_method=scoring_method,
            penalty_per_wrong=section_penalty,
        )
        sections_by_code[code] = section

    return sections_by_code


def _freeze_stimulus(locked_revision, version: QuestionVersion, cache: dict):
    stimulus = version.stimulus
    if stimulus is None:
        return None
    if stimulus.pk not in cache:
        stimulus_snapshot = AssessmentStimulusSnapshot.objects.create(
            revision=locked_revision,
            source_stimulus=stimulus,
            title_snapshot=stimulus.title,
            content_snapshot=stimulus.content,
            media_url_snapshot=stimulus.media_url,
        )
        stim_assets = list(stimulus.assets.all().order_by('display_order', 'id'))
        if stim_assets:
            AssessmentAssetSnapshot.objects.bulk_create([
                AssessmentAssetSnapshot(
                    revision=locked_revision,
                    stimulus=stimulus_snapshot,
                    source_asset=asset,
                    asset_type_snapshot=asset.asset_type,
                    title_snapshot=asset.title,
                    file_url_snapshot=asset.file_url,
                    mime_type_snapshot=asset.mime_type,
                    file_size_bytes_snapshot=asset.file_size_bytes,
                    duration_seconds_snapshot=asset.duration_seconds,
                    max_plays_snapshot=asset.max_plays,
                    display_order=asset.display_order,
                )
                for asset in stim_assets
            ])
        cache[stimulus.pk] = stimulus_snapshot
    return cache[stimulus.pk]


@transaction.atomic
def publish_assessment_revision(
    revision: AssessmentRevision,
    item_specs=None,
    section_specs=None,
    *,
    retire_previous: bool = True,
) -> AssessmentRevision:
    """Freeze approved QuestionVersions (with optional sections & stimuli) and publish."""
    locked_exam = Exam.objects.select_related('organization').select_for_update().get(
        pk=revision.exam_id
    )
    locked_revision = (
        AssessmentRevision.objects
        .select_for_update()
        .get(pk=revision.pk)
    )

    if locked_revision.status != AssessmentRevision.Status.DRAFT:
        raise AssessmentRevisionStateError(
            f'Assessment revision berstatus {locked_revision.status} tidak dapat dipublish ulang.'
        )

    sections_by_code = _create_sections_for_revision(locked_revision, section_specs)
    stimulus_cache: dict[int, AssessmentStimulusSnapshot] = {}

    if item_specs is not None:
        if locked_revision.items.exists():
            raise AssessmentPublishError(
                'Revision sudah memiliki snapshot item. Publish tanpa item_specs atau buat revision baru.'
            )

        parsed_specs = _parse_item_specs(item_specs)
        for order, spec in enumerate(parsed_specs, start=1):
            version = spec['version']
            _validate_question_version_tenant_access(version, locked_exam)
            options = _validate_question_version_for_publish(version)
            section = None
            if spec['section_code']:
                section = sections_by_code.get(spec['section_code'])
                if section is None:
                    raise AssessmentPublishError(
                        f'Section code "{spec["section_code"]}" tidak ditemukan dalam daftar sections.'
                    )

            stimulus_snapshot = _freeze_stimulus(locked_revision, version, stimulus_cache)
            scoring_rule = spec['scoring_rule'] or _default_scoring_rule(version, options, section)

            item_snapshot = AssessmentItemSnapshot.objects.create(
                revision=locked_revision,
                section=section,
                stimulus=stimulus_snapshot,
                question_version=version,
                question_order=order,
                weight=spec['weight'],
                penalty_per_wrong=spec.get('penalty_per_wrong'),
                scoring_rule=scoring_rule,
                question_type_snapshot=version.question_type,
                question_text_snapshot=version.question_text,
                media_url_snapshot=version.media_url,
                explanation_snapshot=version.explanation,
                expected_answer_snapshot=version.expected_answer_text,
                numerical_tolerance_snapshot=version.numerical_tolerance,
            )
            AssessmentOptionSnapshot.objects.bulk_create([
                AssessmentOptionSnapshot(
                    item=item_snapshot,
                    source_option=option,
                    option_text_snapshot=option.option_text,
                    match_target_snapshot=option.match_target,
                    media_url_snapshot=option.media_url,
                    option_order=option.order,
                    is_correct_snapshot=option.is_correct,
                    option_score_snapshot=option.option_score,
                    dimension_weights_snapshot=serialize_option_dimension_weights(option),
                )
                for option in options
            ])
            version_assets = list(version.assets.all().order_by('display_order', 'id'))
            if version_assets:
                AssessmentAssetSnapshot.objects.bulk_create([
                    AssessmentAssetSnapshot(
                        revision=locked_revision,
                        item=item_snapshot,
                        source_asset=asset,
                        asset_type_snapshot=asset.asset_type,
                        title_snapshot=asset.title,
                        file_url_snapshot=asset.file_url,
                        mime_type_snapshot=asset.mime_type,
                        file_size_bytes_snapshot=asset.file_size_bytes,
                        duration_seconds_snapshot=asset.duration_seconds,
                        max_plays_snapshot=asset.max_plays,
                        display_order=asset.display_order,
                    )
                    for asset in version_assets
                ])
    else:
        existing_items = list(
            locked_revision.items
            .select_related('question_version', 'question_version__question')
            .prefetch_related('options', 'question_version__options')
            .order_by('question_order')
        )
        if not existing_items:
            raise AssessmentPublishError(
                'Revision membutuhkan minimal satu soal untuk dipublish.'
            )

        for item in existing_items:
            _validate_question_version_tenant_access(item.question_version, locked_exam)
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
    locked_revision.instructions_snapshot = locked_exam.instructions or ''
    locked_revision.navigation_mode_snapshot = locked_exam.navigation_mode
    locked_revision.scaling_config_snapshot = locked_exam.scaling_config or {}
    locked_revision.save(
        update_fields=[
            'status',
            'published_at',
            'instructions_snapshot',
            'navigation_mode_snapshot',
            'scaling_config_snapshot',
        ]
    )
    return locked_revision


@transaction.atomic
def create_draft_revision(
    exam: Exam,
    *,
    blueprint: AssessmentBlueprint | None = None,
    created_by=None,
) -> AssessmentRevision:
    """Create the next sequential DRAFT AssessmentRevision for an exam."""
    locked_exam = Exam.objects.select_for_update().get(pk=exam.pk)
    max_rev = (
        locked_exam.revisions.aggregate(max_num=Max('revision_number')).get('max_num') or 0
    )
    return AssessmentRevision.objects.create(
        exam=locked_exam,
        blueprint=blueprint,
        revision_number=max_rev + 1,
        status=AssessmentRevision.Status.DRAFT,
        created_by=created_by,
    )


@transaction.atomic
def create_draft_revision_from_blueprint(
    exam: Exam,
    blueprint: AssessmentBlueprint,
    *,
    created_by=None,
    seed: int | None = None,
) -> AssessmentRevision:
    """Assemble a DRAFT AssessmentRevision by selecting PUBLISHED questions matching blueprint rules."""
    if not blueprint.is_active:
        raise BlueprintGenerationError('Blueprint tidak aktif.')

    rules = list(blueprint.rules.all().order_by('id'))
    if not rules:
        raise BlueprintGenerationError('Blueprint belum memiliki aturan pemilihan soal.')

    revision = create_draft_revision(exam, blueprint=blueprint, created_by=created_by)
    rng = random.Random(seed)
    used_question_ids: set[int] = set()
    stimulus_cache: dict[int, AssessmentStimulusSnapshot] = {}
    sections_by_code: dict[str, AssessmentSectionSnapshot] = {}
    question_order = 1

    for rule in rules:
        qs = (
            QuestionVersion.objects
            .filter(workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED)
            .exclude(question_id__in=used_question_ids)
            .select_related('question', 'stimulus')
            .prefetch_related('options')
            .order_by('question_id', '-version_number')
        )
        if exam.organization_id is not None:
            qs = filter_accessible_question_versions(
                qs,
                exam.organization,
                include_platform=True,
            )
        else:
            qs = qs.filter(question__organization__isnull=True)
        if rule.subject_id:
            qs = qs.filter(subject_id=rule.subject_id)
        if rule.topic_id:
            qs = qs.filter(topic_id=rule.topic_id)
        if rule.competency_id:
            qs = qs.filter(competencies__id=rule.competency_id)
        if rule.cognitive_level_id:
            qs = qs.filter(cognitive_level_id=rule.cognitive_level_id)
        if rule.difficulty_code:
            qs = qs.filter(difficulty=rule.difficulty_code)
        if rule.question_type:
            qs = qs.filter(question_type=rule.question_type)

        latest_per_question = []
        seen_q = set()
        for qv in qs:
            if qv.question_id not in seen_q:
                seen_q.add(qv.question_id)
                latest_per_question.append(qv)

        if len(latest_per_question) < rule.quantity:
            raise BlueprintGenerationError(
                f'Rule #{rule.pk} membutuhkan {rule.quantity} soal PUBLISHED, '
                f'tetapi hanya tersedia {len(latest_per_question)}.'
            )

        if rule.selection_strategy == BlueprintRule.SelectionStrategy.RANDOM:
            selected = rng.sample(latest_per_question, rule.quantity)
        else:
            selected = latest_per_question[:rule.quantity]

        rule_section = None
        cleaned_section_code = (rule.section_code or '').strip()
        if cleaned_section_code:
            rule_section = sections_by_code.get(cleaned_section_code)
            if rule_section is None:
                rule_section = AssessmentSectionSnapshot.objects.create(
                    revision=revision,
                    code=cleaned_section_code,
                    name=(rule.section_name or '').strip() or cleaned_section_code,
                    section_order=len(sections_by_code) + 1,
                )
                sections_by_code[cleaned_section_code] = rule_section

        for version in selected:
            options = _validate_question_version_for_publish(version)
            stimulus_snapshot = _freeze_stimulus(revision, version, stimulus_cache)
            item_snapshot = AssessmentItemSnapshot.objects.create(
                revision=revision,
                section=rule_section,
                stimulus=stimulus_snapshot,
                question_version=version,
                question_order=question_order,
                weight=rule.weight,
                scoring_rule=_default_scoring_rule(version, options, rule_section),
                question_type_snapshot=version.question_type,
                question_text_snapshot=version.question_text,
                media_url_snapshot=version.media_url,
                explanation_snapshot=version.explanation,
                expected_answer_snapshot=version.expected_answer_text,
                numerical_tolerance_snapshot=version.numerical_tolerance,
            )
            AssessmentOptionSnapshot.objects.bulk_create([
                AssessmentOptionSnapshot(
                    item=item_snapshot,
                    source_option=option,
                    option_text_snapshot=option.option_text,
                    match_target_snapshot=option.match_target,
                    media_url_snapshot=option.media_url,
                    option_order=option.order,
                    is_correct_snapshot=option.is_correct,
                    option_score_snapshot=option.option_score,
                    dimension_weights_snapshot=serialize_option_dimension_weights(option),
                )
                for option in options
            ])
            version_assets = list(version.assets.all().order_by('display_order', 'id'))
            if version_assets:
                AssessmentAssetSnapshot.objects.bulk_create([
                    AssessmentAssetSnapshot(
                        revision=revision,
                        item=item_snapshot,
                        source_asset=asset,
                        asset_type_snapshot=asset.asset_type,
                        title_snapshot=asset.title,
                        file_url_snapshot=asset.file_url,
                        mime_type_snapshot=asset.mime_type,
                        file_size_bytes_snapshot=asset.file_size_bytes,
                        duration_seconds_snapshot=asset.duration_seconds,
                        max_plays_snapshot=asset.max_plays,
                        display_order=asset.display_order,
                    )
                    for asset in version_assets
                ])
            used_question_ids.add(version.question_id)
            question_order += 1

    return revision
