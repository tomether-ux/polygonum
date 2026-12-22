import logging
import math
from datetime import timedelta

from django.db import models
from django.db.models import Q
from django.contrib.auth.models import User
from django.utils import timezone
from django.utils.html import escape
from django.conf import settings
from django.core import validators as django_validators
from django.core.exceptions import ValidationError
from cloudinary.models import CloudinaryField
from .value_bands import CHOICES, LEGACY_CHOICES

logger = logging.getLogger(__name__)

class Categoria(models.Model):
    nome = models.CharField(max_length=100)
    descrizione = models.TextField(blank=True)
    
    def __str__(self):
        return self.nome

    @property
    def placeholder_icon(self):
        name = self.nome.strip().casefold()
        icons = {
            'abbigliamento': 'shirt', 'accessori': 'toolbox',
            'animali': 'paw', 'animali e accessori': 'paw',
            'arredamento': 'couch', 'auto': 'car-side',
            'bambini e infanzia': 'baby-carriage', 'biciclette': 'bicycle',
            'cibo e bevande': 'utensils', 'collezionismo': 'postage-stamp',
            'elettrodomestici': 'washing-machine', 'elettronica': 'microchip',
            'fai da te': 'screwdriver-wrench', 'fotografia': 'camera',
            'giardino': 'seedling', 'hobby e creatività': 'palette',
            'informatica': 'laptop', 'libri': 'book',
            'motori': 'gears', 'ricambi e accessori veicoli': 'gears',
            'accessori motori': 'gears', 'moto/scooter': 'motorcycle',
            'musica e film': 'record-vinyl', 'nautica': 'ship-wheel',
            'sport': 'futbol', 'strumenti musicali': 'guitar',
            'telefonia': 'cellphone-basic', 'videogiochi': 'joystick',
        }
        if name in icons:
            return icons[name]
        for words, icon in [
            (('chitarr', 'bass'), 'guitar'), (('music', 'strument', 'vinil', 'disch', 'synth', 'tastier'), 'music'),
            (('libr', 'lettur'), 'book'), (('vest', 'abbiglia', 'moda'), 'shirt'),
            (('bambin', 'gioc'), 'puzzle-piece'), (('elettron', 'informat', 'computer'), 'laptop'),
            (('sport',), 'futbol'), (('casa', 'arred'), 'couch'),
            (('foto',), 'camera'), (('giardin', 'piant'), 'leaf'),
        ]:
            if any(word in name for word in words):
                return icon
        return 'box-open'

    @property
    def placeholder_icon_asset(self):
        icon = self.placeholder_icon
        if icon in {'postage-stamp', 'washing-machine', 'ship-wheel', 'cellphone-basic', 'joystick'}:
            return f'img/category-icons/{icon}.svg'
        return ''
    
    class Meta:
        verbose_name_plural = "Categorie"

