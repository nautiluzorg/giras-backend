import re

from django.contrib.auth import get_user_model
from django.core import mail
from django.test import TestCase
from rest_framework.test import APIClient

from config.permissions import ROLE_PARTICIPANT
from questions.models import AssessmentCategory, EducationLevel

User = get_user_model()


class PublicAuthLifecycleTests(TestCase):
    def setUp(self):
        self.client = APIClient()

    def test_register_requires_privacy_consent_and_assigns_participant_role(self):
        rejected = self.client.post(
            '/api/auth/register/',
            data={
                'full_name': 'Budi Santoso',
                'email': 'budi@example.com',
                'password': 'StrongPassword123!',
                'privacy_consent': False,
            },
            format='json',
        )
        self.assertEqual(rejected.status_code, 400)

        created = self.client.post(
            '/api/auth/register/',
            data={
                'full_name': 'Budi Santoso',
                'email': 'budi@example.com',
                'password': 'StrongPassword123!',
                'target_assessment': 'CPNS',
                'province': 'Jawa Barat',
                'city': 'Bandung',
                'privacy_consent': True,
            },
            format='json',
        )
        self.assertEqual(created.status_code, 201)
        self.assertIn('access', created.data)
        self.assertIn('refresh', created.data)
        self.assertEqual(created.data['user']['roles'], [ROLE_PARTICIPANT])
        self.assertEqual(created.data['user']['profile']['full_name'], 'Budi Santoso')
        self.assertFalse(created.data['user']['profile']['email_verified'])
        self.assertIsNotNone(created.data['user']['profile']['privacy_consent_accepted_at'])
        self.assertEqual(len(mail.outbox), 1)

        # Extract uid & token from verification email and verify email
        match = re.search(r'uid=([^&\s]+)&token=([^\s]+)', mail.outbox[0].body)
        self.assertIsNotNone(match)
        uid, token = match.group(1), match.group(2)

        verify_res = self.client.post(
            '/api/auth/verify-email/',
            data={'uid': uid, 'token': token},
            format='json',
        )
        self.assertEqual(verify_res.status_code, 200)
        self.assertTrue(verify_res.data['user']['profile']['email_verified'])

        # Login using EMAIL address (flexible login!)
        email_login = self.client.post(
            '/api/auth/token/',
            data={'username': 'budi@example.com', 'password': 'StrongPassword123!'},
            format='json',
        )
        self.assertEqual(email_login.status_code, 200)
        access = email_login.data['access']

        # Update own profile via PATCH /api/auth/me/
        auth_client = APIClient()
        auth_client.credentials(HTTP_AUTHORIZATION=f'Bearer {access}')
        patch_res = auth_client.patch(
            '/api/auth/me/',
            data={'phone_number': '081234567890', 'institution_name': 'SMAN 1 Bandung'},
            format='json',
        )
        self.assertEqual(patch_res.status_code, 200)
        self.assertEqual(patch_res.data['profile']['phone_number'], '081234567890')
        self.assertEqual(patch_res.data['profile']['institution_name'], 'SMAN 1 Bandung')

    def test_password_reset_change_password_and_uu_pdp_deactivation(self):
        self.client.post(
            '/api/auth/register/',
            data={
                'full_name': 'Siti Rahma',
                'email': 'siti@example.com',
                'username': 'siti_rahma',
                'password': 'OldPassword123!',
                'privacy_consent': True,
            },
            format='json',
        )
        mail.outbox.clear()

        # Unknown email still returns 200 (anti-enumeration)
        anon_reset = self.client.post(
            '/api/auth/password-reset/',
            data={'email': 'tidakada@example.com'},
            format='json',
        )
        self.assertEqual(anon_reset.status_code, 200)
        self.assertEqual(len(mail.outbox), 0)

        # Known email sends reset link
        reset_req = self.client.post(
            '/api/auth/password-reset/',
            data={'email': 'siti@example.com'},
            format='json',
        )
        self.assertEqual(reset_req.status_code, 200)
        self.assertEqual(len(mail.outbox), 1)
        match = re.search(r'uid=([^&\s]+)&token=([^\s]+)', mail.outbox[0].body)
        self.assertIsNotNone(match)
        uid, token = match.group(1), match.group(2)

        confirm_res = self.client.post(
            '/api/auth/password-reset/confirm/',
            data={'uid': uid, 'token': token, 'new_password': 'NewPassword456!'},
            format='json',
        )
        self.assertEqual(confirm_res.status_code, 200)

        # Login with new password
        login_res = self.client.post(
            '/api/auth/token/',
            data={'username': 'siti_rahma', 'password': 'NewPassword456!'},
            format='json',
        )
        self.assertEqual(login_res.status_code, 200)

        auth_client = APIClient()
        auth_client.credentials(HTTP_AUTHORIZATION=f"Bearer {login_res.data['access']}")

        # Change password
        chg = auth_client.post(
            '/api/auth/change-password/',
            data={'old_password': 'NewPassword456!', 'new_password': 'FinalPassword789!'},
            format='json',
        )
        self.assertEqual(chg.status_code, 200)

        # Deactivate & anonymize own account (UU PDP)
        deact = auth_client.post(
            '/api/auth/deactivate-account/',
            data={'password': 'FinalPassword789!'},
            format='json',
        )
        self.assertEqual(deact.status_code, 200)
        user = User.objects.get(username='siti_rahma')
        self.assertFalse(user.is_active)
        self.assertEqual(user.profile.full_name, '')
        self.assertNotEqual(user.email, 'siti@example.com')

    def test_dynamic_profile_taxonomy_relations_default_general_and_legacy_patch(self):
        lvl_sma = EducationLevel.objects.create(code='SMA_SMK', name='SMA / MA / SMK')
        cat_pppk = AssessmentCategory.objects.create(code='PPPK', name='Seleksi PPPK')

        # Register without target_assessment -> defaults to GENERAL, accepts dynamic taxonomy IDs
        reg = self.client.post(
            '/api/auth/register/',
            data={
                'full_name': 'Andi Wijaya',
                'email': 'andi@example.com',
                'password': 'StrongPassword123!',
                'education_level_id': lvl_sma.id,
                'target_exam_category_id': cat_pppk.id,
                'privacy_consent': True,
            },
            format='json',
        )
        self.assertEqual(reg.status_code, 201)
        profile_data = reg.data['user']['profile']
        self.assertEqual(profile_data['target_assessment'], 'GENERAL')
        self.assertEqual(profile_data['education_level'], lvl_sma.id)
        self.assertEqual(profile_data['education_level_code'], 'SMA_SMK')
        self.assertEqual(profile_data['target_exam_category'], cat_pppk.id)
        self.assertEqual(profile_data['target_exam_category_code'], 'PPPK')

        auth_client = APIClient()
        auth_client.credentials(HTTP_AUTHORIZATION=f"Bearer {reg.data['access']}")

        # Dynamic target_assessment code outside old hardcoded enum (e.g. 'PPPK') is accepted
        patch_dynamic = auth_client.patch(
            '/api/auth/me/',
            data={'target_assessment': 'pppk'},
            format='json',
        )
        self.assertEqual(patch_dynamic.status_code, 200)
        self.assertEqual(patch_dynamic.data['profile']['target_assessment'], 'PPPK')
        # Omitted taxonomy FKs are NOT overwritten with null
        self.assertEqual(patch_dynamic.data['profile']['education_level'], lvl_sma.id)
        self.assertEqual(patch_dynamic.data['profile']['target_exam_category'], cat_pppk.id)

        # Invalid education_level_id returns 400
        bad_patch = auth_client.patch(
            '/api/auth/me/',
            data={'education_level_id': 999999},
            format='json',
        )
        self.assertEqual(bad_patch.status_code, 400)

        # Toggle allow_public_ranking via PATCH /api/auth/me/
        self.assertTrue(patch_dynamic.data['profile']['allow_public_ranking'])
        opt_out = auth_client.patch(
            '/api/auth/me/',
            data={'allow_public_ranking': False},
            format='json',
        )
        self.assertEqual(opt_out.status_code, 200)
        self.assertFalse(opt_out.data['profile']['allow_public_ranking'])
        # Existing profile fields stay intact when only allow_public_ranking is sent
        self.assertEqual(opt_out.data['profile']['full_name'], 'Andi Wijaya')

        opt_in = auth_client.patch(
            '/api/auth/me/',
            data={'allow_public_ranking': True},
            format='json',
        )
        self.assertEqual(opt_in.status_code, 200)
        self.assertTrue(opt_in.data['profile']['allow_public_ranking'])
