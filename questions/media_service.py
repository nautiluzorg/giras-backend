"""Image upload & automatic WebP compression service for questions and stimuli."""

from __future__ import annotations

import io
import uuid

from django.core.files.base import ContentFile
from django.core.files.storage import default_storage
from django.utils import timezone
from PIL import Image, ImageOps, UnidentifiedImageError
from rest_framework.exceptions import ValidationError

MAX_UPLOAD_BYTES = 5 * 1024 * 1024  # 5 MB
MAX_IMAGE_WIDTH = 1280
WEBP_QUALITY = 82


def upload_question_image_as_webp(*, uploaded_file, request=None) -> dict:
    if uploaded_file is None:
        raise ValidationError({'file': 'File gambar wajib diunggah.'})

    if getattr(uploaded_file, 'size', 0) > MAX_UPLOAD_BYTES:
        raise ValidationError({'file': 'Ukuran gambar maksimal 5 MB.'})

    raw_bytes = uploaded_file.read()
    if not raw_bytes:
        raise ValidationError({'file': 'File gambar kosong.'})
    if len(raw_bytes) > MAX_UPLOAD_BYTES:
        raise ValidationError({'file': 'Ukuran gambar maksimal 5 MB.'})

    try:
        with Image.open(io.BytesIO(raw_bytes)) as img:
            img = ImageOps.exif_transpose(img)
            if img.mode not in ('RGB', 'RGBA'):
                img = img.convert('RGBA' if 'A' in img.getbands() else 'RGB')
            if img.width > MAX_IMAGE_WIDTH:
                ratio = MAX_IMAGE_WIDTH / img.width
                new_height = max(1, int(img.height * ratio))
                img = img.resize((MAX_IMAGE_WIDTH, new_height), Image.Resampling.LANCZOS)

            width, height = img.size
            output = io.BytesIO()
            img.save(output, format='WEBP', quality=WEBP_QUALITY, method=6)
            webp_bytes = output.getvalue()
    except (UnidentifiedImageError, OSError) as exc:
        raise ValidationError(
            {'file': 'File bukan gambar valid (dukung PNG, JPG, JPEG, WEBP, GIF).'}
        ) from exc

    now = timezone.localtime()
    relative_path = f'questions/{now.year:04d}/{now.month:02d}/{uuid.uuid4().hex}.webp'
    saved_path = default_storage.save(relative_path, ContentFile(webp_bytes))
    url = default_storage.url(saved_path)
    if request is not None and url.startswith('/'):
        url = request.build_absolute_uri(url)

    return {
        'url': url,
        'path': saved_path,
        'width': width,
        'height': height,
        'size_bytes': len(webp_bytes),
        'format': 'WEBP',
    }
