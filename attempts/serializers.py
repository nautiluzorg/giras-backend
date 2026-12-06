from rest_framework import serializers

from .models import Attempt


class AttemptSerializer(serializers.ModelSerializer):

    class Meta:
        model = Attempt

        fields = [
            'id',
            'exam',
            'assessment_revision',
            'participant_id',
            'status',
            'started_at',
            'finished_at',
        ]

        read_only_fields = [
            'id',
            'assessment_revision',
            'status',
            'started_at',
            'finished_at',
        ]
