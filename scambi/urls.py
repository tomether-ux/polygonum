from django.urls import path
from django.contrib.auth import views as auth_views
from . import views
from .moderation_review import review_announcement, retired_review_link
from .views import register, CustomLoginView, RateLimitedPasswordResetView, verify_email, profilo_utente, modifica_profilo, custom_logout

urlpatterns = [
    path('', views.home, name='home'),
    path('annunci/', views.lista_annunci, name='lista_annunci'),
    path('miei-annunci/', views.miei_annunci, name='miei_annunci'),
    path('guida-valore/', views.guida_valore, name='guida_valore'),
    path('annuncio/<int:annuncio_id>/', views.dettaglio_annuncio, name='dettaglio_annuncio'),
    path('crea-annuncio/', views.crea_annuncio, name='crea_annuncio'),
    path('modifica-annuncio/<int:annuncio_id>/', views.modifica_annuncio, name='modifica_annuncio'),
    path('elimina-annuncio/<int:annuncio_id>/', views.elimina_annuncio, name='elimina_annuncio'),
    path('attiva-annuncio/<int:annuncio_id>/', views.attiva_annuncio, name='attiva_annuncio'),
    path('ripubblica-annuncio/<int:annuncio_id>/', views.ripubblica_annuncio, name='ripubblica_annuncio'),
    path('disattiva-annuncio/<int:annuncio_id>/', views.disattiva_annuncio, name='disattiva_annuncio'),
    path('catene-scambio/', views.catene_scambio, name='catene_scambio'),
    path('catene-scambio/community/', views.catene_community, name='catene_community'),
    # path('test-matching/', views.test_matching, name='test_matching'),  # RIMOSSO: XSS vulnerability
    path('register/', register, name='register'),
    path('login/', CustomLoginView.as_view(), name='login'),
    path('logout/', custom_logout, name='logout'),
    path('verify-email/<str:token>/', verify_email, name='verify_email'),

    # Password reset URLs (con rate limiting)
    path('password-reset/',
         RateLimitedPasswordResetView.as_view(
             template_name='scambi/account/password_reset_form.html',
             email_template_name='scambi/account/password_reset_email.html',
             subject_template_name='scambi/account/password_reset_subject.txt'
         ),
         name='password_reset'),
    path('password-reset/done/',
         auth_views.PasswordResetDoneView.as_view(
             template_name='scambi/account/password_reset_done.html'
         ),
         name='password_reset_done'),
    path('password-reset-confirm/<uidb64>/<token>/',
         auth_views.PasswordResetConfirmView.as_view(
             template_name='scambi/account/password_reset_confirm.html'
         ),
         name='password_reset_confirm'),
    path('password-reset-complete/',
         auth_views.PasswordResetCompleteView.as_view(
             template_name='scambi/account/password_reset_complete.html'
         ),
         name='password_reset_complete'),
    path('profilo/<str:username>/', profilo_utente, name='profilo_utente'),
    path('modifica-profilo/', modifica_profilo, name='modifica_profilo'),
    path('impostazioni/catene-nascoste/', views.catene_nascoste, name='catene_nascoste'),
    path('catene/nascondi/<int:ciclo_id>/', views.nascondi_catena, name='nascondi_catena'),
    path('catene/ripristina/<int:ciclo_id>/', views.ripristina_catena, name='ripristina_catena'),

    # Sistema notifiche e preferiti
    path('preferiti/', views.lista_preferiti, name='lista_preferiti'),
    path('preferiti/aggiungi/<int:annuncio_id>/', views.aggiungi_preferito, name='aggiungi_preferito'),
    path('catene/aggiungi-preferita/', views.aggiungi_catena_preferita, name='aggiungi_catena_preferita'),
    path('notifiche/', views.lista_notifiche, name='lista_notifiche'),
    path('notifiche/<int:notifica_id>/letta/', views.segna_notifica_letta, name='segna_notifica_letta'),
    path('notifiche/<int:notifica_id>/click/', views.notifica_click_redirect, name='notifica_click_redirect'),
    path('notifiche/tutte-lette/', views.segna_tutte_notifiche_lette, name='segna_tutte_notifiche_lette'),

    # Sistema proposte di scambio
    path('proposte-scambio/', views.lista_proposte_scambio, name='lista_proposte_scambio'),
    path('proposte-scambio/<int:proposta_id>/', views.dettaglio_proposta_scambio, name='dettaglio_proposta_scambio'),
    path('proposte-scambio/crea/<int:annuncio_offerto_id>/<int:annuncio_richiesto_id>/', views.crea_proposta_scambio, name='crea_proposta_scambio'),
    path('proposte-scambio/<int:proposta_id>/rispondi/', views.rispondi_proposta_scambio, name='rispondi_proposta_scambio'),

    # Sistema di ricerca
    path('cerca/', views.ricerca_annunci, name='ricerca_annunci'),
    path('ricerca-veloce/', views.ricerca_veloce, name='ricerca_veloce'),

    # Sistema messaggistica
    path('messaggi/', views.lista_messaggi, name='lista_messaggi'),
    path('messaggi/<int:conversazione_id>/', views.chat_conversazione, name='chat_conversazione'),
    path('messaggi/verifica-conversazione/<int:user_id>/', views.verifica_conversazione_esistente, name='verifica_conversazione_esistente'),
    path('messaggi/invia-da-annuncio/', views.invia_messaggio_da_annuncio, name='invia_messaggio_da_annuncio'),
    path('inizia-conversazione/<str:username>/', views.inizia_conversazione, name='inizia_conversazione'),

    # Sistema catene di scambio attivabili
    path('catene-attivabili/', views.lista_catene_attivabili, name='lista_catene_attivabili'),
    path('catena/<str:catena_id>/', views.dettaglio_catena, name='dettaglio_catena'),
    path('catena/<str:catena_id>/attiva/', views.attiva_catena, name='attiva_catena'),

    # Le mie catene personali
    path('le-mie-catene/', views.le_mie_catene, name='le_mie_catene'),

    # Sistema proposte catene (MVP)
    path('catene/proponi/<int:ciclo_id>/', views.proponi_catena, name='proponi_catena'),
    path('catene/ritira/<int:proposta_id>/', views.ritira_interesse_catena, name='ritira_interesse_catena'),
    path('catene/rinomina/<int:ciclo_id>/', views.rinomina_catena, name='rinomina_catena'),
    path('catene/rispondi/<int:proposta_id>/', views.rispondi_proposta_catena, name='rispondi_proposta_catena'),
    path('catene/stato/<int:ciclo_id>/', views.stato_proposta_catena, name='stato_proposta_catena'),
    path('mie-proposte-catene/', views.mie_proposte_catene, name='mie_proposte_catene'),

    # Feedback post-scambio: conferma completamento + valutazioni
    path('catene/conferma-completamento/<int:ciclo_id>/', views.conferma_completamento_catena, name='conferma_completamento_catena'),
    path('catene/valuta/<int:proposta_id>/<int:valutato_id>/', views.valuta_scambio, name='valuta_scambio'),

    # Webhook per moderazione contenuti Cloudinary
    path('webhook/cloudinary-moderation/', views.cloudinary_moderation_webhook, name='cloudinary_moderation_webhook'),

    # Moderazione manuale via email
    path('moderazione/approve/<int:annuncio_id>/', review_announcement, {'action': 'approve'}, name='moderazione_approve'),
    path('moderazione/reject/<int:annuncio_id>/', review_announcement, {'action': 'reject'}, name='moderazione_reject'),
    path('moderazione/approve/<str:obsolete>/', retired_review_link),
    path('moderazione/reject/<str:obsolete>/', retired_review_link),

    # Debug views RIMOSSE per sicurezza (esponevano dati utenti pubblicamente)
    # path('debug/basso/', views.debug_basso, name='debug_basso'),
    # path('debug/view-catene/', views.debug_view_catene, name='debug_view_catene'),
    # path('debug/cyclefinder-basso/', views.debug_cyclefinder_basso, name='debug_cyclefinder_basso'),

    # Piani account. I vecchi URL Premium restano come redirect innocui per
    # compatibilità con bookmark e link già inviati.
    path('pricing/', views.pricing, name='pricing'),
    path('premium/checkout/', views.premium_unavailable, name='premium_checkout'),
    path('premium/success/', views.premium_unavailable, name='premium_success'),
    path('premium/cancel/', views.premium_unavailable, name='premium_cancel'),

    # Regolamento e linee guida
    path('regolamento/', views.regolamento, name='regolamento'),
    path('come-funziona/', views.come_funziona, name='come_funziona'),

    # Pagine informative
    path('chi-siamo/', views.chi_siamo, name='chi_siamo'),
    path('contatti/', views.contatti, name='contatti'),
    path('faq/', views.faq, name='faq'),
    path('guida/catene-scambio/', views.guida_catene_scambio, name='guida_catene_scambio'),
    path('guida/annunci/', views.guida_annunci, name='guida_annunci'),
    path('guida/scambi-sicuri/', views.consigli_scambi_sicuri, name='consigli_scambi_sicuri'),
    path('sistema-moderazione/', views.sistema_moderazione, name='sistema_moderazione'),

    # Pagine legali
    path('termini-condizioni/', views.termini_condizioni, name='termini_condizioni'),
    path('privacy/', views.privacy_policy, name='privacy_policy'),
    path('cookie/', views.cookie_policy, name='cookie_policy'),
    path('note-legali/', views.note_legali, name='note_legali'),

    # Newsletter
    path('newsletter/unsubscribe/<str:token>/', views.newsletter_unsubscribe, name='newsletter_unsubscribe'),

]