class Annuncio(models.Model):
    DURATA_PUBBLICAZIONE_GIORNI = 60
    MAX_MODIFICHE = 3

    TIPO_CHOICES = [
        ('offro', 'Offro'),
        ('cerco', 'Cerco'),
    ]

    METODO_SCAMBIO_CHOICES = [
        ('entrambi', 'Scambio a mano o spedizione'),
        ('mano', 'Solo scambio a mano'),
        ('spedizione', 'Solo spedizione'),
    ]

    CONDIZIONE_CHOICES = [
        ('nuovo', 'Come nuovo'),
        ('ottimo', 'Ottime condizioni'),
        ('buono', 'Buone condizioni'),
        ('usato', 'Usato'),
        ('danneggiato', 'Danneggiato/Da riparare'),
    ]

    utente = models.ForeignKey(User, on_delete=models.CASCADE)
    titolo = models.CharField(max_length=200, blank=True)
    descrizione = models.TextField()
    categoria = models.ForeignKey(Categoria, on_delete=models.CASCADE)
    tipo = models.CharField(max_length=10, choices=TIPO_CHOICES)
    cerca_per_categoria = models.BooleanField(
        default=False,
        verbose_name="Cerco qualsiasi cosa in questa categoria",
        help_text="Se attivato, cerca qualsiasi oggetto nella categoria selezionata (solo per annunci 'cerco')"
    )
    # Usa CloudinaryField per storage automatico su Cloudinary
    immagine = CloudinaryField('image', blank=True, null=True, folder='annunci')

    # Nuovi campi per prezzo e modalità di scambio
    prezzo_stimato = models.DecimalField(
        max_digits=10,
        decimal_places=2,
        blank=True,
        null=True,
        verbose_name="Prezzo stimato (€)",
        help_text="Valore indicativo dell'oggetto per facilitare scambi equi"
    )

    # Fascia di prezzo per matching equo
    FASCIA_PREZZO_CHOICES = CHOICES + LEGACY_CHOICES
    fascia_prezzo = models.CharField(
        max_length=20,
        choices=FASCIA_PREZZO_CHOICES,
        blank=True,
        null=True,
        verbose_name="Fascia di prezzo",
        help_text="Fascia di valore scelta dall'utente"
    )
    fascia_secondaria = models.CharField(max_length=20, choices=CHOICES, blank=True, default='')

    @property
    def fasce_display(self):
        labels = [self.get_fascia_prezzo_display()] if self.fascia_prezzo else []
        if self.fascia_secondaria:
            labels.append(self.get_fascia_secondaria_display())
        return ' / '.join(labels)

    metodo_scambio = models.CharField(
        max_length=15,
        choices=METODO_SCAMBIO_CHOICES,
        default='entrambi',
        verbose_name="Metodo di scambio preferito"
    )
    condizione = models.CharField(
        max_length=15,
        choices=CONDIZIONE_CHOICES,
        default='usato',
        verbose_name="Condizioni dell'oggetto",
        help_text="Indica lo stato attuale dell'oggetto"
    )
    distanza_massima_km = models.IntegerField(
        blank=True,
        null=True,
        verbose_name="Distanza massima per scambio a mano (km)",
        help_text="Solo per scambi a mano. Lascia vuoto se disponibile per spedizione"
    )

    attivo = models.BooleanField(default=True)
    disattivato_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Data disattivazione",
        help_text="Timestamp di quando l'annuncio è stato disattivato (per calcolo catene)"
    )

    # Campi moderazione contenuto
    MODERATION_STATUS_CHOICES = [
        ('pending', 'In revisione'),
        ('approved', 'Approvato'),
        ('rejected', 'Rifiutato'),
    ]
    moderation_status = models.CharField(
        max_length=20,
        choices=MODERATION_STATUS_CHOICES,
        default='pending',
        verbose_name="Stato moderazione",
        help_text="Stato della revisione automatica del contenuto"
    )
    moderation_response = models.JSONField(
        null=True,
        blank=True,
        verbose_name="Risultati moderazione",
        help_text="Dati completi dalla moderazione Cloudinary"
    )
    moderation_labels = models.JSONField(
        null=True,
        blank=True,
        verbose_name="Etichette rilevate",
        help_text="Categorie problematiche rilevate (nudity, violence, etc)"
    )
    moderated_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Data moderazione",
        help_text="Quando è stata completata la moderazione automatica"
    )

    data_creazione = models.DateTimeField(auto_now_add=True)
    pubblicato_at = models.DateTimeField(
        default=timezone.now,
        db_index=True,
        verbose_name="Data ultima pubblicazione",
        help_text="Data da cui decorrono i 60 giorni di pubblicazione",
    )
    scaduto_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Data scadenza",
    )
    last_modified = models.DateTimeField(auto_now=True, verbose_name="Ultima modifica")
    modifiche_effettuate = models.PositiveSmallIntegerField(
        default=0,
        verbose_name="Modifiche effettuate",
        help_text="Numero di modifiche effettuate dall'utente dopo la pubblicazione",
    )

    def __str__(self):
        return f"{self.utente.username} - {self.tipo}: {self.titolo}"

    @property
    def puo_essere_modificato(self):
        return self.modifiche_effettuate < self.MAX_MODIFICHE

    @property
    def modifiche_rimanenti(self):
        return max(0, self.MAX_MODIFICHE - self.modifiche_effettuate)

    @classmethod
    def cutoff_scadenza(cls, now=None):
        return (now or timezone.now()) - timedelta(
            days=cls.DURATA_PUBBLICAZIONE_GIORNI
        )

    @property
    def scadenza_at(self):
        return self.pubblicato_at + timedelta(
            days=self.DURATA_PUBBLICAZIONE_GIORNI
        )

    @property
    def is_scaduto(self):
        return bool(
            self.scaduto_at
            or self.pubblicato_at <= self.cutoff_scadenza()
        )

    @property
    def giorni_alla_scadenza(self):
        secondi = (self.scadenza_at - timezone.now()).total_seconds()
        return max(0, math.ceil(secondi / 86400))

    def get_condizione_icon(self):
        """Restituisce l'icona corrispondente alla condizione dell'oggetto"""
        icons = {
            'nuovo': '⭐',
            'ottimo': '✨',
            'buono': '✓',
            'usato': '📦',
            'danneggiato': '🔧',
        }
        return icons.get(self.condizione, '📦')

    def get_condizione_display_short(self):
        """Restituisce la versione abbreviata della condizione"""
        short_labels = {
            'nuovo': 'Nuovo',
            'ottimo': 'Ottimo',
            'buono': 'Buono',
            'usato': 'Usato',
            'danneggiato': 'Danneggiato',
        }
        return short_labels.get(self.condizione, 'Usato')

    def clean(self):
        super().clean()
        from .value_bands import adjacent
        if self.fascia_secondaria and not adjacent(self.fascia_prezzo, self.fascia_secondaria):
            raise ValidationError({'fascia_secondaria': 'La seconda fascia deve essere immediatamente adiacente alla principale.'})

    def calcola_fascia_prezzo(self):
        """Calcola automaticamente la fascia di prezzo basata sul prezzo_stimato"""
        if not self.prezzo_stimato:
            return None

        prezzo = float(self.prezzo_stimato)

        if prezzo < 20:
            return 'economico'
        elif prezzo < 50:
            return 'basso'
        elif prezzo < 150:
            return 'medio'
        elif prezzo < 500:
            return 'alto'
        else:
            return 'premium'

    def get_fascia_display_badge(self):
        """Restituisce HTML badge per la fascia di prezzo"""
        if not self.fascia_prezzo:
            return ''

        colors = {
            'economico': 'secondary',
            'basso': 'info',
            'medio': 'primary',
            'alto': 'warning',
            'premium': 'danger'
        }

        return f'<span class="badge bg-{colors.get(self.fascia_prezzo, "secondary")}">{self.get_fascia_prezzo_display()}</span>'

    def clean(self):
        """
        Validazione del contenuto testuale dell'annuncio.
        Blocca parole vietate e pattern inappropriati.
        """
        from .validators import valida_annuncio_contenuto

        super().clean()

        # Valida titolo e descrizione
        try:
            valida_annuncio_contenuto(self.titolo, self.descrizione)
        except ValidationError as e:
            # Rilancia l'errore per il form
            raise e

    def save(self, *args, **kwargs):
        """Override save - ottimizzazione immagini disabilitata per compatibilità Cloudinary"""
        # NOTA: Ottimizzazione immagini temporaneamente disabilitata
        # L'ottimizzazione causava problemi con l'upload su Cloudinary
        # TODO: Implementare ottimizzazione compatibile con Cloudinary

        # if self.immagine:
        #     from .image_utils import optimize_image
        #     try:
        #         self.immagine = optimize_image(
        #             self.immagine,
        #             max_width=1200,
        #             max_height=1200,
        #             quality=85
        #         )
        #     except Exception as e:
        #         logger.debug(f"Errore nell'ottimizzazione immagine: {e}")

        # Calcola automaticamente fascia di prezzo SOLO se non è già impostata
        # (per annunci esistenti che non hanno ancora la fascia)
        if not self.fascia_prezzo and self.prezzo_stimato:
            self.fascia_prezzo = self.calcola_fascia_prezzo()

        # Genera titolo automatico per annunci "cerco per categoria"
        if self.tipo == 'cerco' and self.cerca_per_categoria and self.categoria:
            self.titolo = f"Cerco {self.categoria.nome}"
            logger.debug(f"📝 Titolo auto-generato per annuncio #{self.pk or 'NEW'}")

        # Validazione lunghezza minima titolo (safety check)
        # Se il titolo è troppo corto, non può funzionare nel matching
        if self.titolo and len(self.titolo.strip()) < 3:
            from django.core.exceptions import ValidationError
            raise ValidationError({
                'titolo': 'Il titolo deve contenere almeno 3 caratteri per permettere il matching con altri annunci.'
            })

        # Verifica se è un'approvazione/rifiuto manuale dall'admin
        # L'admin usa save(update_fields=['moderation_status', ...])
        update_fields = kwargs.get('update_fields')
        is_admin_action = update_fields and 'moderation_status' in update_fields

        # Verifica se è un nuovo annuncio o se l'immagine è cambiata
        is_new = self.pk is None
        old_annuncio = None if is_new else Annuncio.objects.filter(pk=self.pk).first() if Annuncio.objects.filter(pk=self.pk).exists() else None

        # Confronta gli URL delle immagini invece degli oggetti FieldFile per evitare false positives
        old_image_url = str(old_annuncio.immagine) if (old_annuncio and old_annuncio.immagine) else None
        new_image_url = str(self.immagine) if self.immagine else None
        image_changed = is_new or (old_image_url != new_image_url)

        # L'admin moderation è SOLO quando si usa update_fields (azioni admin o approvazione manuale)
        # NON quando un utente normale carica una nuova immagine
        is_admin_moderation = is_admin_action

        # Gestione moderation_status
        if not is_admin_moderation:
            # Non è moderazione admin, applica logica automatica
            if not self.immagine:
                # Nessuna immagine → approva automaticamente
                self.moderation_status = 'approved'
                logger.debug(f"✓ Annuncio #{self.pk or 'NEW'} - senza immagine, approvato automaticamente")
            elif image_changed and self.immagine:
                # Immagine nuova/modificata → metti in moderazione
                self.moderation_status = 'pending'
                # NOTA: attivo=True (annuncio VISIBILE), solo l'IMMAGINE è nascosta finché approvata
                logger.debug(f"📋 Annuncio #{self.pk or 'NEW'} - nuova immagine in moderazione (annuncio visibile)")
        else:
            # L'admin ha appena approvato/rifiutato, preserva lo status
            logger.debug(f"✓ Annuncio #{self.pk} - status '{self.moderation_status}' preservato (moderazione admin)")

        super().save(*args, **kwargs)

        # Triggera moderazione contenuto se c'è un'immagine nuova/modificata
        # MA SOLO se lo status è 'pending' (non se è già stata approvata/rifiutata)
        # E SOLO se NON è una modifica manuale dall'admin
        if image_changed and self.immagine and self.moderation_status == 'pending' and not is_admin_moderation:
            self.trigger_moderation()

    def _get_optimized_url(self, width=800, quality='auto'):
        """
        Helper interno per ottenere URL ottimizzato

        Args:
            width: Larghezza massima in pixel
            quality: Qualità immagine
        """
        if self.immagine:
            try:
                url = str(self.immagine.url) if hasattr(self.immagine, 'url') else str(self.immagine)
                if url and url.strip():
                    # Aggiungi trasformazioni Cloudinary
                    upload_pos = url.find('/upload/')
                    if upload_pos != -1:
                        # f_auto: formato automatico (webp se supportato)
                        # q_auto: qualità automatica ottimizzata
                        # w_XXX: larghezza massima
                        # c_limit: non ingrandisce se l'immagine è già più piccola
                        # dpr_auto: supporto display retina
                        transformations = f"f_auto,q_{quality},w_{width},c_limit,dpr_auto"
                        optimized_url = url[:upload_pos + 8] + transformations + '/' + url[upload_pos + 8:]
                        return optimized_url
                    return url
            except (ValueError, AttributeError):
                pass
        return None

    def get_image_url(self):
        """Restituisce URL ottimizzato per visualizzazione normale (800px)"""
        url = self._get_optimized_url(width=800, quality='auto')
        if url:
            return url
        # Placeholder SVG inline (sfondo bianco, testo blu)
        return 'data:image/svg+xml,%3Csvg xmlns="http://www.w3.org/2000/svg" width="400" height="300"%3E%3Crect width="400" height="300" fill="%23ffffff" stroke="%23667eea" stroke-width="2"/%3E%3Ctext x="50%25" y="50%25" dominant-baseline="middle" text-anchor="middle" font-family="Arial, sans-serif" font-size="20" fill="%23667eea"%3ENessuna Immagine%3C/text%3E%3C/svg%3E'

    def get_thumbnail_url(self):
        """Restituisce URL ottimizzato per thumbnail/card (400px, qualità eco)"""
        url = self._get_optimized_url(width=400, quality='auto')
        if url:
            return url
        return self.get_image_url()  # Fallback al placeholder

    def get_large_image_url(self):
        """Restituisce URL ottimizzato per visualizzazione grande (1200px, alta qualità)"""
        url = self._get_optimized_url(width=1200, quality='auto')
        if url:
            return url
        return self.get_image_url()  # Fallback al placeholder

    def trigger_moderation(self):
        """
        Richiede moderazione contenuto dell'immagine.
        - Se CLOUDINARY_MODERATION_ENABLED=True: usa AWS Rekognition via Cloudinary
        - Se CLOUDINARY_MODERATION_ENABLED=False: invia email all'admin per moderazione manuale
        """
        from django.conf import settings
        import threading

        if not self.immagine:
            # Nessuna immagine, approva automaticamente
            self.moderation_status = 'approved'
            self.save(update_fields=['moderation_status'])
            return

        image_reference = str(self.immagine)

        if settings.MODERATION_QUEUE_ENABLED:
            # Registra il lavoro solo dopo il commit dell'annuncio. Se la coda
            # non fosse disponibile durante il rollout, il thread storico
            # rimane un fallback e l'email non viene persa.
            from django.db import transaction
            from .background_tasks import enqueue_moderation_email

            image_url = self.get_image_url()

            def enqueue_after_commit():
                try:
                    enqueue_moderation_email(
                        self.id,
                        image_reference=image_reference,
                        image_url=image_url,
                    )
                    logger.info(
                        "Moderation email queued annuncio_id=%s",
                        self.id,
                    )
                except Exception:
                    logger.exception(
                        "Moderation queue unavailable; using thread fallback "
                        "annuncio_id=%s",
                        self.id,
                    )
                    fallback_thread = threading.Thread(
                        target=self._perform_moderation_sync,
                        args=(self.id, image_reference),
                        daemon=True,
                    )
                    fallback_thread.start()

            transaction.on_commit(enqueue_after_commit)
            return

        # Flusso storico mantenuto durante la prima fase del rollout.
        thread = threading.Thread(
            target=self._perform_moderation_sync,
            args=(self.id, image_reference),
            daemon=True,
        )
        thread.start()
        logger.debug("Moderation thread started annuncio_id=%s", self.id)

    @staticmethod
    def _perform_moderation_sync(
        annuncio_id,
        public_id,
        *,
        delay_seconds=2,
        image_url_override=None,
        validate_image=False,
        raise_on_error=False,
    ):
        """
        MODERAZIONE MANUALE VIA EMAIL

        Il piano FREE di Cloudinary ha un limite di 500 Admin API calls/mese esaurito.
        Invece di API automatica, invia email all'admin per moderazione manuale.

        Processo:
        1. Annuncio entra in status 'pending'
        2. Email con immagine inviata all'admin
        3. Admin apre il link dall'email e conferma l'azione (anche da telefono)
        """
        from django.db import close_old_connections
        from django.core.mail import EmailMultiAlternatives
        from django.conf import settings
        from django.urls import reverse
        from django.core.signing import TimestampSigner
        import time

        try:
            # SECURITY: Skip email se ADMIN_MODERATION_EMAIL non configurato (dev/CI)
            if not settings.ADMIN_MODERATION_EMAIL:
                logger.debug(f"⚠️ Email moderazione saltata per annuncio #{annuncio_id}: ADMIN_MODERATION_EMAIL non configurato (dev/CI mode)")
                # Approva automaticamente in dev/CI
                annuncio = Annuncio.objects.get(id=annuncio_id)
                annuncio.moderation_status = 'approved'
                annuncio.save(update_fields=['moderation_status'])
                logger.debug(f"✓ Annuncio #{annuncio_id} approvato automaticamente (dev/CI mode)")
                return

            logger.debug(f"📧 Invio email moderazione per annuncio #{annuncio_id}")

            # Il thread storico attende per evitare race condition. Il cron
            # lavora invece su dati già committati e passa delay_seconds=0.
            if delay_seconds:
                time.sleep(delay_seconds)

            # Recupera annuncio
            annuncio = Annuncio.objects.get(id=annuncio_id)

            if validate_image and str(annuncio.immagine or '') != public_id:
                logger.info(
                    "Stale moderation email skipped annuncio_id=%s",
                    annuncio_id,
                )
                return False

            # Crea token firmato per link sicuri con scadenza 24h
            approve_signer = TimestampSigner(salt='moderation-approve')
            reject_signer = TimestampSigner(salt='moderation-reject')
            approve_token = approve_signer.sign(f'approve_{annuncio_id}')
            reject_token = reject_signer.sign(f'reject_{annuncio_id}')

            # Usa un'origine canonica: un cron job non dispone di un proprio
            # URL web e non deve costruire link da variabili della richiesta.
            base_url = settings.SITE_URL.rstrip('/')

            # Link per approve/reject
            approve_url = f"{base_url}/moderazione/approve/{approve_token}/"
            reject_url = f"{base_url}/moderazione/reject/{reject_token}/"

            # Componi email
            subject = f'🔍 Moderazione richiesta - Annuncio #{annuncio.id}'

            # I campi controllati dagli utenti devono essere trattati come testo
            # anche nei client email che interpretano il contenuto HTML.
            html_title = escape(annuncio.titolo)
            html_username = escape(annuncio.utente.username)
            html_category = escape(annuncio.categoria.nome)
            html_type = escape(annuncio.get_tipo_display())
            html_description = escape(annuncio.descrizione).replace('\n', '<br>')
            image_url = image_url_override or annuncio.get_image_url()
            html_image_url = escape(image_url)
            html_approve_url = escape(approve_url)
            html_reject_url = escape(reject_url)

            # Testo semplice (fallback)
            text_content = f"""
Nuovo annuncio da moderare

Annuncio: {annuncio.titolo}
Utente: {annuncio.utente.username}
Categoria: {annuncio.categoria.nome}
Tipo: {annuncio.get_tipo_display()}

Descrizione:
{annuncio.descrizione}

Immagine: {image_url}

---
Per aprire la conferma di approvazione: {approve_url}
Per aprire la conferma di rifiuto: {reject_url}
            """

            # HTML ricco con immagine
            html_content = f"""
<!DOCTYPE html>
<html>
<head>
    <meta charset="utf-8">
    <meta name="viewport" content="width=device-width, initial-scale=1.0">
</head>
<body style="font-family: Arial, sans-serif; line-height: 1.6; color: #333; max-width: 600px; margin: 0 auto; padding: 20px;">
    <div style="background: linear-gradient(135deg, #667eea 0%, #764ba2 100%); color: white; padding: 30px; border-radius: 10px 10px 0 0; text-align: center;">
        <h1 style="margin: 0; font-size: 24px;">🔍 Moderazione Richiesta</h1>
        <p style="margin: 10px 0 0 0; opacity: 0.9;">Annuncio #{annuncio.id}</p>
    </div>

    <div style="background: #f9f9f9; padding: 30px; border: 1px solid #e0e0e0; border-top: none;">
        <h2 style="color: #667eea; margin-top: 0;">{html_title}</h2>

        <div style="background: white; padding: 15px; border-radius: 8px; margin-bottom: 20px;">
            <p style="margin: 5px 0;"><strong>👤 Utente:</strong> {html_username}</p>
            <p style="margin: 5px 0;"><strong>📁 Categoria:</strong> {html_category}</p>
            <p style="margin: 5px 0;"><strong>🏷️ Tipo:</strong> {html_type}</p>
            <p style="margin: 5px 0;"><strong>📅 Data:</strong> {annuncio.data_creazione.strftime('%d/%m/%Y %H:%M')}</p>
        </div>

        <div style="background: white; padding: 15px; border-radius: 8px; margin-bottom: 20px;">
            <h3 style="margin-top: 0; color: #667eea;">📝 Descrizione</h3>
            <p style="margin: 0;">{html_description}</p>
        </div>

        <div style="background: white; padding: 15px; border-radius: 8px; margin-bottom: 30px; text-align: center;">
            <h3 style="margin-top: 0; color: #667eea;">🖼️ Immagine</h3>
            <img src="{html_image_url}" alt="{html_title}"
                 style="max-width: 100%; height: auto; border-radius: 8px; box-shadow: 0 2px 8px rgba(0,0,0,0.1);">
        </div>

        <div style="text-align: center; margin-top: 30px;">
            <a href="{html_approve_url}"
               style="display: inline-block; background: #10b981; color: white; padding: 15px 40px; text-decoration: none; border-radius: 8px; font-weight: bold; margin: 0 10px 10px 0; box-shadow: 0 2px 4px rgba(16, 185, 129, 0.3);">
                ✅ Controlla e approva
            </a>
            <a href="{html_reject_url}"
               style="display: inline-block; background: #ef4444; color: white; padding: 15px 40px; text-decoration: none; border-radius: 8px; font-weight: bold; margin: 0 0 10px 0; box-shadow: 0 2px 4px rgba(239, 68, 68, 0.3);">
                ❌ Controlla e rifiuta
            </a>
        </div>

        <p style="text-align: center; color: #666; font-size: 12px; margin-top: 30px;">
            Questa email è stata inviata automaticamente dal sistema di moderazione Polygonum
        </p>
    </div>
</body>
</html>
            """

            # Invia email
            email = EmailMultiAlternatives(
                subject=subject,
                body=text_content,
                from_email=settings.DEFAULT_FROM_EMAIL,
                to=[settings.ADMIN_MODERATION_EMAIL]
            )
            email.attach_alternative(html_content, "text/html")
            email.send(fail_silently=False)

            logger.info("Moderation email sent annuncio_id=%s", annuncio_id)
            return True

        except Exception as exc:
            logger.error(
                "Moderation email failed annuncio_id=%s error_type=%s",
                annuncio_id,
                type(exc).__name__,
            )
            # Fail closed: se l'email non parte, l'immagine resta in attesa.
            # Un errore SMTP non deve rendere automaticamente pubblico un
            # contenuto che non è ancora stato revisionato.
            if raise_on_error:
                raise
            return False

        finally:
            # CRITICO: Chiudi connessioni DB aperte dal thread per evitare esaurimento pool
            close_old_connections()

    def handle_moderation_result(self, moderation_data):
        """
        Gestisce il risultato della moderazione ricevuto dal webhook.

        Args:
            moderation_data: Dati JSON dalla risposta Cloudinary
                             Formato: {'moderation': [...], 'status': 'approved/rejected'}
        """
        from .moderation import approve_announcement, reject_announcement

        if not isinstance(moderation_data, dict):
            raise ValueError("moderation_data must be a dictionary")

        status = str(
            moderation_data.get('moderation_status')
            or moderation_data.get('status')
            or ''
        ).lower()
        moderation_labels = moderation_data.get('moderation', [])
        problematic_labels = []

        if isinstance(moderation_labels, list):
            for item in moderation_labels:
                if not isinstance(item, dict):
                    continue

                label = str(item.get('label', item.get('name', '')))
                try:
                    confidence = float(
                        item.get('confidence', item.get('value', 0))
                    )
                except (TypeError, ValueError):
                    continue

                blocked_labels = {
                    'explicit nudity',
                    'nudity',
                    'violence',
                    'graphic violence',
                    'drugs',
                    'weapons',
                }
                if confidence > 0.7 and label.lower() in blocked_labels:
                    problematic_labels.append({
                        'label': label,
                        'confidence': confidence,
                    })

        if status == 'rejected' or problematic_labels:
            decision = reject_announcement(
                self.pk,
                moderation_response=moderation_data,
                moderation_labels=problematic_labels,
            )
        else:
            decision = approve_announcement(
                self.pk,
                moderation_response=moderation_data,
                moderation_labels=problematic_labels,
            )

        # Mantiene coerente anche l'istanza già caricata dalla view webhook.
        self.moderation_status = decision.annuncio.moderation_status
        self.attivo = decision.annuncio.attivo
        self.moderation_response = decision.annuncio.moderation_response
        self.moderation_labels = decision.annuncio.moderation_labels
        self.moderated_at = decision.annuncio.moderated_at
        return decision

    class Meta:
        verbose_name_plural = "Annunci"
        ordering = ['-pubblicato_at']


