import csv
import io
import re
import secrets

from django.contrib.auth import get_user_model
from django.db import transaction

from accounts.audit import record_audit_log
from accounts.models import AuditLog, ParticipantProfile
from accounts.services import get_or_create_profile
from billing.subscription_service import SubscriptionQuotaError, check_org_member_quota
from config.permissions import ROLE_PARTICIPANT, assign_role

from .models import (
    ClassGroup,
    ClassGroupMember,
    Organization,
    OrganizationBranch,
    OrganizationMember,
)
from .permissions import ORG_STAFF_ROLES

User = get_user_model()

MAX_MEMBER_IMPORT_ROWS = 2000
VALID_ORG_ROLES = {choice[0] for choice in OrganizationMember.Role.choices}


class OrganizationError(Exception):
    pass


def _generate_unique_username(seed: str) -> str:
    base = re.sub(r'[^a-z0-9_]+', '', (seed or '').lower())[:20] or 'peserta'
    candidate = base
    suffix = 1
    while User.objects.filter(username__iexact=candidate).exists():
        candidate = f'{base}{suffix}'
        suffix += 1
    return candidate


def _org_audit_snapshot(org: Organization) -> dict:
    return {
        'id': org.pk,
        'code': org.code,
        'slug': org.slug,
        'name': org.name,
        'org_type': org.org_type,
        'is_active': org.is_active,
    }


@transaction.atomic
def create_organization(
    *,
    code: str,
    name: str,
    org_type: str = Organization.OrgType.SCHOOL,
    slug: str = '',
    education_levels=None,
    email: str = '',
    phone: str = '',
    city: str = '',
    province: str = '',
    address: str = '',
    settings: dict | None = None,
    owner_user=None,
    actor=None,
    request=None,
) -> Organization:
    org = Organization.objects.create(
        code=code.strip().upper(),
        slug=(slug or '').strip(),
        name=name.strip(),
        org_type=org_type,
        email=(email or '').strip(),
        phone=(phone or '').strip(),
        city=(city or '').strip(),
        province=(province or '').strip(),
        address=(address or '').strip(),
        settings=settings if settings is not None else {},
        created_by=actor,
    )
    if education_levels is not None:
        org.education_levels.set(education_levels)

    if owner_user is not None:
        OrganizationMember.objects.update_or_create(
            organization=org,
            user=owner_user,
            defaults={
                'role': OrganizationMember.Role.ORG_ADMIN,
                'is_active': True,
            },
        )

    record_audit_log(
        actor=actor,
        action=AuditLog.Action.ORG_CREATED,
        target_type='Organization',
        target_id=org.pk,
        summary=f'Organisasi {org.code} ({org.name}) dibuat',
        after_data=_org_audit_snapshot(org),
        request=request,
    )
    return org


def _needs_new_quota_seat(
    existing_member: OrganizationMember | None,
    *,
    target_role: str,
    is_active: bool = True,
) -> bool:
    if not is_active:
        return False
    if existing_member is None or not existing_member.is_active:
        return True
    if target_role == OrganizationMember.Role.STUDENT:
        return existing_member.role != OrganizationMember.Role.STUDENT
    if target_role in ORG_STAFF_ROLES:
        return existing_member.role not in ORG_STAFF_ROLES
    return False


@transaction.atomic
def add_or_update_member(
    *,
    organization: Organization,
    user,
    role: str = OrganizationMember.Role.STUDENT,
    branch: OrganizationBranch | None = None,
    member_code: str = '',
    is_active: bool = True,
    actor=None,
    request=None,
) -> tuple[OrganizationMember, bool]:
    if role not in VALID_ORG_ROLES:
        raise OrganizationError(f'Role organisasi tidak dikenal: {role}.')
    if branch is not None and branch.organization_id != organization.id:
        raise OrganizationError('Cabang tidak termasuk dalam organisasi ini.')

    existing = OrganizationMember.objects.filter(
        organization=organization,
        user=user,
    ).first()
    if _needs_new_quota_seat(existing, target_role=role, is_active=is_active):
        try:
            check_org_member_quota(organization, role=role, additional_count=1)
        except SubscriptionQuotaError as exc:
            raise OrganizationError(str(exc)) from exc
    before_data = (
        {
            'role': existing.role,
            'branch_id': existing.branch_id,
            'member_code': existing.member_code,
            'is_active': existing.is_active,
        }
        if existing is not None
        else {}
    )

    member, created = OrganizationMember.objects.update_or_create(
        organization=organization,
        user=user,
        defaults={
            'role': role,
            'branch': branch,
            'member_code': (member_code or '').strip(),
            'is_active': is_active,
        },
    )

    if role == OrganizationMember.Role.STUDENT and is_active:
        assign_role(user, ROLE_PARTICIPANT)

    record_audit_log(
        actor=actor,
        action=AuditLog.Action.ORG_MEMBER_ADDED if created else AuditLog.Action.ORG_MEMBER_UPDATED,
        target_type='OrganizationMember',
        target_id=member.pk,
        summary=(
            f'Anggota {user.username} ditambahkan ke {organization.code} sebagai {role}'
            if created
            else f'Keanggotaan {user.username} di {organization.code} diperbarui ({role})'
        ),
        before_data=before_data,
        after_data={
            'organization_id': organization.id,
            'user_id': user.id,
            'role': member.role,
            'branch_id': member.branch_id,
            'member_code': member.member_code,
            'is_active': member.is_active,
        },
        request=request,
    )
    return member, created


