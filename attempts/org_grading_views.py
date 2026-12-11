from django.shortcuts import get_object_or_404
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
from exams.models import ExamSession
from organizations.models import Organization
from organizations.permissions import IsOrgTeachingStaff

from .grading_service import get_org_grading_queue
from .models import AttemptResponse
from .serializers import (
    AttemptScoreSerializer,
    GradedAttemptResponseSerializer,
    ManualGradeInputSerializer,
)
from .services import AttemptStateError, AttemptValidationError, grade_attempt_response


class GradingQueueSummarySerializer(serializers.Serializer):
    total_count = serializers.IntegerField()
    pending_count = serializers.IntegerField()
    graded_count = serializers.IntegerField()


class GradingQueueItemSerializer(serializers.ModelSerializer):
    attempt_id = serializers.IntegerField(source='attempt.id', read_only=True)
    exam_id = serializers.IntegerField(source='attempt.exam_id', read_only=True)
    exam_title = serializers.CharField(source='attempt.exam.title', read_only=True)
    session_id = serializers.IntegerField(source='attempt.exam_session_id', read_only=True)
    session_code = serializers.CharField(
        source='attempt.exam_session.code',
        read_only=True,
        default=None,
    )
    participant_id = serializers.IntegerField(source='attempt.participant_id', read_only=True)
    participant_username = serializers.CharField(
        source='attempt.participant.username',
        read_only=True,
        default=None,
    )
    participant_full_name = serializers.SerializerMethodField()
    class_group_id = serializers.IntegerField(source='attempt.class_group_id', read_only=True)
    class_group_name = serializers.CharField(
        source='attempt.class_group.name',
        read_only=True,
        default=None,
    )
    item_id = serializers.IntegerField(source='item.id', read_only=True)
    question_order = serializers.IntegerField(source='item.question_order', read_only=True)
    question_type = serializers.CharField(source='item.question_type_snapshot', read_only=True)
    question_text = serializers.CharField(source='item.question_text_snapshot', read_only=True)
    expected_answer = serializers.CharField(source='item.expected_answer_snapshot', read_only=True)
    max_weight = serializers.DecimalField(
        source='item.weight',
        max_digits=8,
        decimal_places=3,
        read_only=True,
    )
    graded_by_username = serializers.CharField(
        source='graded_by.username',
        read_only=True,
        default=None,
    )

    class Meta:
        model = AttemptResponse
        fields = [
            'id',
            'attempt_id',
            'exam_id',
            'exam_title',
            'session_id',
            'session_code',
            'participant_id',
            'participant_username',
            'participant_full_name',
            'class_group_id',
            'class_group_name',
            'item_id',
            'question_order',
            'question_type',
            'question_text',
            'expected_answer',
            'max_weight',
            'answer_text',
            'score',
            'is_correct',
            'graded_at',
            'graded_by_username',
            'grading_notes',
            'submitted_at',
        ]
        read_only_fields = fields

    def get_participant_full_name(self, obj: AttemptResponse) -> str:
        user = obj.attempt.participant
        if user is None:
            return ''
        profile = getattr(user, 'profile', None)
        if profile and profile.full_name:
            return profile.full_name
        return user.get_full_name().strip() or user.username


PaginatedGradingQueueItemSerializer = paginated_serializer_class(
    GradingQueueItemSerializer,
    'PaginatedOrgGradingQueue',
)


class OrgGradingQueueResponseSerializer(PaginatedGradingQueueItemSerializer):
    summary = GradingQueueSummarySerializer()


class OrgGradeResponseOutputSerializer(serializers.Serializer):
    response = GradedAttemptResponseSerializer()
    score = AttemptScoreSerializer()


def _get_org_or_404(request, org_id: int) -> Organization:
    qs = Organization.objects.all()
    if not is_admin_user(request.user):
        qs = qs.filter(is_active=True)
    return get_object_or_404(qs, pk=org_id)


def _parse_int_param(request, name: str) -> int | None:
    raw = (request.query_params.get(name) or '').strip()
    return int(raw) if raw.isdigit() else None


def _parse_manual_only(request) -> bool:
    raw = request.query_params.get('manual_only')
    if raw is None:
        return True
    return raw.strip().lower() not in {'false', '0', 'no'}


def _render_grading_queue_response(request, org: Organization, *, session=None, view=None):
    summary, qs = get_org_grading_queue(
        org,
        session=session,
        exam_id=_parse_int_param(request, 'exam_id') if session is None else None,
        class_group_id=_parse_int_param(request, 'class_group_id'),
        item_id=_parse_int_param(request, 'item_id'),
        graded_filter=request.query_params.get('graded_filter', 'PENDING'),
        manual_only=_parse_manual_only(request),
        search=request.query_params.get('search', ''),
    )
    resp = paginate_response(request, qs, GradingQueueItemSerializer, view=view)
    resp.data['summary'] = summary
    return resp


class OrgGradingQueueAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='org_grading_queue_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='exam_id', type=int, required=False),
            OpenApiParameter(name='session_id', type=int, required=False),
            OpenApiParameter(name='class_group_id', type=int, required=False),
            OpenApiParameter(name='item_id', type=int, required=False),
            OpenApiParameter(name='graded_filter', type=str, required=False),
            OpenApiParameter(name='manual_only', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: OrgGradingQueueResponseSerializer},
    )
    def get(self, request, org_id):
        org = _get_org_or_404(request, org_id)
        session = None
        session_id = _parse_int_param(request, 'session_id')
        if session_id is not None:
            session = get_object_or_404(ExamSession, pk=session_id, organization=org)
        return _render_grading_queue_response(request, org, session=session, view=self)


class OrgSessionGradingQueueAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='org_session_grading_queue_list',
        parameters=[
            *PAGINATION_OPENAPI_PARAMETERS,
            OpenApiParameter(name='class_group_id', type=int, required=False),
            OpenApiParameter(name='item_id', type=int, required=False),
            OpenApiParameter(name='graded_filter', type=str, required=False),
            OpenApiParameter(name='manual_only', type=bool, required=False),
            OpenApiParameter(name='search', type=str, required=False),
        ],
        responses={200: OrgGradingQueueResponseSerializer},
    )
    def get(self, request, org_id, session_id):
        org = _get_org_or_404(request, org_id)
        session = get_object_or_404(ExamSession, pk=session_id, organization=org)
        return _render_grading_queue_response(request, org, session=session, view=self)


class OrgGradeAttemptResponseAPIView(APIView):
    permission_classes = [IsOrgTeachingStaff]

    @extend_schema(
        operation_id='org_grade_attempt_response',
        request=ManualGradeInputSerializer,
        responses={200: OrgGradeResponseOutputSerializer},
    )
    def post(self, request, org_id, attempt_id, response_id):
        org = _get_org_or_404(request, org_id)
        response_obj = get_object_or_404(
            AttemptResponse.objects.select_related('attempt', 'item'),
            pk=response_id,
            attempt_id=attempt_id,
            attempt__organization=org,
        )
        input_serializer = ManualGradeInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        try:
            graded_response, updated_score = grade_attempt_response(
                response_obj,
                grader=request.user,
                score=validated['score'],
                is_correct=validated.get('is_correct'),
                grading_notes=validated.get('grading_notes', ''),
            )
        except AttemptStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except AttemptValidationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'response': GradedAttemptResponseSerializer(graded_response).data,
                'score': AttemptScoreSerializer(updated_score).data,
            },
            status=status.HTTP_200_OK,
        )