class ModerationEmailJob(models.Model):
    """Coda persistente per le email di moderazione delle immagini."""

    STATUS_PENDING = 'pending'
    STATUS_PROCESSING = 'processing'
    STATUS_SENT = 'sent'
    STATUS_FAILED = 'failed'
    STATUS_CANCELLED = 'cancelled'
    STATUS_CHOICES = [
        (STATUS_PENDING, 'In attesa'),
        (STATUS_PROCESSING, 'In elaborazione'),
        (STATUS_SENT, 'Inviata'),
        (STATUS_FAILED, 'Fallita'),
        (STATUS_CANCELLED, 'Annullata'),
    ]

    annuncio = models.OneToOneField(
        Annuncio,
        on_delete=models.CASCADE,
        related_name='moderation_email_job',
    )
    image_reference = models.CharField(max_length=500)
    image_url = models.URLField(max_length=2000)
    status = models.CharField(
        max_length=20,
        choices=STATUS_CHOICES,
        default=STATUS_PENDING,
        db_index=True,
    )
    attempts = models.PositiveSmallIntegerField(default=0)
    next_attempt_at = models.DateTimeField(default=timezone.now, db_index=True)
    locked_at = models.DateTimeField(null=True, blank=True)
    sent_at = models.DateTimeField(null=True, blank=True)
    last_error_type = models.CharField(max_length=100, blank=True)
    created_at = models.DateTimeField(auto_now_add=True)
    updated_at = models.DateTimeField(auto_now=True)

    class Meta:
        ordering = ['next_attempt_at', 'created_at']
        indexes = [
            models.Index(
                fields=['status', 'next_attempt_at'],
                name='moderation_queue_due_idx',
            ),
        ]
        verbose_name = 'Email di moderazione in coda'
        verbose_name_plural = 'Email di moderazione in coda'

    def __str__(self):
        return f'Annuncio {self.annuncio_id}: {self.status}'


