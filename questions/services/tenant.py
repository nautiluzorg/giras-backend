from django.db.models import Q, QuerySet

from organizations.models import Organization

from ..models import (
    ContentVisibility,
    Question,
    QuestionBank,
    QuestionStimulus,
    QuestionVersion,
)


def organization_can_use_platform_bank(organization: Organization) -> bool:
    """Determine whether an organization may read/use PLATFORM_PUBLIC questions.

    Prioritizes `OrganizationSubscription.plan.can_use_platform_bank` when the
    organization has any subscription record; falls back to
    `organization.settings['can_use_platform_bank']` (default True) otherwise.
    """
    from billing.models import OrganizationSubscription
    from billing.subscription_service import get_active_org_subscription

    if OrganizationSubscription.objects.filter(organization=organization).exists():
        active_sub = get_active_org_subscription(organization)
        if active_sub is None:
            return False
        return bool(active_sub.plan.can_use_platform_bank)

    settings = organization.settings if isinstance(organization.settings, dict) else {}
    return bool(settings.get('can_use_platform_bank', True))


def filter_accessible_question_banks(
    queryset: QuerySet[QuestionBank],
    organization: Organization,
    *,
    include_platform: bool = False,
) -> QuerySet[QuestionBank]:
    org_filter = Q(organization=organization)
    if include_platform and organization_can_use_platform_bank(organization):
        org_filter |= Q(
            organization__isnull=True,
            visibility=ContentVisibility.PLATFORM_PUBLIC,
            is_active=True,
        )
    return queryset.filter(org_filter)


def filter_accessible_stimuli(
    queryset: QuerySet[QuestionStimulus],
    organization: Organization,
    *,
    include_platform: bool = False,
) -> QuerySet[QuestionStimulus]:
    org_filter = Q(organization=organization)
    if include_platform and organization_can_use_platform_bank(organization):
        org_filter |= Q(
            organization__isnull=True,
            visibility=ContentVisibility.PLATFORM_PUBLIC,
        )
    return queryset.filter(org_filter)


def filter_accessible_question_versions(
    queryset: QuerySet[QuestionVersion],
    organization: Organization,
    *,
    include_platform: bool = False,
) -> QuerySet[QuestionVersion]:
    """Return QuestionVersions owned by `organization`, optionally plus read-only PUBLISHED global questions."""
    org_filter = Q(question__organization=organization)
    if include_platform and organization_can_use_platform_bank(organization):
        org_filter |= Q(
            question__organization__isnull=True,
            question__visibility=ContentVisibility.PLATFORM_PUBLIC,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
        )
    return queryset.filter(org_filter)


def is_question_owned_by_organization(question: Question, organization: Organization) -> bool:
    return question.organization_id == organization.id
