from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from django.utils.text import slugify
from drf_spectacular.types import OpenApiTypes
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import is_admin_user
from exams.models import Exam, ExamSession
from organizations.models import Organization, OrganizationMember
from organizations.permissions import (
    ORG_REPORTING_ROLES,
    IsOrgMember,
    IsOrgReportingRole,
    user_has_org_role,
)

from .distribution_service import build_exam_score_distribution
from .org_reports_service import (
    build_org_academic_report,
    build_org_ranking,
    build_org_session_scores_csv,
    build_org_student_report,
)
from .serializers import ExamScoreDistributionSerializer


class OrgRankingEntrySerializer(serializers.Serializer):
    org_rank = serializers.IntegerField()
    branch_rank = serializers.IntegerField(allow_null=True)
    class_rank = serializers.IntegerField(allow_null=True)
    attempt_id = serializers.IntegerField()
    participant_id = serializers.IntegerField(allow_null=True)
    username = serializers.CharField()
    full_name = serializers.CharField()
    member_code = serializers.CharField(allow_blank=True)
    class_group_id = serializers.IntegerField(allow_null=True)
    class_group_name = serializers.CharField(allow_null=True)
    branch_id = serializers.IntegerField(allow_null=True)
    branch_name = serializers.CharField(allow_null=True)
    total_score = serializers.CharField()
    max_score = serializers.CharField()
    percentage = serializers.CharField()
    is_passed = serializers.BooleanField(allow_null=True)
    finished_at = serializers.DateTimeField(allow_null=True)
    is_anonymized = serializers.BooleanField()


PaginatedOrgRankingSerializer = paginated_serializer_class(
    OrgRankingEntrySerializer,
    'PaginatedOrgRankingList',
)


def _get_org_or_404(request, org_id: int) -> Organization:
    qs = Organization.objects.all()
    if not is_admin_user(request.user):
        qs = qs.filter(is_active=True)
    return get_object_or_404(qs, pk=org_id)


def _parse_int_param(request, name: str) -> int | None:
    raw = (request.query_params.get(name) or '').strip()
    return int(raw) if raw.isdigit() else None


class OrgAcademicReportOverviewAPIView(APIView):
    permission_classes = [IsOrgReportingRole]

    @extend_schema(
        operation_id='org_reports_overview',
        parameters=[
            OpenApiParameter(name='exam_id', type=int, required=False),
            OpenApiParameter(name='session_id', type=int, required=False),
            OpenApiParameter(name='class_group_id', type=int, required=False),
            OpenApiParameter(name='branch_id', type=int, required=False),
        ],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        report = build_org_academic_report(
            org,
            exam_id=_parse_int_param(request, 'exam_id'),
            session_id=_parse_int_param(request, 'session_id'),
            class_group_id=_parse_int_param(request, 'class_group_id'),
            branch_id=_parse_int_param(request, 'branch_id'),
        )
        return Response(report, status=status.HTTP_200_OK)


class OrgRankingAPIView(APIView):
    permission_classes = [IsOrgMember]

    @extend_schema(
        operation_id='org_reports_ranking',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='exam_id', type=int, required=False),
            OpenApiParameter(name='session_id', type=int, required=False),
            OpenApiParameter(name='class_group_id', type=int, required=False),
            OpenApiParameter(name='branch_id', type=int, required=False),
        ],
        responses={200: PaginatedOrgRankingSerializer},
    )
    def get(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        is_reporting_staff = user_has_org_role(request.user, org.id, ORG_REPORTING_ROLES)
        entries = build_org_ranking(
            org,
            exam_id=_parse_int_param(request, 'exam_id'),
            session_id=_parse_int_param(request, 'session_id'),
            class_group_id=_parse_int_param(request, 'class_group_id'),
            branch_id=_parse_int_param(request, 'branch_id'),
            for_student_view=not is_reporting_staff,
            current_user_id=request.user.id,
        )
        return paginate_response(request, entries, OrgRankingEntrySerializer, view=self)


class OrgStudentReportAPIView(APIView):
    permission_classes = [IsOrgMember]

    @extend_schema(
        operation_id='org_reports_student_detail',
        parameters=[OpenApiParameter(name='exam_id', type=int, required=False)],
        responses={200: OpenApiTypes.OBJECT},
    )
    def get(self, request, org_id, student_user_id):
        org = _get_org_or_404(request, org_id)
        is_reporting_staff = user_has_org_role(request.user, org.id, ORG_REPORTING_ROLES)
        if not is_reporting_staff and request.user.id != student_user_id:
            return Response(
                {'detail': 'Anda hanya dapat melihat rapor akademik milik Anda sendiri.'},
                status=status.HTTP_403_FORBIDDEN,
            )

        if not OrganizationMember.objects.filter(
            organization=org,
            user_id=student_user_id,
        ).exists():
            return Response(
                {'detail': 'Peserta tidak ditemukan pada organisasi ini.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        report = build_org_student_report(
            org,
            student_user_id=student_user_id,
            exam_id=_parse_int_param(request, 'exam_id'),
        )
        return Response(report, status=status.HTTP_200_OK)


class OrgSessionExportCSVAPIView(APIView):
    permission_classes = [IsOrgReportingRole]

    @extend_schema(
        operation_id='org_session_export_csv',
        parameters=[OpenApiParameter(name='class_group_id', type=int, required=False)],
        responses={200: OpenApiTypes.BINARY},
    )
    def get(self, request, org_id, session_id):
        org = _get_org_or_404(request, org_id)
        session = get_object_or_404(ExamSession, pk=session_id, organization=org)
        csv_content = build_org_session_scores_csv(
            org,
            session=session,
            class_group_id=_parse_int_param(request, 'class_group_id'),
        )
        safe_code = slugify(session.code)[:50] or f'session-{session.id}'
        response = HttpResponse(csv_content, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = (
            f'attachment; filename="rekap_{org.code.lower()}_{safe_code}.csv"'
        )
        return response


class OrgExamScoreDistributionAPIView(APIView):
    permission_classes = [IsOrgReportingRole]

    @extend_schema(
        operation_id='org_exam_score_distribution',
        parameters=[
            OpenApiParameter(name='session_id', type=int, required=False),
            OpenApiParameter(name='bins', type=int, required=False),
        ],
        responses={200: ExamScoreDistributionSerializer},
    )
    def get(self, request, org_id, exam_id):
        org = _get_org_or_404(request, org_id)
        exam = get_object_or_404(Exam, pk=exam_id, organization=org)
        session_id = _parse_int_param(request, 'session_id')
        bins = _parse_int_param(request, 'bins') or 10
        data = build_exam_score_distribution(
            exam,
            organization_id=org.id,
            session_id=session_id,
            bin_count=bins,
        )
        return Response(data, status=status.HTTP_200_OK)