@transaction.atomic
def assign_member_to_class_group(
    *,
    class_group: ClassGroup,
    member: OrganizationMember,
) -> tuple[ClassGroupMember, bool]:
    if member.organization_id != class_group.organization_id:
        raise OrganizationError(
            'Anggota harus berasal dari organisasi yang sama dengan kelas/batch.'
        )
    membership, created = ClassGroupMember.objects.update_or_create(
        class_group=class_group,
        member=member,
        defaults={'is_active': True},
    )
    return membership, created


def generate_member_import_template_csv() -> str:
    output = io.StringIO()
    writer = csv.writer(output)
    writer.writerow([
        'username',
        'email',
        'full_name',
        'member_code',
        'role',
        'branch_code',
        'class_code',
    ])
    writer.writerow([
        'andi.pratama',
        'andi.pratama@sekolah.sch.id',
        'Andi Pratama',
        'NIS2026001',
        'STUDENT',
        '',
        'XII-IPA-1',
    ])
    writer.writerow([
        'siti.rahma',
        'siti.rahma@sekolah.sch.id',
        'Siti Rahmawati',
        'NIS2026002',
        'STUDENT',
        '',
        'XII-IPA-1',
    ])
    return output.getvalue()


def _decode_csv_rows(uploaded_file) -> list[dict[str, str]]:
    raw_bytes = uploaded_file.read()
    if not raw_bytes:
        raise OrganizationError('File CSV kosong.')
    try:
        text = raw_bytes.decode('utf-8-sig')
    except UnicodeDecodeError as exc:
        raise OrganizationError('File CSV harus berformat UTF-8.') from exc

    sample = text[:2048]
    delimiter = ','
    try:
        dialect = csv.Sniffer().sniff(sample, delimiters=',;\t')
        delimiter = dialect.delimiter
    except csv.Error:
        delimiter = ';' if sample.count(';') > sample.count(',') else ','

    reader = csv.DictReader(io.StringIO(text), delimiter=delimiter)
    if not reader.fieldnames:
        raise OrganizationError('Header CSV tidak ditemukan.')

    normalized_rows: list[dict[str, str]] = []
    for raw_row in reader:
        cleaned = {
            (k or '').strip().lower(): (v or '').strip()
            for k, v in raw_row.items()
            if k is not None
        }
        if not any(cleaned.values()):
            continue
        normalized_rows.append(cleaned)

    if len(normalized_rows) > MAX_MEMBER_IMPORT_ROWS:
        raise OrganizationError(
            f'Maksimal {MAX_MEMBER_IMPORT_ROWS} baris per file import.'
        )
    return normalized_rows


