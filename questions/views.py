from django.shortcuts import get_object_or_404

from rest_framework.views import APIView
from rest_framework.response import Response

from exams.models import Exam

from .serializers import QuestionSerializer


class ExamQuestionListAPIView(APIView):

    def get(self, request, exam_id):

        exam = get_object_or_404(
            Exam,
            id=exam_id,
            is_active=True,
        )

        questions = exam.questions.filter(
            is_active=True
        ).prefetch_related('options').order_by('order')

        serializer = QuestionSerializer(
            questions,
            many=True,
        )

        return Response(serializer.data)

# Create your views here.
