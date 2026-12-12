from decimal import Decimal

from rest_framework import serializers

from .models import ParticipantReadinessEntry, ReadinessMetricDefinition, ReadinessTrack


class ReadinessMetricDefinitionSerializer(serializers.ModelSerializer):
    metric_type_label = serializers.CharField(source='get_metric_type_display', read_only=True)

    class Meta:
        model = ReadinessMetricDefinition
        fields = [
            'id',
            'track',
            'code',
            'name',
            'metric_type',
            'metric_type_label',
            'unit',
            'target_value',
            'higher_is_better',
            'guidance',
            'display_order',
            'is_active',
        ]
        read_only_fields = ['id', 'track', 'metric_type_label']

    def validate_code(self, value: str) -> str:
        cleaned = (value or '').strip().upper()
        if not cleaned:
            raise serializers.ValidationError('code wajib diisi.')
        return cleaned


class ReadinessTrackSerializer(serializers.ModelSerializer):
    category_type_label = serializers.CharField(source='get_category_type_display', read_only=True)
    effective_disclaimer = serializers.CharField(source='get_effective_disclaimer', read_only=True)
    is_cbt_replacement = serializers.SerializerMethodField()
    metrics = ReadinessMetricDefinitionSerializer(many=True, read_only=True)

    class Meta:
        model = ReadinessTrack
        fields = [
            'id',
            'slug',
            'title',
            'category_type',
            'category_type_label',
            'description',
            'disclaimer_text',
            'effective_disclaimer',
            'is_cbt_replacement',
            'is_active',
            'display_order',
            'metrics',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'category_type_label',
            'effective_disclaimer',
            'is_cbt_replacement',
            'metrics',
            'created_at',
            'updated_at',
        ]

    def get_is_cbt_replacement(self, obj: ReadinessTrack) -> bool:
        return False


class ParticipantReadinessEntrySerializer(serializers.ModelSerializer):
    metric_code = serializers.CharField(source='metric.code', read_only=True)
    metric_name = serializers.CharField(source='metric.name', read_only=True)
    metric_type = serializers.CharField(source='metric.metric_type', read_only=True)
    unit = serializers.CharField(source='metric.unit', read_only=True)
    track_id = serializers.IntegerField(source='metric.track_id', read_only=True)

    class Meta:
        model = ParticipantReadinessEntry
        fields = [
            'id',
            'track_id',
            'metric',
            'metric_code',
            'metric_name',
            'metric_type',
            'unit',
            'recorded_date',
            'period_label',
            'numeric_value',
            'is_completed',
            'notes',
            'created_at',
            'updated_at',
        ]
        read_only_fields = [
            'id',
            'track_id',
            'metric_code',
            'metric_name',
            'metric_type',
            'unit',
            'created_at',
            'updated_at',
        ]

    def validate(self, attrs):
        metric = attrs.get('metric', getattr(self.instance, 'metric', None))
        if metric is None:
            raise serializers.ValidationError({'metric': 'Metrik wajib dipilih.'})
        if not metric.is_active or not metric.track.is_active:
            raise serializers.ValidationError({'metric': 'Metrik atau track kesiapan sedang tidak aktif.'})

        numeric_value = attrs.get('numeric_value', getattr(self.instance, 'numeric_value', None))
        if metric.metric_type in {
            ReadinessMetricDefinition.MetricType.NUMERIC,
            ReadinessMetricDefinition.MetricType.GRADE_AVG,
        }:
            if numeric_value is None:
                raise serializers.ValidationError(
                    {'numeric_value': 'numeric_value wajib diisi untuk metrik numerik / nilai rapor.'}
                )
            if metric.metric_type == ReadinessMetricDefinition.MetricType.GRADE_AVG and (
                numeric_value < Decimal('0') or numeric_value > Decimal('100')
            ):
                raise serializers.ValidationError(
                    {'numeric_value': 'Nilai rapor (GRADE_AVG) harus berada pada rentang 0–100.'}
                )
        return attrs
