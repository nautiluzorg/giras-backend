import random
from collections import defaultdict
from datetime import timedelta
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation
from math import sqrt

from django.db import transaction
from django.utils import timezone

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from billing.b2c_subscription_service import user_has_active_subscription_for_exam
from config.cache_utils import invalidate_exam_leaderboard_cache
from config.permissions import is_admin_user
from exams.models import (
    AssessmentItemSnapshot,
    AssessmentOptionSnapshot,
    AssessmentSectionSnapshot,
    Exam,
    ExamEnrollment,
    ExamSession,
    ExamVisibility,
)
from exams.services import get_active_revision
from organizations.models import ClassGroupMember, OrganizationMember
from organizations.permissions import ORG_STAFF_ROLES, user_has_org_role
from profiling.services import compute_attempt_dimension_profile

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
from .scaling_service import compute_scaled_score
from .section_service import (
    SectionNavigationError,
    initialize_attempt_section_progress,
    validate_item_section_editable,
)

SCORE_QUANT = Decimal('0.001')
PERCENT_QUANT = Decimal('0.001')
STAT_QUANT = Decimal('0.00001')
_UNSET = object()


class AttemptError(ValueError):
    """Base error for attempt lifecycle operations."""


class AttemptStateError(AttemptError):
    """Raised when an operation is invalid for the current attempt state."""


class AttemptActiveExistsError(AttemptStateError):
    """Raised when a participant already has an active IN_PROGRESS attempt on this exam."""

    def __init__(self, active_attempt: Attempt, message: str | None = None):
        self.active_attempt = active_attempt
        super().__init__(
            message
            or (
                f'Anda masih memiliki attempt aktif (#{active_attempt.pk}) yang sedang berlangsung. '
                'Gunakan resume_if_active=true untuk melanjutkan pengerjaan.'
            )
        )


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


def _validate_access_token(expected_token: str, provided_token: str, *, context_label: str):
    expected = (expected_token or '').strip()
    if not expected:
        return
    provided = (provided_token or '').strip()
    if not provided or provided.casefold() != expected.casefold():
        raise AttemptForbiddenError(
            f'Token akses {context_label} tidak valid atau belum diisi.'
        )


