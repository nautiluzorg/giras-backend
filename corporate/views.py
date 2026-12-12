from django.contrib.auth import get_user_model
from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.db.models import Count, Q
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.parsers import FormParser, MultiPartParser
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import is_admin_user
from organizations.models import Organization
from organizations.permissions import IsOrgHRStaff

from .models import CandidateApplication, JobRequisition, RecruitmentStage
from .serializers import (
    CandidateApplicationSerializer,
    CandidateBulkImportInputSerializer,
    CandidateBulkImportResultSerializer,
    JobRequisitionSerializer,
    RecruitmentStageSerializer,
)
from .services import (
    CorporateError,
    bulk_import_candidates_csv,
    generate_candidate_import_template_csv,
)

User = get_user_model()

PaginatedJobRequisitionSerializer = paginated_serializer_class(
    JobRequisitionSerializer,
    'PaginatedJobRequisitionList',
)
PaginatedCandidateApplicationSerializer = paginated_serializer_class(
    CandidateApplicationSerializer,
    'PaginatedCandidateApplicationList',
)


def _get_org_or_404(request, org_id: int) -> Organization:
    qs = Organization.objects.all()
    if not is_admin_user(request.user):
        qs = qs.filter(is_active=True)
    return get_object_or_404(qs, pk=org_id)


def _with_requisition_counts(qs):
    return qs.annotate(
        annotated_stage_count=Count('stages', distinct=True),
        annotated_candidate_count=Count('applications', distinct=True),
        annotated_competency_target_count=Count('competency_targets', distinct=True),
    )


class OrgJobRequisitionListCreateAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisitions_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='status', type=str, required=False),
            OpenApiParameter(name='employment_type', type=str, required=False),
            OpenApiParameter(name='branch_id', type=int, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedJobRequisitionSerializer},
    )
    def get(self, request, org_id: int):
        org = _get_org_or_404(request, org_id)
        qs = _with_requisition_counts(
            JobRequisition.objects
            .filter(organization=org)
            .select_related('branch')
            .prefetch_related('target_competencies')
        )

        req_status = (request.query_params.get('status') or '').strip().upper()
        if req_status:
            qs = qs.filter(status=req_status)

        emp_type = (request.query_params.get('employment_type') or '').strip().upper()
        if emp_type:
            qs = qs.filter(employment_type=emp_type)

        branch_id = (request.query_params.get('branch_id') or '').strip()
        if branch_id.isdigit():
            qs = qs.filter(branch_id=int(branch_id))

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(code__icontains=search)
                | Q(title__icontains=search)
                | Q(department__icontains=search)
            )

        return paginate_response(
            request,
            qs.order_by('-created_at', '-id'),
            JobRequisitionSerializer,
            view=self,
        )

    @extend_schema(
        operation_id='org_requisitions_create',
        request=JobRequisitionSerializer,
        responses={201: JobRequisitionSerializer},
    )
    def post(self, request, org_id: int):
        org = _get_org_or_404(request, org_id)
        serializer = JobRequisitionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        branch = serializer.validated_data.get('branch')
        if branch is not None and branch.organization_id != org.id:
            return Response(
                {'detail': 'Cabang lowongan harus berasal dari organisasi ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            requisition = serializer.save(organization=org, created_by=request.user)
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Kode lowongan sudah digunakan pada organisasi ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.REQUISITION_CREATED,
            target_type='JobRequisition',
            target_id=requisition.pk,
            summary=f'Lowongan {requisition.code} ({requisition.title}) dibuat di {org.code}',
            after_data={
                'organization_id': org.id,
                'code': requisition.code,
                'title': requisition.title,
                'status': requisition.status,
            },
            request=request,
        )
        return Response(
            JobRequisitionSerializer(requisition).data,
            status=status.HTTP_201_CREATED,
        )


class OrgJobRequisitionDetailAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisitions_detail',
        responses={200: JobRequisitionSerializer},
    )
    def get(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(
            _with_requisition_counts(
                JobRequisition.objects
                .select_related('branch')
                .prefetch_related('target_competencies')
            ),
            pk=req_id,
            organization=org,
        )
        return Response(JobRequisitionSerializer(requisition).data)

    @extend_schema(
        operation_id='org_requisitions_update',
        request=JobRequisitionSerializer,
        responses={200: JobRequisitionSerializer},
    )
    def patch(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        before_data = {
            'title': requisition.title,
            'status': requisition.status,
            'target_headcount': requisition.target_headcount,
        }
        serializer = JobRequisitionSerializer(requisition, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        branch = serializer.validated_data.get('branch')
        if branch is not None and branch.organization_id != org.id:
            return Response(
                {'detail': 'Cabang lowongan harus berasal dari organisasi ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            updated = serializer.save()
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Kode lowongan sudah digunakan atau data cabang tidak valid.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.REQUISITION_UPDATED,
            target_type='JobRequisition',
            target_id=updated.pk,
            summary=f'Lowongan {updated.code} di {org.code} diperbarui',
            before_data=before_data,
            after_data={
                'title': updated.title,
                'status': updated.status,
                'target_headcount': updated.target_headcount,
            },
            request=request,
        )
        return Response(JobRequisitionSerializer(updated).data)


class OrgRecruitmentStageListCreateAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisition_stages_list',
        responses={200: RecruitmentStageSerializer(many=True)},
    )
    def get(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        stages = requisition.stages.select_related('exam').order_by('stage_order', 'id')
        return Response(RecruitmentStageSerializer(stages, many=True).data)

    @extend_schema(
        operation_id='org_requisition_stages_create',
        request=RecruitmentStageSerializer,
        responses={201: RecruitmentStageSerializer},
    )
    def post(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        serializer = RecruitmentStageSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        exam = serializer.validated_data.get('exam')
        if exam is not None and exam.organization_id not in {None, org.id}:
            return Response(
                {'detail': 'Ujian tahapan seleksi harus milik organisasi ini atau ujian publik.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            stage = serializer.save(requisition=requisition)
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Urutan tahapan (stage_order) sudah digunakan pada lowongan ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(RecruitmentStageSerializer(stage).data, status=status.HTTP_201_CREATED)


class OrgRecruitmentStageDetailAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisition_stages_update',
        request=RecruitmentStageSerializer,
        responses={200: RecruitmentStageSerializer},
    )
    def patch(self, request, org_id: int, req_id: int, stage_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        stage = get_object_or_404(RecruitmentStage, pk=stage_id, requisition=requisition)
        serializer = RecruitmentStageSerializer(stage, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        exam = serializer.validated_data.get('exam')
        if exam is not None and exam.organization_id not in {None, org.id}:
            return Response(
                {'detail': 'Ujian tahapan seleksi harus milik organisasi ini atau ujian publik.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            updated = serializer.save()
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Urutan tahapan (stage_order) sudah digunakan pada lowongan ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        return Response(RecruitmentStageSerializer(updated).data)

    @extend_schema(
        operation_id='org_requisition_stages_delete',
        responses={204: None},
    )
    def delete(self, request, org_id: int, req_id: int, stage_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        stage = get_object_or_404(RecruitmentStage, pk=stage_id, requisition=requisition)
        stage.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)


class OrgCandidateListCreateAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisition_candidates_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='status', type=str, required=False),
            OpenApiParameter(name='stage_id', type=int, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedCandidateApplicationSerializer},
    )
    def get(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        qs = (
            CandidateApplication.objects
            .filter(organization=org, requisition=requisition)
            .select_related('user', 'current_stage')
        )

        cand_status = (request.query_params.get('status') or '').strip().upper()
        if cand_status:
            qs = qs.filter(status=cand_status)

        stage_id = (request.query_params.get('stage_id') or '').strip()
        if stage_id.isdigit():
            qs = qs.filter(current_stage_id=int(stage_id))

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(full_name__icontains=search)
                | Q(email__icontains=search)
                | Q(candidate_code__icontains=search)
                | Q(phone_number__icontains=search)
            )

        return paginate_response(
            request,
            qs.order_by('-applied_at', '-id'),
            CandidateApplicationSerializer,
            view=self,
        )

    @extend_schema(
        operation_id='org_requisition_candidates_create',
        request=CandidateApplicationSerializer,
        responses={201: CandidateApplicationSerializer},
    )
    def post(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        serializer = CandidateApplicationSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        current_stage = serializer.validated_data.get('current_stage')
        if current_stage is not None and current_stage.requisition_id != requisition.id:
            return Response(
                {'detail': 'Tahapan kandidat harus milik lowongan ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )
        if current_stage is None:
            current_stage = requisition.stages.order_by('stage_order', 'id').first()

        email = serializer.validated_data['email'].strip().lower()
        matched_user = User.objects.filter(email__iexact=email, is_active=True).first()

        try:
            candidate = serializer.save(
                organization=org,
                requisition=requisition,
                user=matched_user,
                current_stage=current_stage,
            )
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Kandidat dengan email tersebut sudah terdaftar pada lowongan ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.CANDIDATE_CREATED,
            target_type='CandidateApplication',
            target_id=candidate.pk,
            summary=f'Kandidat #{candidate.pk} didaftarkan pada lowongan {requisition.code}',
            after_data={
                'organization_id': org.id,
                'requisition_id': requisition.id,
                'status': candidate.status,
                'current_stage_id': candidate.current_stage_id,
            },
            request=request,
        )
        return Response(
            CandidateApplicationSerializer(candidate).data,
            status=status.HTTP_201_CREATED,
        )


class OrgCandidateDetailAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisition_candidates_detail',
        responses={200: CandidateApplicationSerializer},
    )
    def get(self, request, org_id: int, req_id: int, candidate_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        candidate = get_object_or_404(
            CandidateApplication.objects.select_related('user', 'current_stage'),
            pk=candidate_id,
            organization=org,
            requisition=requisition,
        )
        return Response(CandidateApplicationSerializer(candidate).data)

    @extend_schema(
        operation_id='org_requisition_candidates_update',
        request=CandidateApplicationSerializer,
        responses={200: CandidateApplicationSerializer},
    )
    def patch(self, request, org_id: int, req_id: int, candidate_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        candidate = get_object_or_404(
            CandidateApplication.objects.select_related('user', 'current_stage'),
            pk=candidate_id,
            organization=org,
            requisition=requisition,
        )
        before_data = {
            'status': candidate.status,
            'current_stage_id': candidate.current_stage_id,
        }
        serializer = CandidateApplicationSerializer(candidate, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)

        next_stage = serializer.validated_data.get('current_stage')
        if next_stage is not None and next_stage.requisition_id != requisition.id:
            return Response(
                {'detail': 'Tahapan kandidat harus milik lowongan ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        try:
            updated = serializer.save()
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Data kandidat tidak valid atau email duplikat pada lowongan ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.CANDIDATE_STAGE_UPDATED,
            target_type='CandidateApplication',
            target_id=updated.pk,
            summary=f'Status/tahapan kandidat #{updated.pk} pada {requisition.code} diperbarui',
            before_data=before_data,
            after_data={
                'status': updated.status,
                'current_stage_id': updated.current_stage_id,
            },
            request=request,
        )
        return Response(CandidateApplicationSerializer(updated).data)


class OrgCandidateImportTemplateAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisition_candidates_import_template',
        responses={200: {'type': 'string', 'format': 'binary'}},
    )
    def get(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        csv_content = generate_candidate_import_template_csv()
        response = HttpResponse(csv_content, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = (
            f'attachment; filename="template_kandidat_{requisition.code.lower()}.csv"'
        )
        return response


class OrgCandidateBulkImportAPIView(APIView):
    permission_classes = [IsOrgHRStaff]
    parser_classes = [MultiPartParser, FormParser]

    @extend_schema(
        operation_id='org_requisition_candidates_bulk_import',
        request=CandidateBulkImportInputSerializer,
        responses={200: CandidateBulkImportResultSerializer},
    )
    def post(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        serializer = CandidateBulkImportInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            result = bulk_import_candidates_csv(
                requisition,
                data['file'],
                actor=request.user,
                dry_run=data['dry_run'],
                request=request,
            )
        except CorporateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            CandidateBulkImportResultSerializer(result).data,
            status=status.HTTP_200_OK,
        )
