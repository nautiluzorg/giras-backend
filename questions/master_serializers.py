from rest_framework import serializers

from .asset_views import QuestionAssetSerializer
from .models import (
    Competency,
    LearningIndicator,
    LearningObjective,
    QuestionBank,
    QuestionSource,
    QuestionStimulus,
    Subject,
    Subtopic,
    Tag,
    Topic,
)


class SubjectMasterSerializer(serializers.ModelSerializer):
    class Meta:
        model = Subject
        fields = [
            'id',
            'code',
            'name',
            'description',
            'categories',
            'education_levels',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'created_at', 'updated_at']


class TopicMasterSerializer(serializers.ModelSerializer):
    subject_code = serializers.CharField(source='subject.code', read_only=True)
    subject_name = serializers.CharField(source='subject.name', read_only=True)

    class Meta:
        model = Topic
        fields = [
            'id',
            'subject',
            'subject_code',
            'subject_name',
            'code',
            'name',
            'description',
            'is_active',
        ]
        read_only_fields = ['id', 'subject_code', 'subject_name']


class SubtopicMasterSerializer(serializers.ModelSerializer):
    topic_name = serializers.CharField(source='topic.name', read_only=True)
    subject_id = serializers.IntegerField(source='topic.subject_id', read_only=True)

    class Meta:
        model = Subtopic
        fields = [
            'id',
            'topic',
            'topic_name',
            'subject_id',
            'code',
            'name',
            'description',
            'is_active',
        ]
        read_only_fields = ['id', 'topic_name', 'subject_id']


class CompetencyMasterSerializer(serializers.ModelSerializer):
    class Meta:
        model = Competency
        fields = ['id', 'code', 'name', 'description', 'is_active']
        read_only_fields = ['id']


class LearningObjectiveMasterSerializer(serializers.ModelSerializer):
    class Meta:
        model = LearningObjective
        fields = ['id', 'code', 'name', 'description', 'is_active']
        read_only_fields = ['id']


class LearningIndicatorMasterSerializer(serializers.ModelSerializer):
    objective_code = serializers.CharField(source='objective.code', read_only=True, default=None)

    class Meta:
        model = LearningIndicator
        fields = [
            'id',
            'objective',
            'objective_code',
            'code',
            'name',
            'description',
            'is_active',
        ]
        read_only_fields = ['id', 'objective_code']


class QuestionSourceMasterSerializer(serializers.ModelSerializer):
    source_type_label = serializers.CharField(source='get_source_type_display', read_only=True)

    class Meta:
        model = QuestionSource
        fields = [
            'id',
            'source_type',
            'source_type_label',
            'name',
            'rights_owner',
            'license_type',
            'citation',
            'url',
            'notes',
            'created_at',
        ]
        read_only_fields = ['id', 'source_type_label', 'created_at']


class TagMasterSerializer(serializers.ModelSerializer):
    class Meta:
        model = Tag
        fields = ['id', 'name', 'slug']
        read_only_fields = ['id']


class QuestionStimulusMasterSerializer(serializers.ModelSerializer):
    source_name = serializers.CharField(source='source.name', read_only=True, default=None)
    assets = QuestionAssetSerializer(many=True, read_only=True)

    class Meta:
        model = QuestionStimulus
        fields = [
            'id',
            'title',
            'content',
            'media_url',
            'organization',
            'visibility',
            'source',
            'source_name',
            'assets',
            'created_by',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'organization',
            'source_name',
            'assets',
            'created_by',
            'created_at',
            'updated_at',
        ]


class QuestionBankMasterSerializer(serializers.ModelSerializer):
    owner_username = serializers.CharField(source='owner.username', read_only=True, default=None)

    class Meta:
        model = QuestionBank
        fields = [
            'id',
            'code',
            'name',
            'description',
            'organization',
            'visibility',
            'categories',
            'owner',
            'owner_username',
            'is_active',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'organization',
            'owner_username',
            'created_at',
            'updated_at',
        ]
