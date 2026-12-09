from collections import defaultdict

from django.contrib.auth import get_user_model
from django.db.models import Avg, Count, Q

from billing.models import Order
from exams.models import AssessmentRevision, Exam, ExamEnrollment

from .models import Attempt, AttemptResponse, AttemptScore, AttemptSectionScore

User = get_user_model()


def _compute_exam_leaderboard_rows(exam_id: int, *, current_user_id: int):
    """Return ordered best-per-participant leaderboard rows for an exam."""
    scored_attempts = (
        Attempt.objects.filter(
            exam_id=exam_id,
            status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
            score_summary__isnull=False,
        )
        .select_related('score_summary')
        .order_by('-score_summary__total_score', 'finished_at', 'id')
    )

    best_by_participant = {}
    for att in scored_attempts:
        pid = att.participant_id
        if pid is None or pid in best_by_participant:
            continue
        best_by_participant[pid] = att

    user_ids = list(best_by_participant.keys())
    users_by_id = {
        u.id: u
        for u in User.objects.filter(id__in=user_ids).select_related('profile')
    }

    rows = []
    my_rank = None
    total_participants = len(best_by_participant)
    for rank, (pid, att) in enumerate(best_by_participant.items(), start=1):
        u = users_by_id.get(pid)
        profile = getattr(u, 'profile', None) if u else None
        display_name = (
            (profile.full_name.strip() if profile and profile.full_name else '')
            or (u.username if u else f'Peserta #{pid}')
        )
        is_me = pid == current_user_id
        if is_me:
            my_rank = rank
        rows.append({
            'rank': rank,
            'attempt_id': att.id,
            'display_name': display_name,
            'total_score': float(att.score_summary.total_score),
            'max_score': float(att.score_summary.max_score),
            'percentage': round(float(att.score_summary.percentage), 1),
            'is_passed': att.score_summary.is_passed,
            'is_me': is_me,
        })

    return rows, my_rank, total_participants


