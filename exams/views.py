from django.shortcuts import get_object_or_404

from rest_framework.views import APIView
from rest_framework.response import Response

from .models import Exam
from .serializers import ExamSerializer


class ExamListAPIView(APIView):

    def get(self, request):
        exams = Exam.objects.all()
        serializer = ExamSerializer(exams, many=True)

        return Response(serializer.data)
    


class ExamDetailAPIView(APIView):

    def get(self, request, pk):
        exam = get_object_or_404(Exam,pk=pk)
        serializer = ExamSerializer(exam)

        return Response(serializer.data)

# Create your views here.
