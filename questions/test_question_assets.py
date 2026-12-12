import io
import shutil
import tempfile

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.test import override_settings
from PIL import Image
from rest_framework.test import APITestCase

from exams.models import AssessmentAssetSnapshot, Exam
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.models import Organization, OrganizationMember
from questions.models import ContentVisibility, Question, QuestionAsset, QuestionStimulus
from questions.services.authoring import create_manual_question, create_new_question_version
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

User = get_user_model()


def _make_png_bytes() -> bytes:
    buf = io.BytesIO()
    Image.new('RGB', (40, 40), color=(20, 80, 200)).save(buf, format='PNG')
    return buf.getvalue()


def _make_mp3_bytes() -> bytes:
    return b'ID3\x03\x00\x00\x00\x00\x00\x10' + (b'\xff\xfb\x90\x00' * 16)


def _make_pdf_bytes() -> bytes:
    return b'%PDF-1.4\n1 0 obj\n<<>>\nendobj\ntrailer\n<<>>\n%%EOF\n'


class QuestionAssetAndListeningTests(APITestCase):
    def setUp(self):
        self.temp_media = tempfile.mkdtemp(prefix='giras_test_assets_')
        self.media_override = override_settings(MEDIA_ROOT=self.temp_media)
        self.media_override.enable()

        self.author_group, _ = Group.objects.get_or_create(name='Author')
        self.reviewer_group, _ = Group.objects.get_or_create(name='Reviewer')
        self.participant_group, _ = Group.objects.get_or_create(name='Participant')

        self.author = User.objects.create_user(
            username='asset_author',
            email='asset_author@example.com',
            password='Password123!',
        )
        self.author.groups.add(self.author_group, self.reviewer_group)

        self.participant = User.objects.create_user(
            username='asset_student',
            email='asset_student@example.com',
            password='Password123!',
        )
        self.participant.groups.add(self.participant_group)

        self.other_participant = User.objects.create_user(
            username='asset_other',
            email='asset_other@example.com',
            password='Password123!',
        )
        self.other_participant.groups.add(self.participant_group)

        self.stimulus = QuestionStimulus.objects.create(
            title='Listening Part A Conversation',
            content='Dengarkan rekaman audio berikut dengan saksama.',
            created_by=self.author,
        )
        self.version = create_manual_question(
            {
                'question_text': 'What does the speaker imply about the schedule?',
                'question_type': Question.QuestionType.SINGLE_CHOICE,
                'difficulty': Question.Difficulty.MEDIUM,
                'stimulus_id': self.stimulus.id,
                'options': [
                    {'option_text': 'It was postponed', 'is_correct': True},
                    {'option_text': 'It was cancelled permanently', 'is_correct': False},
                ],
            },
            author=self.author,
        )

    def tearDown(self):
        self.media_override.disable()
        shutil.rmtree(self.temp_media, ignore_errors=True)

    def test_upload_audio_pdf_image_validation_and_branch_clone(self):
        self.client.force_authenticate(self.author)

        # 1. Valid MP3 upload on stimulus with max_plays=2
        mp3_file = SimpleUploadedFile('track1.mp3', _make_mp3_bytes(), content_type='audio/mpeg')
        res = self.client.post(
            '/api/questions/assets/',
            {
                'file': mp3_file,
                'asset_type': 'AUDIO',
                'stimulus_id': self.stimulus.id,
                'title': 'Audio Conversation 1',
                'max_plays': 2,
                'duration_seconds': 45,
                'rights_owner': 'GIRAS Studio',
                'license_type': 'Original',
            },
            format='multipart',
        )
        self.assertEqual(res.status_code, 201, res.data)
        self.assertEqual(res.data['asset_type'], 'AUDIO')
        self.assertEqual(res.data['max_plays'], 2)
        self.assertEqual(res.data['mime_type'], 'audio/mpeg')

        # 2. Valid PDF upload on question_version
        pdf_file = SimpleUploadedFile('passage.pdf', _make_pdf_bytes(), content_type='application/pdf')
        res_pdf = self.client.post(
            '/api/questions/assets/',
            {
                'file': pdf_file,
                'asset_type': 'DOCUMENT',
                'question_version_id': self.version.id,
                'title': 'Reference Sheet',
            },
            format='multipart',
        )
        self.assertEqual(res_pdf.status_code, 201, res_pdf.data)
        self.assertEqual(res_pdf.data['asset_type'], 'DOCUMENT')
        self.assertEqual(res_pdf.data['max_plays'], 0)

        # 3. Valid PNG auto-converted to WebP
        png_file = SimpleUploadedFile('diagram.png', _make_png_bytes(), content_type='image/png')
        res_img = self.client.post(
            '/api/questions/assets/',
            {
                'file': png_file,
                'question_version_id': self.version.id,
                'title': 'Diagram 1',
            },
            format='multipart',
        )
        self.assertEqual(res_img.status_code, 201, res_img.data)
        self.assertEqual(res_img.data['asset_type'], 'IMAGE')
        self.assertEqual(res_img.data['mime_type'], 'image/webp')

        # 4. Disguised fake audio must be rejected (400)
        fake_mp3 = SimpleUploadedFile('evil.mp3', b'not an audio file at all!!', content_type='audio/mpeg')
        res_fake = self.client.post(
            '/api/questions/assets/',
            {'file': fake_mp3, 'asset_type': 'AUDIO'},
            format='multipart',
        )
        self.assertEqual(res_fake.status_code, 400)

        # 5. Disguised fake PDF must be rejected (400)
        fake_pdf = SimpleUploadedFile('evil.pdf', b'<html>alert(1)</html>', content_type='application/pdf')
        res_fake_pdf = self.client.post(
            '/api/questions/assets/',
            {'file': fake_pdf, 'asset_type': 'DOCUMENT'},
            format='multipart',
        )
        self.assertEqual(res_fake_pdf.status_code, 400)

        # 6. Branching QuestionVersion clones attached assets (zero data loss)
        branched = create_new_question_version(self.version.question, source_version=self.version, author=self.author)
        self.assertEqual(branched.assets.count(), 2)
        self.assertEqual(
            set(branched.assets.values_list('asset_type', flat=True)),
            {'DOCUMENT', 'IMAGE'},
        )

    def test_audio_snapshot_immutability_and_server_enforced_max_plays(self):
        self.client.force_authenticate(self.author)

        mp3_file = SimpleUploadedFile('listening.mp3', _make_mp3_bytes(), content_type='audio/mpeg')
        upload_res = self.client.post(
            '/api/questions/assets/',
            {
                'file': mp3_file,
                'asset_type': 'AUDIO',
                'stimulus_id': self.stimulus.id,
                'title': 'TOEFL Preparation Listening Clip',
                'max_plays': 2,
                'duration_seconds': 30,
            },
            format='multipart',
        )
        self.assertEqual(upload_res.status_code, 201)

        item_audio = SimpleUploadedFile('q_clip.mp3', _make_mp3_bytes(), content_type='audio/mpeg')
        item_upload = self.client.post(
            '/api/questions/assets/',
            {
                'file': item_audio,
                'asset_type': 'AUDIO',
                'question_version_id': self.version.id,
                'title': 'Question Prompt Audio',
                'max_plays': 1,
            },
            format='multipart',
        )
        self.assertEqual(item_upload.status_code, 201)
        item_asset_id = item_upload.data['id']

        # Publish question version
        submit_version_for_review(self.version, actor=self.author)
        review_question_version(
            self.version,
            reviewer=self.author,
            decision='APPROVED',
            comments='OK',
        )
        publish_question_version(self.version, actor=self.author)

        # Cannot delete asset attached to published version
        del_res = self.client.delete(f'/api/questions/assets/{item_asset_id}/')
        self.assertEqual(del_res.status_code, 400)

        # Publish exam revision -> freezes stimulus & item assets
        exam = Exam.objects.create(
            title='TOEFL Listening Preparation Test',
            duration=30,
            is_active=True,
            is_free=True,
        )
        rev = create_draft_revision(exam, created_by=self.author)
        publish_assessment_revision(rev, item_specs=[self.version])

        snapshots = list(AssessmentAssetSnapshot.objects.filter(revision=rev))
        self.assertEqual(len(snapshots), 2)

        # Immutable snapshot guard
        with self.assertRaises(DjangoValidationError):
            snapshots[0].title_snapshot = 'Tampered'
            snapshots[0].save()

        # Start attempt as participant
        self.client.force_authenticate(self.participant)
        start_res = self.client.post(f'/api/attempts/exams/{exam.id}/start/', {}, format='json')
        self.assertEqual(start_res.status_code, 201)
        attempt_id = start_res.data['id']

        # Fetch attempt questions -> verify assets present with play counts
        q_res = self.client.get(f'/api/attempts/{attempt_id}/questions/')
        self.assertEqual(q_res.status_code, 200)
        q_data = q_res.data[0]
        self.assertEqual(len(q_data['stimulus']['assets']), 1)
        self.assertEqual(len(q_data['assets']), 1)

        stim_asset = q_data['stimulus']['assets'][0]
        self.assertEqual(stim_asset['max_plays'], 2)
        self.assertEqual(stim_asset['play_count'], 0)
        self.assertEqual(stim_asset['remaining_plays'], 2)
        self.assertTrue(stim_asset['can_play'])

        # Play 1 -> OK
        p1 = self.client.post(f'/api/attempts/{attempt_id}/assets/{stim_asset["id"]}/play/')
        self.assertEqual(p1.status_code, 200)
        self.assertEqual(p1.data['play_count'], 1)
        self.assertEqual(p1.data['remaining_plays'], 1)
        self.assertTrue(p1.data['can_play'])

        # Play 2 -> OK (exhausted)
        p2 = self.client.post(f'/api/attempts/{attempt_id}/assets/{stim_asset["id"]}/play/')
        self.assertEqual(p2.status_code, 200)
        self.assertEqual(p2.data['play_count'], 2)
        self.assertEqual(p2.data['remaining_plays'], 0)
        self.assertFalse(p2.data['can_play'])

        # Play 3 -> Blocked 409 Conflict
        p3 = self.client.post(f'/api/attempts/{attempt_id}/assets/{stim_asset["id"]}/play/')
        self.assertEqual(p3.status_code, 409)
        self.assertEqual(p3.data['remaining_plays'], 0)
        self.assertFalse(p3.data['can_play'])

        # Other user cannot trigger play on this attempt (403 IDOR guard)
        self.client.force_authenticate(self.other_participant)
        idor_res = self.client.post(f'/api/attempts/{attempt_id}/assets/{stim_asset["id"]}/play/')
        self.assertEqual(idor_res.status_code, 403)

    def test_org_asset_tenant_isolation(self):
        org_a = Organization.objects.create(
            code='LPK-A',
            name='LPK Bahasa A',
            slug='lpk-bahasa-a',
            org_type='COURSE',
        )
        org_b = Organization.objects.create(
            code='LPK-B',
            name='LPK Bahasa B',
            slug='lpk-bahasa-b',
            org_type='COURSE',
        )

        trainer_a = User.objects.create_user(username='trainer_a', password='Password123!')
        trainer_b = User.objects.create_user(username='trainer_b', password='Password123!')
        OrganizationMember.objects.create(organization=org_a, user=trainer_a, role=OrganizationMember.Role.TRAINER)
        OrganizationMember.objects.create(organization=org_b, user=trainer_b, role=OrganizationMember.Role.TRAINER)

        stim_b = QuestionStimulus.objects.create(
            title='Stimulus B',
            organization=org_b,
            visibility=ContentVisibility.ORG_PRIVATE,
            created_by=trainer_b,
        )

        self.client.force_authenticate(trainer_a)
        # Trainer A cannot attach asset to Org B's stimulus (403)
        bad_file = SimpleUploadedFile('clip.mp3', _make_mp3_bytes(), content_type='audio/mpeg')
        cross_res = self.client.post(
            f'/api/organizations/{org_a.id}/assets/',
            {'file': bad_file, 'asset_type': 'AUDIO', 'stimulus_id': stim_b.id},
            format='multipart',
        )
        self.assertEqual(cross_res.status_code, 403)

        # Trainer A uploads own org asset -> OK
        ok_file = SimpleUploadedFile('clip_a.mp3', _make_mp3_bytes(), content_type='audio/mpeg')
        ok_res = self.client.post(
            f'/api/organizations/{org_a.id}/assets/',
            {'file': ok_file, 'asset_type': 'AUDIO', 'title': 'Audio A', 'max_plays': 3},
            format='multipart',
        )
        self.assertEqual(ok_res.status_code, 201)
        asset_a_id = ok_res.data['id']
        self.assertEqual(ok_res.data['organization'], org_a.id)

        # Trainer B cannot view/patch/delete Org A's asset
        self.client.force_authenticate(trainer_b)
        self.assertEqual(self.client.get(f'/api/organizations/{org_b.id}/assets/{asset_a_id}/').status_code, 404)
        self.assertEqual(self.client.get(f'/api/organizations/{org_a.id}/assets/{asset_a_id}/').status_code, 403)
        self.assertTrue(QuestionAsset.objects.filter(pk=asset_a_id).exists())
