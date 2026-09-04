from rest_framework import serializers

from .models import Attempt


class AttemptSerializer(serializers.ModelSerializer):

    class Meta:
        model = Attempt

        fields = [
            'id',
            'exam',
            'participant_id',
            'status',
            'started_at',
            'finished_at',
        ]

        read_only_fields = [
            'id',
            'status',
            'started_at',
            'finished_at',
        ]