class Provincia(models.Model):
    """Modello per le province italiane (107 province)"""
    sigla = models.CharField(max_length=2, unique=True, verbose_name="Sigla", help_text="Es: MI, RM, TO")
    nome = models.CharField(max_length=100, verbose_name="Nome", help_text="Es: Milano, Roma, Torino")
    regione = models.CharField(max_length=50, verbose_name="Regione")

    # Coordinate del capoluogo per calcolo distanze
    latitudine = models.FloatField(verbose_name="Latitudine")
    longitudine = models.FloatField(verbose_name="Longitudine")

    class Meta:
        verbose_name = "Provincia"
        verbose_name_plural = "Province"
        ordering = ['nome']

    def __str__(self):
        return f"{self.nome} ({self.sigla})"


class UserProfile(models.Model):
    MAX_ANNUNCI_ATTIVI_PER_TIPO = 3

    user = models.OneToOneField(User, on_delete=models.CASCADE)

    # Sistema località: provincia obbligatoria + città campo libero
    provincia_obj = models.ForeignKey(
        Provincia,
        on_delete=models.PROTECT,
        verbose_name="Provincia",
        help_text="Seleziona la tua provincia"
    )
    citta = models.CharField(
        max_length=100,
        blank=True,
        verbose_name="Città/Comune",
        help_text="Nome della tua città o comune (opzionale ma consigliato)"
    )
    cap = models.CharField(max_length=10, blank=True, verbose_name="CAP")

    # Email verification
    email_verified = models.BooleanField(default=False, verbose_name="Email Verificata")
    email_verification_token = models.CharField(max_length=100, blank=True, null=True)

    # Newsletter preferences
    newsletter_enabled = models.BooleanField(
        default=True,
        verbose_name="Ricevi Newsletter",
        help_text="Vuoi ricevere email dalla community Polygonum?"
    )

    # Premium membership
    is_premium = models.BooleanField(default=False, verbose_name="Utente Premium")
    premium_scadenza = models.DateTimeField(null=True, blank=True, verbose_name="Scadenza Premium")

    # Sistema strike e ban per violazioni
    content_strikes = models.IntegerField(
        default=0,
        verbose_name="Strike contenuto",
        help_text="Numero di violazioni per contenuto inappropriato"
    )
    is_banned = models.BooleanField(
        default=False,
        verbose_name="Utente bannato"
    )
    banned_at = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Data ban"
    )
    ban_reason = models.TextField(
        blank=True,
        verbose_name="Motivo ban",
        help_text="Descrizione del motivo del ban"
    )
    suspension_until = models.DateTimeField(
        null=True,
        blank=True,
        verbose_name="Sospeso fino a",
        help_text="Data di fine sospensione temporanea"
    )

    def __str__(self):
        return f"{self.user.username} - {self.citta}, {self.provincia_obj.sigla}"

    def get_location_string(self):
        """Restituisce una stringa rappresentativa della posizione dell'utente"""
        return f"{self.citta}, {self.provincia_obj.nome} ({self.provincia_obj.sigla})"

    def get_distanza_km(self, altro_profilo):
        """Calcola la distanza tra due province usando le coordinate GPS (formula di Haversine)"""
        from math import radians, sin, cos, sqrt, atan2

        if not self.provincia_obj or not altro_profilo.provincia_obj:
            return 9999  # Distanza default se manca la provincia

        if self.provincia_obj == altro_profilo.provincia_obj:
            return 0  # Stessa provincia

        # Coordinate del capoluogo provincia 1
        lat1 = radians(self.provincia_obj.latitudine)
        lon1 = radians(self.provincia_obj.longitudine)

        # Coordinate del capoluogo provincia 2
        lat2 = radians(altro_profilo.provincia_obj.latitudine)
        lon2 = radians(altro_profilo.provincia_obj.longitudine)

        # Formula di Haversine
        dlat = lat2 - lat1
        dlon = lon2 - lon1
        a = sin(dlat/2)**2 + cos(lat1) * cos(lat2) * sin(dlon/2)**2
        c = 2 * atan2(sqrt(a), sqrt(1-a))

        # Raggio della Terra in km
        r = 6371

        return int(r * c)  # Distanza in km (arrotondata)

    # === SISTEMA LIMITI ANNUNCI ===

    def get_limite_annunci(self, tipo):
        """
        Restituisce il limite di annunci per tipo (offro/cerco)
        - Free: 3 annunci attivi per tipo
        - Premium: illimitato
        """
        if self.is_premium:
            return None  # Nessun limite
        return self.MAX_ANNUNCI_ATTIVI_PER_TIPO

    def get_count_annunci(self, tipo):
        """Conta gli annunci attivi dell'utente per tipo"""
        return Annuncio.objects.filter(
            utente=self.user,
            tipo=tipo,
            attivo=True,
            pubblicato_at__gt=Annuncio.cutoff_scadenza(),
        ).count()

    def puo_creare_annuncio(self, tipo):
        """
        Verifica se l'utente può creare un nuovo annuncio del tipo specificato
        Returns: (bool, str) - (può_creare, messaggio_errore)
        """
        if self.is_premium:
            return True, ""

        limite = self.get_limite_annunci(tipo)
        count_attuale = self.get_count_annunci(tipo)

        if count_attuale >= limite:
            tipo_display = "offro" if tipo == "offro" else "cerco"
            return False, (
                f"Hai raggiunto il limite di {limite} annunci '{tipo_display}'. "
                "Disattiva un altro annuncio dello stesso tipo prima di riprovare."
            )

        return True, ""

    def get_annunci_rimanenti(self, tipo):
        """Calcola quanti annunci può ancora creare l'utente per tipo"""
        if self.is_premium:
            return None  # Illimitati

        limite = self.get_limite_annunci(tipo)
        count_attuale = self.get_count_annunci(tipo)
        return max(0, limite - count_attuale)

    class Meta:
        verbose_name = "Profilo Utente"
        verbose_name_plural = "Profili Utenti"


