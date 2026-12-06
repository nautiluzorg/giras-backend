from django.db import transaction
from django.utils import timezone

from ..models import (
    QuestionAuditLog,
    QuestionReview,
    QuestionStatusHistory,
    QuestionVersion,
)


class QuestionReviewError(ValueError):
    """Base error for question version workflow and review operations."""


class QuestionWorkflowStateError(QuestionReviewError):
    """Raised when a workflow transition is invalid for the current status."""


SCORE_FIELDS = (
    'content_accuracy_score',
    'answer_key_accuracy_score',
    'academic_relevance_score',
    'language_clarity_score',
    'ambiguity_score',
    'difficulty_appropriateness_score',
)


def _record_transition(
    *,
    version: QuestionVersion,
    from_status: str,
    to_status: str,
    actor,
    comment: str,
    audit_action: str,
    audit_details: str,
):
    if from_status != to_status:
        QuestionStatusHistory.objects.create(
            version=version,
            from_status=from_status,
            to_status=to_status,
            changed_by=actor,
            comment=comment,
        )
    QuestionAuditLog.objects.create(
        question=version.question,
        version=version,
        actor=actor,
        action=audit_action,
        details=audit_details,
    )


@transaction.atomic
def submit_version_for_review(
    version: QuestionVersion,
    *,
    actor=None,
    comment: str = '',
) -> QuestionVersion:
    """Move a DRAFT or REVISION_REQUIRED QuestionVersion to PENDING_REVIEW."""
    locked = (
        QuestionVersion.objects
        .select_for_update()
        .select_related('question')
        .get(pk=version.pk)
    )
    allowed = {
        QuestionVersion.WorkflowStatus.DRAFT,
        QuestionVersion.WorkflowStatus.REVISION_REQUIRED,
    }
    if locked.workflow_status not in allowed:
        raise QuestionWorkflowStateError(
            f'QuestionVersion berstatus {locked.workflow_status} tidak dapat dikirim untuk review.'
        )

    previous_status = locked.workflow_status
    locked.workflow_status = QuestionVersion.WorkflowStatus.PENDING_REVIEW
    locked.save(update_fields=['workflow_status', 'updated_at'])

    _record_transition(
        version=locked,
        from_status=previous_status,
        to_status=locked.workflow_status,
        actor=actor,
        comment=comment,
        audit_action=QuestionAuditLog.Action.STATUS_CHANGED,
        audit_details=comment or 'Submitted for manual review.',
    )
    return locked


@transaction.atomic
def review_question_version(
    version: QuestionVersion,
    *,
    reviewer,
    decision: str,
    comments: str = '',
    scores: dict | None = None,
    reference_verified: bool = False,
) -> tuple[QuestionReview, QuestionVersion]:
    """Record a manual review decision and transition QuestionVersion status."""
    if reviewer is None:
        raise QuestionReviewError('Reviewer wajib diisi untuk mencatat review.')

    if decision not in QuestionReview.Decision.values:
        raise QuestionReviewError(f'Decision review tidak dikenal: {decision}.')

    score_kwargs = {}
    for field in SCORE_FIELDS:
        value = (scores or {}).get(field)
        if value is not None:
            if not isinstance(value, int) or value < 1 or value > 5:
                raise QuestionReviewError(f'{field} harus berupa angka 1 sampai 5.')
            score_kwargs[field] = value

    locked = (
        QuestionVersion.objects
        .select_for_update()
        .select_related('question')
        .get(pk=version.pk)
    )
    if locked.workflow_status != QuestionVersion.WorkflowStatus.PENDING_REVIEW:
        raise QuestionWorkflowStateError(
            f'Hanya QuestionVersion berstatus PENDING_REVIEW yang dapat direview '
            f'(status saat ini: {locked.workflow_status}).'
        )

    review = QuestionReview.objects.create(
        version=locked,
        reviewer=reviewer,
        decision=decision,
        comments=comments,
        reference_verified=bool(reference_verified),
        **score_kwargs,
    )

    previous_status = locked.workflow_status
    update_fields = ['updated_at']

    if decision == QuestionReview.Decision.APPROVED:
        locked.workflow_status = QuestionVersion.WorkflowStatus.APPROVED
        locked.approved_at = timezone.now()
        update_fields.extend(['workflow_status', 'approved_at'])
    elif decision == QuestionReview.Decision.REVISION_REQUIRED:
        locked.workflow_status = QuestionVersion.WorkflowStatus.REVISION_REQUIRED
        update_fields.append('workflow_status')
    elif decision == QuestionReview.Decision.REJECTED:
        locked.workflow_status = QuestionVersion.WorkflowStatus.RETIRED
        update_fields.append('workflow_status')

    locked.save(update_fields=update_fields)

    _record_transition(
        version=locked,
        from_status=previous_status,
        to_status=locked.workflow_status,
        actor=reviewer,
        comment=comments,
        audit_action=QuestionAuditLog.Action.REVIEWED,
        audit_details=f'Review decision: {decision}. {comments}'.strip(),
    )
    return review, locked


@transaction.atomic
def publish_question_version(
    version: QuestionVersion,
    *,
    actor=None,
    comment: str = '',
) -> QuestionVersion:
    """Publish an APPROVED QuestionVersion into the active question bank."""
    locked = (
        QuestionVersion.objects
        .select_for_update()
        .select_related('question')
        .get(pk=version.pk)
    )
    if locked.workflow_status != QuestionVersion.WorkflowStatus.APPROVED:
        raise QuestionWorkflowStateError(
            f'Hanya QuestionVersion berstatus APPROVED yang dapat dipublish '
            f'(status saat ini: {locked.workflow_status}).'
        )

    previous_status = locked.workflow_status
    locked.workflow_status = QuestionVersion.WorkflowStatus.PUBLISHED
    locked.published_at = timezone.now()
    locked.save(update_fields=['workflow_status', 'published_at', 'updated_at'])
    locked.question.sync_from_version(locked)

    _record_transition(
        version=locked,
        from_status=previous_status,
        to_status=locked.workflow_status,
        actor=actor,
        comment=comment,
        audit_action=QuestionAuditLog.Action.PUBLISHED,
        audit_details=comment or 'Published to question bank.',
    )
    return locked


@transaction.atomic
def retire_question_version(
    version: QuestionVersion,
    *,
    actor=None,
    comment: str = '',
) -> QuestionVersion:
    """Retire a QuestionVersion so it is no longer selected for new revisions."""
    locked = (
        QuestionVersion.objects
        .select_for_update()
        .select_related('question')
        .get(pk=version.pk)
    )
    if locked.workflow_status == QuestionVersion.WorkflowStatus.RETIRED:
        raise QuestionWorkflowStateError('QuestionVersion sudah berstatus RETIRED.')

    previous_status = locked.workflow_status
    locked.workflow_status = QuestionVersion.WorkflowStatus.RETIRED
    locked.save(update_fields=['workflow_status', 'updated_at'])

    _record_transition(
        version=locked,
        from_status=previous_status,
        to_status=locked.workflow_status,
        actor=actor,
        comment=comment,
        audit_action=QuestionAuditLog.Action.RETIRED,
        audit_details=comment or 'Question version retired.',
    )
    return locked
