from django.db import IntegrityError
from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from billing.subscription_service import SubscriptionQuotaError, check_org_exam_quota
from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import is_admin_user
from organizations.models import ClassGroupMember, Organization, OrganizationMember
from organizations.permissions import (
    ORG_STAFF_ROLES,
    IsOrgMember,
    IsOrgStaff,
    IsOrgTeachingStaff,
    user_has_org_role,
)

from .models import (
    AssessmentBlueprint,
    AssessmentRevision,
    AssessmentStatus,
    Exam,
    ExamSession,
    ExamVisibility,
)
from .serializers import (
    AssessmentRevisionSerializer,
    CreateAssessmentRevisionInputSerializer,
    ExamSerializer,
    ExamSessionSerializer,
    PublishAssessmentRevisionInputSerializer,
)
from .services import (
    AssessmentPublishError,
    AssessmentRevisionStateError,
    BlueprintGenerationError,
    create_draft_revision,
    create_draft_revision_from_blueprint,
    publish_assessment_revision,
)

PaginatedOrgExamSerializer = paginated_serializer_class(ExamSerializer, 'PaginatedOrgExamList')
PaginatedOrgSessionSerializer = paginated_serializer_class(
    ExamSessionSerializer,
    'PaginatedOrgExamSessionList',
)


def _get_org_or_404(request, org_id: int) -> Organization:
    qs = Organization.objects.all()
    if not is_admin_user(request.user):
        qs = qs.filter(is_active=True)
    return get_object_or_404(qs, pk=org_id)


def _validate_session_targets(org: Organization, validated_data: dict) -> str | None:
    target_classes = validated_data.get('target_class_groups')
    if target_classes is not None:
        for cg in target_classes:
            if cg.organization_id != org.id:
                return f'Kelas #{cg.id} bukan milik organisasi ini.'

    eligible_users = validated_data.get('eligible_users')
    if eligible_users is not None:
        user_ids = [u.id for u in eligible_users]
        if user_ids:
            active_org_user_ids = set(
                OrganizationMember.objects
                .filter(organization=org, user_id__in=user_ids, is_active=True)
                .values_list('user_id', flat=True)
            )
            missing = [uid for uid in user_ids if uid not in active_org_user_ids]
            if missing:
                return f'User eligible bukan anggota aktif organisasi ini: {missing}.'
    return None


class OrgExamListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsOrgTeachingStaff()]
        return [IsOrgMember()]

    @extend_schema(
        operation_id='org_exams_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='is_active', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedOrgExamSerializer},
    )
    def get(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        qs = (
            Exam.objects
            .filter(organization=org)
            .select_related('category', 'market_category', 'education_level', 'exam_type')
            .order_by('-id')
        )
        is_staff = user_has_org_role(request.user, org.id, ORG_STAFF_ROLES)
        if not is_staff:
            qs = qs.filter(is_active=True)
        else:
            is_active = (request.query_params.get('is_active') or '').strip().lower()
            if is_active in {'true', '1'}:
                qs = qs.filter(is_active=True)
            elif is_active in {'false', '0'}:
                qs = qs.filter(is_active=False)

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(Q(title__icontains=search) | Q(description__icontains=search))

        return paginate_response(request, qs, ExamSerializer, view=self)

    @extend_schema(
        operation_id='org_exams_create',
        request=ExamSerializer,
        responses={201: ExamSerializer},
    )
    def post(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        try:
            check_org_exam_quota(org, additional_count=1)
        except SubscriptionQuotaError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        payload = request.data.copy() if hasattr(request.data, 'copy') else dict(request.data)
        payload.setdefault('assessment_status', AssessmentStatus.INSTITUTIONAL_INTERNAL)
        serializer = ExamSerializer(data=payload)
        serializer.is_valid(raise_exception=True)
        exam = serializer.save(
            organization=org,
            visibility=ExamVisibility.ORG_ONLY,
        )
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.EXAM_CREATED,
            target_type='Exam',
            target_id=exam.pk,
            summary=f'Ujian institusi #{exam.pk} ({exam.title}) dibuat di {org.code}',
            after_data={
                'organization_id': org.id,
                'title': exam.title,
                'duration': exam.duration,
                'visibility': exam.visibility,
                'assessment_status': exam.assessment_status,
            },
            request=request,
        )
        return Response(ExamSerializer(exam).data, status=status.HTTP_201_CREATED)


class OrgExamDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsOrgTeachingStaff()]
        return [IsOrgMember()]

    @extend_schema(operation_id='org_exams_detail', responses={200: ExamSerializer})
    def get(self, request, org_id, exam_id):
        org = _get_org_or_404(request, org_id)
        qs = Exam.objects.filter(organization=org).select_related(
            'category', 'market_category', 'education_level', 'exam_type',
        )
        if not user_has_org_role(request.user, org.id, ORG_STAFF_ROLES):
            qs = qs.filter(is_active=True)
        exam = get_object_or_404(qs, pk=exam_id)
        return Response(ExamSerializer(exam).data, status=status.HTTP_200_OK)

    @extend_schema(
        operation_id='org_exams_update',
        request=ExamSerializer,
        responses={200: ExamSerializer},
    )
    def patch(self, request, org_id, exam_id):
        org = _get_org_or_404(request, org_id)
        exam = get_object_or_404(Exam, pk=exam_id, organization=org)
        before_data = {
            'title': exam.title,
            'duration': exam.duration,
            'is_active': exam.is_active,
            'assessment_status': exam.assessment_status,
        }
        serializer = ExamSerializer(exam, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        if serializer.validated_data.get('visibility') == ExamVisibility.PUBLIC:
            return Response(
                {'detail': 'Ujian institusi tidak dapat diubah menjadi PUBLIC oleh organisasi.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        updated = serializer.save(organization=org, visibility=ExamVisibility.ORG_ONLY)
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.EXAM_UPDATED,
            target_type='Exam',
            target_id=updated.pk,
            summary=f'Ujian institusi #{updated.pk} ({updated.title}) di {org.code} diperbarui',
            before_data=before_data,
            after_data={
                'title': updated.title,
                'duration': updated.duration,
                'is_active': updated.is_active,
                'assessment_status': updated.assessment_status,
            },
            request=request,
        )
        return Response(ExamSerializer(updated).data, status=status.HTTP_200_OK)


class OrgExamRevisionListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsOrgTeachingStaff()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='org_exam_revisions_list',
        responses={200: AssessmentRevisionSerializer(many=True)},
    )
    def get(self, request, org_id, exam_id):
        org = _get_org_or_404(request, org_id)
        exam = get_object_or_404(Exam, pk=exam_id, organization=org)
        revisions = exam.revisions.order_by('-revision_number')
        return Response(AssessmentRevisionSerializer(revisions, many=True).data)

    @extend_schema(
        operation_id='org_exam_revisions_create',
        request=CreateAssessmentRevisionInputSerializer,
        responses={201: AssessmentRevisionSerializer},
    )
    def post(self, request, org_id, exam_id):
        org = _get_org_or_404(request, org_id)
        exam = get_object_or_404(Exam, pk=exam_id, organization=org)
        input_serializer = CreateAssessmentRevisionInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        blueprint_id = validated.get('blueprint_id')
        if blueprint_id:
            blueprint = get_object_or_404(
                AssessmentBlueprint.objects.filter(
                    Q(organization=org) | Q(organization__isnull=True)
                ),
                pk=blueprint_id,
            )
            try:
                revision = create_draft_revision_from_blueprint(
                    exam,
                    blueprint,
                    created_by=request.user,
                    seed=validated.get('seed'),
                )
            except BlueprintGenerationError as exc:
                return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        else:
            revision = create_draft_revision(exam, created_by=request.user)

        return Response(
            AssessmentRevisionSerializer(revision).data,
            status=status.HTTP_201_CREATED,
        )


class OrgPublishAssessmentRevisionAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='org_exam_revisions_publish',
        request=PublishAssessmentRevisionInputSerializer,
        responses={200: AssessmentRevisionSerializer},
    )
    def post(self, request, org_id, revision_id):
        org = _get_org_or_404(request, org_id)
        revision = get_object_or_404(
            AssessmentRevision.objects.select_related('exam'),
            pk=revision_id,
            exam__organization=org,
        )
        input_serializer = PublishAssessmentRevisionInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        item_specs = validated.get('items') if 'items' in validated else None
        section_specs = validated.get('sections') if 'sections' in validated else None
        retire_previous = validated.get('retire_previous', True)
        before_status = revision.status

        try:
            published = publish_assessment_revision(
                revision,
                item_specs=item_specs,
                section_specs=section_specs,
                retire_previous=retire_previous,
            )
        except AssessmentRevisionStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except AssessmentPublishError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.REVISION_PUBLISHED,
            target_type='AssessmentRevision',
            target_id=published.pk,
            summary=(
                f'Revisi #{published.revision_number} ujian institusi '
                f'#{published.exam_id} ({org.code}) dipublikasikan'
            ),
            before_data={'status': before_status},
            after_data={
                'organization_id': org.id,
                'exam_id': published.exam_id,
                'revision_number': published.revision_number,
                'status': published.status,
            },
            request=request,
        )
        return Response(AssessmentRevisionSerializer(published).data, status=status.HTTP_200_OK)


class OrgExamSessionListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsOrgTeachingStaff()]
        return [IsOrgStaff()]

    @extend_schema(
        operation_id='org_exam_sessions_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='session_type', type=str, required=False),
            OpenApiParameter(name='session_status', type=str, required=False),
        ],
        responses={200: PaginatedOrgSessionSerializer},
    )
    def get(self, request, org_id, exam_id):
        org = _get_org_or_404(request, org_id)
        exam = get_object_or_404(Exam, pk=exam_id, organization=org)
        qs = (
            ExamSession.objects
            .filter(exam=exam, organization=org)
            .prefetch_related('target_class_groups', 'eligible_users')
            .order_by('-starts_at', '-id')
        )
        session_type = (request.query_params.get('session_type') or '').strip().upper()
        if session_type:
            qs = qs.filter(session_type=session_type)
        session_status = (request.query_params.get('session_status') or '').strip().upper()
        if session_status:
            qs = qs.filter(session_status=session_status)
        return paginate_response(request, qs, ExamSessionSerializer, view=self)

    @extend_schema(
        operation_id='org_exam_sessions_create',
        request=ExamSessionSerializer,
        responses={201: ExamSessionSerializer},
    )
    def post(self, request, org_id, exam_id):
        org = _get_org_or_404(request, org_id)
        exam = get_object_or_404(Exam, pk=exam_id, organization=org)
        serializer = ExamSessionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        validation_err = _validate_session_targets(org, serializer.validated_data)
        if validation_err:
            return Response({'detail': validation_err}, status=status.HTTP_400_BAD_REQUEST)
        try:
            session = serializer.save(exam=exam, organization=org, created_by=request.user)
        except IntegrityError:
            return Response(
                {'detail': 'Kode sesi ujian sudah digunakan.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(ExamSessionSerializer(session).data, status=status.HTTP_201_CREATED)


class OrgExamSessionDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsOrgTeachingStaff()]
        return [IsOrgStaff()]

    @extend_schema(operation_id='org_exam_sessions_detail', responses={200: ExamSessionSerializer})
    def get(self, request, org_id, session_id):
        org = _get_org_or_404(request, org_id)
        session = get_object_or_404(
            ExamSession.objects.prefetch_related('target_class_groups', 'eligible_users'),
            pk=session_id,
            organization=org,
        )
        return Response(ExamSessionSerializer(session).data, status=status.HTTP_200_OK)

    @extend_schema(
        operation_id='org_exam_sessions_update',
        request=ExamSessionSerializer,
        responses={200: ExamSessionSerializer},
    )
    def patch(self, request, org_id, session_id):
        org = _get_org_or_404(request, org_id)
        session = get_object_or_404(ExamSession, pk=session_id, organization=org)
        serializer = ExamSessionSerializer(session, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        validation_err = _validate_session_targets(org, serializer.validated_data)
        if validation_err:
            return Response({'detail': validation_err}, status=status.HTTP_400_BAD_REQUEST)
        try:
            updated = serializer.save()
        except IntegrityError:
            return Response(
                {'detail': 'Kode sesi ujian sudah digunakan.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(ExamSessionSerializer(updated).data, status=status.HTTP_200_OK)


class OrgMySessionsAPIView(APIView):
    permission_classes = [IsOrgMember]

    @extend_schema(
        operation_id='org_my_sessions_list',
        parameters=[*PAGINATION_OPENAPI_PARAMETERS],
        responses={200: PaginatedOrgSessionSerializer},
    )
    def get(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        my_class_ids = list(
            ClassGroupMember.objects
            .filter(
                class_group__organization=org,
                member__user=request.user,
                member__is_active=True,
                is_active=True,
            )
            .values_list('class_group_id', flat=True)
        )
        qs = (
            ExamSession.objects
            .filter(
                organization=org,
                exam__is_active=True,
                session_status__in=[
                    ExamSession.SessionStatus.OPEN,
                    ExamSession.SessionStatus.SCHEDULED,
                ],
            )
            .filter(
                Q(eligible_users=request.user)
                | Q(target_class_groups__id__in=my_class_ids)
                | (Q(target_class_groups__isnull=True) & Q(eligible_users__isnull=True))
            )
            .prefetch_related('target_class_groups', 'eligible_users')
            .distinct()
            .order_by('-starts_at', '-id')
        )
        return paginate_response(request, qs, ExamSessionSerializer, view=self)