class Preferiti(models.Model):
    """Modello per gestire gli annunci preferiti degli utenti"""
    utente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='preferiti')
    annuncio = models.ForeignKey(Annuncio, on_delete=models.CASCADE, related_name='preferito_da')
    data_aggiunta = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('utente', 'annuncio')
        verbose_name = "Preferito"
        verbose_name_plural = "Preferiti"
        ordering = ['-data_aggiunta']

    def __str__(self):
        return f"{self.utente.username} - {self.annuncio.titolo}"


class Notifica(models.Model):
    """Modello per gestire le notifiche utente"""
    TIPO_CHOICES = [
        ('nuova_catena', 'Nuova catena di scambio disponibile'),
        ('preferito_aggiunto', 'Il tuo annuncio è stato aggiunto ai preferiti'),
        ('proposta_scambio', 'Nuova proposta di scambio'),
        ('proposta_catena', 'Qualcuno è interessato a una catena'),
        ('risposta_proposta_catena', 'Qualcuno ha risposto alla tua proposta'),
        ('tutti_interessati', 'Tutti sono interessati alla catena'),
        ('proposta_rifiutata', 'Qualcuno ha rifiutato la proposta'),
        ('benvenuto', 'Messaggio di benvenuto'),
        ('sistema', 'Notifica di sistema'),
    ]

    utente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='notifiche')
    tipo = models.CharField(max_length=30, choices=TIPO_CHOICES)
    titolo = models.CharField(max_length=200)
    messaggio = models.TextField()
    letta = models.BooleanField(default=False)
    data_creazione = models.DateTimeField(auto_now_add=True)

    # Collegamenti opzionali ad altri oggetti
    annuncio_collegato = models.ForeignKey(Annuncio, on_delete=models.CASCADE, null=True, blank=True)
    utente_collegato = models.ForeignKey(User, on_delete=models.CASCADE, null=True, blank=True, related_name='notifiche_generate')
    url_azione = models.CharField(max_length=500, blank=True, null=True, help_text="URL o path relativo per azione della notifica")

    class Meta:
        verbose_name = "Notifica"
        verbose_name_plural = "Notifiche"
        ordering = ['-data_creazione']

    def __str__(self):
        return f"{self.utente.username} - {self.get_tipo_display()}"

    @property
    def titolo_menu(self):
        # Older notification titles carry decorative prefixes. Keep the text
        # and the original notification, without repeating emoji in the menu.
        return self.titolo.lstrip(' \t❤️🔗🤝🌱🎉💬✅❌⏰⌛⚠️') or self.titolo

    def mark_as_read(self):
        """Segna la notifica come letta"""
        self.letta = True
        self.save()


class PropostaScambio(models.Model):
    """Modello per gestire le proposte di scambio tra utenti"""
    STATO_CHOICES = [
        ('in_attesa', 'In attesa di risposta'),
        ('accettata', 'Accettata'),
        ('rifiutata', 'Rifiutata'),
        ('completata', 'Scambio completato'),
    ]

    richiedente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='proposte_inviate')
    destinatario = models.ForeignKey(User, on_delete=models.CASCADE, related_name='proposte_ricevute')

    # Annunci coinvolti nello scambio
    annuncio_offerto = models.ForeignKey(Annuncio, on_delete=models.CASCADE, related_name='proposte_come_offerto')
    annuncio_richiesto = models.ForeignKey(Annuncio, on_delete=models.CASCADE, related_name='proposte_come_richiesto')

    messaggio = models.TextField(blank=True, help_text="Messaggio opzionale dal richiedente")
    stato = models.CharField(max_length=15, choices=STATO_CHOICES, default='in_attesa')

    data_creazione = models.DateTimeField(auto_now_add=True)
    data_risposta = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Proposta di Scambio"
        verbose_name_plural = "Proposte di Scambio"
        ordering = ['-data_creazione']

    def __str__(self):
        return f"{self.richiedente.username} → {self.destinatario.username}: {self.annuncio_offerto.titolo} ↔ {self.annuncio_richiesto.titolo}"


# === SISTEMA MESSAGGISTICA ===

class Conversazione(models.Model):
    """Conversazione tra due utenti"""
    TIPO_CHOICES = [
        ('privata', 'Conversazione Privata'),
        ('gruppo', 'Chat di Gruppo'),
    ]

    tipo = models.CharField(max_length=10, choices=TIPO_CHOICES, default='privata')
    utenti = models.ManyToManyField(User, related_name='conversazioni')
    nome = models.CharField(max_length=200, blank=True, help_text="Nome della chat di gruppo")

    # Per chat di gruppo legate a catene di scambio
    catena_scambio_id = models.CharField(max_length=100, blank=True, null=True, help_text="ID della catena di scambio")
    attiva = models.BooleanField(default=True)

    data_creazione = models.DateTimeField(auto_now_add=True)
    ultimo_messaggio = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Conversazione"
        verbose_name_plural = "Conversazioni"
        ordering = ['-ultimo_messaggio']

    def __str__(self):
        if self.tipo == 'gruppo':
            return f"Gruppo: {self.nome or f'Catena {self.catena_scambio_id}'}"
        else:
            utenti = list(self.utenti.all()[:2])
            if len(utenti) == 2:
                return f"{utenti[0].username} ↔ {utenti[1].username}"
            return f"Conversazione {self.id}"

    def get_altri_utenti(self, utente_corrente):
        """Restituisce gli altri utenti nella conversazione"""
        return self.utenti.exclude(id=utente_corrente.id)

    def get_nome_display(self, utente_corrente):
        """Nome da mostrare per la conversazione"""
        if self.tipo == 'gruppo':
            return self.nome or f"Catena di Scambio #{self.catena_scambio_id}"
        else:
            altri = self.get_altri_utenti(utente_corrente)
            if altri.exists():
                return altri.first().username
            return "Conversazione"


