"""Private candidate assessment invitation lifecycle & CBT start bridge (Task 3.2)."""

from __future__ import annotations

import re
import secrets
from datetime import timedelta

from django.conf import settings
from django.contrib.auth import get_user_model
from django.core.mail import send_mail
from django.db import transaction
from django.utils import timezone
from rest_framework_simplejwt.tokens import RefreshToken

from accounts.audit import record_audit_log
from accounts.models import AuditLog, ParticipantProfile
from attempts.models import Attempt
from attempts.services import (
    AttemptError,
    start_or_resume_attempt,
)
from config.permissions import ROLE_PARTICIPANT, assign_role
from exams.models import Exam, ExamSession

from .models import AssessmentInvitation, CandidateApplication, RecruitmentStage
from .services import CorporateError

User = get_user_model()


class InvitationAuthRequiredError(CorporateError):
    """Raised when an invitation belongs to an existing registered account and requires login."""


class InvitationStateError(CorporateError):
    """Raised when an invitation is expired, revoked, completed, or cannot be started."""


def _frontend_invitation_url(token: str) -> str:
    base = getattr(settings, 'FRONTEND_BASE_URL', 'http://localhost:5173').rstrip('/')
    return f'{base}/invite/{token}'


def _generate_candidate_username(email: str) -> str:
    local_part = email.split('@', 1)[0].lower()
    base = re.sub(r'[^a-z0-9_]+', '_', local_part).strip('_') or 'kandidat'
    base = f'cand_{base}'[:110]
    candidate = base
    while User.objects.filter(username__iexact=candidate).exists():
        candidate = f'{base[:100]}_{secrets.token_hex(3)}'
    return candidate


def send_invitation_email(invitation: AssessmentInvitation) -> None:
    invite_url = _frontend_invitation_url(invitation.token)
    org_name = invitation.organization.name
    req_title = invitation.application.requisition.title
    stage_name = invitation.stage.name
    exam_title = invitation.exam.title
    expires_str = timezone.localtime(invitation.expires_at).strftime('%d-%m-%Y %H:%M WIB')

    send_mail(
        subject=f'Undangan Asesmen Online: {req_title} — {org_name}',
        message=(
            f'Halo {invitation.application.full_name},\n\n'
            f'Anda diundang oleh {org_name} untuk mengikuti tahapan seleksi:\n'
            f'- Posisi: {req_title}\n'
            f'- Tahapan: {stage_name}\n'
            f'- Paket Tes: {exam_title} ({invitation.exam.duration} menit)\n'
            f'- Berlaku hingga: {expires_str}\n\n'
            f'Silakan buka tautan undangan privat berikut untuk memulai:\n{invite_url}\n\n'
            'Tautan ini bersifat pribadi dan hanya untuk Anda.'
        ),
        from_email=getattr(settings, 'DEFAULT_FROM_EMAIL', 'no-reply@giras.id'),
        recipient_list=[invitation.application.email],
        fail_silently=False,
    )


def sync_invitation_status(invitation: AssessmentInvitation, *, now=None) -> AssessmentInvitation:
    """Synchronize invitation status with linked attempt completion and expiration."""
    now = now or timezone.now()
    changed_fields: list[str] = []

    if invitation.attempt_id and invitation.attempt is not None:
        if (
            invitation.attempt.status in {Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED}
            and invitation.status != AssessmentInvitation.Status.COMPLETED
        ):
            invitation.status = AssessmentInvitation.Status.COMPLETED
            invitation.completed_at = invitation.attempt.finished_at or now
            changed_fields.extend(['status', 'completed_at'])

    if (
        invitation.status in {AssessmentInvitation.Status.PENDING, AssessmentInvitation.Status.OPENED}
        and invitation.is_expired(now=now)
    ):
        invitation.status = AssessmentInvitation.Status.EXPIRED
        changed_fields.append('status')

    if changed_fields:
        changed_fields.append('updated_at')
        invitation.save(update_fields=changed_fields)
    return invitation


