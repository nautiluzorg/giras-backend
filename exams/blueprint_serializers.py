from django.db import transaction
from rest_framework import serializers

from .models import AssessmentBlueprint, BlueprintRule


class BlueprintRuleSerializer(serializers.ModelSerializer):
    subject_name = serializers.CharField(source='subject.name', read_only=True, default=None)
    topic_name = serializers.CharField(source='topic.name', read_only=True, default=None)
    competency_code = serializers.CharField(
        source='competency.code',
        read_only=True,
        default=None,
    )
    cognitive_level_code = serializers.CharField(
        source='cognitive_level.code',
        read_only=True,
        default=None,
    )

    class Meta:
        model = BlueprintRule
        fields = [
            'id',
            'blueprint',
            'subject',
            'subject_name',
            'topic',
            'topic_name',
            'competency',
            'competency_code',
            'cognitive_level',
            'cognitive_level_code',
            'difficulty_code',
            'question_type',
            'section_code',
            'section_name',
            'quantity',
            'weight',
            'selection_strategy',
        ]
        read_only_fields = [
            'id',
            'blueprint',
            'subject_name',
            'topic_name',
            'competency_code',
            'cognitive_level_code',
        ]

    def validate_quantity(self, value):
        if value < 1:
            raise serializers.ValidationError('quantity minimal 1.')
        return value

    def validate_weight(self, value):
        if value <= 0:
            raise serializers.ValidationError('weight harus lebih besar dari 0.')
        return value


class AssessmentBlueprintSerializer(serializers.ModelSerializer):
    category_code = serializers.CharField(source='category.code', read_only=True, default=None)
    category_name = serializers.CharField(source='category.name', read_only=True, default=None)
    rules = BlueprintRuleSerializer(many=True, read_only=True)

    class Meta:
        model = AssessmentBlueprint
        fields = [
            'id',
            'code',
            'name',
            'version_label',
            'regulation_reference',
            'description',
            'category',
            'category_code',
            'category_name',
            'created_by',
            'is_active',
            'rules',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'category_code',
            'category_name',
            'created_by',
            'rules',
            'created_at',
            'updated_at',
        ]


class AssessmentBlueprintCreateSerializer(serializers.ModelSerializer):
    rules = BlueprintRuleSerializer(many=True, required=False)

    class Meta:
        model = AssessmentBlueprint
        fields = [
            'code',
            'name',
            'version_label',
            'regulation_reference',
            'description',
            'category',
            'is_active',
            'rules',
        ]

    @transaction.atomic
    def create(self, validated_data):
        rules_data = validated_data.pop('rules', [])
        blueprint = AssessmentBlueprint.objects.create(**validated_data)
        for rule_data in rules_data:
            BlueprintRule.objects.create(blueprint=blueprint, **rule_data)
        return blueprint