class Messaggio(models.Model):
    """Singolo messaggio in una conversazione"""
    conversazione = models.ForeignKey(Conversazione, on_delete=models.CASCADE, related_name='messaggi')
    mittente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='messaggi_inviati')
    # SECURITY: validator a livello modello per fail-safe se nuove view dimenticano
    # il check (le view in chat_conversazione e invia_messaggio_da_annuncio limitano
    # già a 2000 char; questo è cintura+bretelle, no migration richiesta).
    contenuto = models.TextField(
        validators=[django_validators.MaxLengthValidator(2000)]
    )

    # Per messaggi di sistema (es. "Mario ha attivato la catena")
    is_sistema = models.BooleanField(default=False)

    data_invio = models.DateTimeField(auto_now_add=True)
    letto_da = models.ManyToManyField(User, through='LetturaMessaggio', related_name='messaggi_letti')

    class Meta:
        verbose_name = "Messaggio"
        verbose_name_plural = "Messaggi"
        ordering = ['data_invio']

    def __str__(self):
        return f"{self.mittente.username}: {self.contenuto[:50]}..."

    def mark_as_read(self, utente):
        """Segna il messaggio come letto da un utente"""
        LetturaMessaggio.objects.get_or_create(messaggio=self, utente=utente)


class LetturaMessaggio(models.Model):
    """Traccia quando un utente ha letto un messaggio"""
    messaggio = models.ForeignKey(Messaggio, on_delete=models.CASCADE)
    utente = models.ForeignKey(User, on_delete=models.CASCADE)
    data_lettura = models.DateTimeField(auto_now_add=True)

    class Meta:
        unique_together = ('messaggio', 'utente')
        verbose_name = "Lettura Messaggio"
        verbose_name_plural = "Letture Messaggi"


class CatenaScambio(models.Model):
    """Rappresenta una catena di scambio attivabile"""
    STATO_CHOICES = [
        ('proposta', 'Proposta'),
        ('attiva', 'Attiva'),
        ('completata', 'Completata'),
        ('annullata', 'Annullata'),
    ]

    catena_id = models.CharField(max_length=100, unique=True, help_text="ID univoco della catena")
    nome = models.CharField(max_length=200, help_text="Nome descrittivo della catena")
    descrizione = models.TextField(blank=True, help_text="Descrizione degli scambi nella catena")

    # Dati della catena (JSON)
    dati_catena = models.JSONField(help_text="Dati completi della catena dal sistema di matching")

    stato = models.CharField(max_length=15, choices=STATO_CHOICES, default='proposta')
    utente_attivatore = models.ForeignKey(User, on_delete=models.SET_NULL, null=True, blank=True,
                                        related_name='catene_attivate')

    # Partecipanti
    partecipanti = models.ManyToManyField(User, through='PartecipazioneScambio', related_name='catene_partecipate')

    data_creazione = models.DateTimeField(auto_now_add=True)
    data_attivazione = models.DateTimeField(null=True, blank=True)
    data_completamento = models.DateTimeField(null=True, blank=True)

    # Chat di gruppo collegata
    conversazione = models.OneToOneField(Conversazione, on_delete=models.SET_NULL, null=True, blank=True)

    class Meta:
        verbose_name = "Catena di Scambio"
        verbose_name_plural = "Catene di Scambio"
        ordering = ['-data_creazione']

    def __str__(self):
        return f"{self.nome} ({self.get_stato_display()})"

    def attiva_catena(self, utente_attivatore):
        """Attiva la catena e crea la chat di gruppo"""
        from .notifications import notifica_catena_attivata

        self.stato = 'attiva'
        self.utente_attivatore = utente_attivatore
        self.data_attivazione = timezone.now()

        # Crea chat di gruppo
        if not self.conversazione:
            conv = Conversazione.objects.create(
                tipo='gruppo',
                nome=self.nome,
                catena_scambio_id=self.catena_id
            )
            conv.utenti.set(self.partecipanti.all())
            self.conversazione = conv

        self.save()

        # Invia notifiche a tutti i partecipanti
        for partecipante in self.partecipanti.exclude(id=utente_attivatore.id):
            notifica_catena_attivata(partecipante, self, utente_attivatore)

        # Messaggio di sistema nella chat
        if self.conversazione:
            Messaggio.objects.create(
                conversazione=self.conversazione,
                mittente=utente_attivatore,
                contenuto=f"🎉 {utente_attivatore.username} ha attivato la catena di scambio! Potete ora coordinarvi per completare gli scambi.",
                is_sistema=True
            )


class PartecipazioneScambio(models.Model):
    """Partecipazione di un utente a una catena di scambio"""
    STATO_CHOICES = [
        ('invitato', 'Invitato'),
        ('accettato', 'Accettato'),
        ('completato', 'Completato'),
        ('rifiutato', 'Rifiutato'),
    ]

    catena = models.ForeignKey(CatenaScambio, on_delete=models.CASCADE)
    utente = models.ForeignKey(User, on_delete=models.CASCADE)
    stato = models.CharField(max_length=15, choices=STATO_CHOICES, default='invitato')

    # Dettagli dello scambio per questo utente
    annuncio_da_dare = models.ForeignKey(Annuncio, on_delete=models.CASCADE, related_name='scambi_dare')
    annuncio_da_ricevere = models.ForeignKey(Annuncio, on_delete=models.CASCADE, related_name='scambi_ricevere')

    data_partecipazione = models.DateTimeField(auto_now_add=True)
    data_completamento = models.DateTimeField(null=True, blank=True)

    class Meta:
        unique_together = ('catena', 'utente')
        verbose_name = "Partecipazione Scambio"
        verbose_name_plural = "Partecipazioni Scambi"

    def __str__(self):
        return f"{self.utente.username} in {self.catena.nome}"


class CatenaPreferita(models.Model):
    """Modello per gestire le catene di scambio preferite degli utenti"""
    utente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='catene_preferite')

    # ID univoco della catena basato sui partecipanti e annunci
    catena_hash = models.CharField(max_length=64, help_text="Hash unico della catena basato sui partecipanti")

    # Dati della catena salvati per visualizzazione futura
    catena_data = models.JSONField(help_text="Dati completi della catena per visualizzazione")

    # Metadati
    data_aggiunta = models.DateTimeField(auto_now_add=True)
    tipo_catena = models.CharField(max_length=20, choices=[
        ('scambio_diretto', 'Scambio Diretto'),
        ('catena_lunga', 'Catena Lunga'),
    ])
    categoria_qualita = models.CharField(max_length=20, choices=[
        ('alta', 'Alta Qualità'),
        ('generica', 'Generica'),
    ])

    class Meta:
        unique_together = ('utente', 'catena_hash')
        verbose_name = "Catena Preferita"
        verbose_name_plural = "Catene Preferite"
        ordering = ['-data_aggiunta']

    def __str__(self):
        return f"Catena preferita di {self.utente.username} ({self.tipo_catena})"


# === SISTEMA CALCOLO CICLI SEPARATO ===

