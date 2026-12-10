"""Question issue reporting and safe retirement workflow (Referensi Bagian 10)."""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from attempts.models import Attempt
from config.permissions import ROLE_ADMIN, ROLE_AUTHOR, ROLE_REVIEWER, user_has_any_role
from exams.models import AssessmentItemSnapshot, AssessmentRevision

from ..models import QuestionAuditLog, QuestionIssueReport, QuestionVersion
from .review import QuestionWorkflowStateError, retire_question_version

OPEN_ISSUE_STATUSES = (
    QuestionIssueReport.ReportStatus.OPEN,
    QuestionIssueReport.ReportStatus.IN_REVIEW,
)

TERMINAL_ISSUE_STATUSES = {
    QuestionIssueReport.ReportStatus.RESOLVED,
    QuestionIssueReport.ReportStatus.DISMISSED,
}

INTERNAL_STAFF_ROLES = (ROLE_AUTHOR, ROLE_REVIEWER, ROLE_ADMIN)
REVIEWER_OR_ADMIN_ROLES = (ROLE_REVIEWER, ROLE_ADMIN)


class QuestionIssueError(ValueError):
    """Base error for question issue reporting operations."""


class QuestionIssuePermissionError(QuestionIssueError):
    """Raised when a user is not allowed to report or view/modify an issue."""


class QuestionIssueStateError(QuestionIssueError):
    """Raised when an issue transition or attempt state is invalid."""


def get_active_revision_usage(question_version: QuestionVersion) -> list[dict]:
    """Return PUBLISHED AssessmentRevisions currently referencing this QuestionVersion."""
    items = (
        AssessmentItemSnapshot.objects
        .filter(
            question_version_id=question_version.pk,
            revision__status=AssessmentRevision.Status.PUBLISHED,
        )
        .select_related('revision', 'revision__exam')
        .order_by('revision__exam_id', 'revision__revision_number', 'question_order')
    )
    return [
        {
            'revision_id': item.revision_id,
            'exam_id': item.revision.exam_id,
            'exam_title': item.revision.exam.title,
            'revision_number': item.revision.revision_number,
            'item_id': item.pk,
            'question_order': item.question_order,
        }
        for item in items
    ]


@transaction.atomic
def create_question_issue_report(
    *,
    reporter,
    issue_type: str,
    description: str,
    question_version_id: int | None = None,
    attempt_id: int | None = None,
    assessment_item_id: int | None = None,
) -> QuestionIssueReport:
    """Create a QuestionIssueReport from a finished participant attempt or internal staff."""
    if reporter is None or not reporter.is_authenticated:
        raise QuestionIssuePermissionError('Autentikasi diperlukan untuk melaporkan soal.')

    is_staff_member = user_has_any_role(reporter, INTERNAL_STAFF_ROLES)
    attempt = None
    assessment_item = None
    question_version = None

    if not is_staff_member:
        # Participants may only report items from their own finished attempt.
        if attempt_id is None or assessment_item_id is None:
            raise QuestionIssueError(
                'Peserta wajib menyertakan attempt_id dan assessment_item_id dari ujian yang sudah selesai.'
            )
        attempt = Attempt.objects.filter(pk=attempt_id).first()
        if attempt is None:
            raise QuestionIssueError(f'Attempt #{attempt_id} tidak ditemukan.')
        if attempt.participant_id != reporter.id:
            raise QuestionIssuePermissionError(
                'Anda hanya dapat melaporkan soal dari attempt milik Anda sendiri.'
            )
        if attempt.status == Attempt.Status.IN_PROGRESS:
            raise QuestionIssueStateError(
                'Pelaporan soal hanya dapat dilakukan setelah attempt disubmit atau berakhir.'
            )
        assessment_item = (
            AssessmentItemSnapshot.objects
            .select_related('question_version', 'question_version__question')
            .filter(pk=assessment_item_id, revision_id=attempt.assessment_revision_id)
            .first()
        )
        if assessment_item is None:
            raise QuestionIssueError(
                'Item soal tidak ditemukan pada revisi ujian dari attempt tersebut.'
            )
        question_version = assessment_item.question_version
    else:
        if attempt_id is not None:
            attempt = Attempt.objects.filter(pk=attempt_id).first()
            if attempt is None:
                raise QuestionIssueError(f'Attempt #{attempt_id} tidak ditemukan.')

        if assessment_item_id is not None:
            assessment_item = (
                AssessmentItemSnapshot.objects
                .select_related('question_version', 'question_version__question')
                .filter(pk=assessment_item_id)
                .first()
            )
            if assessment_item is None:
                raise QuestionIssueError(f'AssessmentItemSnapshot #{assessment_item_id} tidak ditemukan.')
            if attempt is not None and assessment_item.revision_id != attempt.assessment_revision_id:
                raise QuestionIssueError(
                    'assessment_item_id tidak sesuai dengan revisi attempt yang diberikan.'
                )

        if question_version_id is not None:
            question_version = (
                QuestionVersion.objects
                .select_related('question')
                .filter(pk=question_version_id)
                .first()
            )
            if question_version is None:
                raise QuestionIssueError(f'QuestionVersion #{question_version_id} tidak ditemukan.')
            if assessment_item is not None and assessment_item.question_version_id != question_version.pk:
                raise QuestionIssueError(
                    'question_version_id tidak cocok dengan assessment_item_id yang dipilih.'
                )
        elif assessment_item is not None:
            question_version = assessment_item.question_version
        else:
            raise QuestionIssueError(
                'Minimal salah satu dari question_version_id atau assessment_item_id wajib diisi.'
            )

    duplicate_exists = QuestionIssueReport.objects.filter(
        reported_by=reporter,
        question_version=question_version,
        issue_type=issue_type,
        report_status__in=OPEN_ISSUE_STATUSES,
    ).exists()
    if duplicate_exists:
        raise QuestionIssueStateError(
            'Anda sudah memiliki laporan terbuka dengan jenis masalah yang sama untuk versi soal ini.'
        )

    cleaned_description = (description or '').strip()
    report = QuestionIssueReport.objects.create(
        question=question_version.question,
        question_version=question_version,
        assessment_item=assessment_item,
        attempt=attempt,
        reported_by=reporter,
        issue_type=issue_type,
        description=cleaned_description,
        report_status=QuestionIssueReport.ReportStatus.OPEN,
    )

    QuestionAuditLog.objects.create(
        question=question_version.question,
        version=question_version,
        actor=reporter,
        action=QuestionAuditLog.Action.ISSUE_REPORTED,
        details=f'Issue #{report.pk} ({issue_type}): {cleaned_description[:200]}',
    )
    return report