@transaction.atomic
def create_invitations(
    *,
    stage: RecruitmentStage,
    applications: list[CandidateApplication],
    exam: Exam | None = None,
    exam_session: ExamSession | None = None,
    expires_at=None,
    expires_in_hours: int = 72,
    max_uses: int = 1,
    notes: str = '',
    send_email: bool = False,
    actor=None,
    request=None,
) -> list[AssessmentInvitation]:
    org = stage.requisition.organization
    target_exam = exam or stage.exam
    if target_exam is None:
        raise CorporateError(
            'Tahapan seleksi belum memiliki ujian (exam). Pilih exam terlebih dahulu.'
        )
    if target_exam.organization_id not in {None, org.id}:
        raise CorporateError('Exam undangan harus milik organisasi ini atau ujian publik.')

    if exam_session is not None:
        if exam_session.organization_id != org.id or exam_session.exam_id != target_exam.id:
            raise CorporateError('Sesi ujian tidak cocok dengan organisasi atau exam undangan.')

    now = timezone.now()
    resolved_expires_at = expires_at or (now + timedelta(hours=expires_in_hours))
    if resolved_expires_at <= now:
        raise CorporateError('Waktu kedaluwarsa undangan harus di masa depan.')

    created_invitations: list[AssessmentInvitation] = []
    for app in applications:
        if app.requisition_id != stage.requisition_id or app.organization_id != org.id:
            raise CorporateError(f'Kandidat #{app.id} tidak termasuk dalam lowongan ini.')

        inv = AssessmentInvitation.objects.create(
            organization=org,
            application=app,
            stage=stage,
            exam=target_exam,
            exam_session=exam_session,
            expires_at=resolved_expires_at,
            max_uses=max_uses,
            notes=notes.strip(),
            sent_at=now if send_email else None,
            created_by=actor,
        )
        if app.status == CandidateApplication.Status.APPLIED:
            app.status = CandidateApplication.Status.INVITED
            app.current_stage = stage
            app.save(update_fields=['status', 'current_stage', 'updated_at'])

        if send_email:
            send_invitation_email(inv)

        record_audit_log(
            actor=actor,
            action=AuditLog.Action.INVITATION_CREATED,
            target_type='AssessmentInvitation',
            target_id=inv.pk,
            summary=(
                f'Undangan tes #{inv.pk} dibuat untuk kandidat #{app.pk} '
                f'({stage.requisition.code} / {stage.name})'
            ),
            after_data={
                'organization_id': org.id,
                'application_id': app.pk,
                'stage_id': stage.pk,
                'exam_id': target_exam.pk,
                'expires_at': resolved_expires_at.isoformat(),
            },
            request=request,
        )
        created_invitations.append(inv)

    return created_invitations


@transaction.atomic
def revoke_invitation(
    invitation: AssessmentInvitation,
    *,
    reason: str = '',
    actor=None,
    request=None,
) -> AssessmentInvitation:
    invitation = sync_invitation_status(invitation)
    if invitation.status == AssessmentInvitation.Status.COMPLETED:
        raise InvitationStateError('Undangan yang sudah selesai tidak dapat dibatalkan.')

    before_status = invitation.status
    invitation.status = AssessmentInvitation.Status.REVOKED
    invitation.revoked_at = timezone.now()
    if reason.strip():
        invitation.notes = f'{invitation.notes}\n[Revoked] {reason.strip()}'.strip()
    invitation.save(update_fields=['status', 'revoked_at', 'notes', 'updated_at'])

    record_audit_log(
        actor=actor,
        action=AuditLog.Action.INVITATION_REVOKED,
        target_type='AssessmentInvitation',
        target_id=invitation.pk,
        summary=f'Undangan tes #{invitation.pk} dibatalkan',
        before_data={'status': before_status},
        after_data={'status': invitation.status, 'reason': reason.strip()},
        request=request,
    )
    return invitation


