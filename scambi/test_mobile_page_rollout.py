from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse

from .models import (
    Annuncio, CatenaNascosta, Categoria, CicloScambio, Conversazione,
    Messaggio, Notifica, PropostaCatena, Provincia, RispostaProposta, UserProfile,
)


class MobilePageRolloutTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        milano = Provincia.objects.create(
            sigla='MI', nome='Milano', regione='Lombardia', latitudine=45.46, longitudine=9.19,
        )
        torino = Provincia.objects.create(
            sigla='TO', nome='Torino', regione='Piemonte', latitudine=45.07, longitudine=7.69,
        )
        cls.user = User.objects.create_user(username='giulia')
        cls.other = User.objects.create_user(username='luca')
        cls.outside = User.objects.create_user(username='estraneo')
        UserProfile.objects.create(user=cls.user, provincia_obj=milano, citta='Milano')
        UserProfile.objects.create(user=cls.other, provincia_obj=torino, citta='Torino', email_verified=True)
        category = Categoria.objects.create(nome='Strumenti musicali')
        cls.offer = Annuncio.objects.create(
            utente=cls.user, categoria=category, tipo='offro', titolo='Sintetizzatore',
            descrizione='Tastiera e custodia', fascia_prezzo='v5', attivo=True,
        )
        cls.other_offer = Annuncio.objects.create(
            utente=cls.other, categoria=category, tipo='offro', titolo='Chitarra elettrica',
            descrizione='Custodia inclusa', fascia_prezzo='v6', fascia_secondaria='v5', attivo=True,
        )

    def setUp(self):
        self.client.force_login(self.user)

    def test_mobile_routes_render(self):
        public = self.client_class()
        for name in ('faq', 'contatti', 'guida_valore', 'ricerca_annunci', 'login', 'register',
                     'password_reset', 'password_reset_done', 'password_reset_complete'):
            with self.subTest(page=name):
                response = public.get(reverse(name))
                self.assertContains(response, 'polygonum-mobile-pages.css')
                self.assertContains(response, 'media="(max-width: 767.98px)"')
        for name in ('catene_community', 'lista_preferiti', 'lista_notifiche', 'lista_messaggi',
                     'mie_proposte_catene', 'crea_annuncio', 'modifica_profilo'):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name)).status_code, 200)
        for name, args in (
            ('modifica_annuncio', [self.offer.pk]), ('dettaglio_annuncio', [self.other_offer.pk]),
            ('profilo_utente', [self.other.username]),
        ):
            with self.subTest(page=name):
                self.assertEqual(self.client.get(reverse(name, args=args)).status_code, 200)
        self.assertContains(public.get(reverse('faq')), '<strong>3 volte</strong>')

    def test_geographic_search_and_secondary_band(self):
        url = reverse('ricerca_annunci')
        result = self.client.get(url, {'regione': 'Piemonte', 'fascia_prezzo': 'v5'})
        self.assertEqual(list(result.context['annunci']), [self.other_offer])
        self.assertContains(result, 'pg_mobile_fascia_prezzo')
        result = self.client.get(url, {'distanza_max': '0'})
        self.assertEqual(list(result.context['annunci']), [self.offer])
        result = self.client.get(url, {'ordinamento': 'titolo'})
        self.assertEqual(list(result.context['annunci']), [self.other_offer, self.offer])

    def test_inbox_and_notifications_use_real_read_state(self):
        chat = Conversazione.objects.create(tipo='privata')
        chat.utenti.add(self.user, self.other)
        Messaggio.objects.create(conversazione=chat, mittente=self.other, contenuto='Ciao!')
        note = Notifica.objects.create(utente=self.user, tipo='sistema', titolo='Novità', messaggio='Una prova')
        self.assertContains(self.client.get(reverse('lista_messaggi')), '1 chat da leggere')
        self.assertContains(self.client.get(reverse('lista_notifiche')), '1 da leggere')
        self.assertEqual(self.client.get(reverse('chat_conversazione', args=[chat.pk])).status_code, 200)
        self.assertContains(self.client.get(reverse('lista_messaggi')), 'Nessuna chat da leggere')
        response = self.client.post(reverse('segna_notifica_letta', args=[note.pk]))
        self.assertTrue(response.json()['success'])
        self.assertContains(self.client.get(reverse('lista_notifiche')), 'Tutte lette')

    def test_hidden_chain_restore_returns_json_and_is_private(self):
        cycle = CicloScambio.objects.create(
            users=[self.user.pk, self.other.pk], lunghezza=2, hash_ciclo='hidden-mobile',
            dettagli={'scambi': [
                {'da_user': self.user.pk, 'a_user': self.other.pk, 'oggetti': [{'offerto': {'titolo': self.offer.titolo}}]},
                {'da_user': self.other.pk, 'a_user': self.user.pk, 'oggetti': [{'offerto': {'titolo': self.other_offer.titolo}}]},
            ]},
        )
        CatenaNascosta.objects.create(utente=self.user, ciclo=cycle)
        CatenaNascosta.objects.create(utente=self.other, ciclo=cycle)
        self.assertContains(self.client.get(reverse('mie_proposte_catene'), {'tab': 'nascoste'}), 'data-pg-hidden-entry')
        response = self.client.post(reverse('ripristina_catena', args=[cycle.pk]), HTTP_X_REQUESTED_WITH='XMLHttpRequest')
        self.assertTrue(response.json()['success'])
        self.assertFalse(CatenaNascosta.objects.filter(utente=self.user, ciclo=cycle).exists())
        self.assertTrue(CatenaNascosta.objects.filter(utente=self.other, ciclo=cycle).exists())

    def test_cycle_detail_follows_offer_to_recipient_and_is_private(self):
        cycle = CicloScambio.objects.create(
            users=[self.other.pk, self.user.pk], lunghezza=2, hash_ciclo='detail-mobile', dettagli={},
        )
        proposal = PropostaCatena.objects.create(
            ciclo=cycle, iniziatore=self.other, stato='tutti_interessati',
            selezione_annunci={'scambi': [
                {'da_user': self.other.pk, 'a_user': self.user.pk, 'offerto_id': self.other_offer.pk, 'richiesto_id': self.offer.pk},
                {'da_user': self.user.pk, 'a_user': self.other.pk, 'offerto_id': self.offer.pk, 'richiesto_id': self.other_offer.pk},
            ]},
        )
        RispostaProposta.objects.create(utente=self.user, proposta=proposal, risposta='interessato')
        chat = Conversazione.objects.create(
            tipo='gruppo', nome=f'Catena di scambio #{cycle.pk}', catena_scambio_id=str(cycle.pk),
        )
        chat.utenti.add(self.user, self.other)
        url = reverse('dettaglio_catena', args=[cycle.pk])
        result = self.client.get(url)
        self.assertEqual(result.status_code, 200)
        self.assertEqual(result.context['phone_chain_rows'][0]['user'], self.user)
        self.assertEqual(result.context['phone_me']['received_ad'], self.other_offer)
        self.assertEqual(result.context['phone_me']['offered_ad'], self.offer)
        self.assertContains(self.client.get(reverse('mie_proposte_catene')), 'Conferma scambio')
        self.client.force_login(self.outside)
        self.assertEqual(self.client.get(url).status_code, 404)