@transaction.atomic
def start_or_resume_attempt(
    exam: Exam,
    *,
    participant_id: int | None = None,
    user=None,
    seed: int | None = None,
    access_token: str = '',
    session_id: int | None = None,
    resume_if_active: bool = False,
    bypass_org_membership_check: bool = False,
    organization_override=None,
) -> tuple[Attempt, bool]:
    """Create an IN_PROGRESS attempt (or idempotently resume active one) with policy checks."""
    now = timezone.now()
    is_admin = bool(user is not None and is_admin_user(user))

    # 1. Sync stale IN_PROGRESS attempts & enforce resume guard
    if participant_id is not None:
        in_progress_qs = list(
            Attempt.objects
            .select_for_update()
            .filter(
                exam=exam,
                participant_id=participant_id,
                status=Attempt.Status.IN_PROGRESS,
            )
            .order_by('-started_at', '-id')
        )
        active_attempt = None
        for existing in in_progress_qs:
            if existing.is_expired(now=now):
                _expire_locked_attempt(existing)
            elif active_attempt is None:
                active_attempt = existing

        if active_attempt is not None:
            if resume_if_active:
                return active_attempt, False
            raise AttemptActiveExistsError(active_attempt)

    # 2. Schedule check
    if exam.available_from and now < exam.available_from:
        raise AttemptStateError('Ujian belum dibuka sesuai jadwal.')
    if exam.available_until and now > exam.available_until:
        raise AttemptStateError('Periode pengerjaan ujian sudah ditutup.')

    # 2.5 Organization-scoped exam membership check
    resolved_organization = organization_override or exam.organization
    if (
        exam.visibility == ExamVisibility.ORG_ONLY
        and exam.organization_id
        and not is_admin
        and not bypass_org_membership_check
    ):
        if user is None or not OrganizationMember.objects.filter(
            organization_id=exam.organization_id,
            organization__is_active=True,
            user=user,
            is_active=True,
        ).exists():
            raise AttemptForbiddenError(
                'Ujian ini khusus bagi anggota aktif organisasi penyelenggara.'
            )

    # 3. Optional ExamSession & access token checks
    exam_session = None
    resolved_class_group = None
    if session_id is not None:
        exam_session = (
            ExamSession.objects
            .select_related('organization')
            .select_for_update()
            .filter(pk=session_id, exam=exam)
            .first()
        )
        if exam_session is None:
            raise AttemptStateError('Sesi ujian tidak ditemukan untuk ujian ini.')
        if exam_session.organization_id:
            resolved_organization = exam_session.organization
        if exam_session.session_status != ExamSession.SessionStatus.OPEN:
            raise AttemptStateError(
                f'Sesi ujian berstatus {exam_session.session_status} dan tidak dapat diikuti.'
            )
        if exam_session.starts_at and now < exam_session.starts_at:
            raise AttemptStateError('Sesi ujian belum dimulai sesuai jadwal.')
        if exam_session.ends_at and now > exam_session.ends_at:
            raise AttemptStateError('Sesi ujian sudah berakhir.')
        if (
            exam_session.starts_at
            and exam_session.allow_late_join_minutes > 0
            and now > exam_session.starts_at + timedelta(minutes=exam_session.allow_late_join_minutes)
        ):
            raise AttemptStateError(
                f'Batas keterlambatan masuk sesi ({exam_session.allow_late_join_minutes} menit) telah terlewati.'
            )

        is_org_staff = bool(
            user is not None
            and resolved_organization is not None
            and user_has_org_role(user, resolved_organization.id, ORG_STAFF_ROLES)
        )
        if not is_admin and not is_org_staff:
            _validate_access_token(
                exam_session.access_token,
                access_token,
                context_label='sesi ujian',
            )
            target_class_ids = set(
                exam_session.target_class_groups.values_list('id', flat=True)
            )
            eligible_user_ids = set(
                exam_session.eligible_users.values_list('id', flat=True)
            )
            if target_class_ids or eligible_user_ids:
                user_id = user.id if user is not None else participant_id
                in_eligible_users = bool(user_id and user_id in eligible_user_ids)
                matching_cg = None
                if user_id and target_class_ids:
                    matching_cg = (
                        ClassGroupMember.objects
                        .select_related('class_group')
                        .filter(
                            class_group_id__in=target_class_ids,
                            member__user_id=user_id,
                            member__is_active=True,
                            is_active=True,
                        )
                        .first()
                    )
                if not in_eligible_users and matching_cg is None:
                    raise AttemptForbiddenError(
                        'Anda tidak terdaftar sebagai peserta yang berhak mengikuti sesi ujian ini.'
                    )
                if matching_cg is not None:
                    resolved_class_group = matching_cg.class_group

        if exam_session.max_participants > 0:
            used_slots = (
                Attempt.objects
                .filter(exam_session=exam_session)
                .exclude(participant_id__isnull=True)
                .values('participant_id')
                .distinct()
                .count()
            )
            participant_already_in_session = (
                participant_id is not None
                and Attempt.objects.filter(
                    exam_session=exam_session,
                    participant_id=participant_id,
                ).exists()
            )
            if not participant_already_in_session and used_slots >= exam_session.max_participants:
                raise AttemptStateError('Kuota peserta untuk sesi ujian ini telah penuh.')
    elif not is_admin and not bypass_org_membership_check:
        _validate_access_token(
            exam.access_token,
            access_token,
            context_label='ujian',
        )

    if resolved_class_group is None and resolved_organization is not None and participant_id is not None:
        first_cg = (
            ClassGroupMember.objects
            .select_related('class_group')
            .filter(
                class_group__organization=resolved_organization,
                member__user_id=participant_id,
                member__is_active=True,
                is_active=True,
            )
            .order_by('id')
            .first()
        )
        if first_cg is not None:
            resolved_class_group = first_cg.class_group

    # 4. Enrollment check for paid/restricted exams (supports active B2C UserSubscription)
    if not exam.is_free and user is not None and not is_admin and not bypass_org_membership_check:
        enrollment = ExamEnrollment.objects.filter(
            exam=exam,
            user=user,
            status=ExamEnrollment.Status.ACTIVE,
        ).first()
        has_valid_enrollment = (
            enrollment is not None and (enrollment.expires_at is None or now <= enrollment.expires_at)
        )
        if not has_valid_enrollment and not user_has_active_subscription_for_exam(
            user,
            exam,
            now=now,
        ):
            raise AttemptForbiddenError(
                'Anda belum terdaftar atau tidak memiliki akses aktif untuk tryout ini.'
            )

    # 5. Max attempts check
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
        exam_session=exam_session,
        organization=resolved_organization,
        class_group=resolved_class_group,
        participant_id=participant_id,
        last_activity_at=now,
    )
    attempt.expires_at = attempt.started_at + timedelta(minutes=exam.duration)
    attempt.save(update_fields=['expires_at'])
    _create_attempt_item_orders(attempt, exam, seed=seed)
    initialize_attempt_section_progress(attempt, now=attempt.started_at)
    return attempt, True


