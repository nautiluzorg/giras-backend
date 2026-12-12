"""Participant profile avatar upload, WebP square-crop compression, and safe deletion."""

from __future__ import annotations

import io
import uuid

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework.exceptions import ValidationError

from .models import ParticipantProfile
from .services import get_or_create_profile

MAX_AVATAR_BYTES = 2 * 1024 * 1024  # 2 MB
AVATAR_SIZE = (400, 400)
AVATAR_WEBP_QUALITY = 82
ALLOWED_AVATAR_FORMATS = {'PNG', 'JPEG', 'WEBP'}


def delete_avatar_storage_file(storage_path: str) -> None:
    """Safely remove an avatar file from storage without raising if already absent."""
    cleaned = (storage_path or '').strip()
    if not cleaned:
        return
    try:
        if default_storage.exists(cleaned):
            default_storage.delete(cleaned)
    except OSError:
        # Storage deletion failure must never break profile updates or UU PDP erasure.
        pass


def _process_avatar_bytes(uploaded_file) -> bytes:
    if uploaded_file is None:
        raise ValidationError({'file': 'File foto profil wajib diunggah.'})

    if getattr(uploaded_file, 'size', 0) > MAX_AVATAR_BYTES:
        raise ValidationError({'file': 'Ukuran foto profil maksimal 2 MB.'})

    raw_bytes = uploaded_file.read()
    if not raw_bytes:
        raise ValidationError({'file': 'File foto profil kosong.'})
    if len(raw_bytes) > MAX_AVATAR_BYTES:
        raise ValidationError({'file': 'Ukuran foto profil maksimal 2 MB.'})

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img_format = (img.format or '').upper()
            if img_format not in ALLOWED_AVATAR_FORMATS:
                raise ValidationError(
                    {'file': 'Format foto harus PNG, JPG/JPEG, atau WEBP.'}
                )

            img = ImageOps.exif_transpose(img)
            if img.mode not in ('RGB', 'RGBA'):
                img = img.convert('RGBA' if 'A' in img.getbands() else 'RGB')

            cropped = ImageOps.fit(
                img,
                AVATAR_SIZE,
                method=Image.Resampling.LANCZOS,
            )

            output = io.BytesIO()
            # Saving without passing exif strips camera/GPS metadata automatically.
            cropped.save(output, format='WEBP', quality=AVATAR_WEBP_QUALITY, method=6)
            return output.getvalue()
    except ValidationError:
        raise
    except (UnidentifiedImageError, OSError) as exc:
        raise ValidationError(
            {'file': 'File bukan gambar valid (dukung PNG, JPG/JPEG, atau WEBP).'}
        ) from exc


@transaction.atomic
def upload_participant_avatar(*, user, uploaded_file, request=None) -> ParticipantProfile:
    """Validate, center-crop to 400x400 WebP, store avatar, and remove old file."""
    webp_bytes = _process_avatar_bytes(uploaded_file)

    now = timezone.localtime()
    relative_path = f'avatars/{now.year:04d}/{now.month:02d}/{uuid.uuid4().hex}.webp'
    saved_path = default_storage.save(relative_path, ContentFile(webp_bytes))
    url = default_storage.url(saved_path)
    if request is not None and url.startswith('/'):
        url = request.build_absolute_uri(url)

    profile = get_or_create_profile(user)
    old_storage_path = profile.avatar_storage_path

    profile.avatar_storage_path = saved_path
    profile.avatar_url = url
    profile.save(update_fields=['avatar_storage_path', 'avatar_url', 'updated_at'])

    if old_storage_path and old_storage_path != saved_path:
        transaction.on_commit(lambda: delete_avatar_storage_file(old_storage_path))

    return profile


@transaction.atomic
def remove_participant_avatar(*, user) -> ParticipantProfile:
    """Clear participant avatar fields and remove stored file."""
    profile = get_or_create_profile(user)
    old_storage_path = profile.avatar_storage_path

    if profile.avatar_url or profile.avatar_storage_path:
        profile.avatar_url = ''
        profile.avatar_storage_path = ''
        profile.save(update_fields=['avatar_storage_path', 'avatar_url', 'updated_at'])

    if old_storage_path:
        transaction.on_commit(lambda: delete_avatar_storage_file(old_storage_path))

    return profile
