from django.db.models import Q
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from config.pagination import (
    PAGINATION_OPENAPI_PARAMETERS,
    paginate_response,
    paginated_serializer_class,
)
from config.permissions import (
    ROLE_ADMIN,
    ROLE_REVIEWER,
    IsReviewerOrAdmin,
    user_has_any_role,
)
from exams.models import AssessmentRevision

from .issue_serializers import (
    QuestionIssueReportCreateSerializer,
    QuestionIssueReportResolutionResponseSerializer,
    QuestionIssueReportSerializer,
    QuestionIssueReportUpdateSerializer,
)
from .models import QuestionIssueReport
from .services.issues import (
    QuestionIssueError,
    QuestionIssuePermissionError,
    QuestionIssueStateError,
    create_question_issue_report,
    update_question_issue_report,
)

PaginatedQuestionIssueReportSerializer = paginated_serializer_class(
    QuestionIssueReportSerializer,
    'PaginatedQuestionIssueReportList',
)


def _is_reviewer_or_admin(user) -> bool:
    return user_has_any_role(user, (ROLE_REVIEWER, ROLE_ADMIN))


class QuestionIssueReportListCreateAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(
        operation_id='question_issue_reports_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='report_status', type=str, required=False),
            OpenApiParameter(name='issue_type', type=str, required=False),
            OpenApiParameter(name='question_version_id', type=int, required=False),
            OpenApiParameter(name='question_id', type=int, required=False),
            OpenApiParameter(name='in_active_revision', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: PaginatedQuestionIssueReportSerializer},
    )
    def get(self, request):
        qs = (
            QuestionIssueReport.objects
            .select_related('question', 'question_version', 'reported_by', 'resolved_by')
            .order_by('-created_at', '-id')
        )
        if not _is_reviewer_or_admin(request.user):
            qs = qs.filter(reported_by=request.user)

        report_status = (request.query_params.get('report_status') or '').strip()
        if report_status:
            qs = qs.filter(report_status__iexact=report_status)

        issue_type = (request.query_params.get('issue_type') or '').strip()
        if issue_type:
            qs = qs.filter(issue_type__iexact=issue_type)

        question_version_id = (request.query_params.get('question_version_id') or '').strip()
        if question_version_id.isdigit():
            qs = qs.filter(question_version_id=int(question_version_id))

        question_id = (request.query_params.get('question_id') or '').strip()
        if question_id.isdigit():
            qs = qs.filter(question_id=int(question_id))

        in_active_revision = (request.query_params.get('in_active_revision') or '').strip().lower()
        if in_active_revision in {'true', '1'}:
            qs = qs.filter(
                question_version__assessment_snapshots__revision__status=(
                    AssessmentRevision.Status.PUBLISHED
                )
            ).distinct()
        elif in_active_revision in {'false', '0'}:
            qs = qs.exclude(
                question_version__assessment_snapshots__revision__status=(
                    AssessmentRevision.Status.PUBLISHED
                )
            ).distinct()

        search = (request.query_params.get('search') or '').strip()
        if search:
            qs = qs.filter(
                Q(question__code__icontains=search)
                | Q(description__icontains=search)
                | Q(resolution_notes__icontains=search)
                | Q(reported_by__username__icontains=search)
            )

        return paginate_response(request, qs, QuestionIssueReportSerializer, view=self)

    @extend_schema(
        operation_id='question_issue_reports_create',
        request=QuestionIssueReportCreateSerializer,
        responses={201: QuestionIssueReportSerializer},
    )
    def post(self, request):
        input_serializer = QuestionIssueReportCreateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        try:
            report = create_question_issue_report(
                reporter=request.user,
                issue_type=validated['issue_type'],
                description=validated['description'],
                question_version_id=validated.get('question_version_id'),
                attempt_id=validated.get('attempt_id'),
                assessment_item_id=validated.get('assessment_item_id'),
            )
        except QuestionIssuePermissionError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except QuestionIssueStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except QuestionIssueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        report = QuestionIssueReport.objects.select_related(
            'question', 'question_version', 'reported_by', 'resolved_by',
        ).get(pk=report.pk)
        return Response(
            QuestionIssueReportSerializer(report).data,
            status=status.HTTP_201_CREATED,
        )


class QuestionIssueReportDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsReviewerOrAdmin()]
        return [IsAuthenticated()]

    @extend_schema(
        operation_id='question_issue_reports_detail',
        responses={200: QuestionIssueReportSerializer},
    )
    def get(self, request, report_id):
        report = get_object_or_404(
            QuestionIssueReport.objects.select_related(
                'question', 'question_version', 'reported_by', 'resolved_by',
            ),
            pk=report_id,
        )
        if not _is_reviewer_or_admin(request.user) and report.reported_by_id != request.user.id:
            return Response(
                {'detail': 'Anda tidak memiliki akses ke laporan soal ini.'},
                status=status.HTTP_403_FORBIDDEN,
            )
        return Response(QuestionIssueReportSerializer(report).data, status=status.HTTP_200_OK)

    @extend_schema(
        operation_id='question_issue_reports_update',
        request=QuestionIssueReportUpdateSerializer,
        responses={200: QuestionIssueReportResolutionResponseSerializer},
    )
    def patch(self, request, report_id):
        report = get_object_or_404(QuestionIssueReport, pk=report_id)
        input_serializer = QuestionIssueReportUpdateSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        try:
            updated, version_retired, active_usages = update_question_issue_report(
                report,
                actor=request.user,
                report_status=validated['report_status'],
                resolution_notes=validated.get('resolution_notes'),
                retire_version=validated.get('retire_version', False),
            )
        except QuestionIssuePermissionError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_403_FORBIDDEN)
        except QuestionIssueStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except QuestionIssueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        updated = QuestionIssueReport.objects.select_related(
            'question', 'question_version', 'reported_by', 'resolved_by',
        ).get(pk=updated.pk)
        return Response(
            {
                'report': QuestionIssueReportSerializer(updated).data,
                'version_retired': version_retired,
                'active_revision_usages': active_usages,
            },
            status=status.HTTP_200_OK,
        )
