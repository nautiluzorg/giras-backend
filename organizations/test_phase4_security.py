import json

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from django.db import connection
from django.test.utils import CaptureQueriesContext
from rest_framework.test import APITestCase

from accounts.models import AuditLog
from exams.models import Exam
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.integration_service import compute_webhook_signature, verify_org_api_key
from organizations.models import Organization, OrganizationMember, WebhookDeliveryLog
from questions.models import Question, QuestionAsset
from questions.services.authoring import create_manual_question
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)
from readiness.models import ParticipantReadinessEntry, ReadinessMetricDefinition, ReadinessTrack

User = get_user_model()


class Phase4SecurityAndIntegrationTests(APITestCase):
    def setUp(self):
        self.admin_group, _ = Group.objects.get_or_create(name='Admin')
        self.participant_group, _ = Group.objects.get_or_create(name='Participant')

        self.org_a = Organization.objects.create(code='P4-A', name='Org P4 A', slug='org-p4-a')
        self.org_b = Organization.objects.create(code='P4-B', name='Org P4 B', slug='org-p4-b')

        self.admin_a = User.objects.create_user(username='p4_admin_a', password='Password123!')
        self.admin_b = User.objects.create_user(username='p4_admin_b', password='Password123!')
        self.teacher_a = User.objects.create_user(username='p4_teacher_a', password='Password123!')
        self.hr_a = User.objects.create_user(username='p4_hr_a', password='Password123!')
        self.student_a = User.objects.create_user(username='p4_student_a', password='Password123!')
        self.student_a.groups.add(self.participant_group)

        OrganizationMember.objects.create(organization=self.org_a, user=self.admin_a, role=OrganizationMember.Role.ORG_ADMIN)
        OrganizationMember.objects.create(organization=self.org_b, user=self.admin_b, role=OrganizationMember.Role.ORG_ADMIN)
        OrganizationMember.objects.create(organization=self.org_a, user=self.teacher_a, role=OrganizationMember.Role.TEACHER)
        OrganizationMember.objects.create(organization=self.org_a, user=self.hr_a, role=OrganizationMember.Role.HR_RECRUITER)
        OrganizationMember.objects.create(organization=self.org_a, user=self.student_a, role=OrganizationMember.Role.STUDENT)

    def test_org_api_key_lifecycle_rbac_and_zero_plaintext_leak(self):
        # Non-ORG_ADMIN roles strictly blocked (403)
        for user in (self.teacher_a, self.hr_a, self.student_a, self.admin_b):
            self.client.force_authenticate(user)
            res = self.client.post(
                f'/api/organizations/{self.org_a.id}/api-keys/',
                {'name': 'Unauthorized Key', 'scopes': ['results:read']},
                format='json',
            )
            self.assertEqual(res.status_code, 403)

        # ORG_ADMIN creates API key -> plain_key returned ONCE
        self.client.force_authenticate(self.admin_a)
        create_res = self.client.post(
            f'/api/organizations/{self.org_a.id}/api-keys/',
            {'name': 'HRIS Sync Key', 'scopes': ['results:read', 'candidates:read']},
            format='json',
        )
        self.assertEqual(create_res.status_code, 201, create_res.data)
        key_id = create_res.data['id']
        plain_key = create_res.data['plain_key']
        self.assertTrue(plain_key.startswith('grs_live_'))

        # Verify raw key works
        verified = verify_org_api_key(plain_key)
        self.assertIsNotNone(verified)
        self.assertEqual(verified.organization_id, self.org_a.id)

        # List API NEVER leaks plain_key or key_hash
        list_res = self.client.get(f'/api/organizations/{self.org_a.id}/api-keys/')
        self.assertEqual(list_res.status_code, 200)
        self.assertNotIn('plain_key', list_res.data[0])
        self.assertNotIn('key_hash', list_res.data[0])

        # AuditLog NEVER stores plaintext key
        audit = AuditLog.objects.filter(
            action=AuditLog.Action.ORG_API_KEY_CREATED,
            target_id=str(key_id),
        ).first()
        self.assertIsNotNone(audit)
        self.assertNotIn(plain_key, json.dumps(audit.after_data))
        self.assertNotIn(plain_key, audit.summary)

        # Cross-tenant revoke via Org B URL fails 404
        self.client.force_authenticate(self.admin_b)
        self.assertEqual(
            self.client.post(f'/api/organizations/{self.org_b.id}/api-keys/{key_id}/revoke/').status_code,
            404,
        )

        # Org A revokes key -> verify_org_api_key immediately fails
        self.client.force_authenticate(self.admin_a)
        rev_res = self.client.post(f'/api/organizations/{self.org_a.id}/api-keys/{key_id}/revoke/')
        self.assertEqual(rev_res.status_code, 200)
        self.assertFalse(rev_res.data['is_active'])
        self.assertIsNone(verify_org_api_key(plain_key))

    def test_webhook_ssrf_guard_hmac_signature_and_tenant_isolation(self):
        self.client.force_authenticate(self.admin_a)

        # SSRF & non-HTTPS targets must all be rejected (400)
        forbidden_urls = [
            'http://hooks.example.com/giras',
            'https://localhost/hook',
            'https://127.0.0.1/hook',
            'https://169.254.169.254/latest/meta-data/',
            'https://10.0.0.5/internal',
            'https://192.168.1.10/hook',
            'https://metadata.google.internal/computeMetadata/v1/',
            'https://service.local/hook',
        ]
        for bad_url in forbidden_urls:
            res = self.client.post(
                f'/api/organizations/{self.org_a.id}/webhooks/',
                {'name': 'Bad Hook', 'target_url': bad_url, 'events': ['attempt.submitted']},
                format='json',
            )
            self.assertEqual(res.status_code, 400, f'Expected 400 for SSRF URL: {bad_url}')

        # Valid HTTPS public URL succeeds and returns signing_secret ONCE
        ok_res = self.client.post(
            f'/api/organizations/{self.org_a.id}/webhooks/',
            {
                'name': 'HRIS Prod Hook',
                'target_url': 'https://hooks.example.invalid/giras-events',
                'events': ['attempt.submitted', 'certificate.issued'],
            },
            format='json',
        )
        self.assertEqual(ok_res.status_code, 201, ok_res.data)
        webhook_id = ok_res.data['id']
        secret = ok_res.data['signing_secret']
        self.assertTrue(secret.startswith('whsec_'))

        # GET detail NEVER returns signing_secret
        detail_res = self.client.get(f'/api/organizations/{self.org_a.id}/webhooks/{webhook_id}/')
        self.assertEqual(detail_res.status_code, 200)
        self.assertNotIn('signing_secret', detail_res.data)

        # Dry-run test-ping produces verifiable HMAC-SHA256 signature & delivery log
        ping_res = self.client.post(
            f'/api/organizations/{self.org_a.id}/webhooks/{webhook_id}/test-ping/',
            {'dry_run': True},
            format='json',
        )
        self.assertEqual(ping_res.status_code, 200, ping_res.data)
        self.assertEqual(ping_res.data['status'], WebhookDeliveryLog.Status.SUCCESS)
        log = WebhookDeliveryLog.objects.get(pk=ping_res.data['id'])
        raw_body = json.dumps(log.payload, separators=(',', ':'), sort_keys=True).encode('utf-8')
        expected_sig = compute_webhook_signature(secret, str(log.payload['timestamp']), raw_body)
        self.assertEqual(log.signature, expected_sig)

        # Delivery history list works
        deliv_res = self.client.get(
            f'/api/organizations/{self.org_a.id}/webhooks/{webhook_id}/deliveries/'
        )
        self.assertEqual(deliv_res.status_code, 200)
        self.assertEqual(deliv_res.data['count'], 1)

        # Cross-tenant isolation: Org B cannot read/ping/delete Org A webhook
        self.client.force_authenticate(self.admin_b)
        self.assertEqual(
            self.client.get(f'/api/organizations/{self.org_b.id}/webhooks/{webhook_id}/').status_code,
            404,
        )
        self.assertEqual(
            self.client.delete(f'/api/organizations/{self.org_a.id}/webhooks/{webhook_id}/').status_code,
            403,
        )

    def test_phase4_hot_paths_anti_n_plus_1_query_ceilings(self):
        platform_admin = User.objects.create_user(
            username='p4_super',
            password='Password123!',
            is_staff=True,
        )
        platform_admin.groups.add(self.admin_group)

        # Create 5 questions each with an AUDIO asset
        versions = []
        for idx in range(5):
            qv = create_manual_question(
                {
                    'question_text': f'Audio Question #{idx + 1}',
                    'question_type': Question.QuestionType.SINGLE_CHOICE,
                    'difficulty': Question.Difficulty.MEDIUM,
                    'options': [
                        {'option_text': 'Yes', 'is_correct': True},
                        {'option_text': 'No', 'is_correct': False},
                    ],
                },
                author=platform_admin,
            )
            QuestionAsset.objects.create(
                question_version=qv,
                asset_type=QuestionAsset.AssetType.AUDIO,
                title=f'Clip {idx + 1}',
                file_url=f'https://cdn.example.invalid/clip_{idx + 1}.mp3',
                max_plays=2,
            )
            submit_version_for_review(qv, actor=platform_admin)
            review_question_version(qv, reviewer=platform_admin, decision='APPROVED', comments='OK')
            publish_question_version(qv, actor=platform_admin)
            versions.append(qv)

        exam = Exam.objects.create(title='Anti-N+1 Listening Exam', duration=30, is_free=True, is_active=True)
        rev = create_draft_revision(exam, created_by=platform_admin)
        publish_assessment_revision(rev, item_specs=versions)

        self.client.force_authenticate(self.student_a)
        start_res = self.client.post(f'/api/attempts/exams/{exam.id}/start/', {}, format='json')
        self.assertEqual(start_res.status_code, 201)
        attempt_id = start_res.data['id']

        # Hot-path 1: GET /api/attempts/<id>/questions/ with 5 items + 5 assets stays O(1)
        with CaptureQueriesContext(connection) as ctx_q:
            q_res = self.client.get(f'/api/attempts/{attempt_id}/questions/')
        self.assertEqual(q_res.status_code, 200)
        self.assertEqual(len(q_res.data), 5)
        self.assertLessEqual(len(ctx_q), 14, f'N+1 detected on attempt questions: {len(ctx_q)} queries')

        # Hot-path 2: Readiness summary with 5 metrics x 3 entries stays O(1)
        track = ReadinessTrack.objects.create(slug='anti-n1-track', title='Track N+1')
        for m_idx in range(5):
            metric = ReadinessMetricDefinition.objects.create(
                track=track,
                code=f'M{m_idx}',
                name=f'Metric {m_idx}',
                metric_type=ReadinessMetricDefinition.MetricType.NUMERIC,
            )
            for e_idx in range(3):
                ParticipantReadinessEntry.objects.create(
                    participant=self.student_a,
                    metric=metric,
                    numeric_value=10 + e_idx,
                )

        with CaptureQueriesContext(connection) as ctx_r:
            r_res = self.client.get(f'/api/readiness/tracks/{track.id}/summary/')
        self.assertEqual(r_res.status_code, 200)
        self.assertEqual(len(r_res.data['metrics']), 5)
        self.assertLessEqual(len(ctx_r), 10, f'N+1 detected on readiness summary: {len(ctx_r)} queries')

        # Hot-path 3: Score distribution stays O(1)
        self.client.force_authenticate(platform_admin)
        with CaptureQueriesContext(connection) as ctx_d:
            d_res = self.client.get(f'/api/attempts/exams/{exam.id}/score-distribution/')
        self.assertEqual(d_res.status_code, 200)
        self.assertLessEqual(len(ctx_d), 8, f'N+1 detected on score distribution: {len(ctx_d)} queries')
