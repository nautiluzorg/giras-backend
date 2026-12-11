from datetime import timedelta

from django.db import transaction
from django.db.models import Count, Q
from django.utils import timezone

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from exams.models import AssessmentItemSnapshot, ExamSession
from exams.services import get_active_revision
from organizations.models import ClassGroupMember, OrganizationMember

from .models import Attempt
from .services import (
    AttemptStateError,
    AttemptValidationError,
    submit_attempt,
    sync_attempt_expiration,
)

DEFAULT_STALE_AFTER_SECONDS = 120


def record_attempt_heartbeat(attempt: Attempt) -> Attempt:
    """Sync expiration and stamp last_activity_at for an IN_PROGRESS attempt."""
    attempt = sync_attempt_expiration(attempt)
    if attempt.status == Attempt.Status.IN_PROGRESS:
        now = timezone.now()
        attempt.last_activity_at = now
        attempt.save(update_fields=['last_activity_at'])
    return attempt


@transaction.atomic
def extend_attempt_time(
    attempt: Attempt,
    *,
    minutes: int,
    reason: str,
    actor,
    allow_reopen_expired: bool = False,
    request=None,
) -> Attempt:
    """Extend an attempt's deadline by `minutes` (auditable proctor incident control)."""
    if not isinstance(minutes, int) or minutes < 1 or minutes > 180:
        raise AttemptValidationError('Tambahan waktu harus antara 1 hingga 180 menit.')
    cleaned_reason = (reason or '').strip()
    if len(cleaned_reason) < 5:
        raise AttemptValidationError('Alasan perpanjangan waktu minimal 5 karakter.')

    locked = Attempt.objects.select_for_update().get(pk=attempt.pk)
    now = timezone.now()

    if locked.status == Attempt.Status.IN_PROGRESS and locked.is_expired(now=now):
        if not allow_reopen_expired:
            raise AttemptStateError(
                'Attempt sudah melewati batas waktu. Aktifkan allow_reopen_expired=true '
                'jika ingin membuka kembali sesi peserta ini.'
            )

    if locked.status == Attempt.Status.SUBMITTED:
        raise AttemptStateError('Attempt yang sudah disubmit tidak dapat diperpanjang waktunya.')

    if locked.status == Attempt.Status.EXPIRED and not allow_reopen_expired:
        raise AttemptStateError(
            'Attempt sudah berstatus EXPIRED. Aktifkan allow_reopen_expired=true untuk membuka kembali.'
        )

    before_data = {
        'status': locked.status,
        'expires_at': locked.expires_at.isoformat() if locked.expires_at else None,
        'extra_time_minutes': locked.extra_time_minutes,
        'finished_at': locked.finished_at.isoformat() if locked.finished_at else None,
    }

    if locked.status == Attempt.Status.EXPIRED or locked.is_expired(now=now):
        locked.status = Attempt.Status.IN_PROGRESS
        locked.finished_at = None
        locked.expires_at = now + timedelta(minutes=minutes)
    else:
        base_expiry = locked.expires_at or now
        locked.expires_at = base_expiry + timedelta(minutes=minutes)

    locked.extra_time_minutes += minutes
    locked.last_activity_at = now
    locked.save(
        update_fields=['status', 'finished_at', 'expires_at', 'extra_time_minutes', 'last_activity_at']
    )

    record_audit_log(
        actor=actor,
        action=AuditLog.Action.ATTEMPT_TIME_EXTENDED,
        target_type='Attempt',
        target_id=locked.pk,
        summary=(
            f'Waktu Attempt #{locked.pk} diperpanjang +{minutes} menit '
            f'(total tambahan: {locked.extra_time_minutes}m)'
        ),
        before_data=before_data,
        after_data={
            'status': locked.status,
            'expires_at': locked.expires_at.isoformat() if locked.expires_at else None,
            'extra_time_minutes': locked.extra_time_minutes,
            'added_minutes': minutes,
            'allow_reopen_expired': allow_reopen_expired,
            'reason': cleaned_reason,
            'organization_id': locked.organization_id,
            'exam_session_id': locked.exam_session_id,
        },
        request=request,
    )
    return locked


