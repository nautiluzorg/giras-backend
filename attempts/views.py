from rest_framework.views import APIView
from rest_framework.response import Response
from rest_framework import status

from exams.models import Exam

from .models import Attempt
from .serializers import AttemptSerializer


class StartAttemptAPIView(APIView):

    def post(self, request, exam_id):

        try:
            exam = Exam.objects.get(
                id=exam_id,
                is_active=True,
            )

        except Exam.DoesNotExist:
            return Response(
                {
                    'detail': 'Exam tidak ditemukan atau tidak aktif.'
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        attempt = Attempt.objects.create(
            exam=exam,
        )

        serializer = AttemptSerializer(attempt)

        return Response(
            serializer.data,
            status=status.HTTP_201_CREATED,
        )


class AttemptDetailAPIView(APIView):

    def get(self, request, attempt_id):

        try:
            attempt = Attempt.objects.get(
                id=attempt_id
            )

        except Attempt.DoesNotExist:
            return Response(
                {
                    'detail': 'Attempt tidak ditemukan.'
                },
                status=status.HTTP_404_NOT_FOUND,
            )

        serializer = AttemptSerializer(attempt)

        return Response(
            serializer.data,
            status=status.HTTP_200_OK,
        )

# Create your views here.
