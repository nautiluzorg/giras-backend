"""Views for TrainingProgram, TrainingModule, TrainingEnrollment & MyTrainings (Task 3.4)."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import Count, Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    StandardPageNumberPagination,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import is_admin_user
from organizations.models import Organization
from organizations.permissions import IsOrgMember, IsOrgTrainerStaff

from .models import TrainingEnrollment, TrainingModule, TrainingProgram
from .serializers import (
    MyTrainingItemSerializer,
    TrainingEnrollmentBulkCreateResultSerializer,
    TrainingEnrollmentCreateInputSerializer,
    TrainingEnrollmentSerializer,
    TrainingModuleSerializer,
    TrainingProgramSerializer,
)
from .services import (
    TrainingError,
    build_enrollment_progress_map,
    enroll_participants,
)

PaginatedTrainingProgramSerializer = paginated_serializer_class(
    TrainingProgramSerializer,
    'PaginatedTrainingProgramList',
)
PaginatedTrainingEnrollmentSerializer = paginated_serializer_class(
    TrainingEnrollmentSerializer,
    'PaginatedTrainingEnrollmentList',
)


def _get_org_or_404(request, org_id: int) -> Organization:
    qs = Organization.objects.all()
    if not is_admin_user(request.user):
        qs = qs.filter(is_active=True)
    return get_object_or_404(qs, pk=org_id)


def _with_program_counts(qs):
    return qs.annotate(
        annotated_module_count=Count('modules', distinct=True),
        annotated_enrollment_count=Count('enrollments', distinct=True),
    )


def _validate_program_relations(org: Organization, validated_data: dict) -> str | None:
    branch = validated_data.get('branch')
    if branch is not None and branch.organization_id != org.id:
        return 'Cabang program harus berasal dari organisasi ini.'
    pre_exam = validated_data.get('pre_test_exam')
    if pre_exam is not None and pre_exam.organization_id not in {None, org.id}:
        return 'Exam pre-test harus milik organisasi ini atau ujian publik.'
    post_exam = validated_data.get('post_test_exam')
    if post_exam is not None and post_exam.organization_id not in {None, org.id}:
        return 'Exam post-test harus milik organisasi ini atau ujian publik.'
    return None


class OrgTrainingProgramListCreateAPIView(APIView):
    permission_classes = [IsOrgTrainerStaff]

    @extend_schema(
        operation_id='org_trainings_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='status', type=str, required=False),
            OpenApiParameter(name='branch_id', type=int, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedTrainingProgramSerializer},
    )
    def get(self, request, org_id: int):
        org = _get_org_or_404(request, org_id)
        qs = _with_program_counts(
            TrainingProgram.objects
            .filter(organization=org)
            .select_related('branch', 'pre_test_exam', 'post_test_exam')
            .prefetch_related('target_competencies')
        )

        prog_status = (request.query_params.get('status') or '').strip().upper()
        if prog_status:
            qs = qs.filter(status=prog_status)

        branch_id = (request.query_params.get('branch_id') or '').strip()
        if branch_id.isdigit():
            qs = qs.filter(branch_id=int(branch_id))

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(code__icontains=search)
                | Q(title__icontains=search)
                | Q(category_label__icontains=search)
                | Q(level_label__icontains=search)
            )

        return paginate_response(
            request,
            qs.order_by('-created_at', '-id'),
            TrainingProgramSerializer,
            view=self,
        )

    @extend_schema(
        operation_id='org_trainings_create',
        request=TrainingProgramSerializer,
        responses={201: TrainingProgramSerializer},
    )
    def post(self, request, org_id: int):
        org = _get_org_or_404(request, org_id)
        serializer = TrainingProgramSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        relation_err = _validate_program_relations(org, serializer.validated_data)
        if relation_err:
            return Response({'detail': relation_err}, status=status.HTTP_400_BAD_REQUEST)

        try:
            program = serializer.save(organization=org, created_by=request.user)
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Kode program sudah digunakan pada organisasi ini atau data tidak valid.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.TRAINING_PROGRAM_CREATED,
            target_type='TrainingProgram',
            target_id=program.pk,
            summary=f'Program pelatihan {program.code} ({program.title}) dibuat di {org.code}',
            after_data={
                'organization_id': org.id,
                'code': program.code,
                'title': program.title,
                'status': program.status,
                'passing_percentage': str(program.passing_percentage),
            },
            request=request,
        )
        return Response(
            TrainingProgramSerializer(program).data,
            status=status.HTTP_201_CREATED,
        )


class OrgTrainingProgramDetailAPIView(APIView):
    permission_classes = [IsOrgTrainerStaff]

    @extend_schema(
        operation_id='org_trainings_detail',
        responses={200: TrainingProgramSerializer},
    )
    def get(self, request, org_id: int, program_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(
            _with_program_counts(
                TrainingProgram.objects
                .select_related('branch', 'pre_test_exam', 'post_test_exam')
                .prefetch_related('target_competencies')
            ),
            pk=program_id,
            organization=org,
        )
        return Response(TrainingProgramSerializer(program).data)

    @extend_schema(
        operation_id='org_trainings_update',
        request=TrainingProgramSerializer,
        responses={200: TrainingProgramSerializer},
    )
    def patch(self, request, org_id: int, program_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        before_data = {
            'title': program.title,
            'status': program.status,
            'passing_percentage': str(program.passing_percentage),
            'pre_test_exam_id': program.pre_test_exam_id,
            'post_test_exam_id': program.post_test_exam_id,
        }
        serializer = TrainingProgramSerializer(program, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        relation_err = _validate_program_relations(org, serializer.validated_data)
        if relation_err:
            return Response({'detail': relation_err}, status=status.HTTP_400_BAD_REQUEST)

        try:
            updated = serializer.save()
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Kode program sudah digunakan atau data relasi tidak valid.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.TRAINING_PROGRAM_UPDATED,
            target_type='TrainingProgram',
            target_id=updated.pk,
            summary=f'Program pelatihan {updated.code} di {org.code} diperbarui',
            before_data=before_data,
            after_data={
                'title': updated.title,
                'status': updated.status,
                'passing_percentage': str(updated.passing_percentage),
                'pre_test_exam_id': updated.pre_test_exam_id,
                'post_test_exam_id': updated.post_test_exam_id,
            },
            request=request,
        )
        return Response(TrainingProgramSerializer(updated).data)


class OrgTrainingModuleListCreateAPIView(APIView):
    permission_classes = [IsOrgTrainerStaff]

    @extend_schema(
        operation_id='org_training_modules_list',
        responses={200: TrainingModuleSerializer(many=True)},
    )
    def get(self, request, org_id: int, program_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        modules = program.modules.select_related('exam').order_by('module_order', 'id')
        return Response(TrainingModuleSerializer(modules, many=True).data)

    @extend_schema(
        operation_id='org_training_modules_create',
        request=TrainingModuleSerializer,
        responses={201: TrainingModuleSerializer},
    )
    def post(self, request, org_id: int, program_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        serializer = TrainingModuleSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        exam = serializer.validated_data.get('exam')
        if exam is not None and exam.organization_id not in {None, org.id}:
            return Response(
                {'detail': 'Exam modul harus milik organisasi ini atau ujian publik.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            module = serializer.save(program=program)
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Urutan modul (module_order) sudah digunakan pada program ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(TrainingModuleSerializer(module).data, status=status.HTTP_201_CREATED)


class OrgTrainingModuleDetailAPIView(APIView):
    permission_classes = [IsOrgTrainerStaff]

    @extend_schema(
        operation_id='org_training_modules_update',
        request=TrainingModuleSerializer,
        responses={200: TrainingModuleSerializer},
    )
    def patch(self, request, org_id: int, program_id: int, module_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        module = get_object_or_404(TrainingModule, pk=module_id, program=program)
        serializer = TrainingModuleSerializer(module, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        exam = serializer.validated_data.get('exam')
        if exam is not None and exam.organization_id not in {None, org.id}:
            return Response(
                {'detail': 'Exam modul harus milik organisasi ini atau ujian publik.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            updated = serializer.save()
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Urutan modul (module_order) sudah digunakan pada program ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(TrainingModuleSerializer(updated).data)

    @extend_schema(
        operation_id='org_training_modules_delete',
        responses={204: None},
    )
    def delete(self, request, org_id: int, program_id: int, module_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        module = get_object_or_404(TrainingModule, pk=module_id, program=program)
        module.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class OrgTrainingEnrollmentListCreateAPIView(APIView):
    permission_classes = [IsOrgTrainerStaff]

    @extend_schema(
        operation_id='org_training_enrollments_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='status', type=str, required=False),
            OpenApiParameter(name='class_group_id', type=int, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedTrainingEnrollmentSerializer},
    )
    def get(self, request, org_id: int, program_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        qs = (
            TrainingEnrollment.objects
            .filter(organization=org, program=program)
            .select_related(
                'user',
                'user__profile',
                'class_group',
                'program',
                'program__pre_test_exam',
                'program__post_test_exam',
            )
        )

        enr_status = (request.query_params.get('status') or '').strip().upper()
        if enr_status:
            qs = qs.filter(status=enr_status)

        cg_id = (request.query_params.get('class_group_id') or '').strip()
        if cg_id.isdigit():
            qs = qs.filter(class_group_id=int(cg_id))

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(user__username__icontains=search)
                | Q(user__email__icontains=search)
                | Q(user__profile__full_name__icontains=search)
                | Q(participant_level__icontains=search)
            )

        ordered_qs = qs.order_by('-enrolled_at', '-id')
        paginator = StandardPageNumberPagination()
        page_items = list(paginator.paginate_queryset(ordered_qs, request, view=self) or [])
        progress_map = build_enrollment_progress_map(page_items)
        serializer = TrainingEnrollmentSerializer(
            page_items,
            many=True,
            context={'request': request, 'progress_map': progress_map},
        )
        return paginator.get_paginated_response(serializer.data)

    @extend_schema(
        operation_id='org_training_enrollments_create',
        request=TrainingEnrollmentCreateInputSerializer,
        responses={201: TrainingEnrollmentBulkCreateResultSerializer},
    )
    def post(self, request, org_id: int, program_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        serializer = TrainingEnrollmentCreateInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            result = enroll_participants(
                program,
                user_ids=data.get('user_ids'),
                class_group=data.get('class_group'),
                participant_level=data.get('participant_level', ''),
                notes=data.get('notes', ''),
                actor=request.user,
                request=request,
            )
        except TrainingError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        created_ids = [e.id for e in result['created']]
        hydrated = list(
            TrainingEnrollment.objects
            .filter(id__in=created_ids)
            .select_related(
                'user',
                'user__profile',
                'class_group',
                'program',
                'program__pre_test_exam',
                'program__post_test_exam',
            )
            .order_by('id')
        )
        progress_map = build_enrollment_progress_map(hydrated)
        payload = {
            'created_count': result['created_count'],
            'skipped_count': result['skipped_count'],
            'enrollments': TrainingEnrollmentSerializer(
                hydrated,
                many=True,
                context={'progress_map': progress_map},
            ).data,
        }
        return Response(payload, status=status.HTTP_201_CREATED)


class OrgTrainingEnrollmentDetailAPIView(APIView):
    permission_classes = [IsOrgTrainerStaff]

    @extend_schema(
        operation_id='org_training_enrollments_update',
        request=TrainingEnrollmentSerializer,
        responses={200: TrainingEnrollmentSerializer},
    )
    def patch(self, request, org_id: int, program_id: int, enrollment_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        enrollment = get_object_or_404(
            TrainingEnrollment.objects.select_related(
                'user',
                'user__profile',
                'class_group',
                'program',
                'program__pre_test_exam',
                'program__post_test_exam',
            ),
            pk=enrollment_id,
            organization=org,
            program=program,
        )
        before_data = {
            'status': enrollment.status,
            'participant_level': enrollment.participant_level,
            'class_group_id': enrollment.class_group_id,
        }
        serializer = TrainingEnrollmentSerializer(enrollment, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        class_group = serializer.validated_data.get('class_group')
        if class_group is not None and class_group.organization_id != org.id:
            return Response(
                {'detail': 'Kelas/batch harus berasal dari organisasi ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        extra_save = {}
        if (
            serializer.validated_data.get('status') == TrainingEnrollment.Status.COMPLETED
            and enrollment.completed_at is None
            and 'completed_at' not in serializer.validated_data
        ):
            extra_save['completed_at'] = timezone.now()

        updated = serializer.save(**extra_save)
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.TRAINING_ENROLLMENT_UPDATED,
            target_type='TrainingEnrollment',
            target_id=updated.pk,
            summary=f'Enrollment #{updated.pk} pada program {program.code} diperbarui',
            before_data=before_data,
            after_data={
                'status': updated.status,
                'participant_level': updated.participant_level,
                'class_group_id': updated.class_group_id,
            },
            request=request,
        )
        progress_map = build_enrollment_progress_map([updated])
        return Response(
            TrainingEnrollmentSerializer(
                updated,
                context={'progress_map': progress_map},
            ).data
        )

    @extend_schema(
        operation_id='org_training_enrollments_delete',
        responses={204: None},
    )
    def delete(self, request, org_id: int, program_id: int, enrollment_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        enrollment = get_object_or_404(
            TrainingEnrollment,
            pk=enrollment_id,
            organization=org,
            program=program,
        )
        before_data = {
            'organization_id': org.id,
            'program_id': program.id,
            'user_id': enrollment.user_id,
            'status': enrollment.status,
        }
        pk_deleted = enrollment.pk
        enrollment.delete()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.TRAINING_ENROLLMENT_UPDATED,
            target_type='TrainingEnrollment',
            target_id=pk_deleted,
            summary=f'Enrollment #{pk_deleted} dicabut dari program {program.code}',
            before_data=before_data,
            request=request,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


class OrgMyTrainingsAPIView(APIView):
    """Participant view of their enrolled training programs & exam progress inside an org."""

    permission_classes = [IsOrgMember]

    @extend_schema(
        operation_id='org_my_trainings_list',
        responses={200: MyTrainingItemSerializer(many=True)},
    )
    def get(self, request, org_id: int):
        org = _get_org_or_404(request, org_id)
        enrollments = list(
            TrainingEnrollment.objects
            .filter(organization=org, user=request.user)
            .exclude(program__status=TrainingProgram.Status.ARCHIVED)
            .select_related(
                'program',
                'program__pre_test_exam',
                'program__post_test_exam',
            )
            .order_by('-enrolled_at', '-id')
        )
        progress_map = build_enrollment_progress_map(enrollments)

        rows = []
        for enr in enrollments:
            prog = enr.program
            prog_info = progress_map.get(enr.id, {})
            rows.append({
                'enrollment_id': enr.id,
                'program_id': prog.id,
                'program_code': prog.code,
                'program_title': prog.title,
                'program_description': prog.description,
                'category_label': prog.category_label,
                'level_label': prog.level_label,
                'program_status': prog.status,
                'program_status_label': prog.get_status_display(),
                'passing_percentage': float(prog.passing_percentage),
                'starts_at': prog.starts_at,
                'ends_at': prog.ends_at,
                'enrollment_status': enr.status,
                'enrollment_status_label': enr.get_status_display(),
                'participant_level': enr.participant_level,
                'enrolled_at': enr.enrolled_at,
                'completed_at': enr.completed_at,
                'pre_test': prog_info.get('pre_test'),
                'post_test': prog_info.get('post_test'),
                'score_delta_percentage': prog_info.get('score_delta_percentage'),
                'completed_required_modules': prog_info.get('completed_required_modules', 0),
                'total_required_cbt_modules': prog_info.get('total_required_cbt_modules', 0),
                'modules': prog_info.get('modules', []),
            })

        return Response(MyTrainingItemSerializer(rows, many=True).data)
