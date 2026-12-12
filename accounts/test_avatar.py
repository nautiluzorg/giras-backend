import io
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.storage import default_storage
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image
from rest_framework.test import APITestCase

from accounts.models import ParticipantProfile

User = get_user_model()


def _make_image_bytes(fmt: str = 'PNG', size: tuple[int, int] = (800, 500), color=(30, 80, 180)) -> bytes:
    img = Image.new('RGB', size, color=color)
    buf = io.BytesIO()
    img.save(buf, format=fmt)
    return buf.getvalue()


class ParticipantAvatarAPITests(APITestCase):
    def setUp(self):
        self.temp_media = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp_media.cleanup)
        self.media_override = override_settings(MEDIA_ROOT=self.temp_media.name)
        self.media_override.enable()
        self.addCleanup(self.media_override.disable)

        self.user = User.objects.create_user(
            username='avatar_peserta',
            email='avatar@example.com',
            password='StrongPassword123!',
        )
        ParticipantProfile.objects.create(user=self.user, full_name='Peserta Foto')

    def test_upload_replace_export_and_delete_avatar(self):
        # Unauthenticated rejected
        unauth_resp = self.client.post('/api/auth/me/avatar/', {}, format='multipart')
        self.assertEqual(unauth_resp.status_code, 401)

        self.client.force_authenticate(self.user)

        # 1. Upload valid PNG (800x500) -> cropped 400x400 WebP
        png_file = SimpleUploadedFile(
            'photo.png',
            _make_image_bytes('PNG', (800, 500)),
            content_type='image/png',
        )
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post('/api/auth/me/avatar/', {'file': png_file}, format='multipart')

        self.assertEqual(resp.status_code, 200, resp.content)
        avatar_url_1 = resp.data['profile']['avatar_url']
        self.assertTrue(avatar_url_1.endswith('.webp'))

        profile = ParticipantProfile.objects.get(user=self.user)
        path_1 = profile.avatar_storage_path
        self.assertTrue(path_1.startswith('avatars/'))
        self.assertTrue(default_storage.exists(path_1))

        # Verify dimensions are 400x400 WebP
        with default_storage.open(path_1, 'rb') as stored:
            with Image.open(stored) as saved_img:
                self.assertEqual(saved_img.format, 'WEBP')
                self.assertEqual(saved_img.size, (400, 400))

        # GET /api/auth/me/ returns avatar_url
        me_resp = self.client.get('/api/auth/me/')
        self.assertEqual(me_resp.status_code, 200)
        self.assertEqual(me_resp.data['profile']['avatar_url'], avatar_url_1)

        # UU PDP export includes avatar_url
        export_resp = self.client.get('/api/auth/me/export-data/')
        self.assertEqual(export_resp.status_code, 200)
        self.assertEqual(export_resp.data['profile']['avatar_url'], avatar_url_1)

        # 2. Replace with JPEG -> old file deleted on commit
        jpg_file = SimpleUploadedFile(
            'photo2.jpg',
            _make_image_bytes('JPEG', (600, 600), color=(200, 40, 40)),
            content_type='image/jpeg',
        )
        with self.captureOnCommitCallbacks(execute=True):
            resp2 = self.client.post('/api/auth/me/avatar/', {'file': jpg_file}, format='multipart')

        self.assertEqual(resp2.status_code, 200)
        profile.refresh_from_db()
        path_2 = profile.avatar_storage_path
        self.assertNotEqual(path_1, path_2)
        self.assertFalse(default_storage.exists(path_1))
        self.assertTrue(default_storage.exists(path_2))

        # 3. Delete avatar -> cleared & removed from storage
        with self.captureOnCommitCallbacks(execute=True):
            del_resp = self.client.delete('/api/auth/me/avatar/')

        self.assertEqual(del_resp.status_code, 200)
        self.assertEqual(del_resp.data['profile']['avatar_url'], '')
        profile.refresh_from_db()
        self.assertEqual(profile.avatar_storage_path, '')
        self.assertFalse(default_storage.exists(path_2))

    def test_upload_validation_rejects_invalid_gif_and_oversized_files(self):
        self.client.force_authenticate(self.user)

        # Missing file
        resp_empty = self.client.post('/api/auth/me/avatar/', {}, format='multipart')
        self.assertEqual(resp_empty.status_code, 400)

        # Fake non-image bytes
        bad_file = SimpleUploadedFile('evil.png', b'not-an-image-at-all', content_type='image/png')
        resp_bad = self.client.post('/api/auth/me/avatar/', {'file': bad_file}, format='multipart')
        self.assertEqual(resp_bad.status_code, 400)

        # GIF disallowed
        gif_file = SimpleUploadedFile(
            'anim.gif',
            _make_image_bytes('GIF', (100, 100)),
            content_type='image/gif',
        )
        resp_gif = self.client.post('/api/auth/me/avatar/', {'file': gif_file}, format='multipart')
        self.assertEqual(resp_gif.status_code, 400)

        # Oversized > 2MB
        big_file = SimpleUploadedFile(
            'huge.png',
            b'0' * (2 * 1024 * 1024 + 10),
            content_type='image/png',
        )
        resp_big = self.client.post('/api/auth/me/avatar/', {'file': big_file}, format='multipart')
        self.assertEqual(resp_big.status_code, 400)

    def test_deactivate_account_anonymizes_and_deletes_avatar_file(self):
        self.client.force_authenticate(self.user)
        png_file = SimpleUploadedFile(
            'pdp.png',
            _make_image_bytes('PNG', (300, 300)),
            content_type='image/png',
        )
        with self.captureOnCommitCallbacks(execute=True):
            resp = self.client.post('/api/auth/me/avatar/', {'file': png_file}, format='multipart')
        self.assertEqual(resp.status_code, 200)

        profile = ParticipantProfile.objects.get(user=self.user)
        stored_path = profile.avatar_storage_path
        self.assertTrue(default_storage.exists(stored_path))

        with self.captureOnCommitCallbacks(execute=True):
            deact_resp = self.client.post(
                '/api/auth/deactivate-account/',
                {'password': 'StrongPassword123!'},
                format='json',
            )
        self.assertEqual(deact_resp.status_code, 200)
        profile.refresh_from_db()
        self.assertEqual(profile.avatar_url, '')
        self.assertEqual(profile.avatar_storage_path, '')
        self.assertFalse(default_storage.exists(stored_path))
