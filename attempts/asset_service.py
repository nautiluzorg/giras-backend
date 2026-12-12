"""Server-enforced playback tracking for audio/media assets during exam attempts."""

from __future__ import annotations

from django.db import transaction
from django.utils import timezone

from exams.models import AssessmentAssetSnapshot

from .models import Attempt, AttemptAssetPlayLog
from .services import AttemptStateError, sync_attempt_expiration


class AssetNotFoundError(Exception):
    pass


class AssetPlayLimitExceededError(Exception):
    def __init__(self, message: str, *, play_count: int, max_plays: int):
        super().__init__(message)
        self.play_count = play_count
        self.max_plays = max_plays


def serialize_attempt_asset_snapshot(
    asset: AssessmentAssetSnapshot,
    play_counts_by_asset: dict[int, int] | None = None,
) -> dict:
    play_count = (play_counts_by_asset or {}).get(asset.id, 0)
    max_plays = asset.max_plays_snapshot
    if max_plays > 0:
        remaining = max(0, max_plays - play_count)
        can_play = remaining > 0
    else:
        remaining = None
        can_play = True

    return {
        'id': asset.id,
        'asset_type': asset.asset_type_snapshot,
        'title': asset.title_snapshot,
        'file_url': asset.file_url_snapshot,
        'mime_type': asset.mime_type_snapshot,
        'file_size_bytes': asset.file_size_bytes_snapshot,
        'duration_seconds': asset.duration_seconds_snapshot,
        'max_plays': max_plays,
        'play_count': play_count,
        'remaining_plays': remaining,
        'can_play': can_play,
        'display_order': asset.display_order,
    }


@transaction.atomic
def record_attempt_asset_play(attempt: Attempt, asset_id: int) -> dict:
    """Atomically validate and record one playback of a frozen asset snapshot for an attempt."""
    locked_attempt = Attempt.objects.select_for_update().get(pk=attempt.pk)
    locked_attempt = sync_attempt_expiration(locked_attempt)
    if locked_attempt.status != Attempt.Status.IN_PROGRESS:
        raise AttemptStateError(
            f'Attempt #{locked_attempt.pk} berstatus {locked_attempt.status} dan tidak dapat memutar audio.'
        )

    asset = AssessmentAssetSnapshot.objects.filter(
        pk=asset_id,
        revision_id=locked_attempt.assessment_revision_id,
    ).first()
    if asset is None:
        raise AssetNotFoundError(
            f'Aset #{asset_id} tidak ditemukan pada revisi ujian attempt ini.'
        )

    now = timezone.now()
    log, _ = AttemptAssetPlayLog.objects.select_for_update().get_or_create(
        attempt=locked_attempt,
        asset=asset,
        defaults={'play_count': 0},
    )

    if asset.max_plays_snapshot > 0 and log.play_count >= asset.max_plays_snapshot:
        raise AssetPlayLimitExceededError(
            f'Batas pemutaran audio ({asset.max_plays_snapshot}x) telah tercapai untuk sesi ujian ini.',
            play_count=log.play_count,
            max_plays=asset.max_plays_snapshot,
        )

    log.play_count += 1
    if log.first_played_at is None:
        log.first_played_at = now
    log.last_played_at = now
    log.save(update_fields=['play_count', 'first_played_at', 'last_played_at'])

    return serialize_attempt_asset_snapshot(asset, {asset.id: log.play_count})
