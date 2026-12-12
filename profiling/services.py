"""Multi-dimensional non-diagnostic profiling computation & snapshot helpers."""

from __future__ import annotations

from collections import defaultdict
from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q

from profiling.models import (
    AssessmentDimension,
    AttemptDimensionProfile,
    DimensionInterpretationBand,
    QuestionOptionDimensionWeight,
)

NON_DIAGNOSTIC_DISCLAIMER = (
    'Hasil profil ini bersifat eksploratif dan indikatif untuk pengembangan diri '
    '(non-diagnostik); bukan diagnosis psikologis/klinis dan bukan skor IQ tervalidasi.'
)
SCORE_QUANT = Decimal('0.001')
PERCENT_QUANT = Decimal('0.001')


class ProfilingValidationError(ValueError):
    pass


def serialize_option_dimension_weights(option) -> list[dict]:
    """Build immutable JSON snapshot payload for AssessmentOptionSnapshot.dimension_weights_snapshot."""
    weights = list(option.dimension_weights.all())
    if not weights:
        return []
    result = []
    for row in weights:
        dim = row.dimension
        result.append({
            'dimension_id': dim.id,
            'framework_code': dim.framework_code,
            'code': dim.code,
            'name': dim.name,
            'color_hex': dim.color_hex,
            'weight': str(row.weight),
        })
    return result


def sync_option_dimension_weights(
    created_options: list,
    normalized_options: list[dict],
    *,
    organization_id: int | None = None,
) -> None:
    """Validate and bulk-create QuestionOptionDimensionWeight rows for newly saved options."""
    dim_ids_needed: set[int] = set()
    for opt_data in normalized_options:
        for entry in opt_data.get('dimension_weights') or []:
            dim_ids_needed.add(int(entry['dimension_id']))

    if not dim_ids_needed:
        return

    allowed_qs = AssessmentDimension.objects.filter(pk__in=dim_ids_needed, is_active=True)
    if organization_id is not None:
        allowed_qs = allowed_qs.filter(
            Q(organization_id=organization_id) | Q(organization__isnull=True)
        )
    else:
        allowed_qs = allowed_qs.filter(organization__isnull=True)

    dims_by_id = {d.id: d for d in allowed_qs}
    missing = sorted(dim_ids_needed - set(dims_by_id.keys()))
    if missing:
        raise ProfilingValidationError(
            f'AssessmentDimension tidak ditemukan atau tidak dapat diakses: {missing}.'
        )

    rows: list[QuestionOptionDimensionWeight] = []
    for option_obj, opt_data in zip(created_options, normalized_options, strict=False):
        seen_for_opt: set[int] = set()
        for entry in opt_data.get('dimension_weights') or []:
            dim_id = int(entry['dimension_id'])
            if dim_id in seen_for_opt:
                raise ProfilingValidationError(
                    f'Dimensi #{dim_id} duplikat pada opsi yang sama.'
                )
            seen_for_opt.add(dim_id)
            try:
                weight = Decimal(str(entry['weight'])).quantize(SCORE_QUANT, rounding=ROUND_HALF_UP)
            except (InvalidOperation, TypeError, ValueError) as exc:
                raise ProfilingValidationError(
                    f'Bobot dimensi #{dim_id} tidak valid.'
                ) from exc
            rows.append(
                QuestionOptionDimensionWeight(
                    option=option_obj,
                    dimension=dims_by_id[dim_id],
                    weight=weight,
                )
            )
    if rows:
        QuestionOptionDimensionWeight.objects.bulk_create(rows)


def clone_version_dimension_weights(source_options: list, cloned_options: list) -> None:
    """Clone QuestionOptionDimensionWeight records when branching a QuestionVersion."""
    rows: list[QuestionOptionDimensionWeight] = []
    for src, dst in zip(source_options, cloned_options, strict=False):
        for dw in src.dimension_weights.all():
            rows.append(
                QuestionOptionDimensionWeight(
                    option=dst,
                    dimension_id=dw.dimension_id,
                    weight=dw.weight,
                )
            )
    if rows:
        QuestionOptionDimensionWeight.objects.bulk_create(rows)


