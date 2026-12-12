from rest_framework.permissions import BasePermission

from config.permissions import is_admin_user

from .models import OrganizationMember

ORG_ADMIN_ROLES = (OrganizationMember.Role.ORG_ADMIN,)
ORG_TEACHING_ROLES = (
    OrganizationMember.Role.ORG_ADMIN,
    OrganizationMember.Role.TEACHER,
    OrganizationMember.Role.TRAINER,
)
ORG_HR_ROLES = (
    OrganizationMember.Role.ORG_ADMIN,
    OrganizationMember.Role.PRINCIPAL,
    OrganizationMember.Role.HR_RECRUITER,
)
ORG_TRAINER_ROLES = (
    OrganizationMember.Role.ORG_ADMIN,
    OrganizationMember.Role.PRINCIPAL,
    OrganizationMember.Role.TEACHER,
    OrganizationMember.Role.TRAINER,
)
ORG_REPORTING_ROLES = (
    OrganizationMember.Role.ORG_ADMIN,
    OrganizationMember.Role.PRINCIPAL,
    OrganizationMember.Role.TEACHER,
    OrganizationMember.Role.HR_RECRUITER,
    OrganizationMember.Role.TRAINER,
)
ORG_STAFF_ROLES = (
    OrganizationMember.Role.ORG_ADMIN,
    OrganizationMember.Role.PRINCIPAL,
    OrganizationMember.Role.TEACHER,
    OrganizationMember.Role.PROCTOR,
    OrganizationMember.Role.HR_RECRUITER,
    OrganizationMember.Role.TRAINER,
)
ORG_ALL_ROLES = (
    OrganizationMember.Role.ORG_ADMIN,
    OrganizationMember.Role.PRINCIPAL,
    OrganizationMember.Role.TEACHER,
    OrganizationMember.Role.PROCTOR,
    OrganizationMember.Role.HR_RECRUITER,
    OrganizationMember.Role.TRAINER,
    OrganizationMember.Role.STUDENT,
)


def get_active_membership(user, organization_id: int) -> OrganizationMember | None:
    if not user or not user.is_authenticated or not organization_id:
        return None
    return (
        OrganizationMember.objects
        .select_related('organization', 'branch')
        .filter(
            organization_id=organization_id,
            organization__is_active=True,
            user=user,
            is_active=True,
        )
        .first()
    )


def user_has_org_role(
    user,
    organization_id: int,
    allowed_roles: tuple[str, ...] | set[str],
) -> bool:
    if not user or not user.is_authenticated:
        return False
    if is_admin_user(user):
        return True
    if not organization_id:
        return False
    return OrganizationMember.objects.filter(
        organization_id=organization_id,
        organization__is_active=True,
        user=user,
        is_active=True,
        role__in=allowed_roles,
    ).exists()


def get_user_organization_ids(
    user,
    allowed_roles: tuple[str, ...] | set[str] | None = None,
) -> list[int]:
    if not user or not user.is_authenticated:
        return []
    qs = OrganizationMember.objects.filter(
        user=user,
        is_active=True,
        organization__is_active=True,
    )
    if allowed_roles is not None:
        qs = qs.filter(role__in=allowed_roles)
    return list(qs.values_list('organization_id', flat=True).distinct())


class _BaseOrgRolePermission(BasePermission):
    allowed_roles: tuple[str, ...] = ORG_ALL_ROLES

    def has_permission(self, request, view) -> bool:
        if not request.user or not request.user.is_authenticated:
            return False
        if is_admin_user(request.user):
            return True
        org_id = view.kwargs.get('org_id')
        if org_id is None:
            return False
        return user_has_org_role(request.user, int(org_id), self.allowed_roles)


class IsOrgMember(_BaseOrgRolePermission):
    allowed_roles = ORG_ALL_ROLES


class IsOrgStaff(_BaseOrgRolePermission):
    allowed_roles = ORG_STAFF_ROLES


class IsOrgTeachingStaff(_BaseOrgRolePermission):
    allowed_roles = ORG_TEACHING_ROLES


class IsOrgReportingRole(_BaseOrgRolePermission):
    allowed_roles = ORG_REPORTING_ROLES


class IsOrgHRStaff(_BaseOrgRolePermission):
    allowed_roles = ORG_HR_ROLES


class IsOrgTrainerStaff(_BaseOrgRolePermission):
    allowed_roles = ORG_TRAINER_ROLES


class IsOrgAdmin(_BaseOrgRolePermission):
    allowed_roles = ORG_ADMIN_ROLES
