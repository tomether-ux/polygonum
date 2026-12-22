import importlib
import json
from types import SimpleNamespace
from unittest.mock import Mock

from django.apps import apps
from django.contrib.auth.models import User
from django.core.cache import caches
from django.db import connection
from django.http import HttpResponse
from django.test import RequestFactory, SimpleTestCase, TestCase
from django.urls import reverse

from .chain_display import filter_and_window_chains, phone_exchange_steps, saved_chain_preview
from .chain_preload import invalidate_chain_preload, preload_chain_page
from .models import Annuncio, Categoria
from .value_bands import order_by_value_band


class ChainPresentationTests(SimpleTestCase):
    def test_saved_chain_snapshot_matches_incoming_offer(self):
        preview = saved_chain_preview({
            'utenti': [{'user': 'giulia'}, {'user': 'luca'}],
            'scambi_opzioni': [
                {'da_user': 1, 'a_user': 2, 'opzioni': [{'offerta': 'giulia - offro: Sintetizzatore', 'selezionata': True}]},
                {'da_user': 2, 'a_user': 1, 'opzioni': [{'offerta': 'luca - offro: Chitarra', 'selezionata': True}]},
            ],
        }, SimpleNamespace(pk=1))
        self.assertEqual(preview, {'participants': ['giulia', 'luca'], 'offered': 'Sintetizzatore', 'received': 'Chitarra'})
        self.assertEqual(saved_chain_preview({'utenti': 42, 'scambi_opzioni': None}, SimpleNamespace(pk=1))['participants'], [])

    def test_filter_before_window_and_page_counts(self):
        chains = [
            {
                'id_ciclo': str(i),
                'utenti': [{'user': SimpleNamespace(id=1)}, {'user': SimpleNamespace(id=i + 2)}],
                'usa_sinonimi': i < 21,
                'ha_match_parziali': False,
            }
            for i in range(50)
        ]
        visible, total, counts, _ = filter_and_window_chains(
            chains, filters={'include_synonyms': False}, user_id=1, per_length_limit=20,
        )
        self.assertEqual(total, 29)
        self.assertEqual(counts[2], 29)
        self.assertEqual(len(visible), 20)
        self.assertEqual(visible[0]['id_ciclo'], '21')
        visible, total, counts, page = filter_and_window_chains(
            chains, filters={'include_synonyms': False}, page=2, page_size=20, user_id=1,
        )
        self.assertEqual(page.paginator.count, 29)
        self.assertEqual(len(visible), 9)

    def test_receives_preceding_users_offer_and_real_compatible_requests(self):
        users = [SimpleNamespace(id=i, username=f'user{i}') for i in range(1, 4)]
        offers = [SimpleNamespace(id=10 + i, titolo=f'Offerta {i}') for i in range(3)]
        wanted = [SimpleNamespace(id=20 + i, titolo=f'Cerco {i}') for i in range(3)]
        alternative = SimpleNamespace(id=30, titolo='Altra richiesta')
        chain = {
            'utenti': [{'user': user, 'offerta': offer, 'richiede': request}
                       for user, offer, request in zip(users, offers, wanted)],
            'scambi_opzioni': [
                {'da_user': 1, 'a_user': 2, 'opzioni': [{'offerta': offers[0], 'richiesta': wanted[1], 'selezionata': True}]},
                {'da_user': 2, 'a_user': 3, 'opzioni': [{'offerta': offers[1], 'richiesta': wanted[2], 'selezionata': True}]},
                {'da_user': 3, 'a_user': 1, 'opzioni': [
                    {'offerta': offers[2], 'richiesta': wanted[0], 'selezionata': True},
                    {'offerta': offers[2], 'richiesta': alternative, 'selezionata': False},
                ]},
            ],
        }
        rows = phone_exchange_steps(chain, 1)
        self.assertEqual(rows[0]['offered'], [offers[0]])
        self.assertEqual(rows[0]['received'], [offers[2]])
        self.assertEqual(rows[1]['received'], [offers[0]])
        self.assertEqual([pair['request'] for pair in rows[0]['matches']], [wanted[0], alternative])


