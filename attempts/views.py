from django.shortcuts import get_object_or_404
from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from exams.models import Exam

from .models import Attempt, AttemptScore
from .serializers import (
    AttemptQuestionSnapshotSerializer,
    AttemptResponseSavedSerializer,
    AttemptScoreSerializer,
    AttemptSerializer,
    SaveAttemptResponseInputSerializer,
    StartAttemptInputSerializer,
)
from .services import (
    AttemptStateError,
    AttemptValidationError,
    save_attempt_response,
    score_attempt,
    start_attempt,
    submit_attempt,
    sync_attempt_expiration,
)


class StartAttemptAPIView(APIView):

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

        try:
            attempt = start_attempt(
                exam,
                participant_id=input_serializer.validated_data.get('participant_id'),
            )
        except AttemptStateError as exc:
            return Response(
                {'detail': str(exc)},
                status=status.HTTP_409_CONFLICT,
            )

        serializer = AttemptSerializer(attempt)
        return Response(serializer.data, status=status.HTTP_201_CREATED)


class AttemptDetailAPIView(APIView):

    def get(self, request, attempt_id):
        try:
            attempt = Attempt.objects.get(id=attempt_id)
        except Attempt.DoesNotExist:
            return Response(
                {'detail': 'Attempt tidak ditemukan.'},
                status=status.HTTP_404_NOT_FOUND,
            )

        attempt = sync_attempt_expiration(attempt)
        serializer = AttemptSerializer(attempt)
        return Response(serializer.data, status=status.HTTP_200_OK)


class AttemptQuestionListAPIView(APIView):

    def get(self, request, attempt_id):
        attempt = get_object_or_404(
            Attempt.objects.select_related('assessment_revision'),
            id=attempt_id,
        )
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
            for response in attempt.responses.all()
        }
        serializer = AttemptQuestionSnapshotSerializer(
            items,
            many=True,
            context={'responses_by_item': responses_by_item},
        )
        return Response(serializer.data, status=status.HTTP_200_OK)


class SaveAttemptResponseAPIView(APIView):

    def _save(self, request, attempt_id):
        attempt = get_object_or_404(Attempt, id=attempt_id)
        input_serializer = SaveAttemptResponseInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)
        validated = input_serializer.validated_data

        try:
            response = save_attempt_response(
                attempt,
                item_id=validated['item_id'],
                selected_option_id=validated.get('selected_option_id'),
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

    def post(self, request, attempt_id):
        return self._save(request, attempt_id)

    def put(self, request, attempt_id):
        return self._save(request, attempt_id)


class SubmitAttemptAPIView(APIView):

    def post(self, request, attempt_id):
        attempt = get_object_or_404(Attempt, id=attempt_id)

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

    def get(self, request, attempt_id):
        attempt = get_object_or_404(
            Attempt.objects.select_related('assessment_revision'),
            id=attempt_id,
        )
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

        items = (
            attempt.assessment_revision.items
            .order_by('question_order')
        )
        responses_by_item = {
            response.item_id: response
            for response in attempt.responses.all()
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
                'answer_text': response.answer_text if response else '',
                'is_correct': response.is_correct if response else None,
                'score': str(response.score) if response else '0.000',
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