@transaction.atomic
def start_attempt(
    exam: Exam,
    *,
    participant_id: int | None = None,
    user=None,
    seed: int | None = None,
    access_token: str = '',
    session_id: int | None = None,
    resume_if_active: bool = False,
) -> Attempt:
    """Create (or resume if requested) an IN_PROGRESS attempt bound to the active revision."""
    attempt, _created = start_or_resume_attempt(
        exam,
        participant_id=participant_id,
        user=user,
        seed=seed,
        access_token=access_token,
        session_id=session_id,
        resume_if_active=resume_if_active,
    )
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
    selected_option_id=_UNSET,
    selected_option_ids=_UNSET,
    answer_text=_UNSET,
    matching_answers=_UNSET,
    is_marked_for_review=_UNSET,
) -> AttemptResponse:
    """Save or update a participant response (and/or review flag) against an active snapshot."""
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
            try:
                validate_item_section_editable(locked_attempt, item)
            except SectionNavigationError as exc:
                raise AttemptStateError(str(exc)) from exc

            existing_response = (
                AttemptResponse.objects
                .select_for_update()
                .filter(attempt=locked_attempt, item=item)
                .first()
            )

            answer_fields_provided = (
                selected_option_id is not _UNSET
                or selected_option_ids is not _UNSET
                or answer_text is not _UNSET
                or matching_answers is not _UNSET
            )

            if answer_fields_provided:
                raw_opt_id = None if selected_option_id is _UNSET else selected_option_id
                raw_opt_ids = None if selected_option_ids is _UNSET else selected_option_ids
                raw_text = (
                    (existing_response.answer_text if existing_response else '')
                    if answer_text is _UNSET
                    else (answer_text or '')
                )
                raw_matching = (
                    (existing_response.matching_answers if existing_response else {})
                    if matching_answers is _UNSET
                    else (matching_answers or {})
                )

                selected_option = None
                multi_options = None
                normalized_matching = {}

                if item.question_type_snapshot == 'MATCHING':
                    if not isinstance(raw_matching, dict):
                        raise AttemptValidationError(
                            'matching_answers harus berupa objek peta {option_id: target}.'
                        )
                    item_options = list(
                        AssessmentOptionSnapshot.objects.filter(item_id=item.id)
                    )
                    valid_opt_ids = {str(opt.id) for opt in item_options}
                    valid_targets_by_cf = {
                        (opt.match_target_snapshot or '').strip().casefold(): (
                            opt.match_target_snapshot or ''
                        ).strip()
                        for opt in item_options
                        if (opt.match_target_snapshot or '').strip()
                    }
                    for raw_key, raw_val in raw_matching.items():
                        key_str = str(raw_key).strip()
                        if key_str not in valid_opt_ids:
                            raise AttemptValidationError(
                                f'Option ID "{key_str}" tidak valid untuk item soal MATCHING ini.'
                            )
                        val_str = str(raw_val or '').strip()
                        if not val_str:
                            continue
                        canonical = valid_targets_by_cf.get(val_str.casefold())
                        if canonical is None:
                            raise AttemptValidationError(
                                f'Target pasangan "{val_str}" tidak valid untuk item soal ini.'
                            )
                        normalized_matching[key_str] = canonical
                elif item.question_type_snapshot == 'MULTIPLE_CHOICE':
                    if raw_opt_ids is not None:
                        unique_ids = list(dict.fromkeys(raw_opt_ids))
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
                    elif raw_opt_id is not None:
                        option = AssessmentOptionSnapshot.objects.filter(
                            pk=raw_opt_id,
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
                    if raw_opt_id is not None:
                        selected_option = AssessmentOptionSnapshot.objects.filter(
                            pk=raw_opt_id,
                            item_id=item.id,
                        ).first()
                        if selected_option is None:
                            raise AttemptValidationError(
                                'Opsi jawaban tidak valid untuk item soal ini.'
                            )

                resolved_review_flag = (
                    bool(is_marked_for_review)
                    if is_marked_for_review is not _UNSET
                    else (existing_response.is_marked_for_review if existing_response else False)
                )

                response, _ = AttemptResponse.objects.update_or_create(
                    attempt=locked_attempt,
                    item=item,
                    defaults={
                        'selected_option': selected_option,
                        'answer_text': raw_text,
                        'matching_answers': normalized_matching,
                        'is_marked_for_review': resolved_review_flag,
                    },
                )
                if multi_options is not None:
                    response.selected_options.set(multi_options)
                else:
                    response.selected_options.clear()
            else:
                # Only toggling/updating is_marked_for_review (or idempotent touch) without overwriting answers
                resolved_review_flag = (
                    bool(is_marked_for_review)
                    if is_marked_for_review is not _UNSET
                    else (existing_response.is_marked_for_review if existing_response else False)
                )
                if existing_response is None:
                    response = AttemptResponse.objects.create(
                        attempt=locked_attempt,
                        item=item,
                        is_marked_for_review=resolved_review_flag,
                    )
                else:
                    existing_response.is_marked_for_review = resolved_review_flag
                    existing_response.save(update_fields=['is_marked_for_review', 'answered_at'])
                    response = existing_response

            locked_attempt.last_activity_at = timezone.now()
            locked_attempt.save(update_fields=['last_activity_at'])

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

    before_data = {
        'attempt_id': locked_attempt.pk,
        'item_id': locked_response.item_id,
        'score': str(locked_response.score),
        'is_correct': locked_response.is_correct,
        'grading_notes': locked_response.grading_notes,
        'graded_by_id': locked_response.graded_by_id,
    }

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
    record_audit_log(
        actor=grader,
        action=AuditLog.Action.GRADE_UPDATED,
        target_type='AttemptResponse',
        target_id=locked_response.pk,
        summary=(
            f'Penilaian manual response #{locked_response.pk} '
            f'(attempt #{locked_attempt.pk}) diubah ke {decimal_score}'
        ),
        before_data=before_data,
        after_data={
            'attempt_id': locked_attempt.pk,
            'item_id': locked_response.item_id,
            'score': str(locked_response.score),
            'is_correct': locked_response.is_correct,
            'grading_notes': locked_response.grading_notes,
            'graded_by_id': grader.pk,
            'attempt_total_score': str(attempt_score.total_score),
        },
    )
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


def _resolve_wrong_penalty(item: AssessmentItemSnapshot) -> Decimal:
    """Resolve configured negative penalty per wrong answer (0 means no penalty)."""
    if item.penalty_per_wrong is not None:
        return max(Decimal('0'), item.penalty_per_wrong)
    if (
        item.section_id
        and item.section is not None
        and (
            item.section.scoring_method == AssessmentSectionSnapshot.ScoringMethod.PENALTY
            or item.scoring_rule == 'PENALTY'
        )
    ):
        return max(Decimal('0'), item.section.penalty_per_wrong or Decimal('0'))
    return Decimal('0')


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

            if item.question_type_snapshot == 'MATCHING':
                item_options = list(item.options.all())
                raw_map = response.matching_answers or {}
                cleaned_map = {
                    str(k).strip(): str(v).strip()
                    for k, v in raw_map.items()
                    if str(v or '').strip()
                }
                if not cleaned_map or not item_options:
                    continue

                total_pairs = len(item_options)
                correct_pairs = sum(
                    1
                    for opt in item_options
                    if cleaned_map.get(str(opt.id), '').casefold()
                    == (opt.match_target_snapshot or '').strip().casefold()
                )
                exact_match = correct_pairs == total_pairs
                wrong_penalty = _resolve_wrong_penalty(item)

                if item.scoring_rule == 'MATCHING_EXACT':
                    response.score = item.weight if exact_match else -wrong_penalty
                else:
                    if correct_pairs == 0 and wrong_penalty > Decimal('0'):
                        response.score = -wrong_penalty
                    else:
                        ratio = Decimal(correct_pairs) / Decimal(total_pairs)
                        response.score = (item.weight * ratio).quantize(
                            SCORE_QUANT, rounding=ROUND_HALF_UP
                        )

                response.is_correct = exact_match
                response.submitted_at = response.submitted_at or now
                responses_to_update.append(response)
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
                wrong_penalty = _resolve_wrong_penalty(item)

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
                    response.score = item.weight if exact_match else -wrong_penalty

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
                    wrong_penalty = _resolve_wrong_penalty(item)
                    response.is_correct = selected_option.is_correct_snapshot
                    response.score = item.weight if response.is_correct else -wrong_penalty

                response.submitted_at = response.submitted_at or now
                responses_to_update.append(response)
                total_score += response.score
                if item.section_id:
                    section_totals[item.section_id] += response.score
                continue

            # Auto-grade SHORT_ANSWER / NUMERICAL when expected answer is defined
            text_correct = _evaluate_text_response(item, response.answer_text)
            if text_correct is not None:
                wrong_penalty = _resolve_wrong_penalty(item)
                response.is_correct = text_correct
                response.score = item.weight if text_correct else -wrong_penalty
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
            raw_sec_pct = (
                (sec_total / sec_max * Decimal('100'))
                if sec_max
                else Decimal('0')
            )
            sec_pct = max(Decimal('0'), raw_sec_pct).quantize(
                PERCENT_QUANT, rounding=ROUND_HALF_UP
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
        percentage = max(Decimal('0'), raw_percentage).quantize(
            PERCENT_QUANT, rounding=ROUND_HALF_UP
        )

        scaling_cfg = (
            attempt.assessment_revision.scaling_config_snapshot
            or attempt.exam.scaling_config
            or {}
        )
        scaled_score, scaled_score_label = compute_scaled_score(
            total_score=total_score,
            max_score=max_score,
            percentage=percentage,
            scaling_config=scaling_cfg,
        )

        score_obj = AttemptScore.objects.update_or_create(
            attempt=attempt,
            defaults={
                'total_score': total_score,
                'max_score': max_score,
                'percentage': percentage,
                'is_passed': overall_passed,
                'scaled_score': scaled_score,
                'scaled_score_label': scaled_score_label,
            },
        )[0]
        compute_attempt_dimension_profile(attempt)
        return score_obj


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
                discrimination_index = _quantize_stat(
                    _calculate_discrimination_index(
                        item,
                        attempts,
                        responses_by_attempt,
                        total_scores,
                    )
                )
                item_total_correlation = _quantize_stat(
                    _calculate_item_total_correlation(
                        item,
                        attempts,
                        responses_by_attempt,
                        total_scores,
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
                        'discrimination_index': discrimination_index,
                        'point_biserial': point_biserial,
                        'item_total_correlation': item_total_correlation,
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
                    is_effective = _evaluate_distractor_effectiveness(
                        option,
                        evaluated,
                        total_scores,
                        selection_rate,
                    )
                    DistractorStatistic.objects.update_or_create(
                        analysis_run=analysis_run,
                        option=option,
                        defaults={
                            'selection_count': selection_count,
                            'selection_rate': selection_rate,
                            'is_effective': is_effective,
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


def _calculate_discrimination_index(item, attempts, responses_by_attempt, total_scores):
    """Kelley upper-lower 27% discrimination index (works for dichotomous & polytomous items)."""
    n = len(attempts)
    if n < 2:
        return None

    item_max = float(_item_max_score(item))
    if item_max <= 0:
        return None

    ranked = sorted(attempts, key=lambda att: (-total_scores[att.id], att.id))
    group_size = min(n // 2, max(1, round(n * 0.27)))
    upper_group = ranked[:group_size]
    lower_group = ranked[-group_size:]

    def group_mean_proportion(group):
        total = 0.0
        for att in group:
            resp = responses_by_attempt[att.id].get(item.id)
            score = float(resp.score) if resp is not None else 0.0
            total += score / item_max
        return total / len(group)

    raw_d = group_mean_proportion(upper_group) - group_mean_proportion(lower_group)
    clamped = max(-1.0, min(1.0, raw_d))
    return Decimal(str(clamped))


def _calculate_item_total_correlation(item, attempts, responses_by_attempt, total_scores):
    """Corrected Pearson item-total correlation (item score vs rest-of-test total score)."""
    n = len(attempts)
    if n < 2:
        return None

    x_vals = []
    y_vals = []
    for att in attempts:
        resp = responses_by_attempt[att.id].get(item.id)
        item_score = float(resp.score) if resp is not None else 0.0
        rest_total = total_scores[att.id] - item_score
        x_vals.append(item_score)
        y_vals.append(rest_total)

    mean_x = sum(x_vals) / n
    mean_y = sum(y_vals) / n
    var_x = sum((x - mean_x) ** 2 for x in x_vals)
    var_y = sum((y - mean_y) ** 2 for y in y_vals)
    if var_x == 0 or var_y == 0:
        return None

    cov = sum((x - mean_x) * (y - mean_y) for x, y in zip(x_vals, y_vals))
    corr = cov / sqrt(var_x * var_y)
    clamped = max(-1.0, min(1.0, corr))
    return Decimal(str(clamped))


def _evaluate_distractor_effectiveness(
    option: AssessmentOptionSnapshot,
    evaluated_responses,
    total_scores,
    selection_rate: Decimal | None,
) -> bool | None:
    """Evaluate distractor effectiveness (>=5% selection & lower rest-of-test score than key)."""
    if option.is_correct_snapshot:
        return None
    if not evaluated_responses or selection_rate is None:
        return None
    if selection_rate < Decimal('0.05'):
        return False

    distractor_rest_scores = []
    correct_rest_scores = []
    all_rest_scores = []

    for resp in evaluated_responses:
        rest_score = total_scores[resp.attempt_id] - float(resp.score)
        all_rest_scores.append(rest_score)
        if resp.is_correct:
            correct_rest_scores.append(rest_score)

        chose_option = resp.selected_option_id == option.id
        if not chose_option:
            chose_option = any(opt.id == option.id for opt in resp.selected_options.all())
        if chose_option:
            distractor_rest_scores.append(rest_score)

    if not distractor_rest_scores:
        return False

    mean_distractor = sum(distractor_rest_scores) / len(distractor_rest_scores)
    if correct_rest_scores:
        mean_correct = sum(correct_rest_scores) / len(correct_rest_scores)
        return mean_distractor < mean_correct

    mean_all = sum(all_rest_scores) / len(all_rest_scores)
    return mean_distractor < mean_all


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