def bulk_import_members_csv(
    organization: Organization,
    uploaded_file,
    *,
    actor=None,
    default_role: str = OrganizationMember.Role.STUDENT,
    default_class_group: ClassGroup | None = None,
    dry_run: bool = False,
    request=None,
) -> dict:
    if default_role not in VALID_ORG_ROLES:
        raise OrganizationError(f'Default role tidak valid: {default_role}.')
    if default_class_group and default_class_group.organization_id != organization.id:
        raise OrganizationError('Kelas default tidak berasal dari organisasi ini.')

    rows = _decode_csv_rows(uploaded_file)

    branches_by_code = {
        b.code.upper(): b
        for b in OrganizationBranch.objects.filter(organization=organization)
    }
    classes_by_code = {
        c.code.upper(): c
        for c in ClassGroup.objects.filter(organization=organization)
    }

    errors: list[dict] = []
    created_accounts: list[dict] = []
    linked_existing_count = 0
    created_users_count = 0
    enrolled_class_count = 0
    valid_rows = 0

    with transaction.atomic():
        for idx, row in enumerate(rows, start=2):
            raw_username = row.get('username', '').strip()
            raw_email = row.get('email', '').strip().lower()
            full_name = row.get('full_name', '').strip()
            member_code = row.get('member_code', '').strip()
            role = (row.get('role', '').strip().upper() or default_role)
            branch_code = row.get('branch_code', '').strip().upper()
            class_code = row.get('class_code', '').strip().upper()

            if not raw_username and not raw_email:
                errors.append({'row': idx, 'message': 'Minimal username atau email harus diisi.'})
                continue

            if role not in VALID_ORG_ROLES:
                errors.append({'row': idx, 'message': f'Role tidak dikenal: {role}.'})
                continue

            branch = None
            if branch_code:
                branch = branches_by_code.get(branch_code)
                if branch is None:
                    errors.append(
                        {'row': idx, 'message': f'Kode cabang "{branch_code}" tidak ditemukan.'}
                    )
                    continue

            target_class = default_class_group
            if class_code:
                target_class = classes_by_code.get(class_code)
                if target_class is None:
                    errors.append(
                        {'row': idx, 'message': f'Kode kelas "{class_code}" tidak ditemukan.'}
                    )
                    continue

            valid_rows += 1
            if dry_run:
                continue

            existing_user = None
            if raw_email:
                existing_user = User.objects.filter(email__iexact=raw_email).first()
            if existing_user is None and raw_username:
                existing_user = User.objects.filter(username__iexact=raw_username).first()

            existing_member = (
                OrganizationMember.objects.filter(
                    organization=organization,
                    user=existing_user,
                ).first()
                if existing_user is not None
                else None
            )
            if _needs_new_quota_seat(existing_member, target_role=role, is_active=True):
                try:
                    check_org_member_quota(organization, role=role, additional_count=1)
                except SubscriptionQuotaError as exc:
                    errors.append({'row': idx, 'message': str(exc)})
                    continue

            if existing_user is not None:
                user = existing_user
                linked_existing_count += 1
            else:
                username = (
                    raw_username
                    if raw_username and not User.objects.filter(username__iexact=raw_username).exists()
                    else _generate_unique_username(raw_username or raw_email.split('@')[0])
                )
                temp_password = secrets.token_urlsafe(9)
                name_parts = full_name.split(' ', 1) if full_name else []
                first_name = name_parts[0][:150] if name_parts else ''
                last_name = name_parts[1][:150] if len(name_parts) > 1 else ''
                user = User.objects.create_user(
                    username=username,
                    email=raw_email,
                    password=temp_password,
                    first_name=first_name,
                    last_name=last_name,
                )
                profile = get_or_create_profile(user)
                profile.full_name = full_name or username
                profile.institution_name = organization.name
                profile.must_change_password = True
                profile.target_assessment = ParticipantProfile.TargetAssessment.GENERAL
                profile.save(
                    update_fields=[
                        'full_name',
                        'institution_name',
                        'must_change_password',
                        'target_assessment',
                        'updated_at',
                    ]
                )
                created_users_count += 1
                created_accounts.append({
                    'row': idx,
                    'username': user.username,
                    'email': user.email,
                    'full_name': full_name or user.username,
                    'member_code': member_code,
                    'role': role,
                    'temporary_password': temp_password,
                })

            member, _ = OrganizationMember.objects.update_or_create(
                organization=organization,
                user=user,
                defaults={
                    'role': role,
                    'branch': branch,
                    'member_code': member_code,
                    'is_active': True,
                },
            )
            if role == OrganizationMember.Role.STUDENT:
                assign_role(user, ROLE_PARTICIPANT)

            if target_class is not None:
                ClassGroupMember.objects.update_or_create(
                    class_group=target_class,
                    member=member,
                    defaults={'is_active': True},
                )
                enrolled_class_count += 1

        if not dry_run:
            record_audit_log(
                actor=actor,
                action=AuditLog.Action.ORG_MEMBERS_IMPORTED,
                target_type='Organization',
                target_id=organization.pk,
                summary=(
                    f'Import anggota CSV ke {organization.code}: '
                    f'{created_users_count} akun baru, {linked_existing_count} akun ditautkan, '
                    f'{len(errors)} gagal'
                ),
                after_data={
                    'organization_id': organization.id,
                    'total_rows': len(rows),
                    'valid_rows': valid_rows,
                    'created_users_count': created_users_count,
                    'linked_existing_count': linked_existing_count,
                    'enrolled_class_count': enrolled_class_count,
                    'failed_count': len(errors),
                },
                request=request,
            )

    return {
        'total_rows': len(rows),
        'valid_rows': valid_rows,
        'created_users_count': created_users_count,
        'linked_existing_count': linked_existing_count,
        'enrolled_class_count': enrolled_class_count,
        'failed_count': len(errors),
        'dry_run': dry_run,
        'created_accounts': created_accounts,
        'errors': errors,
    }
