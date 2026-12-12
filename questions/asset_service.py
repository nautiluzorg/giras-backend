"""Multi-media asset upload, magic-byte validation, and tenant-safe management for QuestionAsset."""

from __future__ import annotations

import io
import os
import uuid

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.db import transaction
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework.exceptions import PermissionDenied, ValidationError

from questions.models import ContentVisibility, QuestionAsset, QuestionStimulus, QuestionVersion
from questions.services.authoring import EDITABLE_WORKFLOW_STATUSES

MAX_IMAGE_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_AUDIO_BYTES = 15 * 1024 * 1024  # 15 MB
MAX_DOCUMENT_BYTES = 10 * 1024 * 1024  # 10 MB
MAX_IMAGE_WIDTH = 1280
WEBP_QUALITY = 82

AUDIO_EXT_MIME = {
    '.mp3': 'audio/mpeg',
    '.ogg': 'audio/ogg',
    '.wav': 'audio/wav',
    '.m4a': 'audio/mp4',
    '.webm': 'audio/webm',
}

DOCUMENT_EXT_MIME = {
    '.pdf': 'application/pdf',
}


def _detect_audio_format(raw_bytes: bytes, ext: str) -> tuple[str, str]:
    """Validate audio magic headers to prevent disguised non-audio uploads."""
    if len(raw_bytes) < 12:
        raise ValidationError({'file': 'File audio terlalu kecil atau rusak.'})

    head = raw_bytes[:16]
    # MP3: ID3 tag or MPEG audio frame sync (0xFFE0 mask)
    is_mp3 = head.startswith(b'ID3') or (head[0] == 0xFF and (head[1] & 0xE0) == 0xE0)
    # OGG: OggS
    is_ogg = head.startswith(b'OggS')
    # WAV: RIFF....WAVE
    is_wav = head.startswith(b'RIFF') and head[8:12] == b'WAVE'
    # M4A / MP4 audio: ....ftyp
    is_m4a = head[4:8] == b'ftyp'
    # WebM / Matroska EBML header
    is_webm = head.startswith(b'\x1a\x45\xdf\xa3')

    if ext == '.mp3' and is_mp3:
        return '.mp3', 'audio/mpeg'
    if ext == '.ogg' and is_ogg:
        return '.ogg', 'audio/ogg'
    if ext == '.wav' and is_wav:
        return '.wav', 'audio/wav'
    if ext == '.m4a' and is_m4a:
        return '.m4a', 'audio/mp4'
    if ext == '.webm' and is_webm:
        return '.webm', 'audio/webm'

    # Fallback: allow valid magic signature even if extension omitted/uppercased
    if is_mp3:
        return '.mp3', 'audio/mpeg'
    if is_ogg:
        return '.ogg', 'audio/ogg'
    if is_wav:
        return '.wav', 'audio/wav'
    if is_m4a:
        return '.m4a', 'audio/mp4'
    if is_webm:
        return '.webm', 'audio/webm'

    raise ValidationError(
        {'file': 'File bukan audio valid (dukung MP3, OGG, WAV, M4A, atau WebM).'}
    )


def _validate_pdf_bytes(raw_bytes: bytes) -> tuple[str, str]:
    if not raw_bytes.startswith(b'%PDF-'):
        raise ValidationError({'file': 'File dokumen harus berupa PDF yang valid.'})
    return '.pdf', 'application/pdf'


def _process_image_bytes(raw_bytes: bytes) -> tuple[bytes, str, str]:
    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode not in ('RGB', 'RGBA'):
                img = img.convert('RGBA' if 'A' in img.getbands() else 'RGB')
            if img.width > MAX_IMAGE_WIDTH:
                ratio = MAX_IMAGE_WIDTH / img.width
                new_height = max(1, int(img.height * ratio))
                img = img.resize((MAX_IMAGE_WIDTH, new_height), Image.Resampling.LANCZOS)

            output = io.BytesIO()
            img.save(output, format='WEBP', quality=WEBP_QUALITY, method=6)
            return output.getvalue(), '.webp', 'image/webp'
    except (UnidentifiedImageError, OSError) as exc:
        raise ValidationError(
            {'file': 'File bukan gambar valid (dukung PNG, JPG, JPEG, WEBP, GIF).'}
        ) from exc


