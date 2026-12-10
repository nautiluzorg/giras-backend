from datetime import datetime, timezone
from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from accounts.audit import REDACTED_VALUE, record_audit_log, sanitize_audit_payload
from accounts.models import AuditLog, ParticipantProfile
from attempts.models import Attempt, AttemptResponse
from billing.models import Order, TryoutPackage, Voucher
from billing.services import create_order
from config.permissions import (
    ROLE_ADMIN,
    ROLE_AUTHOR,
    ROLE_PARTICIPANT,
    ROLE_REVIEWER,
    assign_role,
    ensure_default_roles,
)
from exams.models import Exam
from exams.services import create_draft_revision
from questions.models import Question, QuestionVersion

User = get_user_model()


class CentralAuditLogTests(APITestCase):
    def setUp(self):
        ensure_default_roles()

        self.admin = User.objects.create_user(username='audit_admin', password='Password123!')
        assign_role(self.admin, ROLE_ADMIN)

        self.reviewer = User.objects.create_user(username='audit_reviewer', password='Password123!')
        assign_role(self.reviewer, ROLE_REVIEWER)

        self.author = User.objects.create_user(username='audit_author', password='Password123!')
        assign_role(self.author, ROLE_AUTHOR)

        self.participant = User.objects.create_user(
            username='audit_peserta',
            email='peserta.audit@giras.id',
            password='Password123!',
        )
        assign_role(self.participant, ROLE_PARTICIPANT)
        ParticipantProfile.objects.create(
            user=self.participant,
            full_name='Budi Audit',
            phone_number='081234567890',
        )

        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

        self.reviewer_client = APIClient()
        self.reviewer_client.force_authenticate(user=self.reviewer)

        self.author_client = APIClient()
        self.author_client.force_authenticate(user=self.author)

        self.participant_client = APIClient()
        self.participant_client.force_authenticate(user=self.participant)

    def test_sanitize_audit_payload_redacts_sensitive_keys_and_coerces_types(self):
        payload = {
            'password': 'super-secret-password',
            'nested': {
                'email': 'rahasia@giras.id',
                'phone_number': '08123456789',
                'api_key_value': 'sk-live-123',
                'refresh_token': 'eyJ.abc.xyz',
                'safe_score': Decimal('92.500'),
                'timestamp': datetime(2026, 12, 10, 9, 0, tzinfo=timezone.utc),
            },
            'items': [{'user_secret': 'xyz', 'count': 3}],
        }
        cleaned = sanitize_audit_payload(payload)
        self.assertEqual(cleaned['password'], REDACTED_VALUE)
        self.assertEqual(cleaned['nested']['email'], REDACTED_VALUE)
        self.assertEqual(cleaned['nested']['phone_number'], REDACTED_VALUE)
        self.assertEqual(cleaned['nested']['api_key_value'], REDACTED_VALUE)
        self.assertEqual(cleaned['nested']['refresh_token'], REDACTED_VALUE)
        self.assertEqual(cleaned['nested']['safe_score'], '92.500')
        self.assertEqual(cleaned['nested']['timestamp'], '2026-12-10T09:00:00+00:00')
        self.assertEqual(cleaned['items'][0]['user_secret'], REDACTED_VALUE)
        self.assertEqual(cleaned['items'][0]['count'], 3)

    def test_record_audit_log_ignores_malformed_ip_address(self):
        entry = record_audit_log(
            actor=self.admin,
            action=AuditLog.Action.EXAM_CREATED,
            target_type='Exam',
            target_id=999,
            summary='Uji IP malformed',
            ip_address='not-a-valid-ip;drop table',
            after_data={'password': 'secret', 'title': 'Tryout Uji'},
        )
        self.assertIsNone(entry.ip_address)
        self.assertEqual(entry.after_data['password'], REDACTED_VALUE)
        self.assertEqual(entry.after_data['title'], 'Tryout Uji')

    def test_sensitive_actions_record_central_audit_logs(self):
        # 1. Admin creates and updates Exam
        create_exam = self.admin_client.post(
            '/api/exams/',
            data={'title': 'Tryout Audit Dasar', 'duration': 45, 'is_free': True},
            format='json',
            HTTP_X_REQUEST_ID='req-audit-exam-1',
            HTTP_X_FORWARDED_FOR='203.0.113.10, 10.0.0.1',
        )
        self.assertEqual(create_exam.status_code, 201)
        exam_id = create_exam.data['id']

        patch_exam = self.admin_client.patch(
            f'/api/exams/{exam_id}/',
            data={'duration': 60},
            format='json',
            HTTP_X_REQUEST_ID='req-audit-exam-2',
        )
        self.assertEqual(patch_exam.status_code, 200)

        exam_created_log = AuditLog.objects.filter(
            action=AuditLog.Action.EXAM_CREATED,
            target_type='Exam',
            target_id=str(exam_id),
        ).first()
        self.assertIsNotNone(exam_created_log)
        self.assertEqual(exam_created_log.actor_id, self.admin.id)
        self.assertEqual(exam_created_log.request_id, 'req-audit-exam-1')
        self.assertEqual(exam_created_log.ip_address, '203.0.113.10')

        exam_updated_log = AuditLog.objects.filter(
            action=AuditLog.Action.EXAM_UPDATED,
            target_type='Exam',
            target_id=str(exam_id),
        ).first()
        self.assertIsNotNone(exam_updated_log)
        self.assertEqual(exam_updated_log.before_data['duration'], 45)
        self.assertEqual(exam_updated_log.after_data['duration'], 60)

        # 2. Publish AssessmentRevision via API
        exam = Exam.objects.get(pk=exam_id)
        question = Question.objects.create(
            exam=exam,
            question_text='Jelaskan prinsip integritas akademik.',
            question_type=Question.QuestionType.ESSAY,
            order=1,
        )
        version = QuestionVersion.objects.create(
            question=question,
            version_number=1,
            question_text=question.question_text,
            question_type=Question.QuestionType.ESSAY,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
        )

        draft_revision = create_draft_revision(exam, created_by=self.admin)
        pub_res = self.admin_client.post(
            f'/api/exams/revisions/{draft_revision.id}/publish/',
            data={
                'items': [{'question_version_id': version.id}],
                'retire_previous': True,
            },
            format='json',
        )
        self.assertEqual(pub_res.status_code, 200)
        rev_log = AuditLog.objects.filter(
            action=AuditLog.Action.REVISION_PUBLISHED,
            target_type='AssessmentRevision',
            target_id=str(draft_revision.id),
        ).first()
        self.assertIsNotNone(rev_log)
        self.assertEqual(rev_log.after_data['exam_id'], exam.id)

        # 3. Manual grading on submitted attempt response
        draft_revision.refresh_from_db()
        item_snapshot = draft_revision.items.first()
        attempt = Attempt.objects.create(
            exam=exam,
            assessment_revision=draft_revision,
            participant_id=self.participant.id,
            status=Attempt.Status.SUBMITTED,
        )
        response_obj = AttemptResponse.objects.create(
            attempt=attempt,
            item=item_snapshot,
            answer_text='Integritas berarti jujur dan bertanggung jawab.',
        )
        grade_res = self.reviewer_client.post(
            f'/api/attempts/{attempt.id}/responses/{response_obj.id}/grade/',
            data={'score': '0.800', 'is_correct': True, 'grading_notes': 'Argumen jelas'},
            format='json',
            HTTP_X_REQUEST_ID='req-grade-1',
        )
        self.assertEqual(grade_res.status_code, 200)
        grade_log = AuditLog.objects.filter(
            action=AuditLog.Action.GRADE_UPDATED,
            target_type='AttemptResponse',
            target_id=str(response_obj.id),
        ).first()
        self.assertIsNotNone(grade_log)
        self.assertEqual(grade_log.actor_id, self.reviewer.id)
        self.assertEqual(grade_log.before_data['score'], '0.000')
        self.assertEqual(grade_log.after_data['score'], '0.800')
        self.assertEqual(grade_log.request_id, 'req-grade-1')

        # 4. Admin Package CRUD, Voucher Create & Batch Voucher
        pkg_res = self.admin_client.post(
            '/api/billing/admin/packages/',
            data={
                'code': 'PKG-AUDIT-01',
                'slug': 'paket-audit-01',
                'title': 'Paket Audit Uji',
                'price_idr': 50000,
                'duration_days': 90,
                'exam_ids': [exam.id],
            },
            format='json',
        )
        self.assertEqual(pkg_res.status_code, 201)
        pkg_id = pkg_res.data['id']
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.PACKAGE_CREATED,
                target_type='TryoutPackage',
                target_id=str(pkg_id),
            ).exists()
        )

        pkg_patch = self.admin_client.patch(
            f'/api/billing/admin/packages/{pkg_id}/',
            data={'price_idr': 45000},
            format='json',
        )
        self.assertEqual(pkg_patch.status_code, 200)
        pkg_update_log = AuditLog.objects.filter(
            action=AuditLog.Action.PACKAGE_UPDATED,
            target_type='TryoutPackage',
            target_id=str(pkg_id),
        ).first()
        self.assertIsNotNone(pkg_update_log)
        self.assertEqual(pkg_update_log.before_data['price_idr'], 50000)
        self.assertEqual(pkg_update_log.after_data['price_idr'], 45000)

        voucher_res = self.admin_client.post(
            '/api/billing/admin/vouchers/',
            data={
                'code': 'AUDITDISC10',
                'discount_type': Voucher.DiscountType.PERCENT,
                'discount_value': 10,
                'package': pkg_id,
                'max_uses': 5,
            },
            format='json',
        )
        self.assertEqual(voucher_res.status_code, 201)
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.VOUCHER_CREATED,
                target_type='Voucher',
                target_id='AUDITDISC10',
            ).exists()
        )

        batch_res = self.admin_client.post(
            '/api/billing/admin/vouchers/batch/',
            data={
                'prefix': 'AUDITBATCH',
                'quantity': 3,
                'discount_type': Voucher.DiscountType.FREE_ACCESS,
                'package_id': pkg_id,
                'max_uses_per_code': 1,
            },
            format='json',
        )
        self.assertEqual(batch_res.status_code, 201)
        batch_log = AuditLog.objects.filter(
            action=AuditLog.Action.VOUCHER_BATCH_CREATED,
            target_type='VoucherBatch',
            target_id='AUDITBATCH',
        ).first()
        self.assertIsNotNone(batch_log)
        self.assertEqual(batch_log.after_data['created_count'], 3)

        # 5. Order Approve & Order Cancel
        package = TryoutPackage.objects.get(pk=pkg_id)
        order_approve = create_order(user=self.participant, package=package)
        approve_res = self.admin_client.post(
            f'/api/billing/orders/{order_approve.invoice_number}/approve/',
            data={'admin_note': 'Mutasi cocok'},
            format='json',
        )
        self.assertEqual(approve_res.status_code, 200)
        approve_log = AuditLog.objects.filter(
            action=AuditLog.Action.ORDER_APPROVED,
            target_type='Order',
            target_id=order_approve.invoice_number,
        ).first()
        self.assertIsNotNone(approve_log)
        self.assertEqual(approve_log.before_data['status'], Order.Status.PENDING_PAYMENT)
        self.assertEqual(approve_log.after_data['status'], Order.Status.PAID)

        order_cancel = create_order(user=self.participant, package=package)
        cancel_res = self.admin_client.post(
            f'/api/billing/orders/{order_cancel.invoice_number}/cancel/',
            data={'admin_note': 'Dibatalkan admin'},
            format='json',
        )
        self.assertEqual(cancel_res.status_code, 200)
        cancel_log = AuditLog.objects.filter(
            action=AuditLog.Action.ORDER_CANCELLED,
            target_type='Order',
            target_id=order_cancel.invoice_number,
        ).first()
        self.assertIsNotNone(cancel_log)
        self.assertEqual(cancel_log.after_data['status'], Order.Status.CANCELLED)

        # 6. Role assignment with actor
        assign_role(self.author, ROLE_REVIEWER, actor=self.admin)
        role_log = AuditLog.objects.filter(
            action=AuditLog.Action.ROLE_ASSIGNED,
            target_type='User',
            target_id=str(self.author.id),
        ).first()
        self.assertIsNotNone(role_log)
        self.assertEqual(role_log.actor_id, self.admin.id)
        self.assertIn(ROLE_REVIEWER, role_log.after_data['roles'])

        # 7. Deactivate own account logs without PII
        deact_res = self.participant_client.post(
            '/api/auth/deactivate-account/',
            data={'password': 'Password123!'},
            format='json',
        )
        self.assertEqual(deact_res.status_code, 200)
        deact_log = AuditLog.objects.filter(
            action=AuditLog.Action.ACCOUNT_DEACTIVATED,
            target_type='User',
            target_id=str(self.participant.id),
        ).first()
        self.assertIsNotNone(deact_log)
        serialized = f'{deact_log.summary} {deact_log.before_data} {deact_log.after_data}'
        self.assertNotIn('peserta.audit@giras.id', serialized)
        self.assertNotIn('081234567890', serialized)
        self.assertNotIn('Password123!', serialized)

    def test_admin_audit_log_endpoint_rbac_and_filters(self):
        # Create two distinct audit logs
        record_audit_log(
            actor=self.admin,
            action=AuditLog.Action.ORDER_APPROVED,
            target_type='Order',
            target_id='INV-20261210-AAA111',
            summary='Approve invoice uji',
            request_id='req-filter-1',
        )
        record_audit_log(
            actor=self.reviewer,
            action=AuditLog.Action.GRADE_UPDATED,
            target_type='AttemptResponse',
            target_id='42',
            summary='Revisi skor esai peserta',
            request_id='req-filter-2',
        )

        # Unauthenticated -> 401
        anon_client = APIClient()
        self.assertEqual(anon_client.get('/api/admin/audit-logs/').status_code, 401)

        # Non-admin roles -> 403
        self.assertEqual(self.participant_client.get('/api/admin/audit-logs/').status_code, 403)
        self.assertEqual(self.author_client.get('/api/admin/audit-logs/').status_code, 403)
        self.assertEqual(self.reviewer_client.get('/api/admin/audit-logs/').status_code, 403)

        # Admin -> 200 paginated
        res_all = self.admin_client.get('/api/admin/audit-logs/')
        self.assertEqual(res_all.status_code, 200)
        self.assertEqual(res_all.data['count'], 2)
        self.assertEqual(len(res_all.data['results']), 2)

        # Filter by action
        res_action = self.admin_client.get('/api/admin/audit-logs/?action=ORDER_APPROVED')
        self.assertEqual(res_action.status_code, 200)
        self.assertEqual(res_action.data['count'], 1)
        self.assertEqual(res_action.data['results'][0]['target_id'], 'INV-20261210-AAA111')

        # Filter by target_type & actor_id
        res_actor = self.admin_client.get(
            f'/api/admin/audit-logs/?target_type=AttemptResponse&actor_id={self.reviewer.id}'
        )
        self.assertEqual(res_actor.status_code, 200)
        self.assertEqual(res_actor.data['count'], 1)
        self.assertEqual(res_actor.data['results'][0]['actor_username'], self.reviewer.username)

        # Search by request_id
        res_search = self.admin_client.get('/api/admin/audit-logs/?search=req-filter-2')
        self.assertEqual(res_search.status_code, 200)
        self.assertEqual(res_search.data['count'], 1)
        self.assertEqual(res_search.data['results'][0]['action'], AuditLog.Action.GRADE_UPDATED)
