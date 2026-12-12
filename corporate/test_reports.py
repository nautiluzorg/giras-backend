import csv
import io
from datetime import timedelta
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.test import TestCase
from django.utils import timezone
from rest_framework.test import APIClient

from accounts.models import AuditLog
from attempts.services import save_attempt_response, submit_attempt
from exams.models import AssessmentStatus, Exam, ExamVisibility
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.models import Organization, OrganizationMember
from questions.models import Competency, ContentVisibility, Question
from questions.services.authoring import create_manual_question
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

from .invitation_service import create_invitations, start_invitation_attempt
from .models import (
    CandidateApplication,
    JobRequisition,
    RecruitmentStage,
    RequisitionCompetencyTarget,
)

User = get_user_model()


class CorporateCompetencyAndHRReportTests(TestCase):
    def setUp(self):
        self.org_a = Organization.objects.create(
            code='PT-REPORT-A',
            name='PT Report Alpha',
            org_type=Organization.OrgType.CORPORATE,
        )
        self.org_b = Organization.objects.create(
            code='PT-REPORT-B',
            name='PT Report Beta',
            org_type=Organization.OrgType.CORPORATE,
        )

        self.hr_a = User.objects.create_user(
            username='hr_rep_a',
            email='hr@rep-a.co.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.hr_a,
            role=OrganizationMember.Role.HR_RECRUITER,
        )

        self.hr_b = User.objects.create_user(
            username='hr_rep_b',
            email='hr@rep-b.co.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_b,
            user=self.hr_b,
            role=OrganizationMember.Role.HR_RECRUITER,
        )

        self.trainer_a = User.objects.create_user(
            username='trainer_rep_a',
            email='trainer@rep-a.co.id',
            password='StrongPassword123!',
        )
        OrganizationMember.objects.create(
            organization=self.org_a,
            user=self.trainer_a,
            role=OrganizationMember.Role.TRAINER,
        )

        self.comp_num = Competency.objects.create(
            code='NUM-REASON',
            name='Numerical Reasoning',
        )
        self.comp_k3 = Competency.objects.create(
            code='SAFETY-K3',
            name='Keselamatan Kerja K3',
        )

        qv1 = self._create_published_question(
            text='Berapakah 15 + 25?',
            correct_text='40',
            wrong_text='35',
            competency=self.comp_num,
        )
        qv2 = self._create_published_question(
            text='Alat pelindung diri wajib di area mesin berat adalah?',
            correct_text='Helm & sepatu safety',
            wrong_text='Sandal jepit',
            competency=self.comp_k3,
        )

        self.exam = Exam.objects.create(
            title='Tes Rekrutmen Operator Manufaktur',
            duration=30,
            is_free=False,
            organization=self.org_a,
            visibility=ExamVisibility.ORG_ONLY,
            assessment_status=AssessmentStatus.ORGANIZATION_CUSTOM,
        )
        draft = create_draft_revision(self.exam, created_by=self.hr_a)
        publish_assessment_revision(
            draft,
            item_specs=[
                {'question_version_id': qv1.id, 'weight': '1'},
                {'question_version_id': qv2.id, 'weight': '1'},
            ],
        )

        self.requisition = JobRequisition.objects.create(
            organization=self.org_a,
            code='MFG-OP-01',
            title='Operator Produksi Shift A',
            department='Produksi',
            status=JobRequisition.Status.OPEN,
            target_headcount=2,
        )
        self.stage_cbt = RecruitmentStage.objects.create(
            requisition=self.requisition,
            stage_order=1,
            name='Tes CBT Numerik & K3',
            stage_type=RecruitmentStage.StageType.CBT_EXAM,
            exam=self.exam,
            min_passing_percentage=Decimal('70.00'),
        )
        self.stage_interview = RecruitmentStage.objects.create(
            requisition=self.requisition,
            stage_order=2,
            name='Wawancara User',
            stage_type=RecruitmentStage.StageType.INTERVIEW,
        )

    def _create_published_question(self, *, text, correct_text, wrong_text, competency):
        qv = create_manual_question(
            {
                'question_text': text,
                'question_type': Question.QuestionType.SINGLE_CHOICE,
                'difficulty': Question.Difficulty.EASY,
                'competency_ids': [competency.id],
                'options': [
                    {'option_text': correct_text, 'is_correct': True, 'order': 1},
                    {'option_text': wrong_text, 'is_correct': False, 'order': 2},
                ],
            },
            author=self.hr_a,
            organization=self.org_a,
            visibility=ContentVisibility.ORG_PRIVATE,
        )
        submit_version_for_review(qv, actor=self.hr_a)
        review_question_version(
            qv,
            reviewer=self.hr_a,
            decision='APPROVED',
            comments='OK',
            scores={
                'content_accuracy': 5,
                'answer_key_accuracy': 5,
                'academic_relevance': 5,
                'language_clarity': 5,
                'ambiguity_score': 5,
                'difficulty_alignment': 5,
            },
            reference_verified=True,
        )
        publish_question_version(qv, actor=self.hr_a)
        return qv

    def _run_candidate_cbt(self, app: CandidateApplication, *, answer_correct_map: dict[int, bool]):
        inv = create_invitations(
            stage=self.stage_cbt,
            applications=[app],
            expires_at=timezone.now() + timedelta(hours=24),
            actor=self.hr_a,
        )[0]
        started = start_invitation_attempt(inv.token)
        attempt = started['attempt']
        items = list(
            attempt.assessment_revision.items
            .select_related('question_version')
            .prefetch_related('options', 'question_version__competencies')
            .order_by('question_order')
        )
        for item in items:
            comp_ids = [c.id for c in item.question_version.competencies.all()]
            should_correct = any(answer_correct_map.get(cid, False) for cid in comp_ids)
            chosen = next(
                opt for opt in item.options.all() if opt.is_correct_snapshot is should_correct
            )
            save_attempt_response(
                attempt,
                item_id=item.id,
                selected_option_id=chosen.id,
            )
        submit_attempt(attempt)
        return attempt

    def test_competency_target_crud_validation_audit_and_tenant_isolation(self):
        client = APIClient()
        base_url = f'/api/organizations/{self.org_a.id}/requisitions/{self.requisition.id}/competencies/'

        # Non-HR (TRAINER) denied
        client.force_authenticate(user=self.trainer_a)
        res_forbidden = client.get(base_url)
        self.assertEqual(res_forbidden.status_code, 403)

        # Cross-tenant HR denied
        client.force_authenticate(user=self.hr_b)
        res_other_org = client.get(base_url)
        self.assertEqual(res_other_org.status_code, 403)

        # HR creates target
        client.force_authenticate(user=self.hr_a)
        res_create = client.post(
            base_url,
            {
                'competency': self.comp_num.id,
                'target_percentage': '80.00',
                'weight': '2.00',
                'is_mandatory': True,
                'notes': 'Wajib untuk operator CNC',
            },
            format='json',
        )
        self.assertEqual(res_create.status_code, 201)
        target_id = res_create.data['id']
        self.assertEqual(res_create.data['competency_code'], 'NUM-REASON')
        self.assertTrue(
            self.requisition.target_competencies.filter(pk=self.comp_num.id).exists()
        )
        self.assertTrue(
            AuditLog.objects.filter(
                action=AuditLog.Action.COMPETENCY_TARGET_UPDATED,
                target_id=str(target_id),
            ).exists()
        )

        # Duplicate rejected
        res_dup = client.post(
            base_url,
            {'competency': self.comp_num.id, 'target_percentage': '75.00', 'weight': '1.00'},
            format='json',
        )
        self.assertEqual(res_dup.status_code, 400)

        # Invalid weight / percentage rejected
        res_bad = client.post(
            base_url,
            {'competency': self.comp_k3.id, 'target_percentage': '120.00', 'weight': '0.00'},
            format='json',
        )
        self.assertEqual(res_bad.status_code, 400)

        # Requisition detail exposes competency_target_count
        req_detail = client.get(
            f'/api/organizations/{self.org_a.id}/requisitions/{self.requisition.id}/'
        )
        self.assertEqual(req_detail.status_code, 200)
        self.assertEqual(req_detail.data['competency_target_count'], 1)

        # PATCH target
        detail_url = f'{base_url}{target_id}/'
        res_patch = client.patch(
            detail_url,
            {'target_percentage': '85.00', 'weight': '3.00'},
            format='json',
        )
        self.assertEqual(res_patch.status_code, 200)
        self.assertEqual(res_patch.data['target_percentage'], '85.00')

        # DELETE target
        res_del = client.delete(detail_url)
        self.assertEqual(res_del.status_code, 204)
        self.assertFalse(RequisitionCompetencyTarget.objects.filter(pk=target_id).exists())

    def test_hr_report_competency_fit_score_stage_comparison_and_disclaimer(self):
        RequisitionCompetencyTarget.objects.create(
            requisition=self.requisition,
            competency=self.comp_num,
            target_percentage=Decimal('80.00'),
            weight=Decimal('2.00'),
            is_mandatory=True,
        )
        RequisitionCompetencyTarget.objects.create(
            requisition=self.requisition,
            competency=self.comp_k3,
            target_percentage=Decimal('60.00'),
            weight=Decimal('1.00'),
            is_mandatory=False,
        )

        cand_a = CandidateApplication.objects.create(
            organization=self.org_a,
            requisition=self.requisition,
            candidate_code='CAND-A',
            full_name='Budi Santoso',
            email='budi@example.com',
            current_stage=self.stage_cbt,
        )
        cand_b = CandidateApplication.objects.create(
            organization=self.org_a,
            requisition=self.requisition,
            candidate_code='CAND-B',
            full_name='Citra Dewi',
            email='citra@example.com',
            current_stage=self.stage_cbt,
        )
        cand_c = CandidateApplication.objects.create(
            organization=self.org_a,
            requisition=self.requisition,
            candidate_code='CAND-C',
            full_name='Andi Belum Tes',
            email='andi@example.com',
            current_stage=self.stage_cbt,
        )

        self._run_candidate_cbt(
            cand_a,
            answer_correct_map={self.comp_num.id: True, self.comp_k3.id: True},
        )
        self._run_candidate_cbt(
            cand_b,
            answer_correct_map={self.comp_num.id: False, self.comp_k3.id: True},
        )

        client = APIClient()
        client.force_authenticate(user=self.hr_a)
        report_url = f'/api/organizations/{self.org_a.id}/requisitions/{self.requisition.id}/hr-report/'
        res = client.get(report_url)
        self.assertEqual(res.status_code, 200)

        data = res.data
        self.assertIn('human-in-the-loop', data['governance_disclaimer'])
        self.assertIn('tidak digantikan oleh CBT', data['governance_disclaimer'])
        self.assertEqual(data['summary']['total_candidates'], 3)
        self.assertEqual(data['summary']['completed_any_cbt_count'], 2)
        self.assertEqual(data['summary']['cbt_stages_count'], 1)
        self.assertEqual(data['summary']['non_cbt_stages_count'], 1)

        # Default sort by competency_fit_score desc: Budi (100) -> Citra (33.3) -> Andi (None)
        rows = data['candidates']
        self.assertEqual([r['application_id'] for r in rows], [cand_a.id, cand_b.id, cand_c.id])

        row_a = rows[0]
        self.assertEqual(row_a['indicative_rank'], 1)
        self.assertEqual(row_a['average_cbt_percentage'], 100.0)
        self.assertEqual(row_a['competency_fit_score'], 100.0)
        self.assertTrue(row_a['mandatory_competencies_met'])
        self.assertEqual(row_a['fit_band'], 'HIGH_FIT')
        self.assertEqual(len(row_a['stage_results']), 2)
        self.assertTrue(row_a['stage_results'][0]['meets_stage_threshold'])
        self.assertTrue(row_a['stage_results'][1]['is_non_cbt'])
        self.assertTrue(bool(row_a['stage_results'][1]['non_cbt_note']))

        row_b = rows[1]
        self.assertEqual(row_b['average_cbt_percentage'], 50.0)
        self.assertAlmostEqual(row_b['competency_fit_score'], 33.3, places=1)
        self.assertFalse(row_b['mandatory_competencies_met'])
        self.assertEqual(row_b['fit_band'], 'NEEDS_REVIEW')
        self.assertFalse(row_b['stage_results'][0]['meets_stage_threshold'])

        row_c = rows[2]
        self.assertIsNone(row_c['competency_fit_score'])
        self.assertEqual(row_c['fit_band'], 'INSUFFICIENT_DATA')

        # Filtering by fit_band
        res_high = client.get(f'{report_url}?fit_band=HIGH_FIT')
        self.assertEqual(res_high.status_code, 200)
        self.assertEqual(len(res_high.data['candidates']), 1)
        self.assertEqual(res_high.data['candidates'][0]['application_id'], cand_a.id)

        # Sorting by full_name
        res_name = client.get(f'{report_url}?sort_by=full_name')
        self.assertEqual(
            [r['application_id'] for r in res_name.data['candidates']],
            [cand_c.id, cand_a.id, cand_b.id],
        )

        # Verify fallback to JobRequisition.target_competencies M2M when explicit targets are deleted
        RequisitionCompetencyTarget.objects.filter(requisition=self.requisition).delete()
        self.requisition.target_competencies.set([self.comp_num])
        res_fallback = client.get(report_url)
        self.assertEqual(res_fallback.status_code, 200)
        self.assertEqual(len(res_fallback.data['competency_targets']), 1)
        self.assertEqual(
            res_fallback.data['competency_targets'][0]['source'],
            'requisition_m2m_fallback',
        )

    def test_hr_report_export_csv_and_formula_injection_sanitization(self):
        RequisitionCompetencyTarget.objects.create(
            requisition=self.requisition,
            competency=self.comp_num,
            target_percentage=Decimal('75.00'),
            weight=Decimal('1.00'),
            is_mandatory=True,
        )
        cand = CandidateApplication.objects.create(
            organization=self.org_a,
            requisition=self.requisition,
            candidate_code='=C001',
            full_name="=CMD|'/C calc'!A0",
            email='formula@example.com',
            hr_notes='+1+1',
            current_stage=self.stage_cbt,
        )
        self._run_candidate_cbt(
            cand,
            answer_correct_map={self.comp_num.id: True, self.comp_k3.id: False},
        )

        export_url = (
            f'/api/organizations/{self.org_a.id}/requisitions/'
            f'{self.requisition.id}/hr-report/export-csv/'
        )

        # Cross-tenant HR denied
        client = APIClient()
        client.force_authenticate(user=self.hr_b)
        self.assertEqual(client.get(export_url).status_code, 403)

        # Authorized HR exports CSV
        client.force_authenticate(user=self.hr_a)
        res = client.get(export_url)
        self.assertEqual(res.status_code, 200)
        self.assertIn('text/csv', res['Content-Type'])
        raw = res.content.decode('utf-8')
        self.assertTrue(raw.startswith('\ufeff'))

        rows = list(csv.reader(io.StringIO(raw.lstrip('\ufeff'))))
        self.assertEqual(len(rows), 2)
        headers, data_row = rows[0], rows[1]

        self.assertIn('Competency Fit Score (%)', headers)
        self.assertIn('Tahap 1: Tes CBT Numerik & K3 (%)', headers)
        self.assertIn('Tahap 2: Wawancara User (Non-CBT)', headers)
        self.assertIn('Kompetensi NUM-REASON (Target 75%) (%)', headers)

        # Formula injection sanitized
        self.assertEqual(data_row[headers.index('Kode Kandidat')], "'=C001")
        self.assertEqual(data_row[headers.index('Nama Lengkap')], "'=CMD|'/C calc'!A0")
        self.assertEqual(data_row[headers.index('Catatan HR')], "'+1+1")
        self.assertEqual(data_row[headers.index('Competency Fit Score (%)')], '100.0')
        self.assertEqual(data_row[headers.index('Kompetensi Wajib Terpenuhi')], 'YA')
        self.assertEqual(
            data_row[headers.index('Tahap 2: Wawancara User (Non-CBT)')],
            'Non-CBT (Evaluasi HR)',
        )
        self.assertIn('human-in-the-loop', data_row[headers.index('Catatan Tata Kelola')])
