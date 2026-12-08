from django.contrib.auth import get_user_model
from django.core.cache import cache
from rest_framework.test import APIClient, APITestCase

from billing.models import TryoutPackage
from config.permissions import ROLE_ADMIN, assign_role, ensure_default_roles

User = get_user_model()


class PublicCatalogCacheTests(APITestCase):
    def setUp(self):
        cache.clear()
        ensure_default_roles()
        self.admin = User.objects.create_user(username='cache_admin', password='password123')
        assign_role(self.admin, ROLE_ADMIN)

        self.pkg = TryoutPackage.objects.create(
            code='CACHE-PKG-1',
            slug='cache-pkg-1',
            title='Paket Awal',
            price_idr=25000,
            is_active=True,
        )
        self.anon = APIClient()
        self.admin_client = APIClient()
        self.admin_client.force_authenticate(user=self.admin)

    def test_public_catalog_caches_and_invalidates_on_admin_update(self):
        first = self.anon.get('/api/billing/packages/')
        self.assertEqual(first.status_code, 200)
        self.assertEqual(first.data[0]['title'], 'Paket Awal')

        # Admin updates title -> versioned cache automatically invalidates
        patch = self.admin_client.patch(
            f'/api/billing/admin/packages/{self.pkg.id}/',
            data={'title': 'Paket Terbaru 2026'},
            format='json',
        )
        self.assertEqual(patch.status_code, 200)

        second = self.anon.get('/api/billing/packages/')
        self.assertEqual(second.status_code, 200)
        self.assertEqual(second.data[0]['title'], 'Paket Terbaru 2026')