def _infer_asset_type(uploaded_file, explicit_type: str | None) -> str:
    if explicit_type:
        normalized = str(explicit_type).strip().upper()
        if normalized not in QuestionAsset.AssetType.values:
            raise ValidationError(
                {'asset_type': f'asset_type tidak valid. Pilihan: {", ".join(QuestionAsset.AssetType.values)}.'}
            )
        return normalized

    filename = (getattr(uploaded_file, 'name', '') or '').lower()
    ext = os.path.splitext(filename)[1]
    content_type = (getattr(uploaded_file, 'content_type', '') or '').lower()
    if ext in AUDIO_EXT_MIME or content_type.startswith('audio/'):
        return QuestionAsset.AssetType.AUDIO
    if ext in DOCUMENT_EXT_MIME or content_type == 'application/pdf':
        return QuestionAsset.AssetType.DOCUMENT
    return QuestionAsset.AssetType.IMAGE


def _validate_asset_targets(
    *,
    question_version: QuestionVersion | None,
    stimulus: QuestionStimulus | None,
    organization=None,
) -> None:
    if question_version is not None:
        if organization is not None and question_version.question.organization_id != organization.id:
            raise PermissionDenied('QuestionVersion tidak dimiliki oleh organisasi ini.')
        if question_version.workflow_status not in EDITABLE_WORKFLOW_STATUSES:
            raise ValidationError(
                {
                    'question_version': (
                        f'Aset tidak dapat ditambahkan ke QuestionVersion berstatus '
                        f'{question_version.workflow_status}. Buat versi baru terlebih dahulu.'
                    )
                }
            )
    if stimulus is not None and organization is not None and stimulus.organization_id != organization.id:
        raise PermissionDenied('QuestionStimulus tidak dimiliki oleh organisasi ini.')


