from django.db.models import Q, QuerySet

from exams.models import ExamSession
from organizations.models import Organization

from .models import Attempt, AttemptResponse


def get_org_grading_queue(
    organization: Organization,
    *,
    session: ExamSession | None = None,
    exam_id: int | None = None,
    class_group_id: int | None = None,
    item_id: int | None = None,
    graded_filter: str = 'PENDING',
    manual_only: bool = True,
    search: str = '',
) -> tuple[dict, QuerySet[AttemptResponse]]:
    """Build tenant-scoped grading queue queryset + summary counts without N+1 queries."""
    base_qs = (
        AttemptResponse.objects
        .filter(
            attempt__organization=organization,
            attempt__status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
        )
        .select_related(
            'attempt',
            'attempt__exam',
            'attempt__exam_session',
            'attempt__participant',
            'attempt__participant__profile',
            'attempt__class_group',
            'item',
            'item__section',
            'graded_by',
        )
    )

    if session is not None:
        base_qs = base_qs.filter(attempt__exam_session=session)
    if exam_id is not None:
        base_qs = base_qs.filter(attempt__exam_id=exam_id)
    if class_group_id is not None:
        base_qs = base_qs.filter(attempt__class_group_id=class_group_id)
    if item_id is not None:
        base_qs = base_qs.filter(item_id=item_id)

    if manual_only:
        base_qs = base_qs.filter(
            Q(item__question_type_snapshot='ESSAY') | Q(item__scoring_rule='MANUAL')
        )

    cleaned_search = (search or '').strip()
    if cleaned_search:
        base_qs = base_qs.filter(
            Q(attempt__participant__username__icontains=cleaned_search)
            | Q(attempt__participant__profile__full_name__icontains=cleaned_search)
            | Q(item__question_text_snapshot__icontains=cleaned_search)
            | Q(answer_text__icontains=cleaned_search)
        )

    total_count = base_qs.count()
    pending_count = base_qs.filter(graded_at__isnull=True).count()
    graded_count = total_count - pending_count

    normalized_filter = (graded_filter or 'PENDING').strip().upper()
    if normalized_filter == 'PENDING':
        filtered_qs = base_qs.filter(graded_at__isnull=True)
    elif normalized_filter == 'GRADED':
        filtered_qs = base_qs.filter(graded_at__isnull=False)
    else:
        filtered_qs = base_qs

    filtered_qs = filtered_qs.order_by('item__question_order', 'attempt__finished_at', 'id')
    summary = {
        'total_count': total_count,
        'pending_count': pending_count,
        'graded_count': graded_count,
    }
    return summary, filtered_qs