@transaction.atomic
def force_submit_attempt(
    attempt: Attempt,
    *,
    reason: str,
    actor,
    request=None,
):
    """Force-submit an IN_PROGRESS attempt by proctor/teacher/admin with mandatory audit log."""
    cleaned_reason = (reason or '').strip()
    if len(cleaned_reason) < 5:
        raise AttemptValidationError('Alasan force-submit minimal 5 karakter.')

    locked = Attempt.objects.select_for_update().get(pk=attempt.pk)
    if locked.status != Attempt.Status.IN_PROGRESS:
        raise AttemptStateError(
            f'Attempt berstatus {locked.status} dan tidak dapat di-force-submit.'
        )

    before_data = {
        'status': locked.status,
        'violation_count': locked.violation_count,
    }
    finalized_attempt, score = submit_attempt(locked)

    record_audit_log(
        actor=actor,
        action=AuditLog.Action.ATTEMPT_FORCE_SUBMITTED,
        target_type='Attempt',
        target_id=finalized_attempt.pk,
        summary=f'Attempt #{finalized_attempt.pk} di-force-submit oleh pengawas',
        before_data=before_data,
        after_data={
            'status': finalized_attempt.status,
            'reason': cleaned_reason,
            'total_score': str(score.total_score),
            'max_score': str(score.max_score),
            'percentage': str(score.percentage),
            'violation_count': finalized_attempt.violation_count,
            'organization_id': finalized_attempt.organization_id,
            'exam_session_id': finalized_attempt.exam_session_id,
        },
        request=request,
    )
    return finalized_attempt, score


def _display_name_for_user(user) -> str:
    profile = getattr(user, 'profile', None)
    if profile and profile.full_name:
        return profile.full_name
    full = user.get_full_name().strip()
    return full or user.username


