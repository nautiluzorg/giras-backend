from decimal import Decimal

from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from config.permissions import (
    ROLE_ADMIN,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)
from exams.models import AssessmentRevision, Exam
from exams.services import publish_assessment_revision
from questions.models import (
    Competency,
    Question,
    QuestionVersion,
    QuestionVersionOption,
    Subject,
    Topic,
)

User = get_user_model()


class DiagnosticsAndCTTCompletionTests(APITestCase):
    def setUp(self):
        ensure_default_roles()

        self.admin = User.objects.create_user(username='diag_admin', password='Password123!')
        assign_role(self.admin, ROLE_ADMIN)

        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

        self.subject_math = Subject.objects.create(code='MATH-DIAG', name='Matematika')
        self.subject_ind = Subject.objects.create(code='IND-DIAG', name='Bahasa Indonesia')

        self.topic_alg = Topic.objects.create(subject=self.subject_math, code='ALG', name='Aljabar')
        self.topic_geo = Topic.objects.create(subject=self.subject_math, code='GEO', name='Geometri')
        self.topic_lit = Topic.objects.create(
            subject=self.subject_ind,
            code='LIT',
            name='Literasi Teks',
        )

        self.comp_num = Competency.objects.create(
            code='COMP-NUM',
            name='Penalaran Numerik',
        )
        self.comp_read = Competency.objects.create(
            code='COMP-READ',
            name='Pemahaman Bacaan',
        )

    def _create_mcq_version(
        self,
        exam: Exam,
        *,
        text: str,
        order: int,
        subject=None,
        topic=None,
        competencies=(),
        options=('Benar', 'Distraktor A', 'Distraktor B'),
    ) -> QuestionVersion:
        question = Question.objects.create(
            exam=exam,
            question_text=text,
            question_type=Question.QuestionType.SINGLE_CHOICE,
            order=order,
            subject=subject,
            topic=topic,
        )
        version = QuestionVersion.objects.create(
            question=question,
            version_number=1,
            question_text=text,
            question_type=Question.QuestionType.SINGLE_CHOICE,
            workflow_status=QuestionVersion.WorkflowStatus.PUBLISHED,
            subject=subject,
            topic=topic,
        )
        if competencies:
            version.competencies.set(competencies)
        for idx, opt_text in enumerate(options, start=1):
            QuestionVersionOption.objects.create(
                version=version,
                option_text=opt_text,
                order=idx,
                is_correct=(idx == 1),
            )
        return version

    def test_attempt_result_and_dashboard_subject_topic_competency_diagnostics(self):
        participant = User.objects.create_user(username='diag_siswa', password='Password123!')
        assign_role(participant, ROLE_PARTICIPANT)
        p_client = APIClient()
        p_client.force_authenticate(user=participant)

        exam = Exam.objects.create(
            title='Simulasi Diagnostik Topik',
            duration=60,
            is_free=True,
        )
        v_alg_1 = self._create_mcq_version(
            exam,
            text='Aljabar 1',
            order=1,
            subject=self.subject_math,
            topic=self.topic_alg,
            competencies=[self.comp_num],
        )
        v_alg_2 = self._create_mcq_version(
            exam,
            text='Aljabar 2',
            order=2,
            subject=self.subject_math,
            topic=self.topic_alg,
            competencies=[self.comp_num],
        )
        v_geo_1 = self._create_mcq_version(
            exam,
            text='Geometri 1',
            order=3,
            subject=self.subject_math,
            topic=self.topic_geo,
            competencies=[self.comp_num],
        )
        v_lit_1 = self._create_mcq_version(
            exam,
            text='Literasi 1',
            order=4,
            subject=self.subject_ind,
            topic=self.topic_lit,
            competencies=[self.comp_read],
        )
        v_untagged = self._create_mcq_version(
            exam,
            text='Soal Tanpa Metadata',
            order=5,
        )

        revision = publish_assessment_revision(
            AssessmentRevision.objects.create(exam=exam, revision_number=1),
            item_specs=[
                {'question_version': v_alg_1, 'weight': Decimal('2.000')},
                {'question_version': v_alg_2, 'weight': Decimal('2.000')},
                {'question_version': v_geo_1, 'weight': Decimal('2.000')},
                {'question_version': v_lit_1, 'weight': Decimal('2.000')},
                {'question_version': v_untagged, 'weight': Decimal('2.000')},
            ],
        )

        start = p_client.post(f'/api/attempts/exams/{exam.id}/start/', format='json')
        self.assertEqual(start.status_code, 201)
        attempt_id = start.data['id']
        items = p_client.get(f'/api/attempts/{attempt_id}/questions/').data
        by_text = {item['question_text']: item for item in items}

        def pick(item_dict, option_label):
            return next(o['id'] for o in item_dict['options'] if o['option_text'] == option_label)

        # Aljabar: 1 right (2/4 = 50%), 1 omitted
        p_client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': by_text['Aljabar 1']['id'], 'selected_option_id': pick(by_text['Aljabar 1'], 'Benar')},
            format='json',
        )
        # Geometri: 1 wrong (0/2 = 0%)
        p_client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': by_text['Geometri 1']['id'], 'selected_option_id': pick(by_text['Geometri 1'], 'Distraktor A')},
            format='json',
        )
        # Literasi: 1 right (2/2 = 100%)
        p_client.put(
            f'/api/attempts/{attempt_id}/responses/',
            data={'item_id': by_text['Literasi 1']['id'], 'selected_option_id': pick(by_text['Literasi 1'], 'Benar')},
            format='json',
        )

        sub = p_client.post(f'/api/attempts/{attempt_id}/submit/', format='json')
        self.assertEqual(sub.status_code, 200)

        # Verify AttemptResultAPIView additive diagnostics
        res = p_client.get(f'/api/attempts/{attempt_id}/result/')
        self.assertEqual(res.status_code, 200)
        data = res.data

        # Topic diagnostics sorted weakest first: Geometri (0%) -> Aljabar (50%) -> Literasi (100%)
        topics = data['topic_diagnostics']
        self.assertEqual([t['topic_name'] for t in topics], ['Geometri', 'Aljabar', 'Literasi Teks'])
        self.assertEqual(topics[0]['percentage'], 0.0)
        self.assertEqual(topics[1]['percentage'], 50.0)
        self.assertEqual(topics[1]['answered_items'], 1)
        self.assertEqual(topics[1]['total_items'], 2)
        self.assertEqual(topics[2]['percentage'], 100.0)

        # Subject diagnostics: Matematika (2/6 = 33.3%) -> Bahasa Indonesia (100.0%)
        subjects = data['subject_diagnostics']
        self.assertEqual([s['subject_name'] for s in subjects], ['Matematika', 'Bahasa Indonesia'])
        self.assertEqual(subjects[0]['percentage'], 33.3)
        self.assertEqual(subjects[1]['percentage'], 100.0)

        # Competency diagnostics: Penalaran Numerik (33.3%) -> Pemahaman Bacaan (100.0%)
        comps = data['competency_diagnostics']
        self.assertEqual(
            [c['competency_code'] for c in comps],
            ['COMP-NUM', 'COMP-READ'],
        )
        self.assertEqual(comps[0]['percentage'], 33.3)
        self.assertEqual(comps[1]['percentage'], 100.0)

        # Item-level additive metadata present
        item_map = {it['question_text']: it for it in data['items']}
        self.assertEqual(item_map['Aljabar 1']['subject_name'], 'Matematika')
        self.assertEqual(item_map['Aljabar 1']['topic_name'], 'Aljabar')
        self.assertEqual(item_map['Aljabar 1']['competency_names'], ['Penalaran Numerik'])
        self.assertIsNone(item_map['Soal Tanpa Metadata']['topic_name'])
        self.assertEqual(item_map['Soal Tanpa Metadata']['competency_names'], [])

        # Verify ParticipantDashboardSummaryAPIView additive diagnostics & weakest_topics
        dash = p_client.get('/api/attempts/dashboard-summary/')
        self.assertEqual(dash.status_code, 200)
        self.assertEqual(
            [t['topic_name'] for t in dash.data['topic_diagnostics']],
            ['Geometri', 'Aljabar', 'Literasi Teks'],
        )
        self.assertEqual(dash.data['weakest_topics'][0]['topic_name'], 'Geometri')
        self.assertEqual(len(dash.data['subject_diagnostics']), 2)
        self.assertEqual(len(dash.data['competency_diagnostics']), 2)
        self.assertIsNotNone(revision.pk)

    def test_ctt_analysis_computes_discrimination_item_total_and_distractor_effectiveness(self):
        exam = Exam.objects.create(title='Tryout CTT Lengkap', duration=60, is_free=True)
        v1 = self._create_mcq_version(
            exam,
            text='Item 1 Diskriminatif',
            order=1,
            options=('Benar', 'Distraktor Efektif', 'Distraktor Kosong'),
        )
        v2 = self._create_mcq_version(
            exam,
            text='Item 2 Diskriminatif',
            order=2,
            options=('Benar', 'Distraktor Efektif', 'Distraktor Kosong'),
        )
        v3 = self._create_mcq_version(
            exam,
            text='Item 3 Semua Benar',
            order=3,
            options=('Benar', 'Salah A', 'Salah B'),
        )
        v4 = self._create_mcq_version(
            exam,
            text='Item 4 Diskriminatif',
            order=4,
            options=('Benar', 'Distraktor Efektif', 'Distraktor Kosong'),
        )

        revision = publish_assessment_revision(
            AssessmentRevision.objects.create(exam=exam, revision_number=1),
            item_specs=[
                {'question_version': v1, 'weight': Decimal('1.000')},
                {'question_version': v2, 'weight': Decimal('1.000')},
                {'question_version': v3, 'weight': Decimal('1.000')},
                {'question_version': v4, 'weight': Decimal('1.000')},
            ],
        )

        # Create 8 participants:
        # 4 high scorers: answer all 4 correctly (total=4)
        # 4 low scorers: answer Item 3 right, Items 1,2,4 with 'Distraktor Efektif' (total=1)
        for idx in range(8):
            user = User.objects.create_user(username=f'ctt_user_{idx}', password='Password123!')
            assign_role(user, ROLE_PARTICIPANT)
            client = APIClient()
            client.force_authenticate(user=user)

            start = client.post(f'/api/attempts/exams/{exam.id}/start/', format='json')
            self.assertEqual(start.status_code, 201)
            attempt_id = start.data['id']
            items = client.get(f'/api/attempts/{attempt_id}/questions/').data

            is_high_group = idx < 4
            for item in items:
                if is_high_group or item['question_text'] == 'Item 3 Semua Benar':
                    target_label = 'Benar'
                else:
                    target_label = 'Distraktor Efektif'
                chosen_opt = next(
                    o['id'] for o in item['options'] if o['option_text'] == target_label
                )
                client.put(
                    f'/api/attempts/{attempt_id}/responses/',
                    data={'item_id': item['id'], 'selected_option_id': chosen_opt},
                    format='json',
                )

            sub = client.post(f'/api/attempts/{attempt_id}/submit/', format='json')
            self.assertEqual(sub.status_code, 200)

        # Trigger CTT analysis run
        run_res = self.admin_client.post(
            f'/api/attempts/revisions/{revision.id}/analysis-runs/',
            data={'async_mode': False},
            format='json',
        )
        self.assertEqual(run_res.status_code, 201)
        run_data = run_res.data
        self.assertEqual(run_data['status'], 'COMPLETED')
        self.assertEqual(run_data['sample_size'], 8)

        stats_by_order = {row['question_order']: row for row in run_data['item_statistics']}

        # Item 1 (discriminating): upper 27% (2/2 correct) - lower 27% (0/2 correct) = +1.00000
        self.assertEqual(stats_by_order[1]['discrimination_index'], '1.00000')
        self.assertEqual(stats_by_order[1]['item_total_correlation'], '1.00000')
        self.assertEqual(stats_by_order[1]['facility_index'], '0.50000')

        # Item 3 (everyone correct): discrimination = 0.00000, item_total_correlation = None (zero variance)
        self.assertEqual(stats_by_order[3]['discrimination_index'], '0.00000')
        self.assertIsNone(stats_by_order[3]['item_total_correlation'])

        # Distractor effectiveness on Item 1:
        item1_id = stats_by_order[1]['item']
        item1_distractors = {
            row['option_order']: row
            for row in run_data['distractor_statistics']
            if row['item_id'] == item1_id
        }
        # Option 1 (Key): is_effective is None
        self.assertTrue(item1_distractors[1]['is_correct_snapshot'])
        self.assertIsNone(item1_distractors[1]['is_effective'])
        # Option 2 (Distraktor Efektif: 50% selected, lower rest-of-test score than key): True
        self.assertEqual(item1_distractors[2]['selection_count'], 4)
        self.assertTrue(item1_distractors[2]['is_effective'])
        # Option 3 (Distraktor Kosong: 0% selected < 5%): False
        self.assertEqual(item1_distractors[3]['selection_count'], 0)
        self.assertFalse(item1_distractors[3]['is_effective'])
