"""Views for Learning Gain Analytics, InternalCertificate management & public verification (Task 3.5)."""

from django.http import HttpResponse
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import AllowAny
from rest_framework.response import Response
from rest_framework.views import APIView

from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.throttles import LoginRateThrottle
from organizations.permissions import IsOrgMember, IsOrgTrainerStaff

from .analytics_service import (
    build_program_learning_gain_csv,
    build_program_learning_gain_report,
    issue_internal_certificates,
    revoke_internal_certificate,
)
from .certificate_serializers import (
    InternalCertificateSerializer,
    IssueCertificatesInputSerializer,
    IssueCertificatesResultSerializer,
    PublicCertificateVerifySerializer,
    RevokeCertificateInputSerializer,
    TrainingLearningGainReportSerializer,
)
from .models import InternalCertificate, TrainingProgram
from .services import TrainingError
from .views import _get_org_or_404

PaginatedInternalCertificateSerializer = paginated_serializer_class(
    InternalCertificateSerializer,
    'PaginatedInternalCertificateList',
)


def _extract_analytics_filters(request) -> dict:
    cg_raw = (request.query_params.get('class_group_id') or '').strip()
    return {
        'class_group_id': int(cg_raw) if cg_raw.isdigit() else None,
        'enrollment_status': (request.query_params.get('status') or '').strip() or None,
        'search': (request.query_params.get('search') or '').strip() or None,
    }


class OrgTrainingAnalyticsAPIView(APIView):
    permission_classes = [IsOrgTrainerStaff]

    @extend_schema(
        operation_id='org_training_analytics',
        parameters=[
            OpenApiParameter(name='class_group_id', type=int, required=False),
            OpenApiParameter(name='status', type=str, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: TrainingLearningGainReportSerializer},
    )
    def get(self, request, org_id: int, program_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        filters = _extract_analytics_filters(request)
        report = build_program_learning_gain_report(program, **filters)
        return Response(TrainingLearningGainReportSerializer(report).data)


class OrgTrainingAnalyticsExportCSVAPIView(APIView):
    permission_classes = [IsOrgTrainerStaff]

    @extend_schema(
        operation_id='org_training_analytics_export_csv',
        parameters=[
            OpenApiParameter(name='class_group_id', type=int, required=False),
            OpenApiParameter(name='status', type=str, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: {'type': 'string', 'format': 'binary'}},
    )
    def get(self, request, org_id: int, program_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        filters = _extract_analytics_filters(request)
        csv_content = build_program_learning_gain_csv(program, **filters)
        response = HttpResponse(csv_content, content_type='text/csv; charset=utf-8')
        response['Content-Disposition'] = (
            f'attachment; filename="learning_gain_{program.code.lower()}.csv"'
        )
        return response


class OrgTrainingCertificateListCreateAPIView(APIView):
    permission_classes = [IsOrgTrainerStaff]

    @extend_schema(
        operation_id='org_training_certificates_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='status', type=str, required=False),
        ],
        responses={200: PaginatedInternalCertificateSerializer},
    )
    def get(self, request, org_id: int, program_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        qs = InternalCertificate.objects.filter(organization=org, program=program)
        cert_status = (request.query_params.get('status') or '').strip().upper()
        if cert_status:
            qs = qs.filter(status=cert_status)
        return paginate_response(
            request,
            qs.order_by('-issued_at', '-id'),
            InternalCertificateSerializer,
            view=self,
        )

    @extend_schema(
        operation_id='org_training_certificates_issue',
        request=IssueCertificatesInputSerializer,
        responses={201: IssueCertificatesResultSerializer},
    )
    def post(self, request, org_id: int, program_id: int):
        org = _get_org_or_404(request, org_id)
        program = get_object_or_404(TrainingProgram, pk=program_id, organization=org)
        serializer = IssueCertificatesInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            result = issue_internal_certificates(
                program,
                enrollment_ids=data['enrollment_ids'],
                signatory_name=data.get('signatory_name', ''),
                signatory_title=data.get('signatory_title', ''),
                disclaimer_text=data.get('disclaimer_text', ''),
                force=data.get('force', False),
                actor=request.user,
                request=request,
            )
        except TrainingError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            IssueCertificatesResultSerializer(result).data,
            status=status.HTTP_201_CREATED,
        )


class OrgCertificateRevokeAPIView(APIView):
    permission_classes = [IsOrgTrainerStaff]

    @extend_schema(
        operation_id='org_training_certificates_revoke',
        request=RevokeCertificateInputSerializer,
        responses={200: InternalCertificateSerializer},
    )
    def post(self, request, org_id: int, cert_id: int):
        org = _get_org_or_404(request, org_id)
        cert = get_object_or_404(InternalCertificate, pk=cert_id, organization=org)
        serializer = RevokeCertificateInputSerializer(data=request.data or {})
        serializer.is_valid(raise_exception=True)

        try:
            updated = revoke_internal_certificate(
                cert,
                reason=serializer.validated_data.get('reason', ''),
                actor=request.user,
                request=request,
            )
        except TrainingError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(InternalCertificateSerializer(updated).data)


class OrgMyCertificatesAPIView(APIView):
    permission_classes = [IsOrgMember]

    @extend_schema(
        operation_id='org_my_certificates_list',
        responses={200: InternalCertificateSerializer(many=True)},
    )
    def get(self, request, org_id: int):
        org = _get_org_or_404(request, org_id)
        certs = InternalCertificate.objects.filter(
            organization=org,
            user=request.user,
        ).order_by('-issued_at', '-id')
        return Response(InternalCertificateSerializer(certs, many=True).data)


class PublicCertificateVerifyAPIView(APIView):
    """Public throttled verification endpoint for non-official internal certificates."""

    permission_classes = [AllowAny]
    throttle_classes = [LoginRateThrottle]

    @extend_schema(
        operation_id='public_certificate_verify',
        responses={200: PublicCertificateVerifySerializer},
    )
    def get(self, request, certificate_code: str):
        code = (certificate_code or '').strip().upper()
        cert = get_object_or_404(InternalCertificate, certificate_code=code)
        payload = {
            'certificate_code': cert.certificate_code,
            'is_valid': cert.status == InternalCertificate.Status.ACTIVE,
            'status': cert.status,
            'status_label': cert.get_status_display(),
            'is_official_certification': False,
            'recipient_name': cert.recipient_name,
            'organization_name': cert.organization_name,
            'program_code': cert.program_code,
            'program_title': cert.program_title,
            'category_label': cert.category_label,
            'level_label': cert.level_label,
            'pre_test_percentage': (
                float(cert.pre_test_percentage) if cert.pre_test_percentage is not None else None
            ),
            'post_test_percentage': (
                float(cert.post_test_percentage) if cert.post_test_percentage is not None else None
            ),
            'learning_gain_delta': (
                float(cert.learning_gain_delta) if cert.learning_gain_delta is not None else None
            ),
            'signatory_name': cert.signatory_name,
            'signatory_title': cert.signatory_title,
            'issued_at': cert.issued_at,
            'revoked_at': cert.revoked_at,
            'revoked_reason': cert.revoked_reason,
            'effective_disclaimer': cert.get_effective_disclaimer(),
        }
        return Response(PublicCertificateVerifySerializer(payload).data)
