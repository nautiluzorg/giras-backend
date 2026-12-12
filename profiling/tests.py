from decimal import Decimal

from django.contrib.auth import get_user_model
from django.contrib.auth.models import Group
from rest_framework.test import APITestCase

from exams.models import Exam
from exams.services import create_draft_revision, publish_assessment_revision
from organizations.models import Organization, OrganizationMember
from profiling.models import AssessmentDimension
from questions.models import Question, QuestionVersion
from questions.services.authoring import create_new_question_version
from questions.services.review import (
    publish_question_version,
    review_question_version,
    submit_version_for_review,
)

User = get_user_model()


class MultiDimensionalProfilingTests(APITestCase):
    def setUp(self):
        self.author_group, _ = Group.objects.get_or_create(name='Author')
        self.reviewer_group, _ = Group.objects.get_or_create(name='Reviewer')
        self.participant_group, _ = Group.objects.get_or_create(name='Participant')

        self.author = User.objects.create_user(
            username='prof_author',
            email='prof_author@example.com',
            password='Password123!',
        )
        self.author.groups.add(self.author_group, self.reviewer_group)

        self.participant = User.objects.create_user(
            username='prof_student',
            email='prof_student@example.com',
            password='Password123!',
        )
        self.participant.groups.add(self.participant_group)

    def test_end_to_end_profiling_dimensions_versioning_and_non_diagnostic_result(self):
        self.client.force_authenticate(self.author)

        # 1. Create 2 dynamic dimensions (zero hard-code)
        d1_res = self.client.post(
            '/api/profiling/dimensions/',
            {
                'framework_code': 'INTEREST',
                'code': 'ANALYTICAL',
                'name': 'Analitis & Investigatif',
                'color_hex': '#0037b0',
                'display_order': 1,
            },
            format='json',
        )
        self.assertEqual(d1_res.status_code, 201, d1_res.data)
        d1_id = d1_res.data['id']

        d2_res = self.client.post(
            '/api/profiling/dimensions/',
            {
                'framework_code': 'INTEREST',
                'code': 'CREATIVE',
                'name': 'Kreatif & Artistik',
                'color_hex': '#9a4200',
                'display_order': 2,
            },
            format='json',
        )
        self.assertEqual(d2_res.status_code, 201, d2_res.data)
        d2_id = d2_res.data['id']

        # Duplicate global code rejected
        dup_res = self.client.post(
            '/api/profiling/dimensions/',
            {'code': 'ANALYTICAL', 'name': 'Duplicate'},
            format='json',
        )
        self.assertEqual(dup_res.status_code, 400)

        # Add interpretation bands
        b1 = self.client.post(
            f'/api/profiling/dimensions/{d1_id}/bands/',
            {
                'label': 'Sangat Menonjol',
                'min_percentage': '70.00',
                'max_percentage': '100.00',
                'summary': 'Anda cenderung menikmati pemecahan masalah berbasis data dan logika.',
                'recommendations': 'Eksplorasi proyek riset, analitik data, atau rekayasa.',
            },
            format='json',
        )
        self.assertEqual(b1.status_code, 201, b1.data)

        b2 = self.client.post(
            f'/api/profiling/dimensions/{d2_id}/bands/',
            {
                'label': 'Tahap Eksplorasi',
                'min_percentage': '0.00',
                'max_percentage': '50.00',
                'summary': 'Minat artistik masih terbuka untuk dieksplorasi lebih lanjut.',
                'recommendations': 'Coba lokakarya desain atau storytelling.',
            },
            format='json',
        )
        self.assertEqual(b2.status_code, 201, b2.data)

        # 2. Author 2 profiling items WITHOUT is_correct=True (weighted by dimension_weights)
        q1_res = self.client.post(
            '/api/questions/',
            {
                'question_text': 'Ketika menghadapi masalah baru, pendekatan mana yang paling Anda sukai?',
                'question_type': Question.QuestionType.SINGLE_CHOICE,
                'difficulty': Question.Difficulty.MEDIUM,
                'options': [
                    {
                        'option_text': 'Menganalisis data dan pola terlebih dahulu',
                        'is_correct': False,
                        'dimension_weights': [{'dimension_id': d1_id, 'weight': '4.000'}],
                    },
                    {
                        'option_text': 'Membuat sketsa ide visual yang unik',
                        'is_correct': False,
                        'dimension_weights': [{'dimension_id': d2_id, 'weight': '4.000'}],
                    },
                ],
            },
            format='json',
        )
        self.assertEqual(q1_res.status_code, 201, q1_res.data)
        qv1 = QuestionVersion.objects.get(pk=q1_res.data['id'])
        self.assertEqual(len(q1_res.data['options'][0]['dimension_weights']), 1)

        # Branching clones dimension_weights cleanly (zero data loss)
        qv1_v2 = create_new_question_version(qv1.question, source_version=qv1, author=self.author)
        self.assertEqual(qv1_v2.options.first().dimension_weights.count(), 1)

        # Cannot delete in-use dimension
        del_in_use = self.client.delete(f'/api/profiling/dimensions/{d1_id}/')
        self.assertEqual(del_in_use.status_code, 400)

        q2_res = self.client.post(
            '/api/questions/',
            {
                'question_text': 'Aktivitas akhir pekan yang paling menarik bagi Anda:',
                'question_type': Question.QuestionType.SINGLE_CHOICE,
                'difficulty': Question.Difficulty.MEDIUM,
                'options': [
                    {
                        'option_text': 'Memecahkan teka-teki logika / coding',
                        'is_correct': False,
                        'dimension_weights': [{'dimension_id': d1_id, 'weight': '4.000'}],
                    },
                    {
                        'option_text': 'Melukis atau menulis cerita fiksi',
                        'is_correct': False,
                        'dimension_weights': [{'dimension_id': d2_id, 'weight': '4.000'}],
                    },
                ],
            },
            format='json',
        )
        self.assertEqual(q2_res.status_code, 201, q2_res.data)
        qv2 = QuestionVersion.objects.get(pk=q2_res.data['id'])

        for qv in (qv1_v2, qv2):
            submit_version_for_review(qv, actor=self.author)
            review_question_version(qv, reviewer=self.author, decision='APPROVED', comments='OK')
            publish_question_version(qv, actor=self.author)

        # 3. Publish profiling exam revision
        exam = Exam.objects.create(
            title='Eksplorasi Minat & Potensi Belajar (Non-Diagnostik)',
            duration=20,
            is_active=True,
            is_free=True,
        )
        rev = create_draft_revision(exam, created_by=self.author)
        publish_assessment_revision(rev, item_specs=[qv1_v2, qv2])

        # Verify immutable snapshot persisted dimension weights
        items = list(rev.items.prefetch_related('options').order_by('question_order'))
        self.assertEqual(len(items[0].options.first().dimension_weights_snapshot), 1)

        # 4. Participant answers both items choosing ANALYTICAL (100% ANALYTICAL, 0% CREATIVE)
        self.client.force_authenticate(self.participant)
        start_res = self.client.post(f'/api/attempts/exams/{exam.id}/start/', {}, format='json')
        self.assertEqual(start_res.status_code, 201)
        attempt_id = start_res.data['id']

        for item in items:
            analytical_opt = next(
                opt for opt in item.options.all()
                if any(w['code'] == 'ANALYTICAL' for w in opt.dimension_weights_snapshot)
            )
            save_res = self.client.put(
                f'/api/attempts/{attempt_id}/responses/',
                {'item_id': item.id, 'selected_option_id': analytical_opt.id},
                format='json',
            )
            self.assertEqual(save_res.status_code, 200)

        sub_res = self.client.post(f'/api/attempts/{attempt_id}/submit/')
        self.assertEqual(sub_res.status_code, 200)
        profile = sub_res.data['dimension_profile']
        self.assertIsNotNone(profile)
        self.assertTrue(profile['is_non_diagnostic'])
        self.assertIn('non-diagnostik', profile['disclaimer'].lower())
        self.assertEqual(len(profile['dimensions']), 2)

        top = profile['dimensions'][0]
        self.assertEqual(top['code'], 'ANALYTICAL')
        self.assertEqual(Decimal(top['percentage']), Decimal('100.000'))
        self.assertEqual(top['rank'], 1)
        self.assertEqual(top['band_label'], 'Sangat Menonjol')
        self.assertIn('data dan logika', top['interpretation_summary'])

        second = profile['dimensions'][1]
        self.assertEqual(second['code'], 'CREATIVE')
        self.assertEqual(Decimal(second['percentage']), Decimal('0.000'))
        self.assertEqual(second['band_label'], 'Tahap Eksplorasi')

        # Also present identically in GET /result/
        res_detail = self.client.get(f'/api/attempts/{attempt_id}/result/')
        self.assertEqual(res_detail.status_code, 200)
        self.assertEqual(res_detail.data['dimension_profile']['dimensions'][0]['code'], 'ANALYTICAL')

    def test_org_dimension_tenant_isolation(self):
        org_a = Organization.objects.create(code='PROF-A', name='Org Prof A', slug='org-prof-a')
        org_b = Organization.objects.create(code='PROF-B', name='Org Prof B', slug='org-prof-b')
        trainer_a = User.objects.create_user(username='prof_ta', password='Password123!')
        trainer_b = User.objects.create_user(username='prof_tb', password='Password123!')
        OrganizationMember.objects.create(organization=org_a, user=trainer_a, role=OrganizationMember.Role.TRAINER)
        OrganizationMember.objects.create(organization=org_b, user=trainer_b, role=OrganizationMember.Role.TRAINER)

        self.client.force_authenticate(trainer_a)
        res_a = self.client.post(
            f'/api/organizations/{org_a.id}/profiling/dimensions/',
            {'framework_code': 'EQ', 'code': 'EMPATHY', 'name': 'Empati'},
            format='json',
        )
        self.assertEqual(res_a.status_code, 201, res_a.data)
        dim_a_id = res_a.data['id']

        # Trainer B cannot inspect Org A's dimension via org B or org A URL
        self.client.force_authenticate(trainer_b)
        self.assertEqual(
            self.client.get(f'/api/organizations/{org_b.id}/profiling/dimensions/{dim_a_id}/').status_code,
            404,
        )
        self.assertEqual(
            self.client.get(f'/api/organizations/{org_a.id}/profiling/dimensions/{dim_a_id}/').status_code,
            403,
        )

        # Trainer B cannot attach Org A's private dimension to Org B's question
        q_cross = self.client.post(
            f'/api/organizations/{org_b.id}/questions/',
            {
                'question_text': 'Cross-tenant dimension attempt',
                'question_type': Question.QuestionType.SINGLE_CHOICE,
                'difficulty': Question.Difficulty.MEDIUM,
                'options': [
                    {
                        'option_text': 'Opt 1',
                        'is_correct': False,
                        'dimension_weights': [{'dimension_id': dim_a_id, 'weight': '2'}],
                    },
                    {
                        'option_text': 'Opt 2',
                        'is_correct': False,
                        'dimension_weights': [{'dimension_id': dim_a_id, 'weight': '1'}],
                    },
                ],
            },
            format='json',
        )
        self.assertEqual(q_cross.status_code, 400)
        self.assertTrue(AssessmentDimension.objects.filter(pk=dim_a_id, organization=org_a).exists())