def build_session_monitor_data(
    session: ExamSession,
    *,
    class_group_id: int | None = None,
    monitor_status: str = '',
    search: str = '',
    stale_after_seconds: int = DEFAULT_STALE_AFTER_SECONDS,
) -> dict:
    """Build real-time proctor monitor summary + per-participant status rows without N+1 queries."""
    now = timezone.now()
    stale_cutoff = now - timedelta(seconds=max(10, stale_after_seconds))

    # Sync expired attempts for this session first
    stale_in_progress = list(
        Attempt.objects
        .filter(
            exam_session=session,
            status=Attempt.Status.IN_PROGRESS,
            expires_at__isnull=False,
            expires_at__lte=now,
        )
        .only('id', 'status', 'expires_at')
    )
    for att in stale_in_progress:
        sync_attempt_expiration(att)

    attempts = list(
        Attempt.objects
        .filter(exam_session=session)
        .select_related('participant', 'participant__profile', 'class_group', 'score_summary')
        .annotate(
            answered_count=Count(
                'responses',
                filter=(
                    Q(responses__selected_option__isnull=False)
                    | ~Q(responses__answer_text='')
                    | Q(responses__selected_options__isnull=False)
                ),
                distinct=True,
            ),
        )
        .order_by('-started_at', '-id')
    )

    revision_ids = {att.assessment_revision_id for att in attempts if att.assessment_revision_id}
    active_rev = get_active_revision(session.exam)
    if active_rev is not None:
        revision_ids.add(active_rev.id)

    total_items_by_rev = dict(
        AssessmentItemSnapshot.objects
        .filter(revision_id__in=revision_ids)
        .values('revision_id')
        .annotate(total=Count('id'))
        .values_list('revision_id', 'total')
    )
    default_total_questions = total_items_by_rev.get(active_rev.id, 0) if active_rev else 0

    latest_attempt_by_user: dict[int, Attempt] = {}
    for att in attempts:
        if att.participant_id and att.participant_id not in latest_attempt_by_user:
            latest_attempt_by_user[att.participant_id] = att

    # Gather all eligible participants for this session
    target_class_ids = list(session.target_class_groups.values_list('id', flat=True))
    explicit_eligible_ids = set(session.eligible_users.values_list('id', flat=True))

    org_members_by_user: dict[int, OrganizationMember] = {}
    if session.organization_id:
        for member in (
            OrganizationMember.objects
            .filter(organization_id=session.organization_id, is_active=True)
            .select_related('user', 'user__profile')
        ):
            org_members_by_user[member.user_id] = member

    class_by_user: dict[int, tuple[int, str]] = {}
    cg_members_qs = ClassGroupMember.objects.filter(
        is_active=True,
        member__is_active=True,
    ).select_related('class_group', 'member')
    if target_class_ids:
        cg_members_qs = cg_members_qs.filter(class_group_id__in=target_class_ids)
    elif session.organization_id:
        cg_members_qs = cg_members_qs.filter(class_group__organization_id=session.organization_id)
    else:
        cg_members_qs = cg_members_qs.none()

    eligible_from_classes: set[int] = set()
    for cgm in cg_members_qs.order_by('id'):
        uid = cgm.member.user_id
        if target_class_ids:
            eligible_from_classes.add(uid)
        class_by_user.setdefault(uid, (cgm.class_group_id, cgm.class_group.name))

    participant_user_ids: set[int] = set(latest_attempt_by_user.keys())
    if target_class_ids or explicit_eligible_ids:
        participant_user_ids |= eligible_from_classes | explicit_eligible_ids
    elif session.organization_id:
        participant_user_ids |= {
            uid
            for uid, mem in org_members_by_user.items()
            if mem.role == OrganizationMember.Role.STUDENT
        }

    # Fetch any missing user objects (e.g., explicit eligible users not in org_members_by_user)
    users_by_id = {uid: mem.user for uid, mem in org_members_by_user.items()}
    for uid, att in latest_attempt_by_user.items():
        if att.participant is not None:
            users_by_id.setdefault(uid, att.participant)
    missing_uids = [uid for uid in participant_user_ids if uid not in users_by_id]
    if missing_uids:
        for u in session.eligible_users.select_related('profile').filter(id__in=missing_uids):
            users_by_id[u.id] = u

    rows = []
    for uid in sorted(participant_user_ids):
        user = users_by_id.get(uid)
        if user is None:
            continue
        member = org_members_by_user.get(uid)
        att = latest_attempt_by_user.get(uid)

        if att is not None and att.class_group_id:
            cg_id = att.class_group_id
            cg_name = att.class_group.name
        elif uid in class_by_user:
            cg_id, cg_name = class_by_user[uid]
        else:
            cg_id, cg_name = None, None

        if att is None:
            status_val = 'NOT_STARTED'
            answered = 0
            total_q = default_total_questions
            remaining = None
            extra_min = 0
            violations = 0
            last_act = None
            is_stalled = False
            score_pct = None
        else:
            status_val = att.status
            answered = getattr(att, 'answered_count', 0) or 0
            total_q = total_items_by_rev.get(att.assessment_revision_id, default_total_questions)
            if att.status == Attempt.Status.IN_PROGRESS and att.expires_at is not None:
                remaining = max(0, int((att.expires_at - now).total_seconds()))
            else:
                remaining = 0
            extra_min = att.extra_time_minutes
            violations = att.violation_count
            last_act = att.last_activity_at or att.started_at
            is_stalled = bool(
                att.status == Attempt.Status.IN_PROGRESS
                and last_act is not None
                and last_act < stale_cutoff
            )
            score_obj = getattr(att, 'score_summary', None)
            score_pct = str(score_obj.percentage) if score_obj is not None else None

        progress_pct = round((answered / total_q) * 100, 1) if total_q > 0 else 0.0
        rows.append({
            'participant_id': uid,
            'username': user.username,
            'full_name': _display_name_for_user(user),
            'member_code': member.member_code if member else '',
            'class_group_id': cg_id,
            'class_group_name': cg_name,
            'attempt_id': att.id if att else None,
            'monitor_status': status_val,
            'answered_count': answered,
            'total_questions': total_q,
            'progress_percent': progress_pct,
            'remaining_seconds': remaining,
            'extra_time_minutes': extra_min,
            'violation_count': violations,
            'last_activity_at': last_act,
            'is_stalled': is_stalled,
            'score_percentage': score_pct,
        })

    # Optional filters applied before pagination, summary reflects class_group scope
    if class_group_id is not None:
        rows = [r for r in rows if r['class_group_id'] == class_group_id]

    summary = {
        'session_id': session.id,
        'session_code': session.code,
        'session_title': session.title,
        'session_status': session.session_status,
        'session_type': session.session_type,
        'exam_id': session.exam_id,
        'total_eligible': len(rows),
        'not_started_count': sum(1 for r in rows if r['monitor_status'] == 'NOT_STARTED'),
        'in_progress_count': sum(1 for r in rows if r['monitor_status'] == 'IN_PROGRESS'),
        'submitted_count': sum(1 for r in rows if r['monitor_status'] == 'SUBMITTED'),
        'expired_count': sum(1 for r in rows if r['monitor_status'] == 'EXPIRED'),
        'stalled_count': sum(1 for r in rows if r['is_stalled']),
        'violation_alert_count': sum(1 for r in rows if r['violation_count'] > 0),
    }

    normalized_status = (monitor_status or '').strip().upper()
    if normalized_status:
        rows = [r for r in rows if r['monitor_status'] == normalized_status]

    cleaned_search = (search or '').strip().casefold()
    if cleaned_search:
        rows = [
            r
            for r in rows
            if cleaned_search in r['username'].casefold()
            or cleaned_search in r['full_name'].casefold()
            or cleaned_search in r['member_code'].casefold()
        ]

    # Sort: IN_PROGRESS stalled/alerts first, then IN_PROGRESS, NOT_STARTED, SUBMITTED/EXPIRED
    status_rank = {'IN_PROGRESS': 0, 'NOT_STARTED': 1, 'EXPIRED': 2, 'SUBMITTED': 3}
    rows.sort(
        key=lambda r: (
            status_rank.get(r['monitor_status'], 9),
            0 if r['is_stalled'] else 1,
            -r['violation_count'],
            r['full_name'].casefold(),
        )
    )
    return {'summary': summary, 'participants': rows}