@transaction.atomic
def compute_attempt_dimension_profile(attempt) -> list[AttemptDimensionProfile]:
    """Aggregate dimensional weights across a finalized Attempt into AttemptDimensionProfile."""
    if not attempt.assessment_revision_id:
        attempt.dimension_profiles.all().delete()
        return []

    items = list(
        attempt.assessment_revision.items
        .prefetch_related('options')
        .order_by('question_order')
    )

    dim_meta: dict[str, dict] = {}
    max_possible: dict[str, Decimal] = defaultdict(lambda: Decimal('0'))
    raw_scores: dict[str, Decimal] = defaultdict(lambda: Decimal('0'))

    has_any_dimension = False
    for item in items:
        item_dim_positive_weights: dict[str, list[Decimal]] = defaultdict(list)
        for opt in item.options.all():
            for entry in opt.dimension_weights_snapshot or []:
                code = str(entry.get('code', '')).strip()
                if not code:
                    continue
                has_any_dimension = True
                weight = Decimal(str(entry.get('weight', '0')))
                if code not in dim_meta:
                    dim_meta[code] = {
                        'dimension_id': entry.get('dimension_id'),
                        'framework_code': str(entry.get('framework_code', '') or ''),
                        'code': code,
                        'name': str(entry.get('name', code) or code),
                        'color_hex': str(entry.get('color_hex', '#1565c0') or '#1565c0'),
                    }
                if weight > 0:
                    item_dim_positive_weights[code].append(weight)

        for code, weights in item_dim_positive_weights.items():
            if item.question_type_snapshot == 'MULTIPLE_CHOICE':
                max_possible[code] += sum(weights, Decimal('0'))
            else:
                max_possible[code] += max(weights)

    if not has_any_dimension:
        attempt.dimension_profiles.all().delete()
        return []

    responses = (
        attempt.responses
        .select_related('selected_option')
        .prefetch_related('selected_options')
    )
    for response in responses:
        chosen_options = []
        multi = list(response.selected_options.all())
        if multi:
            chosen_options = multi
        elif response.selected_option is not None:
            chosen_options = [response.selected_option]

        for opt in chosen_options:
            for entry in opt.dimension_weights_snapshot or []:
                code = str(entry.get('code', '')).strip()
                if not code:
                    continue
                raw_scores[code] += Decimal(str(entry.get('weight', '0')))

    # Batch load interpretation bands for referenced dimensions
    dim_ids = [
        meta['dimension_id']
        for meta in dim_meta.values()
        if meta.get('dimension_id') is not None
    ]
    existing_dim_ids = set(
        AssessmentDimension.objects.filter(pk__in=dim_ids).values_list('id', flat=True)
    )
    bands_by_dim: dict[int, list[DimensionInterpretationBand]] = defaultdict(list)
    for band in DimensionInterpretationBand.objects.filter(dimension_id__in=existing_dim_ids).order_by(
        'min_percentage', 'id'
    ):
        bands_by_dim[band.dimension_id].append(band)

    computed_entries = []
    for code, meta in dim_meta.items():
        raw = raw_scores[code].quantize(SCORE_QUANT, rounding=ROUND_HALF_UP)
        max_val = max_possible[code].quantize(SCORE_QUANT, rounding=ROUND_HALF_UP)
        if max_val > 0:
            pct = max(Decimal('0'), min(Decimal('100'), (raw / max_val) * Decimal('100'))).quantize(
                PERCENT_QUANT, rounding=ROUND_HALF_UP
            )
        else:
            pct = Decimal('0.000')

        dim_id = meta.get('dimension_id') if meta.get('dimension_id') in existing_dim_ids else None
        matched_band = None
        if dim_id is not None:
            for band in bands_by_dim.get(dim_id, []):
                if band.min_percentage <= pct <= band.max_percentage:
                    matched_band = band
                    break

        computed_entries.append({
            'dimension_id': dim_id,
            'meta': meta,
            'raw_score': raw,
            'max_possible_score': max_val,
            'percentage': pct,
            'band_label': matched_band.label if matched_band else '',
            'interpretation_summary': matched_band.summary if matched_band else '',
            'recommendations': matched_band.recommendations if matched_band else '',
        })

    # Rank descending by percentage, then raw_score, then code
    computed_entries.sort(
        key=lambda e: (-e['percentage'], -e['raw_score'], e['meta']['code'])
    )

    attempt.dimension_profiles.all().delete()
    profiles = [
        AttemptDimensionProfile(
            attempt=attempt,
            dimension_id=entry['dimension_id'],
            framework_code_snapshot=entry['meta']['framework_code'],
            dimension_code_snapshot=entry['meta']['code'],
            dimension_name_snapshot=entry['meta']['name'],
            color_hex_snapshot=entry['meta']['color_hex'],
            raw_score=entry['raw_score'],
            max_possible_score=entry['max_possible_score'],
            percentage=entry['percentage'],
            rank=rank,
            band_label=entry['band_label'],
            interpretation_summary=entry['interpretation_summary'],
            recommendations=entry['recommendations'],
        )
        for rank, entry in enumerate(computed_entries, start=1)
    ]
    AttemptDimensionProfile.objects.bulk_create(profiles)
    return list(attempt.dimension_profiles.order_by('rank', 'dimension_code_snapshot'))


def serialize_attempt_dimension_profile(attempt) -> dict | None:
    """Return non-diagnostic multi-dimensional profile payload if attempt has dimensions."""
    profiles = list(attempt.dimension_profiles.order_by('rank', 'dimension_code_snapshot'))
    if not profiles:
        return None

    dimensions = [
        {
            'dimension_id': p.dimension_id,
            'framework_code': p.framework_code_snapshot,
            'code': p.dimension_code_snapshot,
            'name': p.dimension_name_snapshot,
            'color_hex': p.color_hex_snapshot,
            'raw_score': str(p.raw_score),
            'max_possible_score': str(p.max_possible_score),
            'percentage': str(p.percentage),
            'rank': p.rank,
            'band_label': p.band_label,
            'interpretation_summary': p.interpretation_summary,
            'recommendations': p.recommendations,
        }
        for p in profiles
    ]
    dominant = [
        {
            'code': d['code'],
            'name': d['name'],
            'percentage': d['percentage'],
            'band_label': d['band_label'],
        }
        for d in dimensions[:2]
    ]
    return {
        'is_non_diagnostic': True,
        'disclaimer': NON_DIAGNOSTIC_DISCLAIMER,
        'dominant_dimensions': dominant,
        'dimensions': dimensions,
    }