@transaction.atomic
def update_question_issue_report(
    report: QuestionIssueReport,
    *,
    actor,
    report_status: str,
    resolution_notes: str | None = None,
    retire_version: bool = False,
) -> tuple[QuestionIssueReport, bool, list[dict]]:
    """Update issue workflow status and optionally retire the flagged QuestionVersion."""
    if actor is None or not user_has_any_role(actor, REVIEWER_OR_ADMIN_ROLES):
        raise QuestionIssuePermissionError(
            'Hanya Reviewer atau Admin yang berhak menindaklanjuti laporan soal.'
        )

    locked = (
        QuestionIssueReport.objects
        .select_for_update()
        .select_related('question', 'question_version')
        .get(pk=report.pk)
    )
    if locked.report_status in TERMINAL_ISSUE_STATUSES:
        raise QuestionIssueStateError(
            f'Laporan #{locked.pk} sudah berstatus akhir ({locked.report_status}) dan tidak dapat diubah lagi.'
        )

    valid_statuses = {choice for choice, _label in QuestionIssueReport.ReportStatus.choices}
    if report_status not in valid_statuses:
        raise QuestionIssueError(f'Status laporan tidak valid: {report_status}.')

    if retire_version and report_status != QuestionIssueReport.ReportStatus.RESOLVED:
        raise QuestionIssueError(
            'Penarikan versi soal (retire_version=True) hanya dapat dilakukan saat status diubah ke RESOLVED.'
        )

    previous_status = locked.report_status
    locked.report_status = report_status
    if resolution_notes is not None:
        locked.resolution_notes = resolution_notes.strip()

    update_fields = ['report_status', 'resolution_notes', 'updated_at']
    if report_status in TERMINAL_ISSUE_STATUSES:
        locked.resolved_by = actor
        locked.resolved_at = timezone.now()
        update_fields.extend(['resolved_by', 'resolved_at'])
    locked.save(update_fields=update_fields)

    version_retired = False
    if retire_version and locked.question_version.workflow_status != QuestionVersion.WorkflowStatus.RETIRED:
        try:
            retire_question_version(
                locked.question_version,
                actor=actor,
                comment=(
                    f'Ditarik melalui penyelesaian laporan soal #{locked.pk}: '
                    f'{locked.resolution_notes or locked.issue_type}'
                ),
            )
            version_retired = True
        except QuestionWorkflowStateError:
            version_retired = False

    locked.question_version.refresh_from_db()
    active_usages = get_active_revision_usage(locked.question_version)

    QuestionAuditLog.objects.create(
        question=locked.question,
        version=locked.question_version,
        actor=actor,
        action=QuestionAuditLog.Action.ISSUE_RESOLVED,
        details=(
            f'Issue #{locked.pk} status {previous_status} -> {locked.report_status}'
            f'{" (version retired)" if version_retired else ""}. '
            f'{locked.resolution_notes}'
        ).strip(),
    )
    return locked, version_retired, active_usages
