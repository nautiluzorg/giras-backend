from rest_framework import serializers

from .models import (
    AssessmentCategory,
    EducationLevel,
    ExamPromptProfile,
    ExamType,
    MarketCategory,
)


class MarketCategorySerializer(serializers.ModelSerializer):
    class Meta:
        model = MarketCategory
        fields = [
            'id',
            'code',
            'name',
            'description',
            'display_order',
            'is_active',
        ]
        read_only_fields = ['id']


class EducationLevelSerializer(serializers.ModelSerializer):
    market_category_code = serializers.CharField(
        source='market_category.code',
        read_only=True,
        default=None,
    )
    market_category_name = serializers.CharField(
        source='market_category.name',
        read_only=True,
        default=None,
    )

    class Meta:
        model = EducationLevel
        fields = [
            'id',
            'code',
            'name',
            'description',
            'market_category',
            'market_category_code',
            'market_category_name',
            'display_order',
            'is_active',
        ]
        read_only_fields = ['id']


class ExamCategorySerializer(serializers.ModelSerializer):
    market_category_code = serializers.CharField(
        source='market_category.code',
        read_only=True,
        default=None,
    )
    market_category_name = serializers.CharField(
        source='market_category.name',
        read_only=True,
        default=None,
    )
    education_level_ids = serializers.PrimaryKeyRelatedField(
        source='education_levels',
        queryset=EducationLevel.objects.all(),
        many=True,
        required=False,
    )
    education_level_codes = serializers.SerializerMethodField()

    class Meta:
        model = AssessmentCategory
        fields = [
            'id',
            'code',
            'name',
            'description',
            'market_category',
            'market_category_code',
            'market_category_name',
            'education_level_ids',
            'education_level_codes',
            'display_order',
            'is_active',
        ]
        read_only_fields = ['id']

    def get_education_level_codes(self, obj) -> list[str]:
        return [lvl.code for lvl in obj.education_levels.all()]


class ExamTypeSerializer(serializers.ModelSerializer):
    class Meta:
        model = ExamType
        fields = [
            'id',
            'code',
            'name',
            'description',
            'display_order',
            'is_active',
        ]
        read_only_fields = ['id']


class ExamPromptProfileSerializer(serializers.ModelSerializer):
    exam_category_code = serializers.CharField(
        source='exam_category.code',
        read_only=True,
        default=None,
    )
    education_level_code = serializers.CharField(
        source='education_level.code',
        read_only=True,
        default=None,
    )

    class Meta:
        model = ExamPromptProfile
        fields = [
            'id',
            'code',
            'name',
            'guideline',
            'exam_category',
            'exam_category_code',
            'education_level',
            'education_level_code',
            'default_option_count',
            'default_weighted_scoring',
            'default_use_katex',
            'display_order',
            'is_active',
        ]
        read_only_fields = ['id']


class PublicCatalogTaxonomyResponseSerializer(serializers.Serializer):
    market_categories = MarketCategorySerializer(many=True)
    education_levels = EducationLevelSerializer(many=True)
    exam_categories = ExamCategorySerializer(many=True)
    exam_types = ExamTypeSerializer(many=True)
