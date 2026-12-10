"""Versioned cache helpers backed by Django CACHES (Redis in production, LocMem locally)."""

from __future__ import annotations

from django.core.cache import cache

CATALOG_VERSION_KEY = 'giras:v:public_catalog'
LEADERBOARD_VERSION_PREFIX = 'giras:v:leaderboard:'


def _get_version(key: str) -> int:
    val = cache.get(key)
    if val is None:
        cache.set(key, 1, timeout=None)
        return 1
    return int(val)


def _bump_version(key: str) -> int:
    try:
        return cache.incr(key)
    except ValueError:
        cache.set(key, 2, timeout=None)
        return 2


def get_public_catalog_cache_key(
    category: str,
    search: str,
    pricing: str,
    market_category: str = '',
    education_level: str = '',
    exam_type: str = '',
) -> str:
    ver = _get_version(CATALOG_VERSION_KEY)
    return (
        f'giras:catalog:v{ver}:c={category.lower()}:s={search.lower()}:p={pricing.lower()}'
        f':m={market_category.lower()}:e={education_level.lower()}:t={exam_type.lower()}'
    )


def get_taxonomy_cache_key(market_category: str = '', education_level: str = '') -> str:
    ver = _get_version(CATALOG_VERSION_KEY)
    return (
        f'giras:taxonomy:v{ver}:m={market_category.lower()}:e={education_level.lower()}'
    )


def invalidate_public_catalog_cache() -> None:
    _bump_version(CATALOG_VERSION_KEY)


def get_leaderboard_cache_key(exam_id: int, limit: int) -> str:
    ver = _get_version(f'{LEADERBOARD_VERSION_PREFIX}{exam_id}')
    return f'giras:leaderboard:{exam_id}:v{ver}:limit={limit}'


def invalidate_exam_leaderboard_cache(exam_id: int) -> None:
    _bump_version(f'{LEADERBOARD_VERSION_PREFIX}{exam_id}')
