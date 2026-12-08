import io
import tempfile

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image
from rest_framework.test import APIClient, APITestCase

from config.permissions import (
    ROLE_AUTHOR,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)

User = get_user_model()


class QuestionMediaUploadTests(APITestCase):
    def setUp(self):
        ensure_default_roles()
        self.author = User.objects.create_user(username='media_author', password='password123')
        assign_role(self.author, ROLE_AUTHOR)

        self.participant = User.objects.create_user(username='media_peserta', password='password123')
        assign_role(self.participant, ROLE_PARTICIPANT)

        self.author_client = APIClient()
        self.author_client.force_authenticate(user=self.author)
        self.participant_client = APIClient()
        self.participant_client.force_authenticate(user=self.participant)

    def test_upload_png_converts_and_resizes_to_webp(self):
        with tempfile.TemporaryDirectory() as tmpdir, override_settings(MEDIA_ROOT=tmpdir):
            img = Image.new('RGB', (1600, 900), color=(29, 78, 216))
            buf = io.BytesIO()
            img.save(buf, format='PNG')
            upload = SimpleUploadedFile('diagram.png', buf.getvalue(), content_type='image/png')

            # Participant forbidden
            denied = self.participant_client.post(
                '/api/questions/media/upload/',
                data={'file': upload},
                format='multipart',
            )
            self.assertEqual(denied.status_code, 403)

            upload2 = SimpleUploadedFile('diagram.png', buf.getvalue(), content_type='image/png')
            res = self.author_client.post(
                '/api/questions/media/upload/',
                data={'file': upload2},
                format='multipart',
            )
            self.assertEqual(res.status_code, 201)
            self.assertEqual(res.data['format'], 'WEBP')
            self.assertEqual(res.data['width'], 1280)
            self.assertEqual(res.data['height'], 720)
            self.assertTrue(res.data['path'].endswith('.webp'))
            self.assertIn('/media/questions/', res.data['url'])

            # Reject non-image upload
            bad = SimpleUploadedFile('evil.txt', b'not an image', content_type='text/plain')
            bad_res = self.author_client.post(
                '/api/questions/media/upload/',
                data={'file': bad},
                format='multipart',
            )
            self.assertEqual(bad_res.status_code, 400)