@transaction.atomic
def resend_invitation(
    invitation: AssessmentInvitation,
    *,
    expires_in_hours: int | None = None,
    send_email: bool = True,
) -> AssessmentInvitation:
    invitation = sync_invitation_status(invitation)
    if invitation.status in {
        AssessmentInvitation.Status.COMPLETED,
        AssessmentInvitation.Status.REVOKED,
    }:
        raise InvitationStateError(
            f'Undangan berstatus {invitation.status} tidak dapat dikirim ulang.'
        )

    now = timezone.now()
    if expires_in_hours is not None:
        invitation.expires_at = now + timedelta(hours=expires_in_hours)
    elif invitation.is_expired(now=now):
        invitation.expires_at = now + timedelta(hours=72)

    if invitation.status == AssessmentInvitation.Status.EXPIRED:
        invitation.status = AssessmentInvitation.Status.PENDING
    invitation.sent_at = now
    invitation.save(update_fields=['expires_at', 'status', 'sent_at', 'updated_at'])

    if send_email:
        send_invitation_email(invitation)
    return invitation


def inspect_public_invitation(token: str) -> tuple[AssessmentInvitation, bool]:
    """Fetch public invitation by token, mark OPENED on first view, and detect if login is required."""
    invitation = (
        AssessmentInvitation.objects
        .select_related(
            'organization',
            'application',
            'application__requisition',
            'application__user',
            'stage',
            'exam',
            'attempt',
        )
        .filter(token=token)
        .first()
    )
    if invitation is None:
        raise InvitationStateError('Tautan undangan asesmen tidak ditemukan.')

    invitation = sync_invitation_status(invitation)
    if invitation.status == AssessmentInvitation.Status.PENDING:
        invitation.status = AssessmentInvitation.Status.OPENED
        invitation.opened_at = timezone.now()
        invitation.save(update_fields=['status', 'opened_at', 'updated_at'])

    app = invitation.application
    existing_user = app.user or User.objects.filter(email__iexact=app.email, is_active=True).first()
    requires_login = existing_user is not None
    return invitation, requires_login


