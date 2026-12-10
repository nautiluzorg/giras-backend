from django.core.cache import cache
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from accounts.audit import record_audit_log
from accounts.models import AuditLog
from attempts.leaderboard_service import get_exam_top_leaderboard_attempts
from config.cache_utils import get_leaderboard_cache_key
from config.permissions import IsAdminRole, IsInternalStaff

from .models import AssessmentBlueprint, AssessmentRevision, Exam, ExamSession
from .serializers import (
    AssessmentRevisionSerializer,
    CreateAssessmentRevisionInputSerializer,
    ExamLeaderboardEntrySerializer,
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


def _exam_audit_snapshot(exam: Exam) -> dict:
    return {
        'title': exam.title,
        'category_id': exam.category_id,
        'duration': exam.duration,
        'passing_score': str(exam.passing_score) if exam.passing_score is not None else None,
        'is_active': exam.is_active,
        'is_free': exam.is_free,
        'assessment_status': exam.assessment_status,
        'show_result_immediately': exam.show_result_immediately,
        'show_explanation': exam.show_explanation,
    }


class ExamListAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAdminRole()]
        return [IsAuthenticated()]

    @extend_schema(
        operation_id='exams_list',
        parameters=[
            OpenApiParameter(name='category', type=str, required=False),
            OpenApiParameter(name='market_category', type=str, required=False),
            OpenApiParameter(name='education_level', type=str, required=False),
            OpenApiParameter(name='exam_type', type=str, required=False),
            OpenApiParameter(name='is_free', type=str, required=False),
        ],
        responses=ExamSerializer(many=True),
    )
    def get(self, request):
        exams = (
            Exam.objects.select_related(
                'category',
                'market_category',
                'education_level',
                'exam_type',
            )
            .filter(is_active=True)
            .order_by('id')
        )

        category = request.query_params.get('category')
        if category:
            if category.isdigit():
                exams = exams.filter(category_id=int(category))
            else:
                exams = exams.filter(category__code__iexact=category.strip())

        market_category = request.query_params.get('market_category')
        if market_category:
            if market_category.isdigit():
                exams = exams.filter(market_category_id=int(market_category))
            else:
                exams = exams.filter(market_category__code__iexact=market_category.strip())

        education_level = request.query_params.get('education_level')
        if education_level:
            if education_level.isdigit():
                exams = exams.filter(education_level_id=int(education_level))
            else:
                exams = exams.filter(education_level__code__iexact=education_level.strip())

        exam_type = request.query_params.get('exam_type')
        if exam_type:
            if exam_type.isdigit():
                exams = exams.filter(exam_type_id=int(exam_type))
            else:
                exams = exams.filter(exam_type__code__iexact=exam_type.strip())

        is_free = request.query_params.get('is_free')
        if is_free is not None:
            lowered = is_free.strip().lower()
            if lowered in {'true', '1'}:
                exams = exams.filter(is_free=True)
            elif lowered in {'false', '0'}:
                exams = exams.filter(is_free=False)

        serializer = ExamSerializer(exams, many=True)
        return Response(serializer.data)

    @extend_schema(request=ExamSerializer, responses={201: ExamSerializer})
    def post(self, request):
        serializer = ExamSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        exam = serializer.save()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.EXAM_CREATED,
            target_type='Exam',
            target_id=exam.pk,
            summary=f'Ujian #{exam.pk} ({exam.title}) dibuat',
            after_data=_exam_audit_snapshot(exam),
            request=request,
        )
        return Response(ExamSerializer(exam).data, status=status.HTTP_201_CREATED)


class ExamDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method in {'PATCH', 'PUT'}:
            return [IsAdminRole()]
        return [IsAuthenticated()]

    @extend_schema(operation_id='exams_detail', responses=ExamSerializer)
    def get(self, request, pk):
        exam = get_object_or_404(
            Exam.objects.select_related(
                'category',
                'market_category',
                'education_level',
                'exam_type',
            ),
            pk=pk,
            is_active=True,
        )
        serializer = ExamSerializer(exam)
        return Response(serializer.data)

    @extend_schema(request=ExamSerializer, responses=ExamSerializer)
    def patch(self, request, pk):
        exam = get_object_or_404(Exam, pk=pk)
        before_data = _exam_audit_snapshot(exam)
        serializer = ExamSerializer(exam, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        exam = serializer.save()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.EXAM_UPDATED,
            target_type='Exam',
            target_id=exam.pk,
            summary=f'Ujian #{exam.pk} ({exam.title}) diperbarui',
            before_data=before_data,
            after_data=_exam_audit_snapshot(exam),
            request=request,
        )
        return Response(ExamSerializer(exam).data, status=status.HTTP_200_OK)

    @extend_schema(request=ExamSerializer, responses=ExamSerializer)
    def put(self, request, pk):
        exam = get_object_or_404(Exam, pk=pk)
        before_data = _exam_audit_snapshot(exam)
        serializer = ExamSerializer(exam, data=request.data)
        serializer.is_valid(raise_exception=True)
        exam = serializer.save()
        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.EXAM_UPDATED,
            target_type='Exam',
            target_id=exam.pk,
            summary=f'Ujian #{exam.pk} ({exam.title}) diperbarui',
            before_data=before_data,
            after_data=_exam_audit_snapshot(exam),
            request=request,
        )
        return Response(ExamSerializer(exam).data, status=status.HTTP_200_OK)