class ChainPreloadTests(SimpleTestCase):
    def setUp(self):
        caches['chain_preloads'].clear()
        self.factory = RequestFactory()

    def request(self, path, session='session-A', user=1, preload=False):
        request = self.factory.get(path, **({'HTTP_X_POLYGONUM_PRELOAD': '1'} if preload else {}))
        request.user = SimpleNamespace(pk=user, is_authenticated=True)
        request.session = SimpleNamespace(session_key=session)
        return request

    def test_prepared_page_is_private_and_consumed_without_running_view_again(self):
        view = Mock(side_effect=lambda request: HttpResponse(f'<p>user {request.user.pk}</p>'))
        wrapped = preload_chain_page(view)
        prepared = wrapped(self.request('/catene-scambio/?load=true', preload=True))
        ready_url = json.loads(prepared.content)['url']
        self.assertIn('no-store', prepared['Cache-Control'])
        self.assertEqual(view.call_count, 1)
        self.assertContains(wrapped(self.request(ready_url, session='other-session', user=2)), 'user 2')
        self.assertEqual(view.call_count, 2)
        self.assertContains(wrapped(self.request(ready_url)), 'user 1')
        self.assertEqual(view.call_count, 2)
        wrapped(self.request(ready_url))
        self.assertEqual(view.call_count, 3)

    def test_hide_or_restore_invalidates_prepared_results(self):
        view = Mock(return_value=HttpResponse('<p>old results</p>'))
        wrapped = preload_chain_page(view)
        prepared = wrapped(self.request('/catene-scambio/?load=true', preload=True))
        ready_url = json.loads(prepared.content)['url']
        invalidate_chain_preload(self.request('/catene/nascondi/1/'))
        view.return_value = HttpResponse('<p>updated results</p>')
        self.assertContains(wrapped(self.request(ready_url)), 'updated results')
        self.assertEqual(view.call_count, 2)


class ApprovedCategoryAndOrderingTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.user = User.objects.create_user(username='approved_refinements')
        cls.category = Categoria.objects.create(nome='STRUMENTI MUSICALI')

    def listing(self, band):
        return Annuncio.objects.create(
            utente=self.user, categoria=self.category, tipo='cerco',
            titolo=f'Annuncio {band}', descrizione='Descrizione valida', fascia_prezzo=band,
        )

    def test_primary_band_order_handles_old_values_and_missing_values(self):
        high, low, old, absent = [self.listing(band) for band in ('v7', 'v1', 'medio', None)]
        queryset = Annuncio.objects.filter(utente=self.user)
        self.assertEqual(list(order_by_value_band(queryset)), [low, old, high, absent])
        self.assertEqual(list(order_by_value_band(queryset, descending=True)), [high, old, low, absent])
        response = self.client.get(reverse('lista_annunci'), {'ordinamento': 'valore_desc'})
        self.assertEqual(list(response.context['annunci']), [high, old, low, absent])

    def test_approved_placeholder_and_custom_asset_names(self):
        self.assertEqual(self.category.placeholder_icon, 'guitar')
        self.assertEqual(Categoria(nome='BICICLETTE').placeholder_icon, 'bicycle')
        self.assertEqual(Categoria(nome='ELETTRONICA').placeholder_icon, 'microchip')
        self.assertEqual(Categoria(nome='COLLEZIONISMO').placeholder_icon_asset,
                         'img/category-icons/postage-stamp.svg')
        self.assertEqual(Categoria(nome='ANIMALI E ACCESSORI').placeholder_icon, 'paw')

    def test_category_migration_never_deletes_an_ad(self):
        obsolete = Categoria.objects.create(nome='ACCESSORI MOTORI')
        listing = self.listing('v2')
        listing.categoria = obsolete
        listing.save(update_fields=['categoria'])
        migration = importlib.import_module('scambi.migrations.0037_approved_categories')
        with self.assertRaisesRegex(RuntimeError, 'contiene annunci'):
            migration.apply_categories(apps, SimpleNamespace(connection=connection))
        self.assertTrue(Annuncio.objects.filter(pk=listing.pk, categoria=obsolete).exists())

    def test_mobile_home_uses_listing_cards_and_admin_menu_requires_staff(self):
        self.listing('v3')
        self.client.force_login(self.user)
        response = self.client.get(reverse('home'))
        self.assertContains(response, 'pg-phone-page pg-phone-ad-grid d-md-none')
        self.assertContains(response, 'pg-mobile-full-menu')
        self.assertContains(response, '<i class="fas fa-th-large" aria-hidden="true"></i><span>Annunci</span>')
        self.assertNotContains(response, 'class="dropdown-item" href="/admin/">Amministrazione')
        self.assertNotContains(response, 'class="fascia-badge-small fascia-')
