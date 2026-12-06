from django.shortcuts import get_object_or_404

from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from config.permissions import IsAdminRole

from .models import AssessmentRevision, Exam
from .serializers import (
    AssessmentRevisionSerializer,
    ExamSerializer,
    PublishAssessmentRevisionInputSerializer,
)
from .services import (
    AssessmentPublishError,
    AssessmentRevisionStateError,
    publish_assessment_revision,
)


class ExamListAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request):
        exams = Exam.objects.filter(is_active=True).order_by('id')
        serializer = ExamSerializer(exams, many=True)

        return Response(serializer.data)


class ExamDetailAPIView(APIView):
    permission_classes = [IsAuthenticated]

    def get(self, request, pk):
        exam = get_object_or_404(Exam, pk=pk, is_active=True)
        serializer = ExamSerializer(exam)

        return Response(serializer.data)


class PublishAssessmentRevisionAPIView(APIView):
    permission_classes = [IsAdminRole]

    def post(self, request, revision_id):
        revision = get_object_or_404(AssessmentRevision, pk=revision_id)
        input_serializer = PublishAssessmentRevisionInputSerializer(data=request.data)
        input_serializer.is_valid(raise_exception=True)

        validated = input_serializer.validated_data
        item_specs = validated.get('items')
        retire_previous = validated.get('retire_previous', True)

        try:
            published_revision = publish_assessment_revision(
                revision,
                item_specs=item_specs,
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