class ExamLeaderboardAPIView(APIView):
    permission_classes = [IsAuthenticated]

    @extend_schema(responses=ExamLeaderboardEntrySerializer(many=True))
    def get(self, request, exam_id):
        exam = get_object_or_404(Exam, pk=exam_id, is_active=True)
        limit = min(100, max(1, int(request.query_params.get('limit', 50) or 50)))

        cache_key = get_leaderboard_cache_key(exam.id, limit)
        cached = cache.get(cache_key)
        if cached is not None:
            return Response(cached)

        best_rows = get_exam_top_leaderboard_attempts(
            exam.id,
            limit=limit,
            include_anonymous=True,
        )

        entries = []
        for rank, attempt in enumerate(best_rows, start=1):
            summary = attempt.score_summary
            user = attempt.participant
            username = (
                user.username
                if user is not None
                else (
                    f'Peserta #{attempt.participant_id}'
                    if attempt.participant_id
                    else f'Attempt #{attempt.id}'
                )
            )
            entries.append({
                'rank': rank,
                'attempt_id': attempt.id,
                'participant_id': attempt.participant_id,
                'username': username,
                'total_score': summary.total_score,
                'max_score': summary.max_score,
                'percentage': summary.percentage,
                'is_passed': summary.is_passed,
                'finished_at': attempt.finished_at,
            })

        data = ExamLeaderboardEntrySerializer(entries, many=True).data
        cache.set(cache_key, data, timeout=60)
        return Response(data)


class ExamRevisionListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAdminRole()]
        return [IsInternalStaff()]

    @extend_schema(responses=AssessmentRevisionSerializer(many=True))
    def get(self, request, exam_id):
        exam = get_object_or_404(Exam, pk=exam_id)
        revisions = exam.revisions.order_by('-revision_number')
        return Response(AssessmentRevisionSerializer(revisions, many=True).data)

    @extend_schema(
        request=CreateAssessmentRevisionInputSerializer,
        responses={201: AssessmentRevisionSerializer},
    )
    def post(self, request, exam_id):
        exam = get_object_or_404(Exam, pk=exam_id)
        input_serializer = CreateAssessmentRevisionInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        blueprint_id = validated.get('blueprint_id')
        if blueprint_id is not None:
            blueprint = get_object_or_404(AssessmentBlueprint, pk=blueprint_id)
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


class PublishAssessmentRevisionAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        request=PublishAssessmentRevisionInputSerializer,
        responses=AssessmentRevisionSerializer,
    )
    def post(self, request, revision_id):
        revision = get_object_or_404(AssessmentRevision, pk=revision_id)
        input_serializer = PublishAssessmentRevisionInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        validated = input_serializer.validated_data
        item_specs = validated.get('items')
        section_specs = validated.get('sections')
        retire_previous = validated.get('retire_previous', True)

        before_status = revision.status
        try:
            published_revision = publish_assessment_revision(
                revision,
                item_specs=item_specs,
                section_specs=section_specs,
                retire_previous=retire_previous,
            )
        except AssessmentRevisionStateError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_409_CONFLICT,
            )
        except AssessmentPublishError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        record_audit_log(
            actor=request.user,
            action=AuditLog.Action.REVISION_PUBLISHED,
            target_type='AssessmentRevision',
            target_id=published_revision.pk,
            summary=(
                f'Revisi #{published_revision.revision_number} '
                f'untuk ujian #{published_revision.exam_id} dipublikasikan'
            ),
            before_data={'status': before_status},
            after_data={
                'exam_id': published_revision.exam_id,
                'revision_number': published_revision.revision_number,
                'status': published_revision.status,
                'retire_previous': retire_previous,
            },
            request=request,
        )
        serializer = AssessmentRevisionSerializer(published_revision)
        return Response(serializer.data, status=status.HTTP_200_OK)


class ExamSessionListCreateAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAdminRole()]
        return [IsInternalStaff()]

    @extend_schema(responses=ExamSessionSerializer(many=True))
    def get(self, request, exam_id):
        exam = get_object_or_404(Exam, pk=exam_id)
        sessions = exam.sessions.order_by('-starts_at', '-id')
        return Response(ExamSessionSerializer(sessions, many=True).data, status=status.HTTP_200_OK)

    @extend_schema(request=ExamSessionSerializer, responses={201: ExamSessionSerializer})
    def post(self, request, exam_id):
        exam = get_object_or_404(Exam, pk=exam_id)
        serializer = ExamSessionSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        session = serializer.save(exam=exam, created_by=request.user)
        return Response(ExamSessionSerializer(session).data, status=status.HTTP_201_CREATED)


class ExamSessionDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'PATCH':
            return [IsAdminRole()]
        return [IsInternalStaff()]

    @extend_schema(responses=ExamSessionSerializer)
    def get(self, request, session_id):
        session = get_object_or_404(ExamSession, pk=session_id)
        return Response(ExamSessionSerializer(session).data, status=status.HTTP_200_OK)

    @extend_schema(request=ExamSessionSerializer, responses=ExamSessionSerializer)
    def patch(self, request, session_id):
        session = get_object_or_404(ExamSession, pk=session_id)
        serializer = ExamSessionSerializer(session, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        updated = serializer.save()
        return Response(ExamSessionSerializer(updated).data, status=status.HTTP_200_OK)
