import logging

from django import forms
from django.contrib import admin
from django.db import transaction
from django.db.models import Q
from django.utils import timezone
from .models import (
    Categoria, Annuncio, UserProfile, Notifica, Preferiti,
    PropostaScambio, CicloScambio, Provincia,
    ConfermaCompletamento, ValutazioneScambio, ModerationEmailJob
)
from .moderation import approve_announcement, reject_announcement
from .upload_validation import AnnouncementPhotoValidationMixin

logger = logging.getLogger(__name__)


@admin.register(ModerationEmailJob)
class ModerationEmailJobAdmin(admin.ModelAdmin):
    list_display = [
        'annuncio',
        'status',
        'attempts',
        'next_attempt_at',
        'sent_at',
    ]
    list_filter = ['status']
    search_fields = ['annuncio__titolo', 'annuncio__utente__username']
    readonly_fields = [
        'annuncio',
        'image_reference',
        'image_url',
        'attempts',
        'next_attempt_at',
        'locked_at',
        'sent_at',
        'last_error_type',
        'created_at',
        'updated_at',
    ]
    actions = ['retry_selected_jobs']

    @admin.action(description='Riprova le email selezionate', permissions=['change'])
    def retry_selected_jobs(self, request, queryset):
        updated = queryset.filter(
            status__in=[
                ModerationEmailJob.STATUS_FAILED,
                ModerationEmailJob.STATUS_CANCELLED,
            ]
        ).update(
            status=ModerationEmailJob.STATUS_PENDING,
            attempts=0,
            next_attempt_at=timezone.now(),
            locked_at=None,
            sent_at=None,
            last_error_type='',
            updated_at=timezone.now(),
        )
        self.message_user(request, f'{updated} email rimesse in coda.')


@admin.register(Provincia)
class ProvinciaAdmin(admin.ModelAdmin):
    list_display = ['sigla', 'nome', 'regione', 'latitudine', 'longitudine']
    list_filter = ['regione']
    search_fields = ['nome', 'sigla']
    ordering = ['nome']


@admin.register(Categoria)
class CategoriaAdmin(admin.ModelAdmin):
    list_display = ['nome', 'descrizione']

class ScadenzaAnnuncioFilter(admin.SimpleListFilter):
    title = 'scadenza'
    parameter_name = 'scadenza'

    def lookups(self, request, model_admin):
        return [('scaduti', 'Scaduti'), ('validi', 'Non scaduti')]

    def queryset(self, request, queryset):
        expired = Q(scaduto_at__isnull=False) | Q(pubblicato_at__lte=Annuncio.cutoff_scadenza())
        if self.value() == 'scaduti':
            return queryset.filter(expired)
        if self.value() == 'validi':
            return queryset.exclude(expired)
        return queryset


class AnnuncioAdminForm(AnnouncementPhotoValidationMixin, forms.ModelForm):
    class Meta:
        model = Annuncio
        fields = '__all__'


@admin.register(Annuncio)
class AnnuncioAdmin(admin.ModelAdmin):
    form = AnnuncioAdminForm
    list_display = ['titolo', 'utente', 'tipo', 'categoria', 'moderation_status', 'attivo', 'is_scaduto', 'pubblicato_at']
    list_filter = [ScadenzaAnnuncioFilter, 'tipo', 'categoria', 'attivo', 'moderation_status']
    search_fields = ['titolo', 'descrizione']
    actions = ['ripubblica_scaduti', 'approve_annunci', 'reject_annunci', 'force_pending', 'resend_moderation_email']

    @admin.action(description='Ripubblica gli annunci scaduti approvati per 60 giorni', permissions=['change'])
    def ripubblica_scaduti(self, request, queryset):
        selected = queryset.count()
        updated = 0
        with transaction.atomic():
            for annuncio in queryset.select_for_update().filter(
                Q(scaduto_at__isnull=False) | Q(pubblicato_at__lte=Annuncio.cutoff_scadenza()),
                moderation_status='approved',
            ):
                annuncio.pubblicato_at = timezone.now()
                annuncio.scaduto_at = None
                annuncio.disattivato_at = None
                annuncio.attivo = True
                annuncio.save(update_fields=[
                    'pubblicato_at', 'scaduto_at', 'disattivato_at',
                    'attivo', 'moderation_status', 'last_modified',
                ])
                updated += 1
        self.message_user(request, f'{updated} annunci ripubblicati per 60 giorni. '
                          f'{selected - updated} non modificati (non scaduti o non approvati).')

    def save_model(self, request, obj, form, change):
        if (change and 'attivo' in form.changed_data and obj.attivo
                and obj.is_scaduto and obj.moderation_status == 'approved'):
            obj.pubblicato_at = timezone.now()
            obj.scaduto_at = None
            obj.disattivato_at = None
        super().save_model(request, obj, form, change)

    @admin.action(description='⏳ Forza stato "In moderazione"', permissions=['change'])
    def force_pending(self, request, queryset):
        """Forza lo stato pending senza triggerare auto-approvazione"""
        updated = 0
        for annuncio in queryset:
            if annuncio.moderation_status != 'pending':
                annuncio.moderation_status = 'pending'
                # Usa update_fields per evitare la logica di trigger_moderation()
                annuncio.save(update_fields=['moderation_status', 'last_modified'])
                self.log_change(request, annuncio, 'Annuncio rimesso in moderazione.')
                updated += 1

        self.message_user(
            request,
            f'{updated} annuncio/i messo/i in moderazione. Ora puoi approvarli con l\'azione "✅ Approva annunci selezionati".',
            level='warning'
        )

    @admin.action(description='✅ Approva annunci selezionati', permissions=['change'])
    def approve_annunci(self, request, queryset):
        """Approva manualmente gli annunci selezionati (anche se già approvati, per ri-validare immagini)"""
        updated = 0
        for annuncio in queryset:
            decision = approve_announcement(
                annuncio.id,
                allow_rejected_override=True,
            )
            if decision.changed:
                updated += 1
                self.log_change(request, decision.annuncio, 'Annuncio approvato.')

        self.message_user(
            request,
            f'{updated} annuncio/i approvato/i con successo.',
            level='success'
        )

    @admin.action(description='❌ Rifiuta annunci selezionati', permissions=['change'])
    def reject_annunci(self, request, queryset):
        """Rifiuta gli annunci applicando una sola volta strike e notifica."""
        updated = 0
        for annuncio in queryset:
            decision = reject_announcement(annuncio.id)
            if decision.changed:
                updated += 1
                self.log_change(request, decision.annuncio, 'Annuncio rifiutato.')

        self.message_user(
            request,
            f'{updated} annuncio/i rifiutato/i con successo.',
            level='warning'
        )

    @admin.action(description='📧 Reinvia email di moderazione', permissions=['change'])
    def resend_moderation_email(self, request, queryset):
        from django.conf import settings

        if not settings.ADMIN_MODERATION_EMAIL:
            self.message_user(request, 'Indirizzo di moderazione non configurato.', level='warning')
            return

        sent = 0
        pending = queryset.filter(
            moderation_status='pending', immagine__isnull=False,
        ).exclude(immagine='')
        for annuncio in pending:
            if Annuncio._perform_moderation_sync(
                annuncio.pk, str(annuncio.immagine), delay_seconds=0, validate_image=True,
            ):
                sent += 1
        self.message_user(request, f'{sent} email di moderazione inviate.')

