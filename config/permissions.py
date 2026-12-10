from django.contrib.auth.models import Group
from rest_framework.permissions import BasePermission

ROLE_PARTICIPANT = 'Participant'
ROLE_AUTHOR = 'Author'
ROLE_REVIEWER = 'Reviewer'
ROLE_ADMIN = 'Admin'

ALL_ROLES = (
    ROLE_PARTICIPANT,
    ROLE_AUTHOR,
    ROLE_REVIEWER,
    ROLE_ADMIN,
)


def ensure_default_roles() -> list[Group]:
    """Ensure all standard RBAC groups exist in the database."""
    groups = []
    for role_name in ALL_ROLES:
        group, _ = Group.objects.get_or_create(name=role_name)
        groups.append(group)
    return groups


def assign_role(user, role_name: str, *, actor=None) -> Group:
    """Assign a standard RBAC role group to a user (optionally audited when actor is provided)."""
    if role_name not in ALL_ROLES:
        raise ValueError(f'Role tidak dikenal: {role_name}.')
    group, _ = Group.objects.get_or_create(name=role_name)
    already_assigned = user.groups.filter(pk=group.pk).exists()
    before_roles = get_user_roles(user) if (actor is not None and not already_assigned) else None
    user.groups.add(group)
    if actor is not None and not already_assigned:
        from accounts.audit import record_audit_log
        from accounts.models import AuditLog

        record_audit_log(
            actor=actor,
            action=AuditLog.Action.ROLE_ASSIGNED,
            target_type='User',
            target_id=user.pk,
            summary=f'Role {role_name} diberikan kepada user #{user.pk}',
            before_data={'roles': before_roles},
            after_data={'roles': get_user_roles(user), 'assigned_role': role_name},
        )
    return group


def get_user_roles(user) -> list[str]:
    if not user or not user.is_authenticated:
        return []
    roles = list(
        user.groups.filter(name__in=ALL_ROLES).values_list('name', flat=True).order_by('name')
    )
    if user.is_superuser and ROLE_ADMIN not in roles:
        roles.append(ROLE_ADMIN)
    return sorted(roles)


def is_admin_user(user) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(name=ROLE_ADMIN).exists()


def user_has_any_role(user, allowed_roles: set[str] | tuple[str, ...]) -> bool:
    if not user or not user.is_authenticated:
        return False
    if user.is_superuser:
        return True
    return user.groups.filter(name__in=allowed_roles).exists()


def can_access_attempt(user, attempt) -> bool:
    """Admins can access any attempt; participants can only access their own."""
    if is_admin_user(user):
        return True
    return attempt.participant_id == user.id


class HasAnyRolePermission(BasePermission):
    allowed_roles: tuple[str, ...] = ()

    def has_permission(self, request, view) -> bool:
        return user_has_any_role(request.user, self.allowed_roles)


class IsAdminRole(HasAnyRolePermission):
    allowed_roles = (ROLE_ADMIN,)


class IsAuthorOrAdmin(HasAnyRolePermission):
    allowed_roles = (ROLE_AUTHOR, ROLE_ADMIN)


class IsReviewerOrAdmin(HasAnyRolePermission):
    allowed_roles = (ROLE_REVIEWER, ROLE_ADMIN)


class IsInternalStaff(HasAnyRolePermission):
    allowed_roles = (ROLE_AUTHOR, ROLE_REVIEWER, ROLE_ADMIN)


class IsParticipantOrAdmin(HasAnyRolePermission):
    allowed_roles = (ROLE_PARTICIPANT, ROLE_ADMIN)
