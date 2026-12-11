from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import serializers, status
from rest_framework.response import Response
from rest_framework.views import APIView

from config.permissions import is_admin_user
from exams.models import ExamSession
from organizations.models import Organization
from organizations.permissions import IsOrgStaff

from .models import Attempt
from .proctor_service import (
    DEFAULT_STALE_AFTER_SECONDS,
    build_session_monitor_data,
    extend_attempt_time,
    force_submit_attempt,
)
from .serializers import AttemptScoreSerializer, AttemptSerializer
from .services import AttemptStateError, AttemptValidationError


class SessionMonitorSummarySerializer(serializers.Serializer):
    session_id = serializers.IntegerField()
    session_code = serializers.CharField()
    session_title = serializers.CharField()
    session_status = serializers.CharField()
    session_type = serializers.CharField()
    exam_id = serializers.IntegerField()
    total_eligible = serializers.IntegerField()
    not_started_count = serializers.IntegerField()
    in_progress_count = serializers.IntegerField()
    submitted_count = serializers.IntegerField()
    expired_count = serializers.IntegerField()
    stalled_count = serializers.IntegerField()
    violation_alert_count = serializers.IntegerField()


class SessionMonitorParticipantSerializer(serializers.Serializer):
    participant_id = serializers.IntegerField()
    username = serializers.CharField()
    full_name = serializers.CharField()
    member_code = serializers.CharField(allow_blank=True)
    class_group_id = serializers.IntegerField(allow_null=True)
    class_group_name = serializers.CharField(allow_null=True)
    attempt_id = serializers.IntegerField(allow_null=True)
    monitor_status = serializers.CharField()
    answered_count = serializers.IntegerField()
    total_questions = serializers.IntegerField()
    progress_percent = serializers.FloatField()
    remaining_seconds = serializers.IntegerField(allow_null=True)
    extra_time_minutes = serializers.IntegerField()
    violation_count = serializers.IntegerField()
    last_activity_at = serializers.DateTimeField(allow_null=True)
    is_stalled = serializers.BooleanField()
    score_percentage = serializers.CharField(allow_null=True)


class SessionMonitorResponseSerializer(serializers.Serializer):
    summary = SessionMonitorSummarySerializer()
    participants = SessionMonitorParticipantSerializer(many=True)


class ExtendAttemptTimeInputSerializer(serializers.Serializer):
    minutes = serializers.IntegerField(min_value=1, max_value=180)
    reason = serializers.CharField(min_length=5, max_length=500)
    allow_reopen_expired = serializers.BooleanField(required=False, default=False)


class ForceSubmitAttemptInputSerializer(serializers.Serializer):
    reason = serializers.CharField(min_length=5, max_length=500)


class ForceSubmitAttemptResponseSerializer(serializers.Serializer):
    attempt = AttemptSerializer()
    score = AttemptScoreSerializer()


def _get_org_or_404(request, org_id: int) -> Organization:
    qs = Organization.objects.all()
    if not is_admin_user(request.user):
        qs = qs.filter(is_active=True)
    return get_object_or_404(qs, pk=org_id)


class OrgSessionMonitorAPIView(APIView):
    permission_classes = [IsOrgStaff]

    @extend_schema(
        operation_id='org_session_monitor',
        parameters=[
            OpenApiParameter(name='class_group_id', type=int, required=False),
            OpenApiParameter(name='monitor_status', type=str, required=False),
            OpenApiParameter(name='search', type=str, required=False),
            OpenApiParameter(name='stale_after_seconds', type=int, required=False),
        ],
        responses={200: SessionMonitorResponseSerializer},
    )
    def get(self, request, org_id, session_id):
        org = _get_org_or_404(request, org_id)
        session = get_object_or_404(
            ExamSession.objects.select_related('exam', 'organization'),
            pk=session_id,
            organization=org,
        )

        class_group_raw = (request.query_params.get('class_group_id') or '').strip()
        class_group_id = int(class_group_raw) if class_group_raw.isdigit() else None

        stale_raw = (request.query_params.get('stale_after_seconds') or '').strip()
        stale_after_seconds = (
            int(stale_raw) if stale_raw.isdigit() else DEFAULT_STALE_AFTER_SECONDS
        )

        payload = build_session_monitor_data(
            session,
            class_group_id=class_group_id,
            monitor_status=request.query_params.get('monitor_status', ''),
            search=request.query_params.get('search', ''),
            stale_after_seconds=stale_after_seconds,
        )
        return Response(
            SessionMonitorResponseSerializer(payload).data,
            status=status.HTTP_200_OK,
        )


class OrgAttemptExtendTimeAPIView(APIView):
    permission_classes = [IsOrgStaff]

    @extend_schema(
        operation_id='org_attempt_extend_time',
        request=ExtendAttemptTimeInputSerializer,
        responses={200: AttemptSerializer},
    )
    def post(self, request, org_id, attempt_id):
        org = _get_org_or_404(request, org_id)
        attempt = get_object_or_404(Attempt, pk=attempt_id, organization=org)

        serializer = ExtendAttemptTimeInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        try:
            updated = extend_attempt_time(
                attempt,
                minutes=data['minutes'],
                reason=data['reason'],
                actor=request.user,
                allow_reopen_expired=data['allow_reopen_expired'],
                request=request,
            )
        except AttemptStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except AttemptValidationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(AttemptSerializer(updated).data, status=status.HTTP_200_OK)


class OrgAttemptForceSubmitAPIView(APIView):
    permission_classes = [IsOrgStaff]

    @extend_schema(
        operation_id='org_attempt_force_submit',
        request=ForceSubmitAttemptInputSerializer,
        responses={200: ForceSubmitAttemptResponseSerializer},
    )
    def post(self, request, org_id, attempt_id):
        org = _get_org_or_404(request, org_id)
        attempt = get_object_or_404(Attempt, pk=attempt_id, organization=org)

        serializer = ForceSubmitAttemptInputSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            finalized, score = force_submit_attempt(
                attempt,
                reason=serializer.validated_data['reason'],
                actor=request.user,
                request=request,
            )
        except AttemptStateError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_409_CONFLICT)
        except AttemptValidationError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        return Response(
            {
                'attempt': AttemptSerializer(finalized).data,
                'score': AttemptScoreSerializer(score).data,
            },
            status=status.HTTP_200_OK,
        )
