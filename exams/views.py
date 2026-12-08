from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from attempts.models import Attempt
from config.cache_utils import get_leaderboard_cache_key
from config.permissions import IsAdminRole, IsInternalStaff

from .models import AssessmentBlueprint, AssessmentRevision, Exam
from .serializers import (
    AssessmentRevisionSerializer,
    CreateAssessmentRevisionInputSerializer,
    ExamLeaderboardEntrySerializer,
    ExamSerializer,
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

User = get_user_model()


class ExamListAPIView(APIView):
    def get_permissions(self):
        if self.request.method == 'POST':
            return [IsAdminRole()]
        return [IsAuthenticated()]

    @extend_schema(operation_id='exams_list', responses=ExamSerializer(many=True))
    def get(self, request):
        exams = Exam.objects.select_related('category').filter(is_active=True).order_by('id')

        category = request.query_params.get('category')
        if category:
            if category.isdigit():
                exams = exams.filter(category_id=int(category))
            else:
                exams = exams.filter(category__code__iexact=category.strip())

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
        return Response(ExamSerializer(exam).data, status=status.HTTP_201_CREATED)


class ExamDetailAPIView(APIView):
    def get_permissions(self):
        if self.request.method in {'PATCH', 'PUT'}:
            return [IsAdminRole()]
        return [IsAuthenticated()]

    @extend_schema(operation_id='exams_detail', responses=ExamSerializer)
    def get(self, request, pk):
        exam = get_object_or_404(
            Exam.objects.select_related('category'),
            pk=pk,
            is_active=True,
        )
        serializer = ExamSerializer(exam)
        return Response(serializer.data)

    @extend_schema(request=ExamSerializer, responses=ExamSerializer)
    def patch(self, request, pk):
        exam = get_object_or_404(Exam, pk=pk)
        serializer = ExamSerializer(exam, data=request.data, partial=True)
        serializer.is_valid(raise_exception=True)
        exam = serializer.save()
        return Response(ExamSerializer(exam).data, status=status.HTTP_200_OK)

    @extend_schema(request=ExamSerializer, responses=ExamSerializer)
    def put(self, request, pk):
        exam = get_object_or_404(Exam, pk=pk)
        serializer = ExamSerializer(exam, data=request.data)
        serializer.is_valid(raise_exception=True)
        exam = serializer.save()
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

        scored_attempts = (
            Attempt.objects
            .filter(
                exam=exam,
                status__in=[Attempt.Status.SUBMITTED, Attempt.Status.EXPIRED],
                score_summary__isnull=False,
            )
            .select_related('score_summary')
            .order_by('-score_summary__total_score', 'finished_at', 'id')
        )

        # Keep best attempt per participant_id
        best_rows = []
        seen_participants = set()
        participant_ids = []
        for attempt in scored_attempts:
            key = attempt.participant_id if attempt.participant_id is not None else f'anon-{attempt.id}'
            if key in seen_participants:
                continue
            seen_participants.add(key)
            best_rows.append(attempt)
            if attempt.participant_id is not None:
                participant_ids.append(attempt.participant_id)
            if len(best_rows) >= limit:
                break

        usernames_by_id = dict(
            User.objects.filter(id__in=participant_ids).values_list('id', 'username')
        )

        entries = []
        for rank, attempt in enumerate(best_rows, start=1):
            summary = attempt.score_summary
            username = (
                usernames_by_id.get(attempt.participant_id)
                or (f'Peserta #{attempt.participant_id}' if attempt.participant_id else f'Attempt #{attempt.id}')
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

        serializer = AssessmentRevisionSerializer(published_revision)
        return Response(serializer.data, status=status.HTTP_200_OK)
