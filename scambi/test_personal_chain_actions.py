from django.contrib.auth.models import User
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone
from datetime import timedelta

from .conversation_services import get_conversation_display
from .models import (Annuncio, Categoria, CicloScambio, Conversazione, Messaggio,
                     NomeCatenaPersonale, Notifica, PropostaCatena, RispostaProposta)


class PersonalChainActionsTests(TestCase):
    @classmethod
    def setUpTestData(cls):
        cls.a = User.objects.create_user(username='chain_owner')
        cls.b = User.objects.create_user(username='chain_other')
        cls.outside = User.objects.create_user(username='chain_outside')
        cls.cycle = CicloScambio.objects.create(users=[cls.a.pk, cls.b.pk], lunghezza=2, valido=True, hash_ciclo='personal-chain-ui', dettagli={})
        cls.chat = Conversazione.objects.create(tipo='gruppo', nome=f'Catena di scambio #{cls.cycle.pk}', catena_scambio_id=str(cls.cycle.pk))
        cls.chat.utenti.add(cls.a, cls.b)
        cls.proposal = PropostaCatena.objects.create(ciclo=cls.cycle, iniziatore=cls.a, stato='tutti_interessati')
        for user in (cls.a, cls.b):
            RispostaProposta.objects.create(utente=user, proposta=cls.proposal, risposta='interessato')

    def setUp(self):
        self.client.force_login(self.b)

    def test_private_alias_shared_name_unchanged_and_can_reset(self):
        url = reverse('rinomina_catena', args=[self.cycle.pk])
        response = self.client.post(url, {'nome': '  Synth    preferito  ', 'chat_id': self.chat.pk})
        self.assertRedirects(response, reverse('chat_conversazione', args=[self.chat.pk]))
        self.chat.refresh_from_db()
        self.assertEqual(self.chat.nome, f'Catena di scambio #{self.cycle.pk}')
        self.assertEqual(get_conversation_display(self.chat, self.b)['nome'], 'Synth preferito')
        self.assertEqual(get_conversation_display(self.chat, self.a)['nome'], 'Scambio diretto')
        self.assertContains(self.client.get(reverse('lista_messaggi')), 'Synth preferito')
        self.assertContains(self.client.get(reverse('mie_proposte_catene')), 'Synth preferito')
        self.client.force_login(self.a)
        self.assertNotContains(self.client.get(reverse('lista_messaggi')), 'Synth preferito')
        self.client.force_login(self.b)
        self.client.post(url, {'nome': 'x' * 61})
        self.assertEqual(NomeCatenaPersonale.objects.get(utente=self.b).nome, 'Synth preferito')
        self.client.post(url, {'nome': ''})
        self.assertFalse(NomeCatenaPersonale.objects.filter(utente=self.b).exists())
        self.client.force_login(self.outside)
        self.assertEqual(self.client.post(url, {'nome': 'Not mine'}).status_code, 404)

    def test_non_initiator_can_cancel_active_proposal_without_erasing_chat(self):
        url = reverse('ritira_interesse_catena', args=[self.proposal.pk])
        self.assertEqual(self.client.get(url).status_code, 405)
        self.assertContains(self.client.get(reverse('mie_proposte_catene')), 'annullerai la proposta per tutti')
        response = self.client.post(url)
        self.assertRedirects(response, reverse('mie_proposte_catene'))
        self.proposal.refresh_from_db()
        self.cycle.refresh_from_db()
        self.assertEqual(self.proposal.stato, 'annullata')
        self.assertTrue(self.cycle.valido)
        self.assertTrue(Conversazione.objects.filter(pk=self.chat.pk, attiva=True).exists())
        self.assertEqual(Messaggio.objects.filter(conversazione=self.chat, is_sistema=True).count(), 1)
        self.assertEqual(Notifica.objects.filter(utente=self.a, tipo='proposta_rifiutata').count(), 1)
        self.client.post(url)
        self.assertEqual(Messaggio.objects.filter(conversazione=self.chat, is_sistema=True).count(), 1)
        self.client.force_login(self.a)
        self.assertNotContains(self.client.get(reverse('mie_proposte_catene')), 'Ritira interesse')
        stale = self.client.post(reverse('rispondi_proposta_catena', args=[self.proposal.pk]), {'azione': 'interessato'})
        self.assertEqual(stale.status_code, 409)
        detail = self.client.get(reverse('dettaglio_catena', args=[str(self.cycle.pk)]))
        self.assertContains(detail, 'Annullata')

    def test_discovery_withdrawal_requires_explicit_confirmation_and_target(self):
        url = reverse('proponi_catena', args=[self.cycle.pk])
        preliminary = self.client.post(url, {}, content_type='application/json')
        self.assertEqual(preliminary.status_code, 409)
        self.assertTrue(preliminary.json()['requires_withdrawal_confirmation'])
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.stato, 'tutti_interessati')
        self.assertEqual(self.client.post(url, {'ritira_interesse': True, 'proposta_id': self.proposal.pk + 100}, content_type='application/json').status_code, 409)
        done = self.client.post(url, {'ritira_interesse': True, 'proposta_id': self.proposal.pk}, content_type='application/json')
        self.assertTrue(done.json()['success'])
        self.assertFalse(done.json()['proposal_active'])
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.stato, 'annullata')

    def test_cannot_cancel_completed_or_another_users_proposal(self):
        url = reverse('ritira_interesse_catena', args=[self.proposal.pk])
        self.client.force_login(self.outside)
        self.assertEqual(self.client.post(url).status_code, 404)
        self.client.force_login(self.b)
        PropostaCatena.objects.filter(pk=self.proposal.pk).update(stato='completata')
        self.client.post(url)
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.stato, 'completata')
        self.assertFalse(Notifica.objects.exists())

    def test_in_progress_chain_does_not_expire_like_pending_proposal(self):
        PropostaCatena.objects.filter(pk=self.proposal.pk).update(data_scadenza=timezone.now() - timedelta(days=1))
        status = self.client.get(reverse('stato_proposta_catena', args=[self.cycle.pk])).json()
        self.assertTrue(status['has_proposta'])
        self.assertIsNone(status['giorni_scadenza'])
        self.assertContains(self.client.get(reverse('mie_proposte_catene')), 'Annulla catena')
        self.client.post(reverse('ritira_interesse_catena', args=[self.proposal.pk]))
        self.proposal.refresh_from_db()
        self.assertEqual(self.proposal.stato, 'annullata')

    def test_filter_badge_and_home_order_and_current_faq(self):
        category = Categoria.objects.create(nome='Local test instruments')
        request = Annuncio.objects.create(utente=self.b, categoria=category, tipo='cerco', titolo='Synth', descrizione='Cerco sintetizzatore', fascia_prezzo='v3')
        Annuncio.objects.create(utente=self.a, categoria=category, tipo='offro', titolo='Synth', descrizione='Offro sintetizzatore', fascia_prezzo='v3')
        result = self.client.get(reverse('catene_scambio'), {'load': 'true', 'annuncio_id': request.pk, 'lunghezza': 2, 'per_page': 100, 'sinonimi': 1, 'pari': 1})
        self.assertEqual(result.context['chain_active_filter_count'], 4)
        self.assertContains(result, '4 filtri attivi')
        home = self.client.get(reverse('home')).content.decode()
        self.assertLess(home.index('Recenti</span>'), home.index('Suggeriti per te'))
        faq = self.client.get(reverse('faq'))
        self.assertContains(faq, '3 volte', count=2)
        self.assertNotContains(faq, '24 ore')
        self.assertNotContains(faq, 'Trova Scambi Possibili')

    def test_notification_menu_uses_text_without_removing_stored_title(self):
        notification = Notifica.objects.create(utente=self.b, tipo='sistema', titolo='⚠️ Annuncio aggiornato', messaggio='Test')
        self.assertEqual(notification.titolo_menu, 'Annuncio aggiornato')
        self.assertContains(self.client.get(reverse('home')), 'Annuncio aggiornato')
        notification.refresh_from_db()
        self.assertEqual(notification.titolo, '⚠️ Annuncio aggiornato')
