from django.contrib.auth import get_user_model
from rest_framework.test import APIClient, APITestCase

from config.permissions import (
    ROLE_ADMIN,
    ROLE_AUTHOR,
    ROLE_PARTICIPANT,
    assign_role,
    ensure_default_roles,
)

User = get_user_model()


class MasterDataCRUDAPITests(APITestCase):
    def setUp(self):
        ensure_default_roles()

        self.admin = User.objects.create_user(username='master_admin', password='Password123!')
        assign_role(self.admin, ROLE_ADMIN)

        self.author = User.objects.create_user(username='master_author', password='Password123!')
        assign_role(self.author, ROLE_AUTHOR)

        self.participant = User.objects.create_user(
            username='master_peserta',
            password='Password123!',
        )
        assign_role(self.participant, ROLE_PARTICIPANT)

        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

        self.author_client = APIClient()
        self.author_client.force_authenticate(user=self.author)

        self.participant_client = APIClient()
        self.participant_client.force_authenticate(user=self.participant)

    def test_master_data_rbac_and_full_crud_across_all_10_entities(self):
        # Participant blocked from master endpoints -> 403
        self.assertEqual(self.participant_client.get('/api/master/subjects/').status_code, 403)
        self.assertEqual(self.participant_client.get('/api/master/stimuli/').status_code, 403)

        # Author blocked from creating curriculum master (Subject, QuestionBank) -> 403
        self.assertEqual(
            self.author_client.post(
                '/api/master/subjects/',
                data={'code': 'ILLEGAL', 'name': 'Tidak Boleh'},
                format='json',
            ).status_code,
            403,
        )
        self.assertEqual(
            self.author_client.post(
                '/api/master/question-banks/',
                data={'code': 'BANK-ILLEGAL', 'name': 'Tidak Boleh'},
                format='json',
            ).status_code,
            403,
        )

        # 1. Subject CRUD (Admin)
        subj_res = self.admin_client.post(
            '/api/master/subjects/',
            data={'code': 'BIO-SMA', 'name': 'Biologi SMA', 'description': 'Materi Biologi'},
            format='json',
        )
        self.assertEqual(subj_res.status_code, 201)
        subject_id = subj_res.data['id']
        self.assertEqual(
            self.admin_client.patch(
                f'/api/master/subjects/{subject_id}/',
                data={'name': 'Biologi SMA/MA'},
                format='json',
            ).data['name'],
            'Biologi SMA/MA',
        )

        # 2. Topic CRUD + filter ?subject_id=
        topic_res = self.admin_client.post(
            '/api/master/topics/',
            data={'subject': subject_id, 'code': 'SEL', 'name': 'Biologi Sel'},
            format='json',
        )
        self.assertEqual(topic_res.status_code, 201)
        topic_id = topic_res.data['id']
        topics_list = self.author_client.get(f'/api/master/topics/?subject_id={subject_id}')
        self.assertEqual(topics_list.status_code, 200)
        self.assertEqual(topics_list.data['count'], 1)
        self.assertEqual(topics_list.data['results'][0]['subject_code'], 'BIO-SMA')

        # 3. Subtopic CRUD + filter ?topic_id=
        sub_res = self.admin_client.post(
            '/api/master/subtopics/',
            data={'topic': topic_id, 'code': 'MITO', 'name': 'Mitokondria'},
            format='json',
        )
        self.assertEqual(sub_res.status_code, 201)
        subtopic_id = sub_res.data['id']
        self.assertEqual(
            self.author_client.get(f'/api/master/subtopics/?topic_id={topic_id}').data['count'],
            1,
        )
        self.assertEqual(
            self.admin_client.get(f'/api/master/subtopics/{subtopic_id}/').status_code,
            200,
        )

        # 4. Competency CRUD
        comp_res = self.admin_client.post(
            '/api/master/competencies/',
            data={'code': 'COMP-SCI', 'name': 'Literasi Sains'},
            format='json',
        )
        self.assertEqual(comp_res.status_code, 201)
        self.assertEqual(
            self.author_client.get('/api/master/competencies/?search=Sains').data['count'],
            1,
        )

        # 5. LearningObjective & 6. LearningIndicator CRUD + filter ?objective_id=
        obj_res = self.admin_client.post(
            '/api/master/learning-objectives/',
            data={'code': 'LO-BIO-01', 'name': 'Memahami organel sel'},
            format='json',
        )
        self.assertEqual(obj_res.status_code, 201)
        objective_id = obj_res.data['id']

        ind_res = self.admin_client.post(
            '/api/master/learning-indicators/',
            data={
                'objective': objective_id,
                'code': 'IND-BIO-01',
                'name': 'Menjelaskan fungsi mitokondria',
            },
            format='json',
        )
        self.assertEqual(ind_res.status_code, 201)
        self.assertEqual(
            self.author_client.get(
                f'/api/master/learning-indicators/?objective_id={objective_id}'
            ).data['count'],
            1,
        )

        # 7. QuestionSource CRUD (Author allowed!)
        src_res = self.author_client.post(
            '/api/master/sources/',
            data={
                'source_type': 'INTERNAL',
                'name': 'Tim Penulis Biologi GIRAS',
                'rights_owner': 'GIRAS Content Team',
                'license_type': 'Internal Proprietary',
            },
            format='json',
        )
        self.assertEqual(src_res.status_code, 201)
        source_id = src_res.data['id']
        self.assertEqual(
            self.author_client.get('/api/master/sources/?source_type=INTERNAL').data['count'],
            1,
        )

        # 8. Tag CRUD (Author allowed!)
        tag_res = self.author_client.post(
            '/api/master/tags/',
            data={'name': 'Kurikulum Merdeka', 'slug': 'kurikulum-merdeka'},
            format='json',
        )
        self.assertEqual(tag_res.status_code, 201)
        self.assertEqual(
            self.author_client.patch(
                f'/api/master/tags/{tag_res.data["id"]}/',
                data={'name': 'Kurikulum Merdeka 2026'},
                format='json',
            ).data['name'],
            'Kurikulum Merdeka 2026',
        )

        # 9. QuestionStimulus CRUD (Author allowed, auto-sets created_by!)
        stim_res = self.author_client.post(
            '/api/master/stimuli/',
            data={
                'title': 'Wacana Respirasi Seluler',
                'content': 'Mitokondria menghasilkan ATP melalui respirasi aerob.',
                'source': source_id,
            },
            format='json',
        )
        self.assertEqual(stim_res.status_code, 201)
        self.assertEqual(stim_res.data['created_by'], self.author.id)
        self.assertEqual(stim_res.data['source_name'], 'Tim Penulis Biologi GIRAS')

        # 10. QuestionBank CRUD (Admin, auto-sets owner)
        bank_res = self.admin_client.post(
            '/api/master/question-banks/',
            data={'code': 'BANK-BIO-2026', 'name': 'Bank Soal Biologi 2026'},
            format='json',
        )
        self.assertEqual(bank_res.status_code, 201)
        self.assertEqual(bank_res.data['owner'], self.admin.id)
        self.assertEqual(
            self.author_client.get('/api/master/question-banks/?is_active=true').data['count'],
            1,
        )