def start_invitation_attempt(
    token: str,
    *,
    request_user=None,
    request=None,
) -> dict:
    """Validate private invitation, provision/verify candidate user, and start/resume CBT attempt."""
    initial = (
        AssessmentInvitation.objects
        .select_related('attempt')
        .filter(token=token)
        .first()
    )
    if initial is None:
        raise InvitationStateError('Tautan undangan asesmen tidak ditemukan.')

    now = timezone.now()
    initial = sync_invitation_status(initial, now=now)
    if initial.status == AssessmentInvitation.Status.REVOKED:
        raise InvitationStateError('Tautan undangan ini telah dibatalkan oleh pihak penyelenggara.')
    if initial.status == AssessmentInvitation.Status.COMPLETED:
        raise InvitationStateError('Tes untuk undangan ini sudah selesai dikerjakan.')
    if initial.status == AssessmentInvitation.Status.EXPIRED or initial.is_expired(now=now):
        if initial.status != AssessmentInvitation.Status.EXPIRED:
            initial.status = AssessmentInvitation.Status.EXPIRED
            initial.save(update_fields=['status', 'updated_at'])
        raise InvitationStateError('Tautan undangan ini sudah melewati batas waktu berlaku.')

    with transaction.atomic():
        invitation = (
            AssessmentInvitation.objects
            .select_for_update()
            .select_related(
                'organization',
                'application',
                'application__requisition',
                'application__user',
                'stage',
                'exam',
                'exam_session',
                'attempt',
            )
            .filter(pk=initial.pk)
            .first()
        )
        if invitation is None:
            raise InvitationStateError('Tautan undangan asesmen tidak ditemukan.')

        invitation = sync_invitation_status(invitation, now=now)
        if invitation.status in {
            AssessmentInvitation.Status.REVOKED,
            AssessmentInvitation.Status.COMPLETED,
            AssessmentInvitation.Status.EXPIRED,
        }:
            raise InvitationStateError('Tautan undangan ini sudah tidak dapat digunakan.')

        app = invitation.application
        existing_user = app.user or User.objects.filter(email__iexact=app.email, is_active=True).first()
        issued_tokens = None

        if existing_user is not None:
            if not (request_user and request_user.is_authenticated and request_user.pk == existing_user.pk):
                raise InvitationAuthRequiredError(
                    'Email undangan ini sudah terdaftar sebagai akun GIRAS. '
                    'Silakan masuk terlebih dahulu dengan akun Anda untuk memulai tes.'
                )
            candidate_user = existing_user
            if app.user_id != candidate_user.pk:
                app.user = candidate_user
                app.save(update_fields=['user', 'updated_at'])
        else:
            # Provision a lightweight Participant account for an external candidate
            username = _generate_candidate_username(app.email)
            temp_password = secrets.token_urlsafe(16)
            name_parts = app.full_name.strip().split(' ', 1)
            candidate_user = User.objects.create_user(
                username=username,
                email=app.email,
                password=temp_password,
                first_name=name_parts[0][:150] if name_parts and name_parts[0] else '',
                last_name=name_parts[1][:150] if len(name_parts) > 1 else '',
            )
            assign_role(candidate_user, ROLE_PARTICIPANT)
            ParticipantProfile.objects.create(
                user=candidate_user,
                full_name=app.full_name,
                phone_number=app.phone_number,
                target_assessment=ParticipantProfile.TargetAssessment.GENERAL,
                must_change_password=True,
                allow_public_ranking=False,
                privacy_consent_accepted_at=now,
                privacy_policy_version='1.0',
            )
            app.user = candidate_user
            app.save(update_fields=['user', 'updated_at'])

            refresh = RefreshToken.for_user(candidate_user)
            issued_tokens = {
                'access': str(refresh.access_token),
                'refresh': str(refresh),
            }

        # Check max_uses only when starting a fresh attempt (allow resuming active attempt)
        has_active_linked_attempt = bool(
            invitation.attempt_id
            and invitation.attempt is not None
            and invitation.attempt.status == Attempt.Status.IN_PROGRESS
        )
        if not has_active_linked_attempt and invitation.max_uses > 0 and invitation.used_count >= invitation.max_uses:
            raise InvitationStateError('Batas penggunaan tautan undangan ini telah tercapai.')

        try:
            attempt, created = start_or_resume_attempt(
                invitation.exam,
                participant_id=candidate_user.pk,
                user=candidate_user,
                session_id=invitation.exam_session_id,
                resume_if_active=True,
                bypass_org_membership_check=True,
                organization_override=invitation.organization,
            )
        except AttemptError as exc:
            raise InvitationStateError(str(exc)) from exc

        if created:
            invitation.used_count += 1
        invitation.attempt = attempt
        invitation.status = AssessmentInvitation.Status.STARTED
        if invitation.started_at is None:
            invitation.started_at = now
        invitation.save(update_fields=['attempt', 'status', 'started_at', 'used_count', 'updated_at'])

        if app.status in {CandidateApplication.Status.APPLIED, CandidateApplication.Status.INVITED}:
            app.status = CandidateApplication.Status.IN_PROGRESS
            app.current_stage = invitation.stage
            app.save(update_fields=['status', 'current_stage', 'updated_at'])

        record_audit_log(
            actor=candidate_user,
            action=AuditLog.Action.INVITATION_STARTED,
            target_type='AssessmentInvitation',
            target_id=invitation.pk,
            summary=(
                f'Kandidat memulai tes via undangan #{invitation.pk} '
                f'(attempt #{attempt.pk}, {invitation.organization.code})'
            ),
            after_data={
                'organization_id': invitation.organization_id,
                'application_id': app.pk,
                'attempt_id': attempt.pk,
                'created_attempt': created,
            },
            request=request,
        )

        return {
            'invitation': invitation,
            'attempt': attempt,
            'created': created,
            'tokens': issued_tokens,
        }
