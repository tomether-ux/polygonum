from unittest.mock import patch

from django.contrib.admin.models import LogEntry
from django.contrib.auth.models import Permission, User
from django.core import mail
from django.core.cache import cache
from django.test import Client, TestCase
from django.urls import reverse

from .models import Annuncio, Categoria, Notifica, Provincia, UserProfile
from .moderation_review import CONFIRMATION_MAX_AGE


class ModerationLinkSafetyTests(TestCase):
    def setUp(self):
        provincia = Provincia.objects.create(
            sigla='MI',
            nome='Milano',
            regione='Lombardia',
            latitudine=45.4642,
            longitudine=9.1900,
        )
        self.user = User.objects.create_user(
            username='utente_moderato',
            email='moderato@example.com',
            password='Password-sicura-2026!',
        )
        self.profile = UserProfile.objects.create(
            user=self.user,
            provincia_obj=provincia,
            citta='Milano',
        )
        categoria = Categoria.objects.create(nome='Moderazione link')
        self.annuncio = Annuncio.objects.create(
            utente=self.user,
            titolo='Oggetto da controllare',
            descrizione='Descrizione valida',
            categoria=categoria,
            tipo='offro',
            attivo=True,
        )
        Annuncio.objects.filter(pk=self.annuncio.pk).update(
            moderation_status='pending',
        )
        self.client = Client(enforce_csrf_checks=True)
        self.approve_url = self.url_for('approve')
        self.reject_url = self.url_for('reject')
        self.staff = User.objects.create_user(username='moderatore', is_staff=True)
        self.staff.user_permissions.add(Permission.objects.get(codename='change_annuncio'))
        self.client.force_login(self.staff)

    def url_for(self, action):
        return reverse(f'moderazione_{action}', args=[self.annuncio.pk])

    def review(self, url, *, client=None):
        client = client or self.client
        response = client.get(url)
        self.assertEqual(response.status_code, 200)
        return response.context['confirmation']

    def confirm(self, url, confirmation, *, client=None):
        client = client or self.client
        return client.post(
            url, {'confirmation': confirmation},
            HTTP_X_CSRFTOKEN=client.cookies['csrftoken'].value,
        )

    def assert_announcement_is_pending(self):
        self.annuncio.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertEqual(self.annuncio.moderation_status, 'pending')
        self.assertTrue(self.annuncio.attivo)
        self.assertEqual(self.profile.content_strikes, 0)
        self.assertEqual(Notifica.objects.count(), 0)
        self.assertEqual(LogEntry.objects.count(), 0)

    def test_get_on_both_email_links_is_read_only(self):
        approve_response = self.client.get(self.approve_url)
        reject_response = self.client.get(self.reject_url)

        self.assertEqual(approve_response.status_code, 200)
        self.assertContains(approve_response, 'Conferma approvazione')
        self.assertEqual(reject_response.status_code, 200)
        self.assertContains(reject_response, 'Conferma rifiuto')
        self.assertIn('no-store', approve_response['Cache-Control'])
        self.assertIn('no-store', reject_response['Cache-Control'])
        self.assert_announcement_is_pending()

    def test_post_without_csrf_is_rejected_without_changes(self):
        confirmation = self.review(self.approve_url)
        response = self.client.post(self.approve_url, {'confirmation': confirmation})

        self.assertEqual(response.status_code, 403)
        self.assert_announcement_is_pending()

    def test_confirmed_approval_changes_state_once(self):
        confirmation = self.review(self.approve_url)
        first = self.confirm(self.approve_url, confirmation)
        second = self.confirm(self.approve_url, confirmation)

        self.annuncio.refresh_from_db()
        self.assertEqual(first.status_code, 200)
        self.assertContains(first, 'Annuncio Approvato!')
        self.assertEqual(second.status_code, 409)
        self.assertEqual(self.annuncio.moderation_status, 'approved')
        self.assertTrue(self.annuncio.attivo)
        self.assertEqual(Notifica.objects.count(), 1)
        self.assertEqual(LogEntry.objects.get().user_id, self.staff.pk)

    def test_confirmed_rejection_applies_only_one_strike(self):
        confirmation = self.review(self.reject_url)
        first = self.confirm(self.reject_url, confirmation)
        second = self.confirm(self.reject_url, confirmation)

        self.annuncio.refresh_from_db()
        self.profile.refresh_from_db()
        self.assertEqual(first.status_code, 200)
        self.assertContains(first, 'strike 1/3')
        self.assertEqual(second.status_code, 409)
        self.assertEqual(self.annuncio.moderation_status, 'rejected')
        self.assertFalse(self.annuncio.attivo)
        self.assertEqual(self.profile.content_strikes, 1)
        self.assertEqual(Notifica.objects.count(), 1)
        self.assertEqual(LogEntry.objects.get().user_id, self.staff.pk)

    def test_head_request_cannot_moderate(self):
        response = self.client.head(self.reject_url)

        self.assertEqual(response.status_code, 405)
        self.assert_announcement_is_pending()

    def test_confirmation_is_bound_to_the_action_and_expires(self):
        self.assertEqual(self.confirm(self.reject_url, self.review(self.approve_url)).status_code, 409)
        with patch('django.core.signing.time.time', return_value=1_000):
            confirmation = self.review(self.approve_url)
        with patch('django.core.signing.time.time', return_value=1_001 + CONFIRMATION_MAX_AGE):
            self.assertEqual(self.confirm(self.approve_url, confirmation).status_code, 409)
        self.assert_announcement_is_pending()

    def test_review_requires_staff_with_change_permission(self):
        confirmation = self.review(self.approve_url)
        self.client.logout()
        response = self.client.get(self.approve_url)
        self.assertRedirects(
            response, reverse('admin:login') + '?next=' + self.approve_url,
            fetch_redirect_response=False,
        )
        staff_viewer = User.objects.create_user(username='lettore_staff', is_staff=True)
        staff_viewer.user_permissions.add(Permission.objects.get(codename='view_annuncio'))
        for user in (self.user, staff_viewer):
            with self.subTest(user=user):
                client = Client()
                client.force_login(user)
                self.assertEqual(client.get(self.approve_url).status_code, 403)
                self.assertEqual(
                    client.post(self.approve_url, {'confirmation': confirmation}).status_code, 403,
                )
        self.assert_announcement_is_pending()

    def test_confirmation_cannot_be_used_by_another_moderator(self):
        confirmation = self.review(self.approve_url)
        other = User.objects.create_user(username='altro_staff', is_staff=True)
        other.user_permissions.add(Permission.objects.get(codename='change_annuncio'))
        client = Client(enforce_csrf_checks=True)
        client.force_login(other)
        self.review(self.approve_url, client=client)
        self.assertEqual(self.confirm(self.approve_url, confirmation, client=client).status_code, 409)
        self.assert_announcement_is_pending()

    def test_changes_to_the_announcement_require_a_new_review(self):
        confirmation = self.review(self.reject_url)
        Annuncio.objects.filter(pk=self.annuncio.pk).update(
            descrizione='Nuova descrizione', immagine='image/upload/v2/annunci/nuova.jpg',
        )
        self.assertEqual(self.confirm(self.reject_url, confirmation).status_code, 409)
        self.assert_announcement_is_pending()
        self.assertEqual(self.confirm(self.reject_url, self.review(self.reject_url)).status_code, 200)

    def test_legacy_link_has_no_moderation_authority(self):
        path = '/moderazione/reject/old-link/'
        response = self.client.get(path)
        self.assertRedirects(response, reverse('admin:scambi_annuncio_changelist'))
        self.review(self.reject_url)
        self.assertEqual(self.confirm(path, 'unused').status_code, 405)
        self.assert_announcement_is_pending()

    def test_moderation_email_links_to_staff_review_without_tokens(self):
        # A real delivery runs outside the TestCase's outer transaction.
        with patch('django.db.close_old_connections'), self.settings(
            ADMIN_MODERATION_EMAIL='staff@example.invalid', SITE_URL='https://polygonum.io',
        ):
            self.assertTrue(Annuncio._perform_moderation_sync(self.annuncio.pk, '', delay_seconds=0))
        self.assertIn('https://polygonum.io' + self.approve_url, mail.outbox[0].body)
        self.assertIn('https://polygonum.io' + self.reject_url, mail.outbox[0].body)


