from rest_framework import serializers

from .models import AssessmentDimension, DimensionInterpretationBand


class DimensionInterpretationBandSerializer(serializers.ModelSerializer):
    class Meta:
        model = DimensionInterpretationBand
        fields = [
            'id',
            'dimension',
            'label',
            'min_percentage',
            'max_percentage',
            'summary',
            'recommendations',
        ]
        read_only_fields = ['id', 'dimension']

    def validate(self, attrs):
        min_p = attrs.get('min_percentage', getattr(self.instance, 'min_percentage', 0))
        max_p = attrs.get('max_percentage', getattr(self.instance, 'max_percentage', 100))
        if min_p < 0 or max_p > 100 or min_p > max_p:
            raise serializers.ValidationError(
                'min_percentage dan max_percentage harus berada di rentang 0–100 dengan min <= max.'
            )
        return attrs


class AssessmentDimensionSerializer(serializers.ModelSerializer):
    interpretation_bands = DimensionInterpretationBandSerializer(many=True, read_only=True)

    class Meta:
        model = AssessmentDimension
        fields = [
            'id',
            'organization',
            'framework_code',
            'code',
            'name',
            'description',
            'color_hex',
            'display_order',
            'is_active',
            'interpretation_bands',
            'created_at',
            'updated_at',
        ]
        read_only_fields = ['id', 'organization', 'interpretation_bands', 'created_at', 'updated_at']

    def validate_code(self, value: str) -> str:
        cleaned = (value or '').strip().upper()
        if not cleaned:
            raise serializers.ValidationError('code wajib diisi.')
        return cleaned

    def validate_framework_code(self, value: str) -> str:
        return (value or '').strip().upper()
