import io
from decimal import Decimal

from django.contrib.auth import get_user_model
from django.core.files.uploadedfile import SimpleUploadedFile
from openpyxl import Workbook
from rest_framework.test import APIClient, APITestCase

from config.permissions import (
    ROLE_ADMIN,
    ROLE_AUTHOR,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)

from .models import (
    AssessmentCategory,
    EducationLevel,
    QuestionAuditLog,
    QuestionStatusHistory,
    QuestionVersion,
    Subject,
    Topic,
)

User = get_user_model()


class QuestionBulkImportTests(APITestCase):
    def setUp(self):
        ensure_default_roles()
        self.admin = User.objects.create_user(username='imp_admin', password='password123')
        assign_role(self.admin, ROLE_ADMIN)

        self.author = User.objects.create_user(username='imp_author', password='password123')
        assign_role(self.author, ROLE_AUTHOR)

        self.participant = User.objects.create_user(username='imp_peserta', password='password123')
        assign_role(self.participant, ROLE_PARTICIPANT)

        AssessmentCategory.objects.create(code='CPNS', name='CPNS')
        AssessmentCategory.objects.create(code='UTBK', name='UTBK')

        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

        self.author_client = APIClient()
        self.author_client.force_authenticate(user=self.author)

        self.participant_client = APIClient()
        self.participant_client.force_authenticate(user=self.participant)

    def test_download_import_template_csv(self):
        forbidden = self.participant_client.get('/api/questions/import/template/')
        self.assertEqual(forbidden.status_code, 403)

        res = self.author_client.get('/api/questions/import/template/')
        self.assertEqual(res.status_code, 200)
        self.assertIn('text/csv', res['Content-Type'])
        content = res.content.decode('utf-8-sig')
        self.assertIn('question_text,question_type,difficulty', content)
        self.assertIn('score_a,score_b,score_c,score_d,score_e', content)

    def test_import_csv_with_tkp_scores_numerical_and_row_errors(self):
        csv_body = (
            'question_text,question_type,difficulty,category_code,'
            'option_a,option_b,option_c,option_d,option_e,correct_options,'
            'score_a,score_b,score_c,score_d,score_e,expected_answer_text,numerical_tolerance,explanation\n'
            '"Sikap TKP pelayanan publik?",SINGLE_CHOICE,MEDIUM,CPNS,'
            '"Sangat ramah","Ramah","Biasa","Kurang","Tidak",A,5,4,3,2,1,,,"Poin 5 terbaik"\n'
            '"Nilai $x$ dari $2x = 10$?",NUMERICAL,EASY,UTBK,'
            ',,,,,,,,,,,"5","0.01","$x=5$"\n'
            '"Soal rusak tanpa opsi",SINGLE_CHOICE,EASY,CPNS,'
            '"Hanya satu opsi",,,,,A,,,,,,,,,\n'
        ).encode('utf-8')
        upload = SimpleUploadedFile('soal.csv', csv_body, content_type='text/csv')

        # Author cannot auto_publish (403)
        denied = self.author_client.post(
            '/api/questions/import/',
            data={'file': upload, 'auto_publish': True},
            format='multipart',
        )
        self.assertEqual(denied.status_code, 403)

        # Author imports as DRAFT cleanly with partial row error report
        upload2 = SimpleUploadedFile('soal.csv', csv_body, content_type='text/csv')
        res = self.author_client.post(
            '/api/questions/import/',
            data={'file': upload2},
            format='multipart',
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data['total_rows'], 3)
        self.assertEqual(res.data['created_count'], 2)
        self.assertEqual(res.data['failed_count'], 1)
        self.assertEqual(res.data['workflow_status'], QuestionVersion.WorkflowStatus.DRAFT)
        self.assertEqual(res.data['errors'][0]['row'], 4)

        tkp_ver = QuestionVersion.objects.get(pk=res.data['created_version_ids'][0])
        self.assertEqual(tkp_ver.options.count(), 5)
        self.assertEqual(tkp_ver.options.get(order=1).option_score, Decimal('5.000'))
        self.assertEqual(tkp_ver.options.get(order=5).option_score, Decimal('1.000'))

        num_ver = QuestionVersion.objects.get(pk=res.data['created_version_ids'][1])
        self.assertEqual(num_ver.expected_answer_text, '5')
        self.assertEqual(num_ver.numerical_tolerance, Decimal('0.01000'))

    def test_import_xlsx_with_admin_auto_publish(self):
        wb = Workbook()
        ws = wb.active
        ws.append([
            'question_text',
            'question_type',
            'difficulty',
            'category_code',
            'option_a',
            'option_b',
            'option_c',
            'correct_options',
            'explanation',
        ])
        ws.append([
            'Pilih semua bilangan genap:',
            'MULTIPLE_CHOICE',
            'EASY',
            'UTBK',
            '2',
            '3',
            '4',
            'A,C',
            'Bilangan genap habis dibagi 2.',
        ])
        buf = io.BytesIO()
        wb.save(buf)
        xlsx_upload = SimpleUploadedFile(
            'bank_soal.xlsx',
            buf.getvalue(),
            content_type='application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
        )

        res = self.admin_client.post(
            '/api/questions/import/',
            data={'file': xlsx_upload, 'auto_publish': True},
            format='multipart',
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data['created_count'], 1)
        self.assertEqual(res.data['workflow_status'], QuestionVersion.WorkflowStatus.PUBLISHED)
        ver = QuestionVersion.objects.get(pk=res.data['created_version_ids'][0])
        self.assertEqual(ver.workflow_status, QuestionVersion.WorkflowStatus.PUBLISHED)
        correct_texts = list(ver.options.filter(is_correct=True).values_list('option_text', flat=True))
        self.assertEqual(correct_texts, ['2', '4'])

    def test_import_csv_records_audit_log_optional_metadata_and_full_difficulty_error(self):
        lvl = EducationLevel.objects.create(code='SMA_SMK', name='SMA / MA / SMK')
        subj = Subject.objects.create(code='MAT-IMP', name='Matematika')
        topic = Topic.objects.create(subject=subj, code='ALG-IMP', name='Aljabar')

        csv_body = (
            'question_text,question_type,difficulty,category_code,'
            'option_a,option_b,correct_options,explanation,'
            'question_code,education_level_code,subject_code,topic_code,source_name,estimated_time_seconds\n'
            '"Hasil 3 + 4?",SINGLE_CHOICE,VERY_EASY,UTBK,6,7,B,"3+4=7",'
            'IMP-UTBK-001,SMA_SMK,MAT-IMP,ALG-IMP,"Bank Soal Internal",75\n'
            '"Soal level tidak valid",SINGLE_CHOICE,IMPOSSIBLE,UTBK,1,2,A,"",'
            'IMP-UTBK-002,SMA_SMK,MAT-IMP,ALG-IMP,"Bank Soal Internal",60\n'
        ).encode('utf-8')
        upload = SimpleUploadedFile('metadata_import.csv', csv_body, content_type='text/csv')
        res = self.author_client.post(
            '/api/questions/import/',
            data={'file': upload},
            format='multipart',
        )
        self.assertEqual(res.status_code, 201)
        self.assertEqual(res.data['created_count'], 1)
        self.assertEqual(res.data['failed_count'], 1)
        # Error message dynamically lists all 5 difficulty levels including VERY_HARD
        self.assertIn('VERY_HARD', res.data['errors'][0]['message'])

        ver = QuestionVersion.objects.select_related(
            'question', 'education_level', 'subject', 'topic', 'source'
        ).get(pk=res.data['created_version_ids'][0])
        self.assertEqual(ver.question.code, 'IMP-UTBK-001')
        self.assertEqual(ver.education_level_id, lvl.id)
        self.assertEqual(ver.subject_id, subj.id)
        self.assertEqual(ver.topic_id, topic.id)
        self.assertEqual(ver.source.name, 'Bank Soal Internal')
        self.assertEqual(ver.estimated_time_seconds, 75)

        # Audit log & status history recorded for imported question
        self.assertTrue(
            QuestionStatusHistory.objects.filter(
                version=ver,
                to_status=QuestionVersion.WorkflowStatus.DRAFT,
                changed_by=self.author,
            ).exists()
        )
        self.assertTrue(
            QuestionAuditLog.objects.filter(
                question=ver.question,
                version=ver,
                actor=self.author,
                action=QuestionAuditLog.Action.IMPORTED,
            ).exists()
        )
