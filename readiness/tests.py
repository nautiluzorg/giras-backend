from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from rest_framework.test import APITestCase

User = get_user_model()


class ReadinessTrackerTests(APITestCase):
    def setUp(self):
        self.admin_group, _ = Group.objects.get_or_create(name='Admin')
        self.participant_group, _ = Group.objects.get_or_create(name='Participant')

        self.admin = User.objects.create_user(
            username='readiness_admin',
            email='readiness_admin@example.com',
            password='Password123!',
            is_staff=True,
        )
        self.admin.groups.add(self.admin_group)

        self.student1 = User.objects.create_user(
            username='readiness_s1',
            email='readiness_s1@example.com',
            password='Password123!',
        )
        self.student1.groups.add(self.participant_group)

        self.student2 = User.objects.create_user(
            username='readiness_s2',
            email='readiness_s2@example.com',
            password='Password123!',
        )
        self.student2.groups.add(self.participant_group)

    def test_fitness_and_snbp_readiness_tracks_summary_and_isolation(self):
        # Participant blocked from admin endpoint
        self.client.force_authenticate(self.student1)
        self.assertEqual(self.client.get('/api/readiness/admin/tracks/').status_code, 403)

        # Admin creates Kesamaptaan track & metrics
        self.client.force_authenticate(self.admin)
        t_fit = self.client.post(
            '/api/readiness/admin/tracks/',
            {
                'slug': 'kesamaptaan-kedinasan',
                'title': 'Logbook Latihan Kesamaptaan Kedinasan / TNI-POLRI',
                'category_type': 'PHYSICAL_FITNESS',
                'description': 'Pantau progres latihan lari, push-up, dan checklist berkas.',
            },
            format='json',
        )
        self.assertEqual(t_fit.status_code, 201, t_fit.data)
        fit_id = t_fit.data['id']
        self.assertFalse(t_fit.data['is_cbt_replacement'])
        self.assertIn('bukan pengganti tes jasmani resmi', t_fit.data['effective_disclaimer'].lower())

        m_run = self.client.post(
            f'/api/readiness/admin/tracks/{fit_id}/metrics/',
            {
                'code': 'LARI_12M',
                'name': 'Lari 12 Menit',
                'metric_type': 'NUMERIC',
                'unit': 'meter',
                'target_value': '2400.000',
                'higher_is_better': True,
            },
            format='json',
        )
        self.assertEqual(m_run.status_code, 201, m_run.data)
        run_id = m_run.data['id']

        m_shuttle = self.client.post(
            f'/api/readiness/admin/tracks/{fit_id}/metrics/',
            {
                'code': 'SHUTTLE_RUN',
                'name': 'Shuttle Run (Waktu Tempuh)',
                'metric_type': 'NUMERIC',
                'unit': 'detik',
                'target_value': '18.000',
                'higher_is_better': False,
            },
            format='json',
        )
        self.assertEqual(m_shuttle.status_code, 201)
        shuttle_id = m_shuttle.data['id']

        m_check = self.client.post(
            f'/api/readiness/admin/tracks/{fit_id}/metrics/',
            {
                'code': 'MCU_AWAL',
                'name': 'Cek Kesehatan Mandiri Awal',
                'metric_type': 'CHECKLIST',
            },
            format='json',
        )
        self.assertEqual(m_check.status_code, 201)
        check_id = m_check.data['id']

        # Admin creates SNBP Academic Portfolio track
        t_snbp = self.client.post(
            '/api/readiness/admin/tracks/',
            {
                'slug': 'pemetaan-snbp',
                'title': 'Pemetaan Kesiapan Rapor & Prestasi SNBP',
                'category_type': 'ACADEMIC_PORTFOLIO',
            },
            format='json',
        )
        self.assertEqual(t_snbp.status_code, 201)
        snbp_id = t_snbp.data['id']
        self.assertIn('bukan ujian cbt', t_snbp.data['effective_disclaimer'].lower())

        m_sem1 = self.client.post(
            f'/api/readiness/admin/tracks/{snbp_id}/metrics/',
            {
                'code': 'RAPOR_SEM1',
                'name': 'Rata-rata Rapor Semester 1',
                'metric_type': 'GRADE_AVG',
                'unit': 'poin',
                'target_value': '88.000',
            },
            format='json',
        )
        self.assertEqual(m_sem1.status_code, 201)
        sem1_id = m_sem1.data['id']

        # Student 1 logs entries
        self.client.force_authenticate(self.student1)
        e1 = self.client.post(
            '/api/readiness/entries/',
            {'metric': run_id, 'recorded_date': '2026-12-01', 'numeric_value': '2000'},
            format='json',
        )
        self.assertEqual(e1.status_code, 201)
        e1_id = e1.data['id']

        e2 = self.client.post(
            '/api/readiness/entries/',
            {'metric': run_id, 'recorded_date': '2026-12-10', 'numeric_value': '2500'},
            format='json',
        )
        self.assertEqual(e2.status_code, 201)

        e3 = self.client.post(
            '/api/readiness/entries/',
            {'metric': shuttle_id, 'recorded_date': '2026-12-10', 'numeric_value': '17.5'},
            format='json',
        )
        self.assertEqual(e3.status_code, 201)

        e4 = self.client.post(
            '/api/readiness/entries/',
            {'metric': check_id, 'recorded_date': '2026-12-10', 'is_completed': True},
            format='json',
        )
        self.assertEqual(e4.status_code, 201)

        # Invalid SNBP grade > 100 rejected
        bad_grade = self.client.post(
            '/api/readiness/entries/',
            {'metric': sem1_id, 'numeric_value': '105'},
            format='json',
        )
        self.assertEqual(bad_grade.status_code, 400)

        ok_grade = self.client.post(
            '/api/readiness/entries/',
            {'metric': sem1_id, 'period_label': 'Semester 1', 'numeric_value': '90.5'},
            format='json',
        )
        self.assertEqual(ok_grade.status_code, 201)

        # Verify summary for Kesamaptaan
        sum_fit = self.client.get(f'/api/readiness/tracks/{fit_id}/summary/')
        self.assertEqual(sum_fit.status_code, 200)
        self.assertFalse(sum_fit.data['is_cbt_replacement'])
        self.assertEqual(sum_fit.data['checklist_total'], 1)
        self.assertEqual(sum_fit.data['checklist_completed'], 1)
        self.assertEqual(sum_fit.data['checklist_pct'], 100.0)
        self.assertEqual(sum_fit.data['numeric_total'], 2)
        self.assertEqual(sum_fit.data['numeric_on_target'], 2)

        run_summary = next(m for m in sum_fit.data['metrics'] if m['code'] == 'LARI_12M')
        self.assertEqual(Decimal(run_summary['delta_from_first']), Decimal('500.000'))
        self.assertEqual(len(run_summary['history']), 2)

        # Verify summary for SNBP
        sum_snbp = self.client.get(f'/api/readiness/tracks/{snbp_id}/summary/')
        self.assertEqual(sum_snbp.status_code, 200)
        self.assertEqual(sum_snbp.data['grade_avg_mean'], 90.5)

        # Student 2 cannot edit or delete Student 1's entry (404 isolation)
        self.client.force_authenticate(self.student2)
        self.assertEqual(
            self.client.patch(f'/api/readiness/entries/{e1_id}/', {'notes': 'hack'}, format='json').status_code,
            404,
        )
        self.assertEqual(self.client.delete(f'/api/readiness/entries/{e1_id}/').status_code, 404)
