import io
import os
import stat
import tempfile
from urllib.parse import urlparse

from django.conf import settings
from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image
from rest_framework.test import APITestCase

from accounts.models import ParticipantProfile
from questions.models import Question
from questions.services.authoring import create_manual_question

User = get_user_model()


def _make_png_bytes(size: tuple[int, int] = (200, 120)) -> bytes:
    buf = io.BytesIO()
    Image.new('RGB', size, color=(40, 110, 210)).save(buf, format='PNG')
    return buf.getvalue()


def _make_mp3_bytes() -> bytes:
    return b'ID3\x03\x00\x00\x00\x00\x00\x10' + (b'\xff\xfb\x90\x00' * 16)


def _make_pdf_bytes() -> bytes:
    return b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n'


class ProductionMediaConfigAndServingTests(APITestCase):
    def setUp(self):
        self.temp_media = tempfile.TemporaryDirectory(prefix='giras_prod_media_')
        self.addCleanup(self.temp_media.cleanup)

        self.author_group, _ = Group.objects.get_or_create(name='Author')
        self.author = User.objects.create_user(
            username='media_prod_author',
            email='media_prod_author@example.com',
            password='StrongPassword123!',
        )
        self.author.groups.add(self.author_group)
        ParticipantProfile.objects.create(user=self.author, full_name='Author Media Test')

        self.version = create_manual_question(
            {
                'question_text': 'Simak audio berikut dengan saksama.',
                'question_type': Question.QuestionType.SINGLE_CHOICE,
                'options': [
                    {'option_text': 'Pilihan A', 'is_correct': True, 'order': 1},
                    {'option_text': 'Pilihan B', 'is_correct': False, 'order': 2},
                ],
            },
            author=self.author,
        )

    def test_upload_permissions_settings_allow_nginx_read_access(self):
        self.assertEqual(settings.FILE_UPLOAD_PERMISSIONS, 0o644)
        self.assertEqual(settings.FILE_UPLOAD_DIRECTORY_PERMISSIONS, 0o755)

    def test_avatar_question_image_audio_and_pdf_under_debug_false(self):
        self.client.force_authenticate(self.author)
        proxy_headers = {
            'HTTP_HOST': 'tryout.giras.id',
            'HTTP_X_FORWARDED_PROTO': 'https',
        }

        with override_settings(
            DEBUG=False,
            SERVE_MEDIA=False,
            SECURE_SSL_REDIRECT=True,
            SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https'),
            ALLOWED_HOSTS=['testserver', 'tryout.giras.id'],
            MEDIA_ROOT=self.temp_media.name,
        ):
            # 1. Avatar upload -> HTTPS URL + world-readable 0o644 file on disk
            avatar_file = SimpleUploadedFile(
                'avatar.png',
                _make_png_bytes((400, 300)),
                content_type='image/png',
            )
            with self.captureOnCommitCallbacks(execute=True):
                avatar_res = self.client.post(
                    '/api/auth/me/avatar/',
                    {'file': avatar_file},
                    format='multipart',
                    **proxy_headers,
                )
            self.assertEqual(avatar_res.status_code, 200, avatar_res.content)
            avatar_url = avatar_res.data['profile']['avatar_url']
            self.assertTrue(avatar_url.startswith('https://tryout.giras.id/media/avatars/'))
            self.assertTrue(avatar_url.endswith('.webp'))

            # 2. Question WebP image upload -> HTTPS URL + readable file
            img_file = SimpleUploadedFile(
                'diagram.png',
                _make_png_bytes((320, 240)),
                content_type='image/png',
            )
            img_res = self.client.post(
                '/api/questions/media/upload/',
                {'file': img_file},
                format='multipart',
                **proxy_headers,
            )
            self.assertEqual(img_res.status_code, 201, img_res.content)
            img_url = img_res.data['url']
            self.assertTrue(img_url.startswith('https://tryout.giras.id/media/questions/'))
            self.assertTrue(img_url.endswith('.webp'))

            # 3. Listening audio (MP3) upload -> HTTPS URL + readable file
            audio_file = SimpleUploadedFile(
                'listening_part1.mp3',
                _make_mp3_bytes(),
                content_type='audio/mpeg',
            )
            audio_res = self.client.post(
                '/api/questions/assets/',
                {
                    'file': audio_file,
                    'asset_type': 'AUDIO',
                    'title': 'Listening Section 1',
                    'max_plays': 2,
                    'question_version': self.version.id,
                },
                format='multipart',
                **proxy_headers,
            )
            self.assertEqual(audio_res.status_code, 201, audio_res.content)
            audio_url = audio_res.data['file_url']
            self.assertTrue(
                audio_url.startswith('https://tryout.giras.id/media/questions/assets/audio/')
            )
            self.assertTrue(audio_url.endswith('.mp3'))

            # 4. PDF attachment upload -> HTTPS URL + readable file
            pdf_file = SimpleUploadedFile(
                'lampiran.pdf',
                _make_pdf_bytes(),
                content_type='application/pdf',
            )
            pdf_res = self.client.post(
                '/api/questions/assets/',
                {
                    'file': pdf_file,
                    'asset_type': 'DOCUMENT',
                    'title': 'Lampiran Tabel',
                    'question_version': self.version.id,
                },
                format='multipart',
                **proxy_headers,
            )
            self.assertEqual(pdf_res.status_code, 201, pdf_res.content)
            pdf_url = pdf_res.data['file_url']
            self.assertTrue(
                pdf_url.startswith('https://tryout.giras.id/media/questions/assets/documents/')
            )
            self.assertTrue(pdf_url.endswith('.pdf'))

            # Verify all files exist on disk with world-readable (other-read) permission for Nginx
            uploaded_paths = [
                urlparse(avatar_url).path,
                urlparse(img_url).path,
                urlparse(audio_url).path,
                urlparse(pdf_url).path,
            ]
            for media_path in uploaded_paths:
                rel_path = media_path.removeprefix('/media/')
                disk_path = os.path.join(self.temp_media.name, rel_path)
                self.assertTrue(os.path.isfile(disk_path), f'Missing media file: {disk_path}')
                mode = stat.S_IMODE(os.stat(disk_path).st_mode)
                self.assertTrue(
                    bool(mode & stat.S_IROTH),
                    f'Expected world-readable file for Nginx, got {oct(mode)} on {disk_path}',
                )

                # When SERVE_MEDIA=False (production behind Nginx), Django must NOT serve /media/
                blocked = self.client.get(media_path, **proxy_headers)
                self.assertEqual(blocked.status_code, 404)

        # When standalone SERVE_MEDIA=True under DEBUG=False, Django serves all media types cleanly
        with override_settings(
            DEBUG=False,
            SERVE_MEDIA=True,
            SECURE_SSL_REDIRECT=True,
            SECURE_PROXY_SSL_HEADER=('HTTP_X_FORWARDED_PROTO', 'https'),
            ALLOWED_HOSTS=['testserver', 'tryout.giras.id'],
            MEDIA_ROOT=self.temp_media.name,
        ):
            for media_path in uploaded_paths:
                resp = self.client.get(media_path, **proxy_headers)
                self.assertEqual(resp.status_code, 200, f'Failed to serve {media_path}')
                body = b''.join(resp.streaming_content)
                self.assertGreater(len(body), 0)

            missing = self.client.get('/media/avatars/does-not-exist.webp', **proxy_headers)
            self.assertEqual(missing.status_code, 404)