@admin.register(UserProfile)
class UserProfileAdmin(admin.ModelAdmin):
    list_display = ['user', 'get_location_string', 'email_verified', 'is_premium']
    list_filter = ['provincia_obj', 'email_verified', 'is_premium']
    search_fields = ['user__username', 'citta', 'user__email', 'provincia_obj__nome']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('user', 'provincia_obj')


@admin.register(Notifica)
class NotificaAdmin(admin.ModelAdmin):
    list_display = ['utente', 'tipo', 'titolo', 'letta', 'data_creazione']
    list_filter = ['tipo', 'letta', 'data_creazione']
    search_fields = ['utente__username', 'titolo', 'messaggio']
    readonly_fields = ['data_creazione']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('utente', 'annuncio_collegato', 'utente_collegato')


@admin.register(Preferiti)
class PreferitiAdmin(admin.ModelAdmin):
    list_display = ['utente', 'annuncio', 'data_aggiunta']
    list_filter = ['data_aggiunta']
    search_fields = ['utente__username', 'annuncio__titolo']
    readonly_fields = ['data_aggiunta']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('utente', 'annuncio')


@admin.register(PropostaScambio)
class PropostaScambioAdmin(admin.ModelAdmin):
    list_display = ['richiedente', 'destinatario', 'annuncio_offerto', 'annuncio_richiesto', 'stato', 'data_creazione']
    list_filter = ['stato', 'data_creazione']
    search_fields = ['richiedente__username', 'destinatario__username', 'annuncio_offerto__titolo', 'annuncio_richiesto__titolo']
    readonly_fields = ['data_creazione', 'data_risposta']

    def get_queryset(self, request):
        return super().get_queryset(request).select_related('richiedente', 'destinatario', 'annuncio_offerto', 'annuncio_richiesto')


@admin.register(CicloScambio)
class CicloScambioAdmin(admin.ModelAdmin):
    list_display = ['id', 'lunghezza', 'valido', 'calcolato_at', 'get_users_display']
    list_filter = ['lunghezza', 'valido', 'calcolato_at']
    search_fields = ['hash_ciclo']
    readonly_fields = ['hash_ciclo', 'calcolato_at']
    ordering = ['-calcolato_at']

    def get_users_display(self, obj):
        """Mostra gli ID degli utenti nel ciclo"""
        return f"Utenti: {obj.users}"
    get_users_display.short_description = 'Utenti nel ciclo'


@admin.register(ConfermaCompletamento)
class ConfermaCompletamentoAdmin(admin.ModelAdmin):
    list_display = ['id', 'proposta', 'utente', 'data_conferma']
    list_filter = ['data_conferma']
    search_fields = ['utente__username']
    raw_id_fields = ['proposta', 'utente']


@admin.register(ValutazioneScambio)
class ValutazioneScambioAdmin(admin.ModelAdmin):
    list_display = ['id', 'valutatore', 'valutato', 'descrizione_oggetto',
                    'comunicazione', 'velocita_risposta', 'data_creazione']
    list_filter = ['data_creazione', 'descrizione_oggetto', 'comunicazione', 'velocita_risposta']
    search_fields = ['valutatore__username', 'valutato__username']
    raw_id_fields = ['proposta', 'valutatore', 'valutato']