class AdminSecurityTests(TestCase):
    def setUp(self):
        cache.clear()
        self.addCleanup(cache.clear)
        self.password = 'Test-only-staff-password'
        self.user = User.objects.create_superuser(
            username='security-admin', email='security-admin@example.invalid', password=self.password,
        )
        self.login_url = reverse('admin:login')

    def test_admin_login_with_csrf_still_works(self):
        client = Client(enforce_csrf_checks=True)
        credentials = {
            'username': self.user.username,
            'password': self.password,
            'next': reverse('admin:index'),
        }
        self.assertEqual(client.post(self.login_url, credentials).status_code, 403)
        self.assertEqual(client.get(self.login_url).status_code, 200)
        response = client.post(
            self.login_url, credentials, HTTP_X_CSRFTOKEN=client.cookies['csrftoken'].value,
        )
        self.assertRedirects(response, reverse('admin:index'))

    def test_administration_login_has_a_temporary_peer_rate_limit(self):
        with patch('django_ratelimit.core.time.time', return_value=10_000):
            for _ in range(10):
                result = self.client.post(self.login_url, {'username': self.user.username})
                self.assertEqual(result.status_code, 200)
            response = self.client.post(self.login_url, {'username': self.user.username})
        self.assertEqual(response.status_code, 429)
        self.assertEqual(response['Retry-After'], '60')
        self.assertIn('no-store', response['Cache-Control'])
        self.assertEqual(self.client.get(self.login_url).status_code, 200)

    def test_view_only_staff_cannot_use_mutating_bulk_actions(self):
        viewer = User.objects.create_user(username='audit-viewer', is_staff=True)
        viewer.user_permissions.add(*Permission.objects.filter(
            codename__in=['view_annuncio', 'view_moderationemailjob'],
        ))
        self.client.force_login(viewer)
        for model, forbidden_actions in [
            ('annuncio', {'approve_annunci', 'reject_annunci', 'force_pending', 'resend_moderation_email'}),
            ('moderationemailjob', {'retry_selected_jobs'}),
        ]:
            response = self.client.get(reverse(f'admin:scambi_{model}_changelist'))
            self.assertEqual(response.status_code, 200)
            model_admin = response.context['cl'].model_admin
            self.assertFalse(forbidden_actions & set(model_admin.get_actions(response.wsgi_request)))