def build_participant_dashboard_summary(user) -> dict:
    """Compute real-time dashboard metrics, trend, diagnostics, exams, packages, and leaderboard."""
    user_attempts = Attempt.objects.filter(participant_id=user.id)

    completed_qs = (
        user_attempts.filter(status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED])
        .select_related('exam', 'exam__category', 'score_summary')
        .order_by('-finished_at', '-id')
    )
    in_progress_attempt = (
        user_attempts.filter(status=Attempt.Status.IN_PROGRESS)
        .select_related('exam')
        .order_by('-started_at', '-id')
        .first()
    )

    completed_count = completed_qs.count()
    in_progress_count = user_attempts.filter(status=Attempt.Status.IN_PROGRESS).count()

    scored_qs = AttemptScore.objects.filter(
        attempt__participant_id=user.id,
        attempt__status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
    )
    score_agg = scored_qs.aggregate(
        avg_pct=Avg('percentage'),
        passed_count=Count('id', filter=Q(is_passed=True)),
    )

    response_agg = AttemptResponse.objects.filter(
        attempt__participant_id=user.id,
        attempt__status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
    ).aggregate(
        total_answered=Count('id'),
        total_correct=Count('id', filter=Q(is_correct=True)),
    )

    # Latest completed attempt + score trend (up to 6 most recent, chronological order)
    recent_scored = list(completed_qs.filter(score_summary__isnull=False)[:6])
    latest_attempt_data = None
    latest_rank_data = None
    latest_leaderboard_data = None

    if recent_scored:
        latest = recent_scored[0]
        latest_score = latest.score_summary
        latest_attempt_data = {
            'attempt_id': latest.id,
            'exam_id': latest.exam_id,
            'exam_title': latest.exam.title,
            'category_code': latest.exam.category.code if latest.exam.category_id else '',
            'total_score': float(latest_score.total_score),
            'max_score': float(latest_score.max_score),
            'percentage': round(float(latest_score.percentage), 1),
            'is_passed': latest_score.is_passed,
            'finished_at': latest.finished_at.isoformat() if latest.finished_at else None,
        }

        lb_rows, my_rank, total_participants = _compute_exam_leaderboard_rows(
            latest.exam_id,
            current_user_id=user.id,
        )
        if my_rank is not None and total_participants > 0:
            percentile = round(
                ((total_participants - my_rank + 1) / total_participants) * 100.0,
                1,
            )
            latest_rank_data = {
                'rank': my_rank,
                'total_participants': total_participants,
                'percentile': percentile,
                'exam_title': latest.exam.title,
            }
        latest_leaderboard_data = {
            'exam_id': latest.exam_id,
            'exam_title': latest.exam.title,
            'total_participants': total_participants,
            'entries': lb_rows[:5],
        }

    score_trend = [
        {
            'attempt_id': att.id,
            'exam_title': att.exam.title,
            'total_score': float(att.score_summary.total_score),
            'max_score': float(att.score_summary.max_score),
            'percentage': round(float(att.score_summary.percentage), 1),
            'is_passed': att.score_summary.is_passed,
            'finished_at': att.finished_at.isoformat() if att.finished_at else None,
        }
        for att in reversed(recent_scored)
    ]

    # Real section diagnostics from AttemptSectionScore
    section_rows = (
        AttemptSectionScore.objects.filter(
            attempt__participant_id=user.id,
            attempt__status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
        )
        .select_related('section', 'attempt')
        .order_by('-attempt__finished_at', 'section__section_order')
    )
    grouped_sections = defaultdict(list)
    for sec in section_rows:
        key = (sec.section.code or sec.section.name, sec.section.name)
        grouped_sections[key].append(sec)

    section_diagnostics = []
    for (sec_code, sec_name), entries in grouped_sections.items():
        avg_pct = sum(float(e.percentage) for e in entries) / len(entries)
        passed_entries = sum(1 for e in entries if e.is_passed is True)
        latest_entry = entries[0]
        section_diagnostics.append({
            'section_code': sec_code,
            'section_name': sec_name,
            'attempts_count': len(entries),
            'avg_percentage': round(avg_pct, 1),
            'latest_score': float(latest_entry.total_score),
            'max_score': float(latest_entry.max_score),
            'passing_score': (
                float(latest_entry.passing_score)
                if latest_entry.passing_score is not None
                else None
            ),
            'passed_count': passed_entries,
        })
    section_diagnostics.sort(key=lambda item: item['avg_percentage'])

    # Available active exams with published revision
    published_exam_ids = set(
        AssessmentRevision.objects.filter(
            status=AssessmentRevision.Status.PUBLISHED,
        ).values_list('exam_id', flat=True)
    )
    enrolled_exam_ids = set(
        ExamEnrollment.objects.filter(
            user=user,
            status=ExamEnrollment.Status.ACTIVE,
        ).values_list('exam_id', flat=True)
    )
    active_exams_qs = (
        Exam.objects.filter(is_active=True, id__in=published_exam_ids)
        .select_related('category')
        .order_by('-is_free', 'id')[:5]
    )
    available_exams = [
        {
            'id': exam.id,
            'title': exam.title,
            'duration': exam.duration,
            'category_code': exam.category.code if exam.category_id else '',
            'is_free': exam.is_free,
            'is_enrolled': exam.is_free or exam.id in enrolled_exam_ids,
        }
        for exam in active_exams_qs
    ]

    # Fallback leaderboard if user has not completed any exam yet
    if latest_leaderboard_data is None and available_exams:
        first_exam = available_exams[0]
        lb_rows, _my_rank, total_participants = _compute_exam_leaderboard_rows(
            first_exam['id'],
            current_user_id=user.id,
        )
        if lb_rows:
            latest_leaderboard_data = {
                'exam_id': first_exam['id'],
                'exam_title': first_exam['title'],
                'total_participants': total_participants,
                'entries': lb_rows[:5],
            }

    # Active owned packages from PAID orders
    paid_orders = (
        Order.objects.filter(user=user, status=Order.Status.PAID)
        .select_related('package')
        .prefetch_related('package__exams')
        .order_by('-paid_at', '-created_at')[:5]
    )
    active_packages = [
        {
            'invoice_number': order.invoice_number,
            'package_id': order.package_id,
            'package_title': order.package.title,
            'exam_count': order.package.exams.count(),
            'duration_days': order.package.duration_days,
            'paid_at': order.paid_at.isoformat() if order.paid_at else order.created_at.isoformat(),
        }
        for order in paid_orders
    ]

    return {
        'kpis': {
            'completed_attempts': completed_count,
            'in_progress_attempts': in_progress_count,
            'active_attempt_id': in_progress_attempt.id if in_progress_attempt else None,
            'active_attempt_exam_title': (
                in_progress_attempt.exam.title if in_progress_attempt else ''
            ),
            'passed_attempts': score_agg['passed_count'] or 0,
            'average_percentage': (
                round(float(score_agg['avg_pct']), 1)
                if score_agg['avg_pct'] is not None
                else None
            ),
            'total_answered_questions': response_agg['total_answered'] or 0,
            'total_correct_questions': response_agg['total_correct'] or 0,
            'latest_attempt': latest_attempt_data,
            'latest_rank': latest_rank_data,
        },
        'score_trend': score_trend,
        'section_diagnostics': section_diagnostics,
        'available_exams': available_exams,
        'active_packages': active_packages,
        'latest_leaderboard': latest_leaderboard_data,
    }
