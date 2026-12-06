from django.shortcuts import get_object_or_404

from rest_framework import status
from rest_framework.response import Response
from rest_framework.views import APIView

from exams.models import Exam
from exams.services import get_active_revision

from .serializers import SnapshotQuestionSerializer


class ExamQuestionListAPIView(APIView):

    def get(self, request, exam_id):
        exam = get_object_or_404(
            Exam,
            id=exam_id,
            is_active=True,
        )

        revision = get_active_revision(exam)
        if revision is None:
            return Response(
                {'detail': 'Exam belum memiliki revision yang dipublish.'},
                status=status.HTTP_409_CONFLICT,
            )

        items = revision.items.prefetch_related('options').order_by('question_order')
        serializer = SnapshotQuestionSerializer(items, many=True)
        return Response(serializer.data)