@transaction.atomic
def upload_question_asset(
    *,
    uploaded_file,
    asset_type: str | None = None,
    title: str = '',
    max_plays: int = 0,
    duration_seconds: int | None = None,
    display_order: int = 1,
    rights_owner: str = '',
    license_type: str = '',
    question_version: QuestionVersion | None = None,
    stimulus: QuestionStimulus | None = None,
    organization=None,
    uploaded_by=None,
    request=None,
) -> QuestionAsset:
    if uploaded_file is None:
        raise ValidationError({'file': 'File wajib diunggah.'})

    resolved_type = _infer_asset_type(uploaded_file, asset_type)
    _validate_asset_targets(
        question_version=question_version,
        stimulus=stimulus,
        organization=organization,
    )

    if max_plays < 0:
        raise ValidationError({'max_plays': 'max_plays tidak boleh negatif.'})
    if duration_seconds is not None and duration_seconds < 0:
        raise ValidationError({'duration_seconds': 'duration_seconds tidak boleh negatif.'})
    if display_order < 1:
        raise ValidationError({'display_order': 'display_order minimal 1.'})

    max_limit = {
        QuestionAsset.AssetType.IMAGE: MAX_IMAGE_BYTES,
        QuestionAsset.AssetType.AUDIO: MAX_AUDIO_BYTES,
        QuestionAsset.AssetType.DOCUMENT: MAX_DOCUMENT_BYTES,
    }[resolved_type]

    if getattr(uploaded_file, 'size', 0) > max_limit:
        raise ValidationError(
            {'file': f'Ukuran file maksimal {max_limit // (1024 * 1024)} MB untuk tipe {resolved_type}.'}
        )

    raw_bytes = uploaded_file.read()
    if not raw_bytes:
        raise ValidationError({'file': 'File yang diunggah kosong.'})
    if len(raw_bytes) > max_limit:
        raise ValidationError(
            {'file': f'Ukuran file maksimal {max_limit // (1024 * 1024)} MB untuk tipe {resolved_type}.'}
        )

    filename = (getattr(uploaded_file, 'name', '') or '').lower()
    ext = os.path.splitext(filename)[1]

    if resolved_type == QuestionAsset.AssetType.IMAGE:
        payload_bytes, saved_ext, mime_type = _process_image_bytes(raw_bytes)
        folder = 'questions/assets/images'
    elif resolved_type == QuestionAsset.AssetType.AUDIO:
        saved_ext, mime_type = _detect_audio_format(raw_bytes, ext)
        payload_bytes = raw_bytes
        folder = 'questions/assets/audio'
    else:
        saved_ext, mime_type = _validate_pdf_bytes(raw_bytes)
        payload_bytes = raw_bytes
        folder = 'questions/assets/documents'

    now = timezone.localtime()
    relative_path = f'{folder}/{now.year:04d}/{now.month:02d}/{uuid.uuid4().hex}{saved_ext}'
    saved_path = default_storage.save(relative_path, ContentFile(payload_bytes))
    url = default_storage.url(saved_path)
    if request is not None and url.startswith('/'):
        url = request.build_absolute_uri(url)

    resolved_org = organization
    if resolved_org is None and question_version is not None:
        resolved_org = question_version.question.organization
    elif resolved_org is None and stimulus is not None:
        resolved_org = stimulus.organization

    visibility = (
        ContentVisibility.ORG_PRIVATE
        if resolved_org is not None
        else ContentVisibility.PLATFORM_PUBLIC
    )

    return QuestionAsset.objects.create(
        organization=resolved_org,
        visibility=visibility,
        stimulus=stimulus,
        question_version=question_version,
        asset_type=resolved_type,
        title=(title or '').strip()[:200],
        file_url=url,
        storage_path=saved_path,
        mime_type=mime_type,
        file_size_bytes=len(payload_bytes),
        duration_seconds=duration_seconds,
        max_plays=max_plays if resolved_type == QuestionAsset.AssetType.AUDIO else 0,
        display_order=display_order,
        rights_owner=(rights_owner or '').strip()[:200],
        license_type=(license_type or '').strip()[:100],
        uploaded_by=uploaded_by,
    )


@transaction.atomic
def update_question_asset(asset: QuestionAsset, payload: dict, *, organization=None) -> QuestionAsset:
    if organization is not None and asset.organization_id != organization.id:
        raise PermissionDenied('Aset tidak dimiliki oleh organisasi ini.')
    if asset.question_version_id and asset.question_version.workflow_status not in EDITABLE_WORKFLOW_STATUSES:
        raise ValidationError(
            {'detail': 'Aset pada QuestionVersion yang sudah disetujui/dipublish tidak dapat diubah.'}
        )

    for field in ('title', 'rights_owner', 'license_type'):
        if field in payload:
            setattr(asset, field, (payload[field] or '').strip())
    if 'display_order' in payload and payload['display_order'] is not None:
        asset.display_order = max(1, int(payload['display_order']))
    if 'duration_seconds' in payload:
        asset.duration_seconds = payload['duration_seconds']
    if 'max_plays' in payload and payload['max_plays'] is not None:
        if asset.asset_type == QuestionAsset.AssetType.AUDIO:
            asset.max_plays = max(0, int(payload['max_plays']))
        else:
            asset.max_plays = 0

    asset.save()
    return asset


@transaction.atomic
def delete_question_asset(asset: QuestionAsset, *, organization=None) -> None:
    if organization is not None and asset.organization_id != organization.id:
        raise PermissionDenied('Aset tidak dimiliki oleh organisasi ini.')
    if asset.question_version_id and asset.question_version.workflow_status not in EDITABLE_WORKFLOW_STATUSES:
        raise ValidationError(
            {'detail': 'Aset pada QuestionVersion yang sudah disetujui/dipublish tidak dapat dihapus.'}
        )
    if asset.assessment_snapshots.exists():
        raise ValidationError(
            {'detail': 'Aset sudah dibekukan pada AssessmentRevision dan tidak dapat dihapus.'}
        )
    asset.delete()
