"""Views for Competency Framework targets, HR Reports, and CSV export (Task 3.3)."""

from django.core.exceptions import ValidationError as DjangoValidationError
from django.db import IntegrityError
from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from organizations.permissions import IsOrgHRStaff

from .models import JobRequisition, RequisitionCompetencyTarget
from .report_serializers import (
    RequisitionCompetencyTargetSerializer,
    RequisitionHRReportSerializer,
)
from .report_service import (
    build_requisition_hr_report,
    build_requisition_hr_report_csv,
)
from .views import _get_org_or_404


class OrgRequisitionCompetencyTargetListCreateAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisition_competencies_list',
        responses={200: RequisitionCompetencyTargetSerializer(many=True)},
    )
    def get(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        targets = (
            RequisitionCompetencyTarget.objects
            .filter(requisition=requisition)
            .select_related('competency')
            .order_by('-weight', 'competency__name', 'id')
        )
        return Response(RequisitionCompetencyTargetSerializer(targets, many=True).data)

    @extend_schema(
        operation_id='org_requisition_competencies_create',
        request=RequisitionCompetencyTargetSerializer,
        responses={201: RequisitionCompetencyTargetSerializer},
    )
    def post(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        serializer = RequisitionCompetencyTargetSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            target = serializer.save(requisition=requisition)
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Kompetensi tersebut sudah terdaftar sebagai target pada lowongan ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        # Keep legacy M2M target_competencies synced additively
        requisition.target_competencies.add(target.competency_id)

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.COMPETENCY_TARGET_UPDATED,
            target_type='RequisitionCompetencyTarget',
            target_id=target.pk,
            summary=(
                f'Target kompetensi {target.competency.code} ditambahkan pada '
                f'lowongan {requisition.code}'
            ),
            after_data={
                'organization_id': org.id,
                'requisition_id': requisition.id,
                'competency_id': target.competency_id,
                'target_percentage': str(target.target_percentage),
                'weight': str(target.weight),
                'is_mandatory': target.is_mandatory,
            },
            request=request,
        )
        return Response(
            RequisitionCompetencyTargetSerializer(target).data,
            status=status.HTTP_201_CREATED,
        )


class OrgRequisitionCompetencyTargetDetailAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisition_competencies_update',
        request=RequisitionCompetencyTargetSerializer,
        responses={200: RequisitionCompetencyTargetSerializer},
    )
    def patch(self, request, org_id: int, req_id: int, target_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        target = get_object_or_404(
            RequisitionCompetencyTarget.objects.select_related('competency'),
            pk=target_id,
            requisition=requisition,
        )
        before_data = {
            'competency_id': target.competency_id,
            'target_percentage': str(target.target_percentage),
            'weight': str(target.weight),
            'is_mandatory': target.is_mandatory,
        }
        serializer = RequisitionCompetencyTargetSerializer(
            target,
            data=request.data,
            partial=True,
        )
        serializer.is_valid(raise_exception=True)

        try:
            updated = serializer.save()
        except (IntegrityError, DjangoValidationError):
            return Response(
                {'detail': 'Data target kompetensi tidak valid atau duplikat pada lowongan ini.'},
                status=status.HTTP_400_BAD_REQUEST,
            )

        requisition.target_competencies.add(updated.competency_id)

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.COMPETENCY_TARGET_UPDATED,
            target_type='RequisitionCompetencyTarget',
            target_id=updated.pk,
            summary=(
                f'Target kompetensi {updated.competency.code} pada '
                f'lowongan {requisition.code} diperbarui'
            ),
            before_data=before_data,
            after_data={
                'competency_id': updated.competency_id,
                'target_percentage': str(updated.target_percentage),
                'weight': str(updated.weight),
                'is_mandatory': updated.is_mandatory,
            },
            request=request,
        )
        return Response(RequisitionCompetencyTargetSerializer(updated).data)

    @extend_schema(
        operation_id='org_requisition_competencies_delete',
        responses={204: None},
    )
    def delete(self, request, org_id: int, req_id: int, target_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        target = get_object_or_404(
            RequisitionCompetencyTarget.objects.select_related('competency'),
            pk=target_id,
            requisition=requisition,
        )
        before_data = {
            'organization_id': org.id,
            'requisition_id': requisition.id,
            'competency_id': target.competency_id,
            'competency_code': target.competency.code,
            'target_percentage': str(target.target_percentage),
            'weight': str(target.weight),
            'is_mandatory': target.is_mandatory,
        }
        pk_deleted = target.pk
        comp_code = target.competency.code
        target.delete()

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.COMPETENCY_TARGET_UPDATED,
            target_type='RequisitionCompetencyTarget',
            target_id=pk_deleted,
            summary=f'Target kompetensi {comp_code} dihapus dari lowongan {requisition.code}',
            before_data=before_data,
            request=request,
        )
        return Response(status=status.HTTP_204_NO_CONTENT)


def _extract_hr_report_filters(request) -> dict:
    stage_raw = (request.query_params.get('stage_id') or '').strip()
    stage_id = int(stage_raw) if stage_raw.isdigit() else None
    return {
        'candidate_status': (request.query_params.get('status') or '').strip() or None,
        'stage_id': stage_id,
        'fit_band': (request.query_params.get('fit_band') or '').strip() or None,
        'search': (request.query_params.get('search') or '').strip() or None,
        'sort_by': (request.query_params.get('sort_by') or 'competency_fit_score').strip(),
    }


class OrgRequisitionHRReportAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisition_hr_report',
        parameters=[
            OpenApiParameter(name='status', type=str, required=False),
            OpenApiParameter(name='stage_id', type=int, required=False),
            OpenApiParameter(
                name='fit_band',
                type=str,
                required=False,
                description='HIGH_FIT | MODERATE_FIT | NEEDS_REVIEW | INSUFFICIENT_DATA',
            ),
            OpenApiParameter(name='search', type=str, required=False),
            OpenApiParameter(
                name='sort_by',
                type=str,
                required=False,
                description='competency_fit_score | average_cbt_percentage | applied_at | full_name',
            ),
        ],
        responses={200: RequisitionHRReportSerializer},
    )
    def get(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        filters = _extract_hr_report_filters(request)
        report = build_requisition_hr_report(requisition, **filters)
        return Response(RequisitionHRReportSerializer(report).data)


class OrgRequisitionHRReportExportCSVAPIView(APIView):
    permission_classes = [IsOrgHRStaff]

    @extend_schema(
        operation_id='org_requisition_hr_report_export_csv',
        parameters=[
            OpenApiParameter(name='status', type=str, required=False),
            OpenApiParameter(name='stage_id', type=int, required=False),
            OpenApiParameter(name='fit_band', type=str, required=False),
            OpenApiParameter(name='search', type=str, required=False),
            OpenApiParameter(name='sort_by', type=str, required=False),
        ],
        responses={200: {'type': 'string', 'format': 'binary'}},
    )
    def get(self, request, org_id: int, req_id: int):
        org = _get_org_or_404(request, org_id)
        requisition = get_object_or_404(JobRequisition, pk=req_id, organization=org)
        filters = _extract_hr_report_filters(request)
        csv_content = build_requisition_hr_report_csv(requisition, **filters)
        response = HttpResponse(csv_content, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = (
            f'attachment; filename="hr_report_{requisition.code.lower()}.csv"'
        )
        return response
