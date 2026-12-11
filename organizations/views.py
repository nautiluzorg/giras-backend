from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import IsAdminRole, is_admin_user

from .models import (
    ClassGroup,
    ClassGroupMember,
    Organization,
    OrganizationBranch,
    OrganizationMember,
)
from .permissions import (
    IsOrgAdmin,
    IsOrgMember,
    IsOrgStaff,
    IsOrgTeachingStaff,
    get_user_organization_ids,
)
from .serializers import (
    ClassGroupMemberAddSerializer,
    ClassGroupMemberSerializer,
    ClassGroupSerializer,
    MemberBulkImportInputSerializer,
    MemberBulkImportResultSerializer,
    OrganizationBranchSerializer,
    OrganizationCreateSerializer,
    OrganizationMemberCreateSerializer,
    OrganizationMemberSerializer,
    OrganizationMemberUpdateSerializer,
    OrganizationSerializer,
)
from .services import (
    OrganizationError,
    add_or_update_member,
    assign_member_to_class_group,
    bulk_import_members_csv,
    create_organization,
    generate_member_import_template_csv,
)

User = get_user_model()

PaginatedOrganizationSerializer = paginated_serializer_class(
    OrganizationSerializer,
    'PaginatedOrganizationList',
)
PaginatedOrganizationBranchSerializer = paginated_serializer_class(
    OrganizationBranchSerializer,
    'PaginatedOrganizationBranchList',
)
PaginatedOrganizationMemberSerializer = paginated_serializer_class(
    OrganizationMemberSerializer,
    'PaginatedOrganizationMemberList',
)
PaginatedClassGroupSerializer = paginated_serializer_class(
    ClassGroupSerializer,
    'PaginatedClassGroupList',
)
PaginatedClassGroupMemberSerializer = paginated_serializer_class(
    ClassGroupMemberSerializer,
    'PaginatedClassGroupMemberList',
)


def _get_organization_or_404(request, org_id: int) -> Organization:
    qs = Organization.objects.all()
    if not is_admin_user(request.user):
        qs = qs.filter(is_active=True)
    return get_object_or_404(qs, pk=org_id)


def _with_org_counts(qs):
    return qs.annotate(
        active_member_count=Count('members', filter=Q(members__is_active=True), distinct=True),
        active_branch_count=Count('branches', filter=Q(branches__is_active=True), distinct=True),
        active_class_count=Count(
            'class_groups',
            filter=Q(class_groups__is_active=True),
            distinct=True,
        ),
    )


class OrganizationListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAdminRole()]
        return [IsAuthenticated()]

    @extend_schema(
        operation_id='organizations_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='org_type', type=str, required=False),
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedOrganizationSerializer},
    )
    def get(self, request):
        qs = _with_org_counts(Organization.objects.prefetch_related('education_levels'))
        if not is_admin_user(request.user):
            org_ids = get_user_organization_ids(request.user)
            qs = qs.filter(id__in=org_ids, is_active=True)

        org_type = (request.query_params.get('org_type') or '').strip().upper()
        if org_type:
            qs = qs.filter(org_type=org_type)

        is_active = (request.query_params.get('is_active') or '').strip().lower()
        if is_active in {'true', '1'}:
            qs = qs.filter(is_active=True)
        elif is_active in {'false', '0'}:
            qs = qs.filter(is_active=False)

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(code__icontains=search)
                | Q(name__icontains=search)
                | Q(city__icontains=search)
            )

        my_role_map = dict(
            OrganizationMember.objects
            .filter(user=request.user, is_active=True)
            .values_list('organization_id', 'role')
        )
        return paginate_response(
            request,
            qs.order_by('name', 'id'),
            OrganizationSerializer,
            view=self,
            serializer_context={'request': request, 'my_role_map': my_role_map},
        )

    @extend_schema(
        operation_id='organizations_create',
        request=OrganizationCreateSerializer,
        responses={201: OrganizationSerializer},
    )
    def post(self, request):
        serializer = OrganizationCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        owner_user = None
        owner_user_id = data.get('owner_user_id')
        if owner_user_id:
            owner_user = User.objects.filter(pk=owner_user_id).first()
            if owner_user is None:
                return Response(
                    {'detail': f'User owner #{owner_user_id} tidak ditemukan.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            org = create_organization(
                code=data['code'],
                slug=data.get('slug', ''),
                name=data['name'],
                org_type=data['org_type'],
                education_levels=data.get('education_levels'),
                email=data.get('email', ''),
                phone=data.get('phone', ''),
                city=data.get('city', ''),
                province=data.get('province', ''),
                address=data.get('address', ''),
                settings=data.get('settings', {}),
                owner_user=owner_user,
                actor=request.user,
                request=request,
            )
        except IntegrityError as exc:
            return Response(
                {'detail': f'Kode atau slug organisasi sudah digunakan ({exc}).'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        return Response(
            OrganizationSerializer(org, context={'request': request}).data,
            status=status.HTTP_201_CREATED,
        )


class OrganizationDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsOrgAdmin()]
        return [IsOrgMember()]

    @extend_schema(
        operation_id='organizations_detail',
        responses={200: OrganizationSerializer},
    )
    def get(self, request, org_id):
        org = _get_organization_or_404(request, org_id)
        return Response(
            OrganizationSerializer(org, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )

    @extend_schema(
        operation_id='organizations_update',
        request=OrganizationSerializer,
        responses={200: OrganizationSerializer},
    )
    def patch(self, request, org_id):
        org = _get_organization_or_404(request, org_id)
        before_data = {
            'name': org.name,
            'org_type': org.org_type,
            'is_active': org.is_active,
            'city': org.city,
        }
        serializer = OrganizationSerializer(
            org,
            data=request.data,
            partial=True,
            context={'request': request},
        )
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.ORG_UPDATED,
            target_type='Organization',
            target_id=updated.pk,
            summary=f'Profil organisasi {updated.code} diperbarui',
            before_data=before_data,
            after_data={
                'name': updated.name,
                'org_type': updated.org_type,
                'is_active': updated.is_active,
                'city': updated.city,
            },
            request=request,
        )
        return Response(
            OrganizationSerializer(updated, context={'request': request}).data,
            status=status.HTTP_200_OK,
        )


class OrganizationBranchListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsOrgAdmin()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='organization_branches_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedOrganizationBranchSerializer},
    )
    def get(self, request, org_id):
        org = _get_organization_or_404(request, org_id)
        qs = OrganizationBranch.objects.filter(organization=org)
        is_active = (request.query_params.get('is_active') or '').strip().lower()
        if is_active in {'true', '1'}:
            qs = qs.filter(is_active=True)
        elif is_active in {'false', '0'}:
            qs = qs.filter(is_active=False)

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(code__icontains=search) | Q(name__icontains=search) | Q(city__icontains=search)
            )
        return paginate_response(
            request,
            qs.order_by('name', 'id'),
            OrganizationBranchSerializer,
            view=self,
        )

    @extend_schema(
        operation_id='organization_branches_create',
        request=OrganizationBranchSerializer,
        responses={201: OrganizationBranchSerializer},
    )
    def post(self, request, org_id):
        org = _get_organization_or_404(request, org_id)
        serializer = OrganizationBranchSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            branch = serializer.save(organization=org)
        except IntegrityError:
            return Response(
                {'detail': 'Kode cabang sudah digunakan pada organisasi ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(OrganizationBranchSerializer(branch).data, status=status.HTTP_201_CREATED)


class OrganizationBranchDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsOrgAdmin()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='organization_branches_detail',
        responses={200: OrganizationBranchSerializer},
    )
    def get(self, request, org_id, branch_id):
        org = _get_organization_or_404(request, org_id)
        branch = get_object_or_404(OrganizationBranch, pk=branch_id, organization=org)
        return Response(OrganizationBranchSerializer(branch).data, status=status.HTTP_200_OK)

    @extend_schema(
        operation_id='organization_branches_update',
        request=OrganizationBranchSerializer,
        responses={200: OrganizationBranchSerializer},
    )
    def patch(self, request, org_id, branch_id):
        org = _get_organization_or_404(request, org_id)
        branch = get_object_or_404(OrganizationBranch, pk=branch_id, organization=org)
        serializer = OrganizationBranchSerializer(branch, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        try:
            updated = serializer.save()
        except IntegrityError:
            return Response(
                {'detail': 'Kode cabang sudah digunakan pada organisasi ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(OrganizationBranchSerializer(updated).data, status=status.HTTP_200_OK)


class OrganizationMemberListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsOrgAdmin()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='organization_members_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='role', type=str, required=False),
            OpenApiParameter(name='branch_id', type=int, required=False),
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedOrganizationMemberSerializer},
    )
    def get(self, request, org_id):
        org = _get_organization_or_404(request, org_id)
        qs = (
            OrganizationMember.objects
            .filter(organization=org)
            .select_related('user', 'user__profile', 'branch')
        )
        role = (request.query_params.get('role') or '').strip().upper()
        if role:
            qs = qs.filter(role=role)

        branch_id = (request.query_params.get('branch_id') or '').strip()
        if branch_id.isdigit():
            qs = qs.filter(branch_id=int(branch_id))

        is_active = (request.query_params.get('is_active') or '').strip().lower()
        if is_active in {'true', '1'}:
            qs = qs.filter(is_active=True)
        elif is_active in {'false', '0'}:
            qs = qs.filter(is_active=False)

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(user__username__icontains=search)
                | Q(user__email__icontains=search)
                | Q(user__profile__full_name__icontains=search)
                | Q(member_code__icontains=search)
            )
        return paginate_response(
            request,
            qs.order_by('role', 'user__username', 'id'),
            OrganizationMemberSerializer,
            view=self,
        )

    @extend_schema(
        operation_id='organization_members_create',
        request=OrganizationMemberCreateSerializer,
        responses={201: OrganizationMemberSerializer},
    )
    def post(self, request, org_id):
        org = _get_organization_or_404(request, org_id)
        serializer = OrganizationMemberCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        user = None
        if data.get('user_id'):
            user = User.objects.filter(pk=data['user_id']).first()
        elif data.get('email'):
            user = User.objects.filter(email__iexact=data['email'].strip()).first()
        elif data.get('username'):
            user = User.objects.filter(username__iexact=data['username'].strip()).first()

        if user is None:
            return Response(
                {'detail': 'User tidak ditemukan. Gunakan import CSV untuk membuat akun baru otomatis.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        branch = None
        if data.get('branch_id'):
            branch = OrganizationBranch.objects.filter(
                pk=data['branch_id'],
                organization=org,
            ).first()
            if branch is None:
                return Response(
                    {'detail': 'Cabang tidak ditemukan pada organisasi ini.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            member, created = add_or_update_member(
                organization=org,
                user=user,
                role=data['role'],
                branch=branch,
                member_code=data.get('member_code', ''),
                is_active=data.get('is_active', True),
                actor=request.user,
                request=request,
            )
        except OrganizationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        member = OrganizationMember.objects.select_related(
            'user', 'user__profile', 'branch',
        ).get(pk=member.pk)
        return Response(
            OrganizationMemberSerializer(member).data,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class OrganizationMemberDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsOrgAdmin()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='organization_members_update',
        request=OrganizationMemberUpdateSerializer,
        responses={200: OrganizationMemberSerializer},
    )
    def patch(self, request, org_id, member_id):
        org = _get_organization_or_404(request, org_id)
        member = get_object_or_404(
            OrganizationMember.objects.select_related('user', 'user__profile', 'branch'),
            pk=member_id,
            organization=org,
        )
        serializer = OrganizationMemberUpdateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        branch = member.branch
        if 'branch_id' in data:
            branch_id = data['branch_id']
            if branch_id is None:
                branch = None
            else:
                branch = OrganizationBranch.objects.filter(
                    pk=branch_id,
                    organization=org,
                ).first()
                if branch is None:
                    return Response(
                        {'detail': 'Cabang tidak ditemukan pada organisasi ini.'},
                        status=status.HTTP_400_BAD_REQUEST,
                    )

        try:
            updated, _ = add_or_update_member(
                organization=org,
                user=member.user,
                role=data.get('role', member.role),
                branch=branch,
                member_code=data.get('member_code', member.member_code),
                is_active=data.get('is_active', member.is_active),
                actor=request.user,
                request=request,
            )
        except OrganizationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        updated = OrganizationMember.objects.select_related(
            'user', 'user__profile', 'branch',
        ).get(pk=updated.pk)
        return Response(OrganizationMemberSerializer(updated).data, status=status.HTTP_200_OK)


class OrganizationMemberImportTemplateAPIView(APIView):
    permission_classes = [IsOrgAdmin]

    @extend_schema(
        operation_id='organization_members_import_template',
        responses={200: {'type': 'string', 'format': 'binary'}},
    )
    def get(self, request, org_id):
        org = _get_organization_or_404(request, org_id)
        csv_content = generate_member_import_template_csv()
        response = HttpResponse(csv_content, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = (
            f'attachment; filename="template_import_anggota_{org.code.lower()}.csv"'
        )
        return response


class OrganizationMemberBulkImportAPIView(APIView):
    permission_classes = [IsOrgAdmin]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        operation_id='organization_members_bulk_import',
        request=MemberBulkImportInputSerializer,
        responses={200: MemberBulkImportResultSerializer},
    )
    def post(self, request, org_id):
        org = _get_organization_or_404(request, org_id)
        serializer = MemberBulkImportInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        default_class = None
        if data.get('default_class_group_id'):
            default_class = ClassGroup.objects.filter(
                pk=data['default_class_group_id'],
                organization=org,
            ).first()
            if default_class is None:
                return Response(
                    {'detail': 'Kelas default tidak ditemukan pada organisasi ini.'},
                    status=status.HTTP_400_BAD_REQUEST,
                )

        try:
            result = bulk_import_members_csv(
                org,
                data['file'],
                actor=request.user,
                default_role=data['default_role'],
                default_class_group=default_class,
                dry_run=data['dry_run'],
                request=request,
            )
        except OrganizationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            MemberBulkImportResultSerializer(result).data,
            status=status.HTTP_200_OK,
        )


class ClassGroupListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsOrgTeachingStaff()]
        return [IsOrgMember()]

    @extend_schema(
        operation_id='organization_classes_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='branch_id', type=int, required=False),
            OpenApiParameter(name='academic_year', type=str, required=False),
            OpenApiParameter(name='group_type', type=str, required=False),
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedClassGroupSerializer},
    )
    def get(self, request, org_id):
        org = _get_organization_or_404(request, org_id)
        qs = (
            ClassGroup.objects
            .filter(organization=org)
            .select_related('branch', 'education_level', 'homeroom_teacher')
            .annotate(
                active_member_count=Count(
                    'memberships',
                    filter=Q(memberships__is_active=True),
                    distinct=True,
                ),
            )
        )
        branch_id = (request.query_params.get('branch_id') or '').strip()
        if branch_id.isdigit():
            qs = qs.filter(branch_id=int(branch_id))

        academic_year = (request.query_params.get('academic_year') or '').strip()
        if academic_year:
            qs = qs.filter(academic_year__iexact=academic_year)

        group_type = (request.query_params.get('group_type') or '').strip().upper()
        if group_type:
            qs = qs.filter(group_type=group_type)

        is_active = (request.query_params.get('is_active') or '').strip().lower()
        if is_active in {'true', '1'}:
            qs = qs.filter(is_active=True)
        elif is_active in {'false', '0'}:
            qs = qs.filter(is_active=False)

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(Q(code__icontains=search) | Q(name__icontains=search))

        return paginate_response(
            request,
            qs.order_by('academic_year', 'name', 'id'),
            ClassGroupSerializer,
            view=self,
        )

    @extend_schema(
        operation_id='organization_classes_create',
        request=ClassGroupSerializer,
        responses={201: ClassGroupSerializer},
    )
    def post(self, request, org_id):
        org = _get_organization_or_404(request, org_id)
        serializer = ClassGroupSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        branch = serializer.validated_data.get('branch')
        if branch is not None and branch.organization_id != org.id:
            return Response(
                {'detail': 'Cabang kelas harus berasal dari organisasi ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            class_group = serializer.save(organization=org)
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Kode kelas/batch sudah digunakan atau data cabang tidak valid.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.CLASS_GROUP_CREATED,
            target_type='ClassGroup',
            target_id=class_group.pk,
            summary=f'Kelas/batch {class_group.code} ({class_group.name}) dibuat di {org.code}',
            after_data={
                'organization_id': org.id,
                'code': class_group.code,
                'name': class_group.name,
                'academic_year': class_group.academic_year,
                'group_type': class_group.group_type,
            },
            request=request,
        )
        return Response(ClassGroupSerializer(class_group).data, status=status.HTTP_201_CREATED)


class ClassGroupDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsOrgTeachingStaff()]
        return [IsOrgMember()]

    @extend_schema(
        operation_id='organization_classes_detail',
        responses={200: ClassGroupSerializer},
    )
    def get(self, request, org_id, class_id):
        org = _get_organization_or_404(request, org_id)
        class_group = get_object_or_404(
            ClassGroup.objects.select_related('branch', 'education_level', 'homeroom_teacher'),
            pk=class_id,
            organization=org,
        )
        return Response(ClassGroupSerializer(class_group).data, status=status.HTTP_200_OK)

    @extend_schema(
        operation_id='organization_classes_update',
        request=ClassGroupSerializer,
        responses={200: ClassGroupSerializer},
    )
    def patch(self, request, org_id, class_id):
        org = _get_organization_or_404(request, org_id)
        class_group = get_object_or_404(ClassGroup, pk=class_id, organization=org)
        before_data = {
            'name': class_group.name,
            'academic_year': class_group.academic_year,
            'is_active': class_group.is_active,
        }
        serializer = ClassGroupSerializer(class_group, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        branch = serializer.validated_data.get('branch')
        if branch is not None and branch.organization_id != org.id:
            return Response(
                {'detail': 'Cabang kelas harus berasal dari organisasi ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        try:
            updated = serializer.save()
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Kode kelas/batch sudah digunakan atau data cabang tidak valid.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.CLASS_GROUP_UPDATED,
            target_type='ClassGroup',
            target_id=updated.pk,
            summary=f'Kelas/batch {updated.code} di {org.code} diperbarui',
            before_data=before_data,
            after_data={
                'name': updated.name,
                'academic_year': updated.academic_year,
                'is_active': updated.is_active,
            },
            request=request,
        )
        return Response(ClassGroupSerializer(updated).data, status=status.HTTP_200_OK)


class ClassGroupMemberListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsOrgTeachingStaff()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='organization_class_members_list',
        parameters=[*PAGINATION_OPENAPI_PARAMETERS],
        responses={200: PaginatedClassGroupMemberSerializer},
    )
    def get(self, request, org_id, class_id):
        org = _get_organization_or_404(request, org_id)
        class_group = get_object_or_404(ClassGroup, pk=class_id, organization=org)
        qs = (
            ClassGroupMember.objects
            .filter(class_group=class_group, is_active=True)
            .select_related('member', 'member__user', 'member__user__profile', 'member__branch')
            .order_by('member__user__username', 'id')
        )
        return paginate_response(request, qs, ClassGroupMemberSerializer, view=self)

    @extend_schema(
        operation_id='organization_class_members_add',
        request=ClassGroupMemberAddSerializer,
        responses={201: ClassGroupMemberSerializer(many=True)},
    )
    def post(self, request, org_id, class_id):
        org = _get_organization_or_404(request, org_id)
        class_group = get_object_or_404(ClassGroup, pk=class_id, organization=org)
        serializer = ClassGroupMemberAddSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        ids = list(data.get('member_ids') or [])
        if data.get('member_id') and data['member_id'] not in ids:
            ids.append(data['member_id'])

        members = list(
            OrganizationMember.objects
            .select_related('user', 'user__profile', 'branch')
            .filter(organization=org, id__in=ids, is_active=True)
        )
        if len(members) != len(set(ids)):
            return Response(
                {'detail': 'Sebagian member_id tidak ditemukan atau berasal dari organisasi lain.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        enrolled = []
        for member in members:
            cg_member, _ = assign_member_to_class_group(
                class_group=class_group,
                member=member,
            )
            enrolled.append(cg_member)

        return Response(
            ClassGroupMemberSerializer(enrolled, many=True).data,
            status=status.HTTP_201_CREATED,
        )


class ClassGroupMemberDeleteAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='organization_class_members_remove',
        responses={204: None},
    )
    def delete(self, request, org_id, class_id, member_id):
        org = _get_organization_or_404(request, org_id)
        class_group = get_object_or_404(ClassGroup, pk=class_id, organization=org)
        membership = get_object_or_404(
            ClassGroupMember,
            class_group=class_group,
            member_id=member_id,
            member__organization=org,
        )
        membership.is_active = False
        membership.save(update_fields=['is_active'])
        return Response(status=status.HTTP_204_NO_CONTENT)
