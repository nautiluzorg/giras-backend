"""Configurable ScaledScore computation engine (LINEAR_RANGE, MULTIPLIER)."""

from __future__ import annotations

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

SCALE_QUANT = Decimal('0.001')
SUPPORTED_SCALING_METHODS = ('LINEAR_RANGE', 'MULTIPLIER')


def _to_decimal(value, field_name: str) -> Decimal:
    try:
        return Decimal(str(value))
    except (InvalidOperation, TypeError, ValueError) as exc:
        raise ValueError(f'{field_name} pada scaling_config harus berupa angka valid.') from exc


def validate_scaling_config(config) -> dict:
    """Validate optional Exam.scaling_config JSON structure."""
    if config is None or config == {}:
        return {}
    if not isinstance(config, dict):
        raise ValueError('scaling_config harus berupa objek JSON.')

    method = str(config.get('method', '')).strip().upper()
    if not method:
        return {}
    if method not in SUPPORTED_SCALING_METHODS:
        raise ValueError(
            f'method scaling_config tidak dikenal: {method}. '
            f'Pilihan: {", ".join(SUPPORTED_SCALING_METHODS)}.'
        )

    cleaned: dict = {
        'method': method,
        'label': str(config.get('label', '') or '').strip()[:120],
        'round_to_int': bool(config.get('round_to_int', False)),
    }

    if method == 'LINEAR_RANGE':
        if 'min_scale' not in config or 'max_scale' not in config:
            raise ValueError('LINEAR_RANGE wajib menyertakan min_scale dan max_scale.')
        min_scale = _to_decimal(config['min_scale'], 'min_scale')
        max_scale = _to_decimal(config['max_scale'], 'max_scale')
        if max_scale <= min_scale:
            raise ValueError('max_scale harus lebih besar dari min_scale.')
        cleaned['min_scale'] = float(min_scale)
        cleaned['max_scale'] = float(max_scale)
    elif method == 'MULTIPLIER':
        if 'multiplier' not in config:
            raise ValueError('MULTIPLIER wajib menyertakan multiplier.')
        multiplier = _to_decimal(config['multiplier'], 'multiplier')
        offset = _to_decimal(config.get('offset', 0), 'offset')
        cleaned['multiplier'] = float(multiplier)
        cleaned['offset'] = float(offset)
        if config.get('min_scale') is not None:
            cleaned['min_scale'] = float(_to_decimal(config['min_scale'], 'min_scale'))
        if config.get('max_scale') is not None:
            cleaned['max_scale'] = float(_to_decimal(config['max_scale'], 'max_scale'))

    return cleaned


def compute_scaled_score(
    *,
    total_score: Decimal,
    max_score: Decimal,
    percentage: Decimal,
    scaling_config: dict | None,
) -> tuple[Decimal | None, str]:
    """Compute optional scaled_score and human-readable label from scaling_config."""
    if not scaling_config or not isinstance(scaling_config, dict):
        return None, ''

    method = str(scaling_config.get('method', '')).strip().upper()
    if method not in SUPPORTED_SCALING_METHODS:
        return None, ''

    label = str(scaling_config.get('label', '') or '').strip()[:120]
    round_to_int = bool(scaling_config.get('round_to_int', False))

    if method == 'LINEAR_RANGE':
        try:
            min_scale = Decimal(str(scaling_config['min_scale']))
            max_scale = Decimal(str(scaling_config['max_scale']))
        except (KeyError, InvalidOperation, TypeError, ValueError):
            return None, ''
        if max_scale <= min_scale:
            return None, ''

        if max_score > 0:
            ratio = max(Decimal('0'), min(Decimal('1'), total_score / max_score))
        else:
            ratio = max(Decimal('0'), min(Decimal('1'), percentage / Decimal('100')))

        scaled = min_scale + (ratio * (max_scale - min_scale))
        if not label:
            label = f'Skor Skala ({int(min_scale)}–{int(max_scale)})'
    else:
        try:
            multiplier = Decimal(str(scaling_config['multiplier']))
            offset = Decimal(str(scaling_config.get('offset', 0)))
        except (KeyError, InvalidOperation, TypeError, ValueError):
            return None, ''

        scaled = (total_score * multiplier) + offset
        if scaling_config.get('min_scale') is not None:
            scaled = max(Decimal(str(scaling_config['min_scale'])), scaled)
        if scaling_config.get('max_scale') is not None:
            scaled = min(Decimal(str(scaling_config['max_scale'])), scaled)
        if not label:
            label = 'Skor Skala'

    if round_to_int:
        scaled = scaled.quantize(Decimal('1'), rounding=ROUND_HALF_UP).quantize(SCALE_QUANT)
    else:
        scaled = scaled.quantize(SCALE_QUANT, rounding=ROUND_HALF_UP)

    return scaled, label
