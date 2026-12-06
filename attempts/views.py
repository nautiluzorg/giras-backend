from django.shortcuts import get_object_or_404
from drf_spectacular.utils import extend_schema
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from config.permissions import (
    IsAdminRole,
    IsInternalStaff,
    IsParticipantOrAdmin,
    IsReviewerOrAdmin,
    can_access_attempt,
    is_admin_user,
)
from config.tasks import dispatch_background_task, is_async_mode_enabled
from exams.models import AssessmentRevision, Exam

from .models import AssessmentAnalysisRun, Attempt, AttemptResponse, AttemptScore
from .serializers import (
    AssessmentAnalysisRunSerializer,
    AttemptQuestionSnapshotSerializer,
    AttemptResponseSavedSerializer,
    AttemptScoreSerializer,
    AttemptSerializer,
    CreateAnalysisRunInputSerializer,
    GradedAttemptResponseSerializer,
    ManualGradeInputSerializer,
    SaveAttemptResponseInputSerializer,
    StartAttemptInputSerializer,
)
from .services import (
    AttemptStateError,
    AttemptValidationError,
    calculate_ctt_analysis,
    grade_attempt_response,
    save_attempt_response,
    score_attempt,
    start_attempt,
    submit_attempt,
    sync_attempt_expiration,
)


def _get_authorized_attempt(request, attempt_id, *, select_related=()):
    queryset = Attempt.objects.all()
    if select_related:
        queryset = queryset.select_related(*select_related)
    attempt = get_object_or_404(queryset, id=attempt_id)
    if not can_access_attempt(request.user, attempt):
        return None, Response(
            {'detail': 'Anda tidak memiliki izin mengakses attempt ini.'},
            status=status.HTTP_403_FORBIDDEN,
        )
    return attempt, None


class StartAttemptAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(
        request=StartAttemptInputSerializer,
        responses={201: AttemptSerializer},
    )
    def post(self, request, exam_id):
        try:
            exam = Exam.objects.get(
                id=exam_id,
                is_active=True,
            )
        except Exam.DoesNotExist:
            return Response(
                {'detail': 'Exam tidak ditemukan atau tidak aktif.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        input_serializer = StartAttemptInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        if is_admin_user(request.user):
            participant_id = input_serializer.validated_data.get('participant_id') or request.user.id
        else:
            participant_id = request.user.id

        try:
            attempt = start_attempt(
                exam,
                participant_id=participant_id,
            )
        except AttemptStateError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_409_CONFLICT,
            )

        serializer = AttemptSerializer(attempt)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class AttemptDetailAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(responses=AttemptSerializer)
    def get(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(request, attempt_id)
        if forbidden is not None:
            return forbidden

        attempt = sync_attempt_expiration(attempt)
        serializer = AttemptSerializer(attempt)
        return Response(serializer.data, status=status.HTTP_200_OK)


class AttemptQuestionListAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(responses=AttemptQuestionSnapshotSerializer(many=True))
    def get(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(
            request,
            attempt_id,
            select_related=('assessment_revision',),
        )
        if forbidden is not None:
            return forbidden

        attempt = sync_attempt_expiration(attempt)
        if not attempt.assessment_revision_id:
            return Response(
                {'detail': 'Attempt belum memiliki assessment revision.'},
                status=status.HTTP_409_CONFLICT,
            )

        items = (
            attempt.assessment_revision.items
            .prefetch_related('options')
            .order_by('question_order')
        )
        responses_by_item = {
            response.item_id: response
            for response in attempt.responses.prefetch_related('selected_options')
        }
        serializer = AttemptQuestionSnapshotSerializer(
            items,
            many=True,
            context={'responses_by_item': responses_by_item},
        )
        return Response(serializer.data, status=status.HTTP_200_OK)


class SaveAttemptResponseAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    def _save(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(request, attempt_id)
        if forbidden is not None:
            return forbidden

        input_serializer = SaveAttemptResponseInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        try:
            response = save_attempt_response(
                attempt,
                item_id=validated['item_id'],
                selected_option_id=validated.get('selected_option_id'),
                selected_option_ids=validated.get('selected_option_ids'),
                answer_text=validated.get('answer_text', ''),
            )
        except AttemptStateError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_409_CONFLICT,
            )
        except AttemptValidationError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_400_BAD_REQUEST,
            )

        serializer = AttemptResponseSavedSerializer(response)
        return Response(serializer.data, status=status.HTTP_200_OK)

    @extend_schema(
        request=SaveAttemptResponseInputSerializer,
        responses=AttemptResponseSavedSerializer,
    )
    def post(self, request, attempt_id):
        return self._save(request, attempt_id)

    @extend_schema(
        request=SaveAttemptResponseInputSerializer,
        responses=AttemptResponseSavedSerializer,
    )
    def put(self, request, attempt_id):
        return self._save(request, attempt_id)


class SubmitAttemptAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(request=None, responses=dict)
    def post(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(request, attempt_id)
        if forbidden is not None:
            return forbidden

        try:
            finalized_attempt, score = submit_attempt(attempt)
        except AttemptStateError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_409_CONFLICT,
            )

        return Response(
            {
                'attempt': AttemptSerializer(finalized_attempt).data,
                'score': AttemptScoreSerializer(score).data,
            },
            status=status.HTTP_200_OK,
        )


class AttemptResultAPIView(APIView):
    permission_classes = [IsParticipantOrAdmin]

    @extend_schema(responses=dict)
    def get(self, request, attempt_id):
        attempt, forbidden = _get_authorized_attempt(
            request,
            attempt_id,
            select_related=('assessment_revision',),
        )
        if forbidden is not None:
            return forbidden

        attempt = sync_attempt_expiration(attempt)

        if attempt.status == Attempt.Status.IN_PROGRESS:
            return Response(
                {'detail': 'Hasil belum tersedia sebelum attempt disubmit atau kedaluwarsa.'},
                status=status.HTTP_409_CONFLICT,
            )

        if not attempt.assessment_revision_id:
            return Response(
                {'detail': 'Attempt belum memiliki assessment revision.'},
                status=status.HTTP_409_CONFLICT,
            )

        try:
            score = attempt.score_summary
        except AttemptScore.DoesNotExist:
            score = score_attempt(attempt)

        items = attempt.assessment_revision.items.order_by('question_order')
        responses_by_item = {
            response.item_id: response
            for response in attempt.responses.prefetch_related('selected_options')
        }

        item_results = []
        for item in items:
            response = responses_by_item.get(item.id)
            item_results.append({
                'item_id': item.id,
                'question_order': item.question_order,
                'question_type': item.question_type_snapshot,
                'question_text': item.question_text_snapshot,
                'weight': str(item.weight),
                'selected_option_id': response.selected_option_id if response else None,
                'selected_option_ids': (
                    [opt.id for opt in response.selected_options.all()] if response else []
                ),
                'answer_text': response.answer_text if response else '',
                'is_correct': response.is_correct if response else None,
                'score': str(response.score) if response else '0.000',
                'graded_at': response.graded_at if response else None,
                'grading_notes': response.grading_notes if response else '',
                'explanation': item.explanation_snapshot,
            })

        return Response(
            {
                'attempt': AttemptSerializer(attempt).data,
                'score': AttemptScoreSerializer(score).data,
                'items': item_results,
            },
            status=status.HTTP_200_OK,
        )


class GradeAttemptResponseAPIView(APIView):
    permission_classes = [IsReviewerOrAdmin]

    @extend_schema(
        request=ManualGradeInputSerializer,
        responses=dict,
    )
    def post(self, request, attempt_id, response_id):
        response_obj = get_object_or_404(
            AttemptResponse,
            pk=response_id,
            attempt_id=attempt_id,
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


class CreateCTTAnalysisRunAPIView(APIView):
    permission_classes = [IsAdminRole]

    @extend_schema(
        request=CreateAnalysisRunInputSerializer,
        responses={201: AssessmentAnalysisRunSerializer, 202: AssessmentAnalysisRunSerializer},
    )
    def post(self, request, revision_id):
        revision = get_object_or_404(AssessmentRevision, pk=revision_id)
        input_serializer = CreateAnalysisRunInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        attempt_ids = input_serializer.validated_data.get('attempt_ids')
        async_override = input_serializer.validated_data.get('async_mode', None)

        attempts_qs = Attempt.objects.filter(
            assessment_revision=revision,
            status=Attempt.Status.SUBMITTED,
        )
        if attempt_ids is not None:
            attempts_qs = attempts_qs.filter(id__in=attempt_ids)

        run = AssessmentAnalysisRun.objects.create(
            revision=revision,
            created_by=request.user,
        )
        run.attempts.set(attempts_qs)

        if is_async_mode_enabled(async_override):
            dispatch_background_task(
                calculate_ctt_analysis,
                run,
                async_override=True,
            )
            return Response(
                AssessmentAnalysisRunSerializer(run).data,
                status=status.HTTP_202_ACCEPTED,
            )

        try:
            calculate_ctt_analysis(run)
        except ValueError as exc:
            return Response({'detail': str(exc)}, status=status.HTTP_400_BAD_REQUEST)

        run = (
            AssessmentAnalysisRun.objects
            .select_related('reliability')
            .prefetch_related('item_statistics__item', 'distractor_statistics__option')
            .get(pk=run.pk)
        )
        return Response(
            AssessmentAnalysisRunSerializer(run).data,
            status=status.HTTP_201_CREATED,
        )


class CTTAnalysisRunDetailAPIView(APIView):
    permission_classes = [IsInternalStaff]

    @extend_schema(responses=AssessmentAnalysisRunSerializer)
    def get(self, request, run_id):
        run = get_object_or_404(
            AssessmentAnalysisRun.objects
            .select_related('reliability')
            .prefetch_related('item_statistics__item', 'distractor_statistics__option'),
            pk=run_id,
        )
        return Response(
            AssessmentAnalysisRunSerializer(run).data,
            status=status.HTTP_200_OK,
        )