class CicloScambio(models.Model):
    """
    Modello per memorizzare i cicli di scambio precalcolati
    Utilizzato dal sistema di calcolo separato per performance ottimali
    """

    # Array di user_id che formano il ciclo (ordinato e normalizzato)
    # Es: [1, 3, 7] significa User(1) -> User(3) -> User(7) -> User(1)
    users = models.JSONField(
        help_text="Array ordinato di user_id che formano il ciclo"
    )

    # Lunghezza del ciclo (2-6 utenti)
    lunghezza = models.IntegerField(
        help_text="Numero di utenti nel ciclo"
    )

    # Dettagli completi del ciclo (annunci coinvolti, oggetti scambiati, etc.)
    dettagli = models.JSONField(
        help_text="Dettagli completi del ciclo: annunci, oggetti, compatibilità"
    )

    # Metadati di calcolo
    calcolato_at = models.DateTimeField(
        auto_now=True,
        help_text="Timestamp dell'ultimo calcolo"
    )

    # Flag per invalidare cicli vecchi/non più validi
    valido = models.BooleanField(
        default=True,
        help_text="Indica se il ciclo è ancora valido (annunci attivi)"
    )

    # Hash unico del ciclo per evitare duplicati
    hash_ciclo = models.CharField(
        max_length=64,
        unique=True,
        help_text="Hash MD5 del ciclo per rilevare duplicati"
    )

    class Meta:
        verbose_name = "Ciclo di Scambio"
        verbose_name_plural = "Cicli di Scambio"
        ordering = ['lunghezza', '-calcolato_at']

        # Indici per query veloci
        indexes = [
            models.Index(fields=['valido', 'lunghezza']),
            models.Index(fields=['calcolato_at']),
            models.Index(fields=['hash_ciclo']),
        ]

    def __str__(self):
        users_str = " → ".join([f"User({uid})" for uid in self.users])
        return f"Ciclo {self.lunghezza} utenti: {users_str}"

    def to_dict(self):
        """
        Serializza il ciclo per l'API JSON
        """
        return {
            'id': self.id,
            'users': self.users,
            'lunghezza': self.lunghezza,
            'dettagli': self.dettagli,
            'calcolato_at': self.calcolato_at.isoformat(),
            'valido': self.valido,
            'hash_ciclo': self.hash_ciclo
        }

    def contains_user(self, user_id):
        """
        Verifica se un utente è presente nel ciclo
        """
        return user_id in self.users

    @classmethod
    def find_for_user(cls, user_id, limit=50):
        """
        Trova in modo esatto i cicli validi contenenti un utente specifico.

        PostgreSQL esegue il filtro direttamente sul JSON. SQLite, usato in
        locale e nei test, non supporta lo stesso lookup sugli array JSON:
        in quel caso vengono letti soltanto ID e lista utenti, evitando il
        precedente confronto testuale che poteva confondere ID simili.
        """
        from django.db import connections

        user_id = int(user_id)
        queryset = cls.objects.filter(valido=True).order_by(
            'lunghezza', '-calcolato_at', 'id'
        )

        if connections[queryset.db].vendor == 'postgresql':
            queryset = queryset.filter(users__contains=[user_id])
        else:
            matching_ids = [
                row['id']
                for row in queryset.values('id', 'users')
                if user_id in (row['users'] or [])
            ]
            queryset = queryset.filter(id__in=matching_ids)

        if limit is None:
            return queryset

        return queryset[:max(0, int(limit))]

    @classmethod
    def invalidate_all(cls):
        """
        Invalida tutti i cicli esistenti (chiamato prima del ricalcolo)
        """
        return cls.objects.update(valido=False)

    @classmethod
    def cleanup_old(cls, days=7):
        """
        Rimuove i cicli invalidati più vecchi di N giorni
        """
        from django.utils import timezone
        cutoff = timezone.now() - timezone.timedelta(days=days)
        return cls.objects.filter(
            valido=False,
            calcolato_at__lt=cutoff
        ).delete()

    def validate_annunci(self):
        """
        Valida che tutti gli annunci nel ciclo esistano ancora e siano attivi
        Returns: (bool, list) - (is_valid, missing_annunci_ids)
        """
        # Estrae gli ID degli annunci dai dettagli
        annunci_ids = set()
        if 'utenti' in self.dettagli:
            for utente_data in self.dettagli['utenti']:
                if 'richiede' in utente_data and utente_data['richiede']:
                    annunci_ids.add(utente_data['richiede'].get('id'))
                if 'offerta' in utente_data and utente_data['offerta']:
                    annunci_ids.add(utente_data['offerta'].get('id'))

        # Rimuovi None se presente
        annunci_ids.discard(None)

        if not annunci_ids:
            # Nessun annuncio trovato nei dettagli, ciclo invalido
            return False, []

        # Controlla quali annunci esistono ancora e sono attivi
        annunci_attivi = Annuncio.objects.filter(
            id__in=annunci_ids,
            attivo=True
        ).values_list('id', flat=True)

        annunci_attivi_set = set(annunci_attivi)
        annunci_mancanti = annunci_ids - annunci_attivi_set

        is_valid = len(annunci_mancanti) == 0
        return is_valid, list(annunci_mancanti)

    @classmethod
    def validate_all_cycles(cls):
        """
        Valida tutti i cicli marcati come validi e invalida quelli con annunci mancanti
        Returns: dict con statistiche della validazione
        """
        cicli_validi = cls.objects.filter(valido=True)
        total_checked = cicli_validi.count()
        invalidated = 0
        missing_annunci_log = []

        for ciclo in cicli_validi:
            is_valid, missing_ids = ciclo.validate_annunci()
            if not is_valid:
                ciclo.valido = False
                ciclo.save(update_fields=['valido'])
                invalidated += 1
                missing_annunci_log.append({
                    'ciclo_id': ciclo.id,
                    'hash': ciclo.hash_ciclo,
                    'missing_annunci': missing_ids
                })

        return {
            'total_checked': total_checked,
            'invalidated': invalidated,
            'still_valid': total_checked - invalidated,
            'missing_annunci_details': missing_annunci_log
        }


class CatenaNascosta(models.Model):
    """Preferenza personale per non mostrare un ciclo nei risultati."""

    utente = models.ForeignKey(
        User,
        on_delete=models.CASCADE,
        related_name='catene_nascoste',
    )
    ciclo = models.ForeignKey(
        CicloScambio,
        on_delete=models.CASCADE,
        related_name='nascosta_da',
    )
    data_nascosta = models.DateTimeField(auto_now_add=True)

    class Meta:
        constraints = [
            models.UniqueConstraint(
                fields=['utente', 'ciclo'],
                name='unique_hidden_cycle_per_user',
            ),
        ]
        ordering = ['-data_nascosta']
        verbose_name = 'Catena nascosta'
        verbose_name_plural = 'Catene nascoste'

    def __str__(self):
        return f'Catena {self.ciclo_id} nascosta da {self.utente.username}'


# === SISTEMA PROPOSTE CATENE MVP ===

class NomeCatenaPersonale(models.Model):
    """Nome privato di una catena, indipendente dal nome della chat."""

    utente = models.ForeignKey(User, on_delete=models.CASCADE)
    ciclo = models.ForeignKey(CicloScambio, on_delete=models.CASCADE)
    nome = models.CharField(max_length=60)

    class Meta:
        constraints = [models.UniqueConstraint(fields=['utente', 'ciclo'], name='unique_nome_catena_personale')]


class PropostaCatena(models.Model):
    """
    Modello per gestire le proposte di catene di scambio
    MVP: tracking di chi è interessato a una catena
    """
    STATO_CHOICES = [
        ('in_attesa', 'In attesa'),
        ('tutti_interessati', 'Tutti interessati'),
        ('completata', 'Scambio completato'),
        ('rifiutata', 'Rifiutata'),
        ('annullata', 'Annullata'),
    ]

    # Il ciclo di scambio proposto
    ciclo = models.ForeignKey(CicloScambio, on_delete=models.CASCADE, related_name='proposte')

    # Chi ha iniziato la proposta
    iniziatore = models.ForeignKey(User, on_delete=models.CASCADE, related_name='proposte_catena_iniziate')

    # Combinazione esatta scelta dall'iniziatore. Il default vuoto mantiene
    # compatibili le proposte create prima dell'introduzione del selettore.
    selezione_annunci = models.JSONField(
        default=dict,
        blank=True,
        help_text=(
            "Una coppia offerta/richiesta per ogni passaggio della catena"
        ),
    )

    # Stato della proposta
    stato = models.CharField(max_length=20, choices=STATO_CHOICES, default='in_attesa')

    # Timestamps
    data_creazione = models.DateTimeField(auto_now_add=True)
    data_ultimo_aggiornamento = models.DateTimeField(auto_now=True)

    # Scadenza proposta (7 giorni dalla creazione)
    data_scadenza = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Data di scadenza della proposta (auto-calcolata: creazione + 7 giorni)"
    )

    # Flag per reminder
    reminder_inviato = models.BooleanField(
        default=False,
        help_text="Indica se il reminder di scadenza è stato inviato"
    )

    class Meta:
        verbose_name = "Proposta Catena"
        verbose_name_plural = "Proposte Catene"
        ordering = ['-data_creazione']
        # Le proposte concluse o scadute restano nello storico. La view
        # serializza sul ciclo la creazione di una nuova proposta attiva.

    def __str__(self):
        return f"Proposta di {self.iniziatore.username} per ciclo {self.ciclo.id} ({self.get_stato_display()})"

    def get_utenti_coinvolti(self):
        """Restituisce tutti gli utenti coinvolti nel ciclo"""
        from django.contrib.auth.models import User
        return User.objects.filter(id__in=self.ciclo.users)

    def get_count_interessati(self):
        """Conta quanti utenti sono interessati"""
        return self.risposte.filter(risposta='interessato').count()

    def get_count_totale(self):
        """Conta quanti utenti totali sono coinvolti"""
        return len(self.ciclo.users)

    def check_tutti_interessati(self):
        """Verifica se tutti sono interessati e aggiorna lo stato"""
        if self.get_count_interessati() == self.get_count_totale():
            self.stato = 'tutti_interessati'
            self.save()
            return True
        return False

    def annulla(self):
        """Annulla la proposta"""
        self.stato = 'annullata'
        self.save()

    def get_count_conferme(self):
        """Conta quanti utenti hanno confermato il completamento dello scambio"""
        return self.conferme_completamento.count()

    def ha_confermato(self, utente):
        """Verifica se un utente ha confermato il completamento"""
        return self.conferme_completamento.filter(utente=utente).exists()

    def check_tutti_confermato(self):
        """
        Se tutti i partecipanti hanno confermato il completamento, marca la
        proposta come 'completata' (sblocca le valutazioni). Ritorna True se
        la catena è ora completata.
        """
        if self.get_count_conferme() >= self.get_count_totale():
            # Compare-and-set atomico: anche senza un lock esterno una sola
            # richiesta può effettuare la transizione a "completata".
            aggiornate = type(self).objects.filter(pk=self.pk).exclude(
                stato='completata'
            ).update(
                stato='completata',
                data_ultimo_aggiornamento=timezone.now(),
            )
            if aggiornate:
                self.stato = 'completata'
                return True
        return False

    @property
    def is_completata(self):
        return self.stato == 'completata'

    def save(self, *args, **kwargs):
        """Override save per calcolare la data_scadenza automaticamente"""
        if not self.data_scadenza:
            from datetime import timedelta
            self.data_scadenza = timezone.now() + timedelta(days=7)
        super().save(*args, **kwargs)

    def is_scaduta(self):
        """Verifica se la proposta è scaduta"""
        return timezone.now() > self.data_scadenza

    def giorni_alla_scadenza(self):
        """Calcola quanti giorni mancano alla scadenza"""
        if self.is_scaduta():
            return 0
        delta = self.data_scadenza - timezone.now()
        return delta.days

    def necessita_reminder(self):
        """Verifica se è il momento di inviare il reminder (1 giorno prima della scadenza)"""
        if self.reminder_inviato or self.is_scaduta():
            return False
        giorni_rimasti = self.giorni_alla_scadenza()
        return giorni_rimasti <= 1


