from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from .models import Annuncio, Categoria, Provincia, UserProfile


class MobileLayoutsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        provincia = Provincia.objects.create(
            sigla='MI', nome='Milano', regione='Lombardia',
            latitudine=45.46, longitudine=9.19,
        )
        cls.owner = User.objects.create_user(username='mobile_owner')
        cls.other = User.objects.create_user(username='mobile_other')
        for user in (cls.owner, cls.other):
            UserProfile.objects.create(user=user, provincia_obj=provincia, citta='Milano')
        category = Categoria.objects.create(nome='Musica')
        cls.offer = Annuncio.objects.create(
            utente=cls.owner, categoria=category, tipo='offro', attivo=True,
            titolo='Chitarra elettrica', descrizione='Discreta custodia inclusa',
        )
        cls.request = Annuncio.objects.create(
            utente=cls.owner, categoria=category, tipo='cerco', attivo=False,
            titolo='Pianoforte', descrizione='Solo ritiro',
        )
        cls.expired = Annuncio.objects.create(
            utente=cls.owner, categoria=category, tipo='offro', attivo=True,
            titolo='Octatrack', descrizione='Campionatore',
        )
        Annuncio.objects.filter(pk=cls.expired.pk).update(
            pubblicato_at=Annuncio.cutoff_scadenza(), scaduto_at=timezone.now(), attivo=False,
        )
        cls.foreign = Annuncio.objects.create(
            utente=cls.other, categoria=category, tipo='offro', attivo=True,
            titolo='Chitarra non mia', descrizione='Discreta custodia inclusa',
        )

    def test_mobile_styles_are_scoped_below_md(self):
        response = self.client.get(reverse('home'))
        self.assertContains(response, 'polygonum-mobile.css')
        self.assertContains(response, 'media="(max-width: 767.98px)"')

    def test_listing_can_deselect_both_types(self):
        response = self.client.get(reverse('lista_annunci'), {'offro': '0', 'cerco': '0'})
        self.assertContains(response, 'Cerca annunci')
        self.assertFalse(response.context['annunci'])

    def test_my_listings_combines_search_and_type_without_exposing_other_ads(self):
        self.client.force_login(self.owner)
        response = self.client.get(reverse('miei_annunci'), {
            'q': 'custodia', 'offro': '1', 'cerco': '0', 'stato': 'attivi',
        })
        self.assertEqual(list(response.context['annunci']), [self.offer])
        self.assertContains(response, 'aria-label="Disattiva"')
        self.assertNotContains(response, self.foreign.titolo)

    def test_my_listings_supports_both_types_disabled_and_legacy_type(self):
        self.client.force_login(self.owner)
        url = reverse('miei_annunci')
        self.assertFalse(self.client.get(url, {'offro': '0', 'cerco': '0'}).context['annunci'])
        self.assertEqual(list(self.client.get(url, {'tipo': 'cerco'}).context['annunci']), [self.request])

    def test_owner_mobile_cards_use_existing_post_actions(self):
        self.client.force_login(self.owner)
        for url in (
            reverse('miei_annunci'),
            reverse('profilo_utente', args=[self.owner.username]),
        ):
            response = self.client.get(url)
            for endpoint, ad, label in (
                ('disattiva_annuncio', self.offer, 'Disattiva'),
                ('attiva_annuncio', self.request, 'Riattiva'),
                ('ripubblica_annuncio', self.expired, 'Ripubblica'),
            ):
                action = reverse(endpoint, args=[ad.pk])
                self.assertContains(response, f'method="post" action="{action}"')
                self.assertContains(response, f'aria-label="{label}"')
            self.assertContains(response, 'name="csrfmiddlewaretoken"')

    def test_other_users_do_not_get_mobile_owner_actions(self):
        self.client.force_login(self.other)
        response = self.client.get(reverse('profilo_utente', args=[self.owner.username]))
        self.assertNotContains(response, 'pg-phone-identity')
        self.assertNotContains(response, reverse('disattiva_annuncio', args=[self.offer.pk]))