class RispostaProposta(models.Model):
    """
    Modello per le risposte degli utenti a una proposta di catena
    """
    RISPOSTA_CHOICES = [
        ('in_attesa', 'In attesa'),
        ('interessato', 'Interessato'),
        ('non_interessato', 'Non interessato'),
    ]

    proposta = models.ForeignKey(PropostaCatena, on_delete=models.CASCADE, related_name='risposte')
    utente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='risposte_proposte_catena')
    risposta = models.CharField(max_length=20, choices=RISPOSTA_CHOICES, default='in_attesa')

    data_risposta = models.DateTimeField(null=True, blank=True)

    class Meta:
        verbose_name = "Risposta Proposta"
        verbose_name_plural = "Risposte Proposte"
        unique_together = ('proposta', 'utente')
        ordering = ['data_risposta']

    def __str__(self):
        return f"{self.utente.username}: {self.get_risposta_display()} per proposta {self.proposta.id}"

    def segna_interessato(self):
        """Segna l'utente come interessato"""
        self.risposta = 'interessato'
        self.data_risposta = timezone.now()
        self.save()

        # Controlla se tutti sono interessati
        self.proposta.check_tutti_interessati()

    def segna_non_interessato(self):
        """Segna l'utente come non interessato"""
        self.risposta = 'non_interessato'
        self.data_risposta = timezone.now()
        self.save()

        # Annulla la proposta se qualcuno non è interessato
        self.proposta.stato = 'rifiutata'
        self.proposta.save()


# === SISTEMA FEEDBACK POST-SCAMBIO ===

class ConfermaCompletamento(models.Model):
    """
    Conferma di un partecipante che lo scambio della catena è andato a buon fine.
    Quando TUTTI i partecipanti confermano, la proposta diventa 'completata' e
    si sbloccano le valutazioni reciproche.
    """
    proposta = models.ForeignKey(
        PropostaCatena,
        on_delete=models.CASCADE,
        related_name='conferme_completamento'
    )
    utente = models.ForeignKey(User, on_delete=models.CASCADE, related_name='conferme_completamento')
    data_conferma = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Conferma Completamento"
        verbose_name_plural = "Conferme Completamento"
        unique_together = ('proposta', 'utente')

    def __str__(self):
        return f"{self.utente.username} ha confermato proposta {self.proposta_id}"


class ValutazioneScambio(models.Model):
    """
    Valutazione che un partecipante lascia a un altro partecipante dopo che la
    catena di scambio è stata completata da tutti. Tre criteri da 1 a 5.
    """
    SCORE_VALIDATORS = [
        django_validators.MinValueValidator(1),
        django_validators.MaxValueValidator(5),
    ]

    proposta = models.ForeignKey(
        PropostaCatena,
        on_delete=models.CASCADE,
        related_name='valutazioni'
    )
    valutatore = models.ForeignKey(User, on_delete=models.CASCADE, related_name='valutazioni_date')
    valutato = models.ForeignKey(User, on_delete=models.CASCADE, related_name='valutazioni_ricevute')

    descrizione_oggetto = models.PositiveSmallIntegerField(
        validators=SCORE_VALIDATORS,
        help_text="Corrispondenza tra oggetto ricevuto e descrizione (1-5)"
    )
    comunicazione = models.PositiveSmallIntegerField(
        validators=SCORE_VALIDATORS,
        help_text="Facilità di comunicazione (1-5)"
    )
    velocita_risposta = models.PositiveSmallIntegerField(
        validators=SCORE_VALIDATORS,
        help_text="Velocità nella risposta (1-5)"
    )
    commento = models.TextField(blank=True, max_length=1000)

    data_creazione = models.DateTimeField(auto_now_add=True)

    class Meta:
        verbose_name = "Valutazione Scambio"
        verbose_name_plural = "Valutazioni Scambi"
        # Un utente può valutare un altro utente una sola volta per catena
        unique_together = ('proposta', 'valutatore', 'valutato')

    def __str__(self):
        return f"{self.valutatore.username} → {self.valutato.username} (proposta {self.proposta_id})"

    @property
    def media(self):
        """Media dei 3 criteri di questa singola valutazione"""
        return round((self.descrizione_oggetto + self.comunicazione + self.velocita_risposta) / 3, 1)


# === SISTEMA CALCOLO INCREMENTALE ===

class CalcoloMetadata(models.Model):
    """
    Modello per tracciare i metadati dell'ultimo calcolo cicli
    Utilizzato per il calcolo incrementale
    """
    # Singleton pattern: solo 1 record nel DB
    singleton_id = models.IntegerField(default=1, unique=True)

    # Timestamp dell'ultimo calcolo completo
    ultimo_calcolo_completo = models.DateTimeField(
        help_text="Timestamp dell'ultimo calcolo completo di tutti i cicli"
    )

    # Una modifica agli annunci richiede un nuovo calcolo al prossimo passaggio
    # del cron, senza eseguire lavoro pesante dentro la richiesta web.
    ricalcolo_richiesto_at = models.DateTimeField(
        null=True,
        blank=True,
        help_text="Ultima modifica agli annunci ancora da considerare",
    )

    # Statistiche dell'ultimo calcolo
    cicli_calcolati = models.IntegerField(default=0)
    durata_calcolo_secondi = models.FloatField(default=0.0)

    class Meta:
        verbose_name = "Metadata Calcolo"
        verbose_name_plural = "Metadata Calcoli"

    def __str__(self):
        return f"Ultimo calcolo: {self.ultimo_calcolo_completo}"

    @classmethod
    def get_or_create_singleton(cls):
        """Ottiene o crea il record singleton"""
        obj, created = cls.objects.get_or_create(
            singleton_id=1,
            defaults={'ultimo_calcolo_completo': timezone.now()}
        )
        return obj

    @classmethod
    def richiedi_ricalcolo(cls):
        """Registra in modo persistente una modifica rilevante agli annunci."""
        obj = cls.get_or_create_singleton()
        requested_at = timezone.now()
        cls.objects.filter(pk=obj.pk).update(
            ricalcolo_richiesto_at=requested_at,
        )
        return requested_at

    @classmethod
    def aggiorna_calcolo(
        cls,
        cicli_count,
        durata,
        *,
        calculated_through=None,
    ):
        """Aggiorna i metadati dopo un calcolo"""
        obj = cls.get_or_create_singleton()
        cls.objects.filter(pk=obj.pk).update(
            ultimo_calcolo_completo=calculated_through or timezone.now(),
            cicli_calcolati=cicli_count,
            durata_calcolo_secondi=durata,
        )
        # Non salviamo l'oggetto intero: una richiesta di ricalcolo arrivata
        # durante il calcolo non deve essere sovrascritta da dati già letti.
        obj.refresh_from_db()
        return obj
