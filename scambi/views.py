import json

from django.contrib.auth import login
from django.contrib.auth.models import User
from django.contrib.auth.views import LoginView
from django.contrib.auth import views as auth_views
from django.contrib.auth.forms import UserCreationForm  # Se usi il form base
from django.core.exceptions import RequestDataTooBig
from django.shortcuts import render, redirect
from django.urls import reverse
from django.http import Http404, HttpResponse, JsonResponse
from django.utils.http import url_has_allowed_host_and_scheme
from django.views.decorators.csrf import csrf_exempt
from django.views.decorators.cache import never_cache
from django.views.decorators.http import require_POST, require_http_methods
from django.utils.decorators import method_decorator
from django_ratelimit.decorators import ratelimit
from django_ratelimit.exceptions import Ratelimited
from django.conf import settings
from django.db import transaction
from django.db.models import Q, Case, When, Value, IntegerField
from .value_bands import BANDS, chain_is_equal, order_by_value_band
from .chain_display import phone_exchange_steps, saved_chain_preview
from .chain_preload import invalidate_chain_preload, preload_chain_page
from .ratelimit_utils import get_real_ip_for_ratelimit
from .conversation_services import (
    decorate_conversations_for_user,
    find_private_conversation,
    get_conversation_display,
    get_or_create_cycle_group_conversation,
    get_or_create_private_conversation,
)
from .chain_proposals import (
    ChainSelectionError,
    normalize_chain_selection,
    proposal_exchange_rows,
)
from .matching import trova_catene_scambio, trova_scambi_diretti, filtra_catene_per_utente, trova_catene_per_annuncio, trova_scambi_diretti_ottimizzato, trova_catene_scambio_ottimizzato, filtra_catene_per_utente_ottimizzato, trova_catene_per_annuncio_ottimizzato
from .models import (
    Annuncio,
    CatenaNascosta,
    CicloScambio,
    NomeCatenaPersonale,
    PropostaCatena,
    RispostaProposta,
)
import hashlib
import logging
import re
import time

logger = logging.getLogger(__name__)

ACTIVE_CHAIN_PROPOSAL_STATES = ('in_attesa', 'tutti_interessati')

# ============================================================
# UTILITY FUNCTIONS
# ============================================================

def is_search_engine_bot(request):
    """
    Rileva se la richiesta proviene da un bot di motori di ricerca legittimo.
    SECURITY: Whitelist per evitare di bloccare crawling Google/Bing/etc
    """
    user_agent = request.META.get('HTTP_USER_AGENT', '').lower()

    # Lista bot legittimi (motori di ricerca e social media verificati)
    legitimate_bots = [
        'googlebot',           # Google
        'bingbot',             # Microsoft Bing
        'slurp',               # Yahoo
        'duckduckbot',         # DuckDuckGo
        'baiduspider',         # Baidu (Cina)
        'yandexbot',           # Yandex (Russia)
        'facebookexternalhit', # Facebook preview
        'twitterbot',          # Twitter preview
        'linkedinbot',         # LinkedIn preview
        'discordbot',          # Discord preview
    ]

    return any(bot in user_agent for bot in legitimate_bots)

# ============================================================
# VIEWS
# ============================================================

# SECURITY: funzione test_matching rimossa — era una view di debug pubblica
# che costruiva HTML con f-string concatenando titoli annunci e username
# senza escape (XSS stored). La URL era già stata commentata in urls.py.
# Vedi commit history per recuperarla in locale se serve.

from django.contrib.auth.decorators import login_required
from django.contrib import messages
from .matching import trova_catene_scambio
from .models import Annuncio, Categoria
from .forms import AnnuncioForm, FotoRipubblicazioneForm


def _photo_priority():
    return Case(
        When(Q(tipo='cerco') & (Q(immagine='') | Q(immagine__isnull=True) | ~Q(moderation_status='approved')), then=Value(1)),
        default=Value(0), output_field=IntegerField(),
    )


def guida_valore(request):
    return render(request, 'scambi/guida_valore.html', {'fasce': BANDS})

@ratelimit(key=get_real_ip_for_ratelimit, rate='60/m', method='GET')
def home(request):
    """Vista principale del sito (SECURITY: rate limited per anti-scraping)"""
    from django.db.models import Count, Q

    # SECURITY: rimosso bypass via User-Agent (era triv. aggirabile settando
    # User-Agent: Googlebot). Il rate-limit di 30/min è ampio anche per
    # crawler legittimi. Per gestire ufficialmente i bot, andrebbe verificato
    # via reverse-DNS, non via header client-controlled.

    cutoff_scadenza = Annuncio.cutoff_scadenza()
    annunci_recenti = Annuncio.objects.filter(
        attivo=True,
        pubblicato_at__gt=cutoff_scadenza,
    ).annotate(photo_priority=_photo_priority()).filter(photo_priority=0).order_by('-pubblicato_at')[:6]
    richieste_senza_foto = Annuncio.objects.filter(
        attivo=True, pubblicato_at__gt=cutoff_scadenza,
    ).annotate(photo_priority=_photo_priority()).filter(photo_priority=1).order_by('-pubblicato_at')[:4]

    # Categorie ordinate per numero di annunci (più popolate e meno popolate)
    categorie_con_count = Categoria.objects.annotate(
        num_annunci=Count(
            'annuncio',
            filter=Q(
                annuncio__attivo=True,
                annuncio__pubblicato_at__gt=cutoff_scadenza,
            ),
        )
    ).order_by('-num_annunci')

    # Top 4 categorie più popolate
    categorie_popolari = categorie_con_count[:4]

    # Top 4 categorie meno popolate (con almeno 1 annuncio)
    categorie_da_scoprire = categorie_con_count.filter(num_annunci__gt=0).order_by('num_annunci')[:4]

    # Suggerimenti personalizzati basati sulle categorie degli annunci "cerco" dell'utente
    annunci_suggeriti = []
    if request.user.is_authenticated:
        # Trova le categorie degli annunci "cerco" dell'utente
        mie_categorie = Annuncio.objects.filter(
            utente=request.user,
            tipo='cerco',
            attivo=True
        ).values_list('categoria_id', flat=True).distinct()

        # Se l'utente ha almeno un annuncio "cerco", suggerisci annunci "offro" in quelle categorie
        if mie_categorie:
            annunci_suggeriti = Annuncio.objects.filter(
                categoria_id__in=mie_categorie,
                tipo='offro',
                attivo=True,
                pubblicato_at__gt=cutoff_scadenza,
            ).exclude(utente=request.user).order_by('-pubblicato_at')[:6]

    return render(request, 'scambi/home.html', {
        'annunci_recenti': annunci_recenti,
        'richieste_senza_foto': richieste_senza_foto,
        'categorie_popolari': categorie_popolari,
        'categorie_da_scoprire': categorie_da_scoprire,
        'annunci_suggeriti': annunci_suggeriti,
    })

@ratelimit(key=get_real_ip_for_ratelimit, rate='30/m', method='GET')
def lista_annunci(request):
    """Mostra tutti gli annunci (SECURITY: rate limited per anti-scraping)"""
    # SECURITY: rimosso bypass via User-Agent (era triv. aggirabile settando
    # User-Agent: Googlebot). Il rate-limit di 30/min è ampio anche per
    # crawler legittimi. Per gestire ufficialmente i bot, andrebbe verificato
    # via reverse-DNS, non via header client-controlled.

    # Il selettore Offro/Cerco supporta due scelte indipendenti. In assenza
    # dei parametri (prima apertura o vecchi link) entrambi restano attivi.
    has_type_params = 'offro' in request.GET or 'cerco' in request.GET
    mostra_offro = request.GET.get('offro') == '1' if has_type_params else True
    mostra_cerco = request.GET.get('cerco') == '1' if has_type_params else True
    categoria_filtro = request.GET.get('categoria')
    query = request.GET.get('q', '').strip()
    ordinamento = request.GET.get('ordinamento', '-pubblicato_at')

    annunci = Annuncio.objects.filter(
        attivo=True,
        pubblicato_at__gt=Annuncio.cutoff_scadenza(),
    )

    tipi_attivi = []
    if mostra_offro:
        tipi_attivi.append('offro')
    if mostra_cerco:
        tipi_attivi.append('cerco')
    if tipi_attivi:
        annunci = annunci.filter(tipo__in=tipi_attivi)
    else:
        annunci = annunci.none()
    if categoria_filtro:
        annunci = annunci.filter(categoria_id=categoria_filtro)
    if query:
        annunci = annunci.filter(
            Q(titolo__icontains=query) |
            Q(descrizione__icontains=query) |
            Q(categoria__nome__icontains=query)
        )

    ordinamenti_validi = {
        '-pubblicato_at': '-pubblicato_at',
        'pubblicato_at': 'pubblicato_at',
        'titolo': 'titolo',
    }
    order = ordinamenti_validi.get(ordinamento, '-pubblicato_at')
    if ordinamento in ('valore_asc', 'valore_desc'):
        annunci = order_by_value_band(annunci, descending=ordinamento == 'valore_desc')
    elif not (has_type_params or categoria_filtro or query or 'ordinamento' in request.GET):
        annunci = annunci.annotate(photo_priority=_photo_priority()).order_by('photo_priority', order)
    else:
        annunci = annunci.order_by(order)

    categorie = Categoria.objects.all()

    return render(request, 'scambi/lista_annunci.html', {
        'annunci': annunci,
        'categorie': categorie,
        'mostra_offro': mostra_offro,
        'mostra_cerco': mostra_cerco,
        'categoria_filtro': categoria_filtro,
        'query': query,
        'ordinamento': ordinamento,
    })

@login_required
def miei_annunci(request):
    """Mostra tutti gli annunci dell'utente corrente"""
    tipo_filtro = request.GET.get('tipo')
    categoria_filtro = request.GET.get('categoria')
    stato_filtro = request.GET.get('stato', 'tutti')
    query = request.GET.get('q', '').strip()[:200]
    has_type_params = 'offro' in request.GET or 'cerco' in request.GET
    mostra_offro = request.GET.get('offro') == '1' if has_type_params else tipo_filtro != 'cerco'
    mostra_cerco = request.GET.get('cerco') == '1' if has_type_params else tipo_filtro != 'offro'

    # Filtra per utente corrente
    annunci = Annuncio.objects.filter(utente=request.user)

    scaduti = Q(scaduto_at__isnull=False) | Q(pubblicato_at__lte=Annuncio.cutoff_scadenza())
    numero_scaduti = annunci.filter(scaduti).count()
    if stato_filtro == 'attivi':
        annunci = annunci.filter(attivo=True).exclude(scaduti)
    elif stato_filtro == 'disattivati':
        annunci = annunci.filter(attivo=False).exclude(scaduti)
    elif stato_filtro == 'scaduti':
        annunci = annunci.filter(scaduti)
    # Se stato_filtro == 'tutti', non filtra per attivo

    if has_type_params:
        tipi_attivi = [tipo for tipo, mostra in [('offro', mostra_offro), ('cerco', mostra_cerco)] if mostra]
        annunci = annunci.filter(tipo__in=tipi_attivi) if tipi_attivi else annunci.none()
    elif tipo_filtro:
        annunci = annunci.filter(tipo=tipo_filtro)
    if categoria_filtro:
        annunci = annunci.filter(categoria_id=categoria_filtro)
    if query:
        annunci = annunci.filter(
            Q(titolo__icontains=query) | Q(descrizione__icontains=query) | Q(categoria__nome__icontains=query)
        )

    annunci = annunci.order_by('-pubblicato_at')

    categorie = Categoria.objects.all()

    return render(request, 'scambi/miei_annunci.html', {
        'annunci': annunci,
        'categorie': categorie,
        'tipo_filtro': tipo_filtro,
        'categoria_filtro': categoria_filtro,
        'stato_filtro': stato_filtro,
        'numero_scaduti': numero_scaduti,
        'query': query,
        'mostra_offro': mostra_offro,
        'mostra_cerco': mostra_cerco,
    })

@ratelimit(key=get_real_ip_for_ratelimit, rate='60/m', method='GET')
def dettaglio_annuncio(request, annuncio_id):
    """Mostra i dettagli di un singolo annuncio (SECURITY: rate limited per anti-scraping)"""
    # SECURITY: rimosso bypass via User-Agent (era triv. aggirabile settando
    # User-Agent: Googlebot). Il rate-limit di 30/min è ampio anche per
    # crawler legittimi. Per gestire ufficialmente i bot, andrebbe verificato
    # via reverse-DNS, non via header client-controlled.

    annuncio = get_object_or_404(Annuncio, id=annuncio_id)

    is_owner = request.user.is_authenticated and annuncio.utente_id == request.user.id

    # Annuncio disattivato (disattivato a mano dal proprietario oppure rifiutato
    # dalla moderazione): visibile SOLO al proprietario, con le relative etichette
    # di stato. Gli altri utenti vedono una pagina "non disponibile" pulita,
    # invece di un errore 404 grezzo.
    if (not annuncio.attivo or annuncio.is_scaduto) and not is_owner:
        return render(request, 'scambi/annuncio_non_disponibile.html', status=404)

    return render(request, 'scambi/dettaglio_annuncio.html', {
        'annuncio': annuncio,
        'is_owner': is_owner,
    })

@login_required
def crea_annuncio(request):
    """Crea un nuovo annuncio"""
    try:
        profilo = request.user.userprofile
    except UserProfile.DoesNotExist:
        messages.warning(
            request,
            'Completa il profilo e seleziona la provincia prima di pubblicare un annuncio.',
        )
        return redirect('modifica_profilo')

    if request.method == 'POST':
        form = AnnuncioForm(request.POST, request.FILES)  # Aggiungi request.FILES
        if form.is_valid():
            annuncio = form.save(commit=False)
            annuncio.utente = request.user

            # Serializza le creazioni dello stesso utente: due POST simultanei
            # non possono superare il limite di annunci attivi.
            with transaction.atomic():
                User.objects.select_for_update().only('pk').get(pk=request.user.pk)
                puo_creare, messaggio_errore = profilo.puo_creare_annuncio(
                    annuncio.tipo
                )
                if not puo_creare:
                    messages.error(request, messaggio_errore)
                    return render(
                        request,
                        'scambi/crea_annuncio.html',
                        _crea_annuncio_context(form, profilo),
                    )
                annuncio.save()

            # Messaggio diverso se l'annuncio ha immagine in moderazione
            if annuncio.immagine and annuncio.moderation_status == 'pending':
                messages.warning(request, 'Annuncio pubblicato! L’immagine è in attesa di moderazione e sarà mostrata dopo l’approvazione.')
            else:
                messages.success(request, 'Annuncio pubblicato con successo!')

            return redirect('lista_annunci')
    else:
        form = AnnuncioForm()

    # Calcola statistiche per il template
    context = _crea_annuncio_context(form, profilo)

    return render(request, 'scambi/crea_annuncio.html', context)


def _crea_annuncio_context(form, profilo):
    """Contesto coerente anche quando il limite viene raggiunto via POST."""
    return {
        'form': form,
        'profilo': profilo,
        'count_offro': profilo.get_count_annunci('offro'),
        'count_cerco': profilo.get_count_annunci('cerco'),
        'limite_offro': profilo.get_limite_annunci('offro'),
        'limite_cerco': profilo.get_limite_annunci('cerco'),
        'rimanenti_offro': profilo.get_annunci_rimanenti('offro'),
        'rimanenti_cerco': profilo.get_annunci_rimanenti('cerco'),
    }

@login_required
def modifica_annuncio(request, annuncio_id):
    """Modifica un annuncio esistente"""
    annuncio = get_object_or_404(Annuncio, id=annuncio_id, utente=request.user)

    if not annuncio.puo_essere_modificato:
        messages.warning(
            request,
            'Hai già utilizzato le 3 modifiche disponibili per questo annuncio. '
            'Per cambiare ancora i contenuti devi pubblicare un nuovo annuncio.',
        )
        return redirect('profilo_utente', username=request.user.username)

    if request.method == 'POST':
        with transaction.atomic():
            User.objects.select_for_update().only('pk').get(pk=request.user.pk)
            annuncio = get_object_or_404(
                Annuncio.objects.select_for_update(),
                id=annuncio_id,
                utente=request.user,
            )
            if not annuncio.puo_essere_modificato:
                messages.warning(
                    request,
                    'Hai già utilizzato le 3 modifiche disponibili per questo annuncio.',
                )
                return redirect('profilo_utente', username=request.user.username)

            tipo_originale = annuncio.tipo
            form = AnnuncioForm(request.POST, request.FILES, instance=annuncio)

            if form.is_valid():
                if not form.has_changed():
                    messages.info(request, 'Nessuna modifica da salvare.')
                    return redirect(
                        'profilo_utente',
                        username=request.user.username,
                    )

                nuovo_tipo = form.cleaned_data['tipo']
                profilo = UserProfile.objects.filter(user=request.user).first()
                if (
                    annuncio.attivo
                    and nuovo_tipo != tipo_originale
                    and not (profilo and profilo.is_premium)
                ):
                    limite = (
                        profilo.get_limite_annunci(nuovo_tipo)
                        if profilo
                        else UserProfile.MAX_ANNUNCI_ATTIVI_PER_TIPO
                    )
                    count_destinazione = Annuncio.objects.filter(
                        utente=request.user,
                        tipo=nuovo_tipo,
                        attivo=True,
                    ).exclude(pk=annuncio.pk).count()
                    if count_destinazione >= limite:
                        form.add_error(
                            'tipo',
                            f'Hai già {limite} annunci attivi di questo tipo.',
                        )

                if not form.errors:
                    annuncio.modifiche_effettuate += 1
                    annuncio_aggiornato = form.save()

                    if (
                        'immagine' in request.FILES
                        and annuncio_aggiornato.moderation_status == 'pending'
                    ):
                        messages.warning(
                            request,
                            '⏳ Nuova immagine caricata. L\'annuncio è in '
                            'moderazione. Riceverai una notifica quando sarà approvato.',
                        )
                    else:
                        messages.success(
                            request,
                            'Annuncio modificato con successo! '
                            f'Restano {annuncio_aggiornato.modifiche_rimanenti} modifiche.',
                        )

                    return redirect(
                        'profilo_utente',
                        username=request.user.username,
                    )

            messages.error(
                request,
                'Errore nel salvataggio. Controlla i campi del form.',
            )
    else:
        form = AnnuncioForm(instance=annuncio)

    return render(request, 'scambi/modifica_annuncio.html', {
        'form': form,
        'annuncio': annuncio
    })

@login_required
def elimina_annuncio(request, annuncio_id):
    """Elimina un annuncio"""
    annuncio = get_object_or_404(Annuncio, id=annuncio_id, utente=request.user)

    if request.method == 'POST':
        annuncio.delete()
        messages.success(request, 'Annuncio eliminato con successo!')
        return redirect('profilo_utente', username=request.user.username)

    return render(request, 'scambi/conferma_eliminazione.html', {'annuncio': annuncio})

@login_required
@require_POST
def attiva_annuncio(request, annuncio_id):
    """Attiva un annuncio disattivato (SECURITY: POST-only per CSRF protection)"""
    with transaction.atomic():
        User.objects.select_for_update().only('pk').get(pk=request.user.pk)
        annuncio = get_object_or_404(
            Annuncio.objects.select_for_update(),
            id=annuncio_id,
            utente=request.user,
        )

        # Un account incompleto non deve generare automaticamente un profilo.
        try:
            profilo = request.user.userprofile
        except UserProfile.DoesNotExist:
            messages.warning(
                request,
                'Completa il profilo e seleziona la provincia prima di '
                'riattivare un annuncio.',
            )
            return redirect('modifica_profilo')

        if annuncio.moderation_status == 'rejected':
            messages.error(request, 'Un annuncio bloccato non può essere riattivato.')
            return redirect('profilo_utente', username=request.user.username)

        if annuncio.is_scaduto:
            messages.warning(
                request,
                'Questo annuncio è scaduto: usa “Ripubblica” per avviare '
                'un nuovo periodo di 60 giorni.',
            )
            return redirect('profilo_utente', username=request.user.username)

        if annuncio.attivo:
            messages.info(request, 'Questo annuncio è già attivo.')
            return redirect('profilo_utente', username=request.user.username)

        if not profilo.is_premium:
            limite = profilo.get_limite_annunci(annuncio.tipo)
            count_attivi = profilo.get_count_annunci(annuncio.tipo)
            if count_attivi >= limite:
                tipo_display = "offro" if annuncio.tipo == "offro" else "cerco"
                messages.error(
                    request,
                    f'Non puoi riattivare questo annuncio: hai raggiunto il '
                    f'limite di {limite} annunci "{tipo_display}". Disattiva '
                    'un altro annuncio dello stesso tipo prima di riprovare.',
                )
                return redirect(
                    'profilo_utente',
                    username=request.user.username,
                )

        annuncio.attivo = True
        annuncio.save()
    messages.success(request, f'Annuncio "{annuncio.titolo}" attivato con successo!')
    return redirect('profilo_utente', username=request.user.username)


@login_required
@require_POST
def ripubblica_annuncio(request, annuncio_id):
    """Ripubblica per 60 giorni un annuncio scaduto senza duplicarlo."""
    with transaction.atomic():
        User.objects.select_for_update().only('pk').get(pk=request.user.pk)
        annuncio = get_object_or_404(
            Annuncio.objects.select_for_update(),
            id=annuncio_id,
            utente=request.user,
        )

        try:
            profilo = request.user.userprofile
        except UserProfile.DoesNotExist:
            messages.warning(
                request,
                'Completa il profilo prima di ripubblicare un annuncio.',
            )
            return redirect('modifica_profilo')

        if annuncio.moderation_status == 'rejected':
            messages.error(request, 'Un annuncio bloccato non può essere ripubblicato.')
            return redirect('profilo_utente', username=request.user.username)

        if not annuncio.is_scaduto:
            messages.info(
                request,
                'Questo annuncio non è scaduto. Puoi riattivarlo normalmente.',
            )
            return redirect('profilo_utente', username=request.user.username)

        if not profilo.is_premium:
            limite = profilo.get_limite_annunci(annuncio.tipo)
            count_attivi = Annuncio.objects.filter(
                utente=request.user,
                tipo=annuncio.tipo,
                attivo=True,
                pubblicato_at__gt=Annuncio.cutoff_scadenza(),
            ).exclude(pk=annuncio.pk).count()
            if count_attivi >= limite:
                messages.error(
                    request,
                    f'Non puoi ripubblicare: hai già {limite} annunci '
                    f'“{annuncio.get_tipo_display()}” attivi.',
                )
                return redirect(
                    'profilo_utente',
                    username=request.user.username,
                )

        uploaded_photo = False
        if annuncio.tipo == 'offro' and not annuncio.immagine:
            photo_form = FotoRipubblicazioneForm(request.POST, request.FILES, instance=annuncio)
            if not photo_form.is_valid():
                return render(request, 'scambi/ripubblica_foto.html', {'form': photo_form, 'annuncio': annuncio})
            annuncio = photo_form.save(commit=False)
            uploaded_photo = True

        annuncio.pubblicato_at = timezone.now()
        annuncio.scaduto_at = None
        annuncio.disattivato_at = None
        annuncio.attivo = True
        if uploaded_photo:
            annuncio.save()  # A new image follows normal moderation.
        else:
            annuncio.save(update_fields=[
                'pubblicato_at', 'scaduto_at', 'disattivato_at',
                'attivo', 'moderation_status', 'last_modified',
            ])

    messages.success(
        request,
        f'Annuncio "{annuncio.titolo}" ripubblicato per altri 60 giorni!',
    )
    return redirect('miei_annunci')

@login_required
@require_POST
def disattiva_annuncio(request, annuncio_id):
    """Disattiva un annuncio (SECURITY: POST-only per CSRF protection)"""
    annuncio = get_object_or_404(Annuncio, id=annuncio_id, utente=request.user)
    annuncio.attivo = False
    annuncio.save()
    messages.success(request, f'Annuncio "{annuncio.titolo}" disattivato con successo!')
    return redirect('profilo_utente', username=request.user.username)

@preload_chain_page
def catene_scambio(request):
    """
    Mostra le catene di scambio pre-calcolate dal job pianificato.
    NUOVA LOGICA (2025):
    - Carica dal DB soltanto le catene dell'utente corrente
    - Mostra fino a 20 catene per lunghezza nella vista completa
    - Permette pagine da 20, 50 o 100 quando si seleziona una lunghezza
    - Applica il filtro annuncio prima della paginazione
    - I ricalcoli avvengono solo tramite il job protetto, mai dalla richiesta web
    - CARICAMENTO LAZY: ?load=true → carica catene dal DB, altrimenti pagina vuota
    - SOLO UTENTI AUTENTICATI: utenti non loggati vedono solo avviso di login
    """
    # BLOCCA utenti non autenticati
    if not request.user.is_authenticated:
        return render(request, 'scambi/catene_scambio.html', {
            'catene_specifiche': [],
            'catene_2': [],
            'catene_3': [],
            'catene_4': [],
            'catene_5': [],
            'catene_6': [],
            'totale_catene': 0,
            'totale_scambi_diretti': 0,
            'totale_catene_lunghe': 0,
            'miei_annunci': [],
            'annuncio_selezionato': None,
            'not_authenticated': True,  # Flag per mostrare avviso login
            'cicli_interessati': set(),  # Set vuoto - utente non autenticato
        })

    # Check se richiesto clear session (pulsante Reset)
    if request.GET.get('clear_session') == 'true':
        request.session.pop('catene_loaded', None)
        request.session.pop('catene_timestamp', None)
        messages.info(request, 'Sessione resettata. Clicca "Cerca Catene" per una nuova ricerca.')

    # Check se richiesto caricamento catene. I vecchi link con
    # ?ricalcola=true vengono trattati come un semplice caricamento: il
    # ricalcolo è riservato al job protetto e non può essere avviato via GET.
    load_chains = request.GET.get('load') == 'true'
    legacy_recalculation_requested = request.GET.get('ricalcola') == 'true'
    if legacy_recalculation_requested:
        load_chains = True
        logger.info(
            "Richiesta web di ricalcolo ignorata user_id=%s",
            request.user.id,
        )

    # NUOVA LOGICA SESSIONE: Se l'utente ha già caricato catene in precedenza, ricarica automaticamente
    has_session = request.session.get('catene_loaded', False)

    # Se non è richiesto esplicitamente load ma c'è una sessione attiva, carica automaticamente
    if not load_chains and has_session:
        load_chains = True

    # Controlla se c'è un ciclo_id specifico da evidenziare (per link da notifiche)
    highlight_ciclo_id = request.GET.get('ciclo_id')

    # Se c'è un ciclo_id specifico (da notifica), abilita auto-load
    if highlight_ciclo_id and not load_chains:
        load_chains = True

    # Controlla se è stato richiesto un filtro per annuncio specifico
    annuncio_id = request.GET.get('annuncio_id')
    annuncio_selezionato = None
    if annuncio_id:
        try:
            annuncio_selezionato = Annuncio.objects.get(
                id=annuncio_id,
                utente=request.user,
                attivo=True,
                pubblicato_at__gt=Annuncio.cutoff_scadenza(),
            )
        except (Annuncio.DoesNotExist, TypeError, ValueError):
            pass

    # Filtri server-side con valori chiusi: impediscono richieste arbitrarie
    # che potrebbero caricare troppe catene in una singola risposta.
    tipo_catena_selezionato = {
        str(length): length for length in range(2, 7)
    }.get(request.GET.get('lunghezza'))
    try:
        catene_per_pagina = int(request.GET.get('per_page', 50))
    except (TypeError, ValueError):
        catene_per_pagina = 50
    if catene_per_pagina not in {20, 50, 100}:
        catene_per_pagina = 50

    quick_filters = {
        'include_synonyms': request.GET.get('sinonimi') == '1',
        'exact_only': request.GET.get('esatti') == '1',
        'equal_only': request.GET.get('pari') == '1',
    }
    chain_filter_context = {
        'chain_filters_server': True,
        'chain_active_filter_count': sum(quick_filters.values()) + int(bool(annuncio_selezionato)) + int(bool(tipo_catena_selezionato)),
        'chain_include_synonyms': quick_filters['include_synonyms'],
        'chain_exact_matches': quick_filters['exact_only'],
        'chain_equal_only': quick_filters['equal_only'],
        'chain_filter_query': (
            f"&sinonimi={int(quick_filters['include_synonyms'])}"
            f"&esatti={int(quick_filters['exact_only'])}"
            f"&pari={int(quick_filters['equal_only'])}"
        ),
    }

    # Se non richiesto caricamento E non c'è sessione, mostra pagina vuota con solo il bottone
    if not load_chains:
        # Passa annunci utente per il filtro JavaScript (anche se non ci sono catene)
        miei_annunci = []
        if request.user.is_authenticated:
            miei_annunci = Annuncio.objects.filter(
                utente=request.user,
                attivo=True,
                pubblicato_at__gt=Annuncio.cutoff_scadenza(),
            ).order_by('-pubblicato_at')

        return render(request, 'scambi/catene_scambio.html', {
            'catene_specifiche': [],
            'catene_2': [],
            'catene_3': [],
            'catene_4': [],
            'catene_5': [],
            'catene_6': [],
            'totale_catene': 0,
            'totale_scambi_diretti': 0,
            'totale_catene_lunghe': 0,
            'miei_annunci': miei_annunci,
            'annuncio_selezionato': annuncio_selezionato,
            'tipo_catena_selezionato': tipo_catena_selezionato,
            'catene_per_pagina': catene_per_pagina,
            'empty_state': True,  # Flag per mostrare stato vuoto
            'cicli_interessati': set(),  # Set vuoto - nessuna catena
            **chain_filter_context,
        })

    # SECURITY/STABILITY: questo ramo legacy resta temporaneamente nel file
    # per ridurre il rischio di regressioni, ma non è più raggiungibile da una
    # richiesta HTTP. Il calcolo autorizzato passa dal job pianificato.
    ricalcola_per_utente = False
    pagina_catene = None
    totale_catene_disponibili = None
    totali_per_lunghezza = {length: 0 for length in range(2, 7)}

    if ricalcola_per_utente and request.user.is_authenticated:
        # RICALCOLO PARZIALE: invalida cicli utente e ricalcola
        logger.debug(f"🔄 Ricalcolo parziale richiesto per user_id={request.user.id}")

        import time
        start_time = time.time()

        try:
            from .matching import CycleFinder, get_cicli_precalcolati, calcola_qualita_ciclo, filtra_catene_per_utente_ottimizzato
            from .models import CicloScambio

            # Controlla se l'utente ha annunci attivi
            annunci_utente = Annuncio.objects.filter(
                utente=request.user,
                attivo=True,
                pubblicato_at__gt=Annuncio.cutoff_scadenza(),
            )
            if not annunci_utente.exists():
                tutte_catene = []
                messages.warning(request, 'Non hai annunci attivi! Pubblica un annuncio per partecipare agli scambi.')
            else:
                # Step 1: Invalida cicli vecchi per questo utente
                logger.debug(f"   ❌ Invalidando cicli vecchi per utente {request.user.id}...")
                finder = CycleFinder()
                invalidati = finder.invalida_cicli_con_utenti([request.user.id])
                logger.debug(f"   Invalidati {invalidati} cicli")

                # Step 2: Costruisci grafo e ricalcola
                logger.debug(f"   🔨 Costruendo grafo...")
                finder.costruisci_grafo()

                logger.debug(f"   🔍 Cercando nuovi cicli...")
                cicli_raw = finder.trova_cicli_per_utenti([request.user.id], max_length=6)
                logger.debug(f"   Trovati {len(cicli_raw)} cicli raw")

                # Step 3: Salva cicli nel DB
                logger.debug(f"   💾 Salvando cicli nel DB...")
                from .management.commands.calcola_cicli import Command as CalcolaCicliCommand
                cmd = CalcolaCicliCommand()

                salvati = 0
                aggiornati = 0
                for ciclo_raw in cicli_raw:
                    # Usa update_or_create per gestire duplicati (hash_ciclo è UNIQUE)
                    ciclo, created = CicloScambio.objects.update_or_create(
                        hash_ciclo=ciclo_raw['hash_ciclo'],
                        defaults={
                            'users': ciclo_raw['users'],
                            'lunghezza': ciclo_raw['lunghezza'],
                            'dettagli': ciclo_raw['dettagli'],
                            'valido': True
                        }
                    )
                    if created:
                        salvati += 1
                    else:
                        aggiornati += 1

                logger.debug(f"   ✅ Salvati {salvati} nuovi cicli, aggiornati {aggiornati} cicli nel DB")

                # Step 4: Ricarica con funzione esistente
                risultato = get_cicli_precalcolati()
                scambi_diretti = risultato['scambi_diretti']
                catene_lunghe = risultato['catene']

                # Aggiungi punteggi qualità
                for c in scambi_diretti:
                    c['punteggio_qualita'] = calcola_qualita_ciclo(c)
                for c in catene_lunghe:
                    c['punteggio_qualita'] = calcola_qualita_ciclo(c)

                # Filtra solo catene per questo utente
                scambi_diretti_utente, catene_lunghe_utente = filtra_catene_per_utente_ottimizzato(
                    scambi_diretti, catene_lunghe, request.user
                )

                tutte_catene = scambi_diretti_utente + catene_lunghe_utente

                elapsed = time.time() - start_time
                logger.debug(f"✅ Ricalcolo completato in {elapsed:.2f}s - Trovate {len(tutte_catene)} catene per l'utente")
                messages.success(request, f'🔄 Catene aggiornate! Trovate {len(tutte_catene)} catene in {elapsed:.1f} secondi.')

        except Exception:
            logger.exception(
                'Errore durante il ricalcolo parziale user_id=%s',
                request.user.id,
            )
            tutte_catene = []
            messages.error(request, 'Errore durante il ricalcolo. Riprova più tardi.')

    elif False:  # Blocco legacy disabilitato (era if cerca_nuove:)
        import time

        logger.debug("🔍 RICERCA CATENE ATTIVATA MANUALMENTE")

        try:
            start_time = time.time()
            timeout_seconds = 15  # 15 secondi di timeout (ultra-sicuro)

            # Se l'utente è autenticato, mostra solo le catene che lo coinvolgono
            if request.user.is_authenticated:
                # Controlla se l'utente ha annunci attivi
                annunci_utente = Annuncio.objects.filter(
                    utente=request.user,
                    attivo=True,
                    pubblicato_at__gt=Annuncio.cutoff_scadenza(),
                )
                if annunci_utente.exists():
                    logger.debug(f"🔍 Filtrando catene per user_id={request.user.id}")

                    # OTTIMIZZAZIONE: Se è stato selezionato un annuncio specifico, usa ricerca ottimizzata
                    if annuncio_filtro_id:
                        try:
                            annuncio_specifico = Annuncio.objects.get(id=annuncio_filtro_id, utente=request.user, attivo=True)
                            logger.debug(f"🎯 RICERCA OTTIMIZZATA per annuncio_id={annuncio_specifico.id}")

                            # Usa la funzione ottimizzata che cerca solo catene per questo annuncio (solo specifiche)
                            tutte_catene = trova_catene_per_annuncio_ottimizzato(annuncio_specifico, max_lunghezza=6, includi_generiche=False)

                            elapsed = time.time() - start_time
                            messages.success(request, f'🎯 Ricerca ottimizzata completata in {elapsed:.1f} secondi. Trovate {len(tutte_catene)} catene per "{annuncio_specifico.titolo}"!')

                        except Annuncio.DoesNotExist:
                            logger.debug("❌ Annuncio specificato non valido, eseguo ricerca completa")
                            # Fallback alla ricerca completa se l'annuncio non esiste
                            annuncio_filtro_id = None

                    # Se non c'è filtro specifico, esegui ricerca completa
                    if not annuncio_filtro_id:
                        # Esegui ricerca con limitazioni per evitare timeout
                        logger.debug("⚡ Caricamento scambi diretti da database...")
                        scambi_diretti = []  # Inizializza prima per evitare UnboundLocalError
                        scambi_diretti = trova_scambi_diretti_ottimizzato()

                        if time.time() - start_time > timeout_seconds:
                            messages.error(request, 'Ricerca interrotta per timeout. Troppi dati da elaborare.')
                            # IMPORTANTE: Filtra scambi diretti anche in caso di timeout
                            from .matching import calcola_qualita_ciclo, filtra_catene_per_utente_ottimizzato
                            scambi_diretti_specifici = []
                            for c in scambi_diretti:
                                _, ha_match_titoli = calcola_qualita_ciclo(c, return_tipo_match=True)
                                if ha_match_titoli:
                                    scambi_diretti_specifici.append(c)
                            scambi_diretti_utente, _ = filtra_catene_per_utente_ottimizzato(
                                scambi_diretti_specifici, [], request.user
                            )
                            tutte_catene = scambi_diretti_utente
                        else:
                            logger.debug("⏰ Inizio ricerca catene lunghe...")
                            try:
                                # Import della funzione aggiornata
                                from .matching import calcola_qualita_ciclo

                                # Carica tutte le catene dal database ottimizzato (2-6 utenti)
                                catene = trova_catene_scambio_ottimizzato()

                                if time.time() - start_time > timeout_seconds:
                                    messages.warning(request, 'Ricerca parziale completata (timeout raggiunto). Mostrando solo scambi diretti.')
                                    # IMPORTANTE: Filtra scambi diretti anche in caso di timeout parziale
                                    scambi_diretti_specifici = []
                                    for c in scambi_diretti:
                                        _, ha_match_titoli = calcola_qualita_ciclo(c, return_tipo_match=True)
                                        if ha_match_titoli:
                                            scambi_diretti_specifici.append(c)
                                    scambi_diretti_utente, _ = filtra_catene_per_utente_ottimizzato(
                                        scambi_diretti_specifici, [], request.user
                                    )
                                    tutte_catene = scambi_diretti_utente
                                else:
                                    # Filtra SOLO catene con match sui titoli (specifico/parziale)
                                    # Prima filtriamo gli scambi diretti
                                    scambi_diretti_specifici = []
                                    for c in scambi_diretti:
                                        punteggio, ha_match_titoli = calcola_qualita_ciclo(c, return_tipo_match=True)
                                        c['punteggio_qualita'] = punteggio
                                        if ha_match_titoli:
                                            scambi_diretti_specifici.append(c)

                                    # Poi filtriamo le catene lunghe
                                    catene_specifiche = []
                                    for c in catene:
                                        # Calcola qualità e determina se ha match sui titoli
                                        punteggio, ha_match_titoli = calcola_qualita_ciclo(c, return_tipo_match=True)
                                        c['punteggio_qualita'] = punteggio

                                        # Includi SOLO se ha match sui titoli
                                        if ha_match_titoli:
                                            catene_specifiche.append(c)

                                    # Filtra tutto per l'utente attuale (solo catene specifiche)
                                    scambi_diretti_utente, catene_lunghe_utente = filtra_catene_per_utente_ottimizzato(
                                        scambi_diretti_specifici, catene_specifiche, request.user
                                    )

                                    # Ricomponi le catene filtrate
                                    tutte_catene = scambi_diretti_utente + catene_lunghe_utente

                                    elapsed = time.time() - start_time
                                    messages.success(request, f'Ricerca completata in {elapsed:.1f} secondi. Trovate {len(tutte_catene)} catene con parole in comune nei titoli!')
                            except Exception:
                                logger.exception(
                                    'Errore durante la ricerca legacy delle catene lunghe'
                                )
                                # IMPORTANTE: Filtra scambi diretti anche in caso di errore
                                from .matching import calcola_qualita_ciclo, filtra_catene_per_utente_ottimizzato
                                scambi_diretti_specifici = []
                                for c in scambi_diretti:
                                    _, ha_match_titoli = calcola_qualita_ciclo(c, return_tipo_match=True)
                                    if ha_match_titoli:
                                        scambi_diretti_specifici.append(c)
                                scambi_diretti_utente, _ = filtra_catene_per_utente_ottimizzato(
                                    scambi_diretti_specifici, [], request.user
                                )
                                tutte_catene = scambi_diretti_utente
                                messages.warning(request, f'Errore nella ricerca catene lunghe: {type(e).__name__}. Mostrando solo scambi diretti.')
                else:
                    tutte_catene = []
                    messages.warning(request, 'Non hai annunci attivi! Pubblica un annuncio per partecipare agli scambi.')
            else:
                # Utente non autenticato - ricerca molto limitata
                logger.debug("🔍 Ricerca per utente non autenticato (limitata a scambi diretti)")
                try:
                    scambi_diretti = trova_scambi_diretti_ottimizzato()
                    tutte_catene = scambi_diretti
                    elapsed = time.time() - start_time
                    messages.info(request, f'Ricerca completata in {elapsed:.1f} secondi. Solo scambi diretti per utenti non registrati.')
                except Exception:
                    logger.exception('Errore durante la ricerca pubblica legacy')
                    tutte_catene = []
                    messages.error(request, 'Errore durante la ricerca. Riprova più tardi.')

        except Exception:
            logger.exception('Errore generale durante la ricerca legacy delle catene')
            messages.error(request, 'Errore durante la ricerca delle catene. Riprova più tardi.')
            tutte_catene = []
    else:
        # Carica soltanto le catene pre-calcolate dell'utente corrente.
        if request.user.is_authenticated:
            # Controlla se l'utente ha annunci attivi
            annunci_utente = Annuncio.objects.filter(
                utente=request.user,
                attivo=True,
                pubblicato_at__gt=Annuncio.cutoff_scadenza(),
            )
            if annunci_utente.exists():
                try:
                    # Filtra prima nel DB e converte soltanto la pagina richiesta.
                    from .matching import (
                        get_cicli_precalcolati,
                        filtra_catene_per_utente_ottimizzato,
                        calcola_qualita_ciclo
                    )

                    risultato = get_cicli_precalcolati(
                        preferred_announcement_id=(
                            annuncio_selezionato.id
                            if annuncio_selezionato else None
                        ),
                        user_id=request.user.id,
                        page=(
                            request.GET.get('page')
                            if tipo_catena_selezionato else None
                        ),
                        page_size=(
                            catene_per_pagina
                            if tipo_catena_selezionato else None
                        ),
                        focus_cycle_id=highlight_ciclo_id,
                        cycle_length=tipo_catena_selezionato,
                        per_length_limit=(
                            20 if tipo_catena_selezionato is None else None
                        ),
                        quick_filters=quick_filters,
                    )
                    pagina_catene = risultato['pagina']
                    totale_catene_disponibili = risultato[
                        'totale_disponibili'
                    ]
                    totali_per_lunghezza = risultato[
                        'totali_per_lunghezza'
                    ]
                    scambi_diretti = risultato['scambi_diretti']
                    catene_lunghe = risultato['catene']

                    # Aggiungi punteggi qualità (per ordinamento/display)
                    for c in scambi_diretti:
                        c['punteggio_qualita'] = calcola_qualita_ciclo(c)
                    for c in catene_lunghe:
                        c['punteggio_qualita'] = calcola_qualita_ciclo(c)

                    # Controllo difensivo: la query è già personale, ma non
                    # mostrare comunque un ciclo incoerente all'utente.
                    scambi_diretti_utente, catene_lunghe_utente = filtra_catene_per_utente_ottimizzato(
                        scambi_diretti, catene_lunghe, request.user
                    )

                    tutte_catene = scambi_diretti_utente + catene_lunghe_utente

                    logger.debug(f"✅ Caricate {len(tutte_catene)} catene totali per user_id={request.user.id}")
                    logger.debug(f"   (Include: sinonimi, match categoria, annunci disattivati <3 min)")

                except Exception:
                    logger.exception(
                        'Errore caricamento catene dal DB user_id=%s',
                        request.user.id,
                    )
                    tutte_catene = []
                    messages.error(request, 'Errore durante il caricamento delle catene. Riprova più tardi.')
            else:
                tutte_catene = []
                messages.warning(request, 'Non hai annunci attivi! Pubblica un annuncio per partecipare agli scambi.')

    # Rimuovi duplicati
    catene_uniche = []
    combinazioni_viste = set()

    for catena in tutte_catene:
        # Ordina per ID utente invece di oggetti utente completi
        utenti_ids = tuple(sorted([u['user'].id for u in catena['utenti']]))
        if utenti_ids not in combinazioni_viste:
            combinazioni_viste.add(utenti_ids)
            catene_uniche.append(catena)

    # Le catene sono già state filtrate per qualità e utente
    # Non serve ri-filtrare
    catene_specifiche = catene_uniche


    # Il filtro per annuncio è già stato applicato prima della paginazione.

    # Ordina per lunghezza e punteggio
    catene_specifiche.sort(key=lambda x: (len(x.get('utenti', [])), -x.get('punteggio_qualita', 0)))

    # Carica una sola volta i preferiti: evita una query per ogni catena.
    hash_catene_preferite = (
        get_hash_catene_preferite(request.user)
        if request.user.is_authenticated and catene_specifiche
        else set()
    )

    # Aggiungi flag per i preferiti, hash e fasce pari
    for catena in catene_specifiche:
        catena['fasce_pari'] = chain_is_equal(catena)

        if request.user.is_authenticated:
            # Riordina la catena in modo che l'utente loggato sia sempre il primo
            riordina_catena_per_utente(catena, request.user)

            catena_hash = genera_hash_catena(catena)
            catena['is_favorita'] = catena_hash in hash_catene_preferite
            catena['hash_catena'] = catena_hash
            # Converti la catena in JSON string per il template
            catena['json_data'] = json.dumps(catena, default=str)
            catena['phone_exchange_steps'] = phone_exchange_steps(catena, request.user.id)

    # Passa annunci utente per filtro JavaScript
    miei_annunci = []
    if request.user.is_authenticated:
        miei_annunci = Annuncio.objects.filter(
            utente=request.user,
            attivo=True,
            pubblicato_at__gt=Annuncio.cutoff_scadenza(),
        ).order_by('-pubblicato_at')

    # UNIFICATO: Raggruppa TUTTE le catene (2-6) per numero di partecipanti
    catene_2 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 2]
    catene_3 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 3]
    catene_4 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 4]
    catene_5 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 5]
    catene_6 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 6]

    # Carica i cicli per cui l'utente ha già espresso interesse (escluse proposte scadute)
    cicli_interessati = set()
    if request.user.is_authenticated:
        from .models import RispostaProposta
        from django.utils import timezone
        # Converti in stringhe per match con id_ciclo nel template (che è stringa)
        # Filtra solo proposte NON scadute
        cicli_interessati = set(
            str(cid) for cid in RispostaProposta.objects.filter(
                utente=request.user,
                risposta='interessato',
            ).filter(Q(proposta__stato='tutti_interessati') | Q(proposta__stato='in_attesa', proposta__data_scadenza__gt=timezone.now())).values_list('proposta__ciclo_id', flat=True)
        )

    # SALVA IN SESSIONE: Catene caricate con successo
    if len(catene_specifiche) > 0:
        request.session['catene_loaded'] = True
        from django.utils import timezone
        request.session['catene_timestamp'] = timezone.now().isoformat()

    return render(request, 'scambi/catene_scambio.html', {
        'catene_specifiche': catene_specifiche,
        'catene_2': catene_2,
        'catene_3': catene_3,
        'catene_4': catene_4,
        'catene_5': catene_5,
        'catene_6': catene_6,
        'totale_catene': (
            totale_catene_disponibili
            if totale_catene_disponibili is not None and catene_specifiche
            else len(catene_specifiche)
        ),
        'totale_scambi_diretti': len(catene_2),
        'totale_catene_lunghe': len(catene_specifiche) - len(catene_2),
        'miei_annunci': miei_annunci,
        'annuncio_selezionato': annuncio_selezionato,
        'tipo_catena_selezionato': tipo_catena_selezionato,
        'catene_per_pagina': catene_per_pagina,
        'totale_catene_2': totali_per_lunghezza[2],
        'totale_catene_3': totali_per_lunghezza[3],
        'totale_catene_4': totali_per_lunghezza[4],
        'totale_catene_5': totali_per_lunghezza[5],
        'totale_catene_6': totali_per_lunghezza[6],
        'catene_2_limitata': totali_per_lunghezza[2] > len(catene_2),
        'catene_3_limitata': totali_per_lunghezza[3] > len(catene_3),
        'catene_4_limitata': totali_per_lunghezza[4] > len(catene_4),
        'catene_5_limitata': totali_per_lunghezza[5] > len(catene_5),
        'catene_6_limitata': totali_per_lunghezza[6] > len(catene_6),
        'cicli_interessati': cicli_interessati,  # IDs dei cicli per cui l'utente ha già mostrato interesse
        'highlight_ciclo_id': highlight_ciclo_id,  # ID ciclo da evidenziare (per link notifiche)
        'pagina_catene': pagina_catene,
        'from_session': has_session and not request.GET.get('load'),  # Flag per indicare caricamento da sessione
        **chain_filter_context,
    })


@login_required
@preload_chain_page
def catene_community(request):
    """
    Modalità "Community": mostra SOLO le catene mono-categoria (tutti gli annunci
    coinvolti appartengono alla stessa categoria), raggruppate in sezioni per
    categoria (Libri, Vinili, Vestiti bambini, ...).

    Livello A: filtra le catene già pre-calcolate (e filtrate per l'utente
    corrente, come la pagina tradizionale), senza toccare l'algoritmo di matching.
    """
    import json as _json
    from django.utils import timezone
    from django.core.cache import cache
    from django.template.loader import render_to_string
    from .matching import (
        get_cicli_precalcolati,
        filtra_catene_per_utente_ottimizzato,
        calcola_qualita_ciclo,
    )
    from .models import CalcoloMetadata, RispostaProposta

    cache_key = f'community_sections_bands_v5_{request.user.id}'
    ts_key = f'community_updated_{request.user.id}'
    version_key = f'community_cycle_version_{request.user.id}'
    aggiorna = request.GET.get('aggiorna') == 'true'
    ultimo_calcolo = CalcoloMetadata.objects.filter(
        singleton_id=1,
    ).values_list('ultimo_calcolo_completo', flat=True).first()
    cycle_version = ultimo_calcolo.isoformat() if ultimo_calcolo else 'none'

    # La cache personale resta valida soltanto fino al successivo ricalcolo.
    cached_html = None if aggiorna else cache.get(cache_key)
    cached_version = cache.get(version_key)
    if cached_html is not None and cached_version == cycle_version:
        return render(request, 'scambi/catene_community.html', {
            'sections_html': cached_html,
            'updated_at': cache.get(ts_key),
        })

    # ===== CALCOLO (primo caricamento o pulsante "Aggiorna") =====
    annunci_utente = Annuncio.objects.filter(
        utente=request.user,
        attivo=True,
        pubblicato_at__gt=Annuncio.cutoff_scadenza(),
    )
    sezioni = []
    totale_catene = 0

    if annunci_utente.exists():
        risultato = get_cicli_precalcolati(
            user_id=request.user.id,
            single_category=True,
        )
        scambi_diretti = risultato['scambi_diretti']
        catene_lunghe = risultato['catene']

        for c in scambi_diretti:
            c['punteggio_qualita'] = calcola_qualita_ciclo(c)
        for c in catene_lunghe:
            c['punteggio_qualita'] = calcola_qualita_ciclo(c)

        # Solo le catene che coinvolgono l'utente corrente
        scambi_diretti_utente, catene_lunghe_utente = filtra_catene_per_utente_ottimizzato(
            scambi_diretti, catene_lunghe, request.user
        )
        tutte_catene = scambi_diretti_utente + catene_lunghe_utente

        # Rimuovi duplicati (stessa combinazione di utenti)
        catene_uniche = []
        viste = set()
        for catena in tutte_catene:
            uid = tuple(sorted([u['user'].id for u in catena['utenti']]))
            if uid not in viste:
                viste.add(uid)
                catene_uniche.append(catena)

        # Carica una sola volta i preferiti: evita una query per ogni catena.
        hash_catene_preferite = (
            get_hash_catene_preferite(request.user)
            if catene_uniche else set()
        )

        # Tieni solo le catene mono-categoria e raggruppale per categoria
        gruppi = {}  # categoria_id -> {'categoria': obj, 'catene': [...]}
        for catena in catene_uniche:
            categoria_obj = catena.get('community_category')
            if categoria_obj is None:
                continue

            # Arricchimento identico alla pagina tradizionale (per chain_card.html)
            catena['fasce_pari'] = chain_is_equal(catena)

            riordina_catena_per_utente(catena, request.user)
            catena_hash = genera_hash_catena(catena)
            catena['is_favorita'] = catena_hash in hash_catene_preferite
            catena['hash_catena'] = catena_hash
            catena['json_data'] = _json.dumps(catena, default=str)
            catena['phone_exchange_steps'] = phone_exchange_steps(catena, request.user.id)

            gruppo = gruppi.setdefault(categoria_obj.id, {'categoria': categoria_obj, 'catene': []})
            gruppo['catene'].append(catena)

        # Ordina le catene dentro ogni sezione e le sezioni per numero di catene
        for gruppo in gruppi.values():
            gruppo['catene'].sort(key=lambda x: (len(x.get('utenti', [])), -x.get('punteggio_qualita', 0)))
            totale_catene += len(gruppo['catene'])
        sezioni = sorted(gruppi.values(), key=lambda g: (-len(g['catene']), g['categoria'].nome))

    # Cicli per cui l'utente ha già mostrato interesse (proposte non scadute)
    cicli_interessati = set(
        str(cid) for cid in RispostaProposta.objects.filter(
            utente=request.user,
            risposta='interessato',
        ).filter(Q(proposta__stato='tutti_interessati') | Q(proposta__stato='in_attesa', proposta__data_scadenza__gt=timezone.now())).values_list('proposta__ciclo_id', flat=True)
    )

    # Renderizza la regione risultati e mettila in cache (riusata fino al prossimo "Aggiorna")
    sections_html = render_to_string('scambi/partials/community_sections.html', {
        'sezioni': sezioni,
        'totale_catene': totale_catene,
        'ha_annunci': annunci_utente.exists(),
        'cicli_interessati': cicli_interessati,
    }, request=request)
    updated_at = timezone.now()
    cache.set(cache_key, sections_html, 60 * 60 * 24)  # TTL 24h
    cache.set(ts_key, updated_at, 60 * 60 * 24)
    cache.set(version_key, cycle_version, 60 * 60 * 24)

    # PRG: dopo un "Aggiorna" esplicito torna all'URL pulito (evita ricalcolo su F5)
    if aggiorna:
        return redirect('catene_community')

    return render(request, 'scambi/catene_community.html', {
        'sections_html': sections_html,
        'updated_at': updated_at,
    })


from django.contrib.auth import login
from django.contrib.auth.views import LoginView
from .forms import CustomUserCreationForm, UserProfileForm
from .email_utils import send_verification_email
from .models import UserProfile
from django.shortcuts import get_object_or_404
from django.contrib.auth import logout
from django.contrib.auth.decorators import login_required

@ratelimit(key=get_real_ip_for_ratelimit, rate='3/1h', method='POST')
def register(request):
    # Check if rate limited
    if getattr(request, 'limited', False):
        messages.error(request, '⏰ Troppi tentativi di registrazione. Riprova tra un\'ora.')
        return render(request, 'registration/register.html', {'form': CustomUserCreationForm()})

    if request.method == 'POST':
        form = CustomUserCreationForm(request.POST)

        logger.info("Registration attempt")

        if form.is_valid():
            logger.info("Registration form valid")

            try:
                user = form.save()
                logger.info("User created successfully user_id=%s", user.id)

                # Invia email di verifica con timeout gestito
                try:
                    user_profile = UserProfile.objects.get(user=user)
                    logger.info("UserProfile found profile_id=%s", user_profile.id)

                    # Usa la nuova funzione con timeout esteso per SendGrid
                    from .email_utils import send_verification_email_with_timeout
                    email_result = send_verification_email_with_timeout(request, user, user_profile, timeout_seconds=30)

                    if email_result["success"]:
                        messages.success(request,
                            f'🎉 Registrazione completata! Ti abbiamo inviato un\'email di verifica a {user.email}. '
                            'Controlla la tua casella di posta e clicca sul link per attivare il tuo account.')
                    elif email_result["message"] == "timeout":
                        messages.warning(request,
                            f'✅ Registrazione completata! L\'invio dell\'email di verifica a {user.email} ha richiesto più di 30 secondi. '
                            'L\'email potrebbe essere ancora in elaborazione e arrivare nei prossimi minuti. '
                            'Se non la ricevi entro 10 minuti, contatta il supporto.')
                        logger.warning("Email timeout after registration user_id=%s", user.id)
                    else:
                        messages.warning(request,
                            f'✅ Registrazione completata! Tuttavia c\'è stato un problema tecnico nell\'invio immediato dell\'email di verifica a {user.email}. '
                            'L\'email dovrebbe arrivare comunque nei prossimi minuti. Se non la ricevi, contatta il supporto.')
                        logger.error("Email sending failed after registration user_id=%s", user.id)

                except UserProfile.DoesNotExist:
                    logger.error("UserProfile missing after registration user_id=%s", user.id)
                    messages.error(request, 'Errore nella creazione del profilo utente.')
                except Exception as exc:
                    logger.error(
                        "Profile retrieval or email failed user_id=%s error_type=%s",
                        user.id,
                        type(exc).__name__,
                    )
                    messages.warning(request,
                        f'✅ Registrazione completata! Tuttavia c\'è stato un problema nell\'invio dell\'email di verifica. '
                        'L\'email dovrebbe arrivare nei prossimi minuti.')

            except Exception as exc:
                logger.error(
                    "Error during user creation error_type=%s",
                    type(exc).__name__,
                )
                messages.error(
                    request,
                    'Errore tecnico durante la registrazione. Riprova più tardi o contatta il supporto.'
                )
                return render(request, 'registration/register.html', {'form': form})

            return redirect('login')
        else:
            logger.warning(
                "Registration validation failed fields=%s",
                sorted(form.errors.keys()),
            )
            # Aggiungi messaggi di errore per il debug
            for field, errors in form.errors.items():
                for error in errors:
                    messages.error(request, f'{field}: {error}')
    else:
        form = CustomUserCreationForm()

    return render(request, 'registration/register.html', {'form': form})

def verify_email(request, token):
    """Vista per verificare l'email tramite token con scadenza (SECURITY: 72h)"""
    from django.core.signing import TimestampSigner, BadSignature, SignatureExpired
    from django.contrib.auth.models import User

    try:
        # Verifica token con scadenza 72 ore
        signer = TimestampSigner(salt='email-verification')
        user_id = signer.unsign(token, max_age=259200)  # 72 ore = 259200 secondi

        # Trova user e profilo tramite user_id estratto dal token
        user = User.objects.get(id=int(user_id))
        user_profile = user.userprofile

        if not user_profile.email_verified:
            # Attiva utente e profilo
            user_profile.email_verified = True
            user_profile.email_verification_token = None  # Pulisci il vecchio token
            user_profile.save()

            user.is_active = True
            user.save()

            messages.success(request, '✅ Email verificata con successo! Ora puoi accedere al tuo account.')
        else:
            messages.info(request, 'Email già verificata precedentemente.')

    except SignatureExpired:
        messages.error(request, '❌ Link di verifica scaduto. I link sono validi per 48 ore. Contatta il supporto per richiedere un nuovo link.')
    except BadSignature:
        messages.error(request, '❌ Link di verifica non valido.')
    except (User.DoesNotExist, UserProfile.DoesNotExist):
        messages.error(request, '❌ Utente non trovato.')
    except Exception as exc:
        messages.error(request, '❌ Errore durante la verifica. Contatta il supporto.')
        logger.error("Email verification failed error_type=%s", type(exc).__name__)

    return redirect('login')

class CustomLoginView(LoginView):
    template_name = 'registration/login.html'
    redirect_authenticated_user = True

    # SECURITY: Rate limiting per prevenire brute-force attacks
    # 5 tentativi al minuto per IP (solo POST)
    @method_decorator(ratelimit(key=get_real_ip_for_ratelimit, rate='5/m', method='POST'))
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)

    def form_invalid(self, form):
        # Aggiungi messaggi di errore per il debug
        for field, errors in form.errors.items():
            for error in errors:
                messages.error(self.request, f'Login error - {field}: {error}')

        return super().form_invalid(form)

class RateLimitedPasswordResetView(auth_views.PasswordResetView):
    """Password reset view con rate limiting per prevenire abusi"""

    # SECURITY: Rate limiting per prevenire spam e abusi
    # 3 tentativi al minuto per IP (più stringente del login)
    @method_decorator(ratelimit(key=get_real_ip_for_ratelimit, rate='3/m', method='POST'))
    def dispatch(self, request, *args, **kwargs):
        return super().dispatch(request, *args, **kwargs)

@ratelimit(key=get_real_ip_for_ratelimit, rate='30/m', method='GET')
def profilo_utente(request, username):
    """Vista pubblica del profilo utente con i suoi annunci (SECURITY: rate limited per anti-scraping)"""
    # SECURITY: rimosso bypass via User-Agent (era triv. aggirabile settando
    # User-Agent: Googlebot). Il rate-limit di 30/min è ampio anche per
    # crawler legittimi. Per gestire ufficialmente i bot, andrebbe verificato
    # via reverse-DNS, non via header client-controlled.

    utente = get_object_or_404(User, username=username)

    try:
        profilo = utente.userprofile
    except UserProfile.DoesNotExist:
        # Una visita GET non deve modificare il database. Il proprietario può
        # completare il profilo; per gli altri il profilo incompleto non è pubblico.
        if request.user.is_authenticated and request.user == utente:
            messages.warning(request, 'Completa il tuo profilo per continuare.')
            return redirect('modifica_profilo')
        from django.http import Http404
        raise Http404('Profilo utente non disponibile')

    # Se è il proprio profilo, mostra tutti gli annunci (anche disattivati)
    # Se è il profilo di un altro, mostra solo quelli attivi
    if request.user == utente:
        annunci = Annuncio.objects.filter(utente=utente).order_by('-pubblicato_at')
    else:
        annunci = Annuncio.objects.filter(
            utente=utente,
            attivo=True,
            pubblicato_at__gt=Annuncio.cutoff_scadenza(),
        ).order_by('-pubblicato_at')

    # Dividi annunci per tipo
    annunci_offro = annunci.filter(tipo='offro')
    annunci_cerco = annunci.filter(tipo='cerco')

    # Conta solo gli annunci attivi per le statistiche pubbliche
    annunci_attivi = Annuncio.objects.filter(
        utente=utente,
        attivo=True,
        pubblicato_at__gt=Annuncio.cutoff_scadenza(),
    )

    # Valutazioni ricevute (feedback post-scambio): medie per criterio + complessiva
    from django.db.models import Avg, Count
    from .models import ValutazioneScambio

    val_agg = ValutazioneScambio.objects.filter(valutato=utente).aggregate(
        media_descrizione=Avg('descrizione_oggetto'),
        media_comunicazione=Avg('comunicazione'),
        media_velocita=Avg('velocita_risposta'),
        n=Count('id'),
    )
    n_val = val_agg['n'] or 0
    if n_val:
        md, mc, mv = val_agg['media_descrizione'], val_agg['media_comunicazione'], val_agg['media_velocita']
        valutazioni = {
            'count': n_val,
            'media_complessiva': round((md + mc + mv) / 3, 1),
            'media_descrizione': round(md, 1),
            'media_comunicazione': round(mc, 1),
            'media_velocita': round(mv, 1),
        }
    else:
        valutazioni = {'count': 0}

    context = {
        'utente': utente,
        'profilo': profilo,
        'annunci_offro': annunci_offro,
        'annunci_cerco': annunci_cerco,
        'totale_annunci': annunci_attivi.count(),
        'is_own_profile': request.user == utente,
        'valutazioni': valutazioni,
    }

    # Se è il proprio profilo e l'utente è loggato, aggiungi la sezione "I Miei Scambi"
    if request.user == utente and request.user.is_authenticated:
        # Controlla se l'utente ha annunci attivi
        ha_annunci = annunci_attivi.exists()
        ricerca_eseguita = request.GET.get('cerca_scambi', False)

        if ricerca_eseguita and ha_annunci:
            # Esegui ricerca completa
            scambi_diretti = trova_scambi_diretti_ottimizzato()
            catene = trova_catene_scambio_ottimizzato()

            # Separa catene per qualità (come nella vista originale)
            catene_alta_qualita = [c for c in catene if c.get('categoria_qualita') == 'alta']
            catene_generiche = [c for c in catene if c.get('categoria_qualita') == 'generica']

            # Filtra tutto per l'utente attuale
            scambi_diretti_utente, catene_lunghe_utente = filtra_catene_per_utente_ottimizzato(
                scambi_diretti, catene_alta_qualita + catene_generiche, request.user
            )

            # Ri-separa per qualità dopo il filtraggio
            catene_alta_qualita_utente = [c for c in catene_lunghe_utente if c.get('categoria_qualita') == 'alta']
            catene_generiche_utente = [c for c in catene_lunghe_utente if c.get('categoria_qualita') == 'generica']

            # Separa scambi diretti per qualità
            scambi_diretti_alta = [s for s in scambi_diretti_utente if s.get('categoria_qualita') == 'alta']
            scambi_diretti_generici = [s for s in scambi_diretti_utente if s.get('categoria_qualita') == 'generica']

            # Calcola totali
            totale_scambi_diretti = len(scambi_diretti_utente)
            totale_catene_lunghe = len(catene_lunghe_utente)
            totale_catene = totale_scambi_diretti + totale_catene_lunghe

            context.update({
                'scambi_ricerca_eseguita': True,
                'scambi_diretti_alta': scambi_diretti_alta,
                'scambi_diretti_generici': scambi_diretti_generici,
                'catene_alta_qualita': catene_alta_qualita_utente,
                'catene_generiche': catene_generiche_utente,
                'totale_scambi_diretti': totale_scambi_diretti,
                'totale_catene_lunghe': totale_catene_lunghe,
                'totale_catene': totale_catene,
            })

            messages.info(request, f'Trovate {totale_catene} opportunità di scambio per i tuoi annunci!')

        elif ricerca_eseguita and not ha_annunci:
            # Utente ha cercato ma non ha annunci
            context.update({
                'scambi_ricerca_eseguita': True,
                'scambi_diretti_alta': [],
                'scambi_diretti_generici': [],
                'catene_alta_qualita': [],
                'catene_generiche': [],
                'totale_scambi_diretti': 0,
                'totale_catene_lunghe': 0,
                'totale_catene': 0,
                'nessun_annuncio': True,
            })

            messages.warning(request,
                'Non hai annunci attivi! Pubblica un annuncio per trovare opportunità di scambio.')

        else:
            # Prima visita o utente senza annunci
            context.update({
                'scambi_ricerca_eseguita': False,
                'ha_annunci': ha_annunci,
            })

    return render(request, 'scambi/profilo_utente.html', context)

@login_required
def modifica_profilo(request):
    """Vista per modificare il proprio profilo"""
    try:
        profilo = request.user.userprofile
    except UserProfile.DoesNotExist:
        # Istanza non ancora salvata: il profilo verrà creato soltanto dopo un
        # POST valido contenente la provincia obbligatoria.
        profilo = UserProfile(user=request.user)

    if request.method == 'POST':
        form = UserProfileForm(request.POST, instance=profilo)
        if form.is_valid():
            form.save()
            messages.success(request, 'Profilo aggiornato con successo!')
            return redirect('profilo_utente', username=request.user.username)
    else:
        form = UserProfileForm(instance=profilo)

    return render(request, 'scambi/modifica_profilo.html', {
        'form': form,
        'profilo': profilo,
    })


def _clear_hidden_chain_cache(user_id):
    """Invalida la sezione Community personale dopo hide/restore."""
    from django.core.cache import cache

    cache.delete_many([
        f'community_sections_{user_id}',
        f'community_sections_bands_v3_{user_id}',
        f'community_sections_bands_v4_{user_id}',
        f'community_sections_bands_v5_{user_id}',
        f'community_updated_{user_id}',
        f'community_cycle_version_{user_id}',
    ])


def _redirect_after_hiding_chain(request):
    """Accetta soltanto redirect interni provenienti dal form della card."""
    next_url = request.POST.get('next', '')
    if next_url and url_has_allowed_host_and_scheme(
        next_url,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        return redirect(next_url)
    return redirect(f"{reverse('catene_scambio')}?load=true")


@login_required
@require_POST
def nascondi_catena(request, ciclo_id):
    """Nasconde un ciclo soltanto per l'utente autenticato."""
    # A card may have been rendered just before the background matching job
    # invalidated its cycle. The personal preference still applies if the
    # same cycle gets reactivated. Membership is checked below even then.
    ciclo = get_object_or_404(CicloScambio, id=ciclo_id)
    ciclo_utenti = ciclo.users if isinstance(ciclo.users, list) else []
    if str(request.user.id) not in {
        str(user_id) for user_id in ciclo_utenti
    }:
        raise Http404

    _, created = CatenaNascosta.objects.get_or_create(
        utente=request.user,
        ciclo=ciclo,
    )
    _clear_hidden_chain_cache(request.user.id)
    invalidate_chain_preload(request)
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({
            'success': True,
            'created': created,
            'message': 'Catena nascosta',
        })

    if created:
        messages.success(
            request,
            'Catena nascosta. Puoi ripristinarla da Le mie catene → Nascoste.',
        )
    else:
        messages.info(request, 'Questa catena era già nascosta.')
    return _redirect_after_hiding_chain(request)


@login_required
@require_POST
def ripristina_catena(request, ciclo_id):
    """Rende nuovamente visibile una catena nascosta dall'utente."""
    nascosta = get_object_or_404(
        CatenaNascosta,
        utente=request.user,
        ciclo_id=ciclo_id,
    )
    # Viene rimosso soltanto il marcatore personale, mai il ciclo.
    nascosta.delete()
    _clear_hidden_chain_cache(request.user.id)
    invalidate_chain_preload(request)
    if request.headers.get('X-Requested-With') == 'XMLHttpRequest':
        return JsonResponse({'success': True})
    messages.success(request, 'Catena ripristinata nei risultati.')
    return redirect(f"{reverse('mie_proposte_catene')}?tab=nascoste")


@login_required
@require_http_methods(['GET'])
def catene_nascoste(request):
    """Conserva i vecchi link alla pagina delle catene nascoste."""
    query = request.GET.copy()
    query['tab'] = 'nascoste'
    return redirect(f"{reverse('mie_proposte_catene')}?{query.urlencode()}")


def _hidden_chains_context(request):
    """Dati della scheda Nascoste, sempre limitati all'utente autenticato."""
    from django.contrib.auth.models import User
    from django.core.paginator import Paginator

    queryset = CatenaNascosta.objects.filter(
        utente=request.user,
    ).select_related('ciclo')
    pagina = Paginator(queryset, 30).get_page(request.GET.get('page'))
    nascoste = list(pagina.object_list)

    utenti_per_ciclo = {}
    utenti_ids = set()
    for nascosta in nascoste:
        ciclo_utenti = []
        raw_ciclo_utenti = (
            nascosta.ciclo.users
            if isinstance(nascosta.ciclo.users, list)
            else []
        )
        for raw_user_id in raw_ciclo_utenti:
            try:
                user_id = int(raw_user_id)
            except (TypeError, ValueError):
                continue
            ciclo_utenti.append(user_id)
            utenti_ids.add(user_id)
        utenti_per_ciclo[nascosta.ciclo_id] = ciclo_utenti

    utenti = User.objects.in_bulk(utenti_ids)
    catene_info = []
    for nascosta in nascoste:
        ciclo = nascosta.ciclo
        nomi_utenti = [
            utenti[user_id].username
            for user_id in utenti_per_ciclo[ciclo.id]
            if user_id in utenti
        ]

        titoli = []
        phone_offer = phone_receive = None
        titoli_visti = set()
        dettagli = ciclo.dettagli if isinstance(ciclo.dettagli, dict) else {}
        for scambio in dettagli.get('scambi', []):
            if not isinstance(scambio, dict):
                continue
            for oggetto in scambio.get('oggetti', []):
                if not isinstance(oggetto, dict):
                    continue
                for ruolo in ('offerto', 'richiesto'):
                    dati_annuncio = oggetto.get(ruolo) or {}
                    if not isinstance(dati_annuncio, dict):
                        continue
                    titolo = dati_annuncio.get('titolo')
                    if titolo and titolo not in titoli_visti:
                        titoli_visti.add(titolo)
                        titoli.append(titolo)
                    if titolo and ruolo == 'offerto':
                        if str(scambio.get('da_user')) == str(request.user.pk):
                            phone_offer = phone_offer or titolo
                        if str(scambio.get('a_user')) == str(request.user.pk):
                            phone_receive = phone_receive or titolo

        catene_info.append({
            'nascosta': nascosta,
            'ciclo': ciclo,
            'nomi_utenti': nomi_utenti,
            'titoli': titoli[:8],
            'phone_receive': phone_receive,
            'phone_offer': phone_offer,
        })

    return {
        'catene_info': catene_info,
        'pagina': pagina,
        'totale_catene_nascoste': pagina.paginator.count,
        'chains_tab': 'nascoste',
    }

def custom_logout(request):
    """View personalizzata per il logout"""
    logout(request)
    return render(request, 'registration/logout.html')

@login_required
def mie_catene_scambio(request):
    """Vista personalizzata che mostra solo le catene di scambio rilevanti per l'utente loggato"""

    # Controlla se l'utente ha annunci attivi
    annunci_utente = Annuncio.objects.filter(
        utente=request.user,
        attivo=True,
        pubblicato_at__gt=Annuncio.cutoff_scadenza(),
    )
    ha_annunci = annunci_utente.exists()

    ricerca_eseguita = request.GET.get('cerca', False)

    if ricerca_eseguita and ha_annunci:
        # Esegui ricerca completa
        scambi_diretti = trova_scambi_diretti_ottimizzato()
        catene = trova_catene_scambio_ottimizzato()

        # Separa catene per qualità (come nella vista originale)
        catene_alta_qualita = [c for c in catene if c.get('categoria_qualita') == 'alta']
        catene_generiche = [c for c in catene if c.get('categoria_qualita') == 'generica']

        # Filtra tutto per l'utente attuale
        scambi_diretti_utente, catene_lunghe_utente = filtra_catene_per_utente_ottimizzato(
            scambi_diretti, catene_alta_qualita + catene_generiche, request.user
        )

        # Ri-separa per qualità dopo il filtraggio
        catene_alta_qualita_utente = [c for c in catene_lunghe_utente if c.get('categoria_qualita') == 'alta']
        catene_generiche_utente = [c for c in catene_lunghe_utente if c.get('categoria_qualita') == 'generica']

        # Separa scambi diretti per qualità
        scambi_diretti_alta = [s for s in scambi_diretti_utente if s.get('categoria_qualita') == 'alta']
        scambi_diretti_generici = [s for s in scambi_diretti_utente if s.get('categoria_qualita') == 'generica']

        # Calcola totali
        totale_scambi_diretti = len(scambi_diretti_utente)
        totale_catene_lunghe = len(catene_lunghe_utente)
        totale_catene = totale_scambi_diretti + totale_catene_lunghe

        context = {
            'ricerca_eseguita': True,
            'scambi_diretti_alta': scambi_diretti_alta,
            'scambi_diretti_generici': scambi_diretti_generici,
            'catene_alta_qualita': catene_alta_qualita_utente,
            'catene_generiche': catene_generiche_utente,
            'totale_scambi_diretti': totale_scambi_diretti,
            'totale_catene_lunghe': totale_catene_lunghe,
            'totale_catene': totale_catene,
            'personalizzato': True,  # Flag per template
        }

        messages.info(request, f'Trovate {totale_catene} opportunità di scambio per i tuoi annunci!')

    elif ricerca_eseguita and not ha_annunci:
        # Utente ha cercato ma non ha annunci
        context = {
            'ricerca_eseguita': True,
            'scambi_diretti_alta': [],
            'scambi_diretti_generici': [],
            'catene_alta_qualita': [],
            'catene_generiche': [],
            'totale_scambi_diretti': 0,
            'totale_catene_lunghe': 0,
            'totale_catene': 0,
            'personalizzato': True,
            'nessun_annuncio': True,
        }

        messages.warning(request,
            'Non hai annunci attivi! Pubblica un annuncio per trovare opportunità di scambio.')

    else:
        # Prima visita o utente senza annunci
        context = {
            'ricerca_eseguita': False,
            'personalizzato': True,
            'ha_annunci': ha_annunci,
        }

    return render(request, 'scambi/catene_scambio.html', context)


@login_required
def le_mie_catene(request):
    """
    Vista ottimizzata per le catene personali dell'utente.
    NUOVA LOGICA:
    - Di default: carica catene dal DB (CicloScambio) senza ricalcolare
    - I vecchi link ?cerca=true caricano i dati esistenti senza ricalcolare
    """
    import time

    # Controlla se l'utente ha annunci attivi
    annunci_utente = Annuncio.objects.filter(
        utente=request.user,
        attivo=True,
        pubblicato_at__gt=Annuncio.cutoff_scadenza(),
    )
    ha_annunci = annunci_utente.exists()

    # SECURITY/STABILITY: un parametro GET non deve avviare lavoro pesante.
    # Conserviamo la compatibilità del vecchio URL, ma carichiamo soltanto i
    # cicli già presenti nel database.
    cerca_nuove = False
    if request.GET.get('cerca') == 'true':
        logger.info(
            "Richiesta web di ricerca completa ignorata user_id=%s",
            request.user.id,
        )

    # Controlla se è stata richiesta una ricerca per annuncio specifico
    annuncio_id = request.GET.get('annuncio_id')
    annuncio_selezionato = None
    if annuncio_id:
        try:
            annuncio_selezionato = Annuncio.objects.get(
                id=annuncio_id,
                utente=request.user,
                attivo=True,
                pubblicato_at__gt=Annuncio.cutoff_scadenza(),
            )
        except Annuncio.DoesNotExist:
            messages.error(request, 'Annuncio non trovato o non accessibile.')
            annuncio_id = None

    # NUOVA LOGICA: Se non è richiesto ricalcolo, carica dal DB
    if not cerca_nuove and ha_annunci:
        logger.debug(f"📦 CARICAMENTO CATENE DAL DB per user_id={request.user.id}")

        # Carica cicli dal DB che contengono questo utente
        cicli_db = list(
            CicloScambio.find_for_user(request.user.id, limit=None)
            .exclude(nascosta_da__utente=request.user)[:200]
        )

        from .matching import (
            converti_ciclo_db_a_view_format,
            estrai_annunci_ids_dettagli,
        )

        # Filtra per annuncio specifico se richiesto
        if annuncio_selezionato:
            # Cerca anche nelle alternative del ciclo, non soltanto nella coppia
            # che era stata scelta come anteprima durante il calcolo.
            cicli_db = [
                ciclo for ciclo in cicli_db
                if annuncio_selezionato.id in estrai_annunci_ids_dettagli(ciclo.dettagli)
            ]

        # Converti cicli DB in formato template
        annunci_ids = set()
        utenti_ids = set()
        for ciclo in cicli_db:
            annunci_ids.update(estrai_annunci_ids_dettagli(ciclo.dettagli))
            utenti_ids.update(ciclo.users)

        annunci_dict = Annuncio.objects.filter(
            id__in=annunci_ids,
        ).select_related('categoria').in_bulk()
        utenti_dict = User.objects.in_bulk(utenti_ids)
        preferred_announcement_id = (
            annuncio_selezionato.id if annuncio_selezionato else None
        )
        catene_uniche = [
            catena
            for ciclo in cicli_db
            if (catena := converti_ciclo_db_a_view_format(
                ciclo,
                annunci_dict,
                utenti_dict=utenti_dict,
                preferred_announcement_id=preferred_announcement_id,
            ))
        ]

        logger.debug(f"✅ Caricate {len(catene_uniche)} catene dal DB")

        # Separa per qualità
        catene_alta_qualita = [c for c in catene_uniche if c.get('categoria_qualita') == 'alta']
        catene_generiche = [c for c in catene_uniche if c.get('categoria_qualita') == 'generica']

        # Ordina
        catene_alta_qualita.sort(key=lambda x: (len(x.get('utenti', [])), -x.get('punteggio_qualita', 0)))
        catene_generiche.sort(key=lambda x: (len(x.get('utenti', [])), -x.get('punteggio_qualita', 0)))

        # Carica una sola volta i preferiti: evita una query per ogni catena.
        hash_catene_preferite = (
            get_hash_catene_preferite(request.user)
            if catene_alta_qualita or catene_generiche else set()
        )

        # Aggiungi flag per preferiti e fasce pari
        for catena in catene_alta_qualita + catene_generiche:
            catena['fasce_pari'] = chain_is_equal(catena)

            catena_hash = genera_hash_catena(catena)
            catena['is_favorita'] = catena_hash in hash_catene_preferite
            catena['hash_catena'] = catena_hash
            catena['json_data'] = json.dumps(catena, default=str)

        # Ottieni catene preferite
        catene_preferite_qs = CatenaPreferita.objects.filter(utente=request.user).order_by('-data_aggiunta')
        catene_preferite = processa_catene_preferite(catene_preferite_qs)

        # Raggruppa per numero partecipanti
        catene_specifiche = catene_alta_qualita + catene_generiche
        catene_2 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 2]
        catene_3 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 3]
        catene_4 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 4]
        catene_5 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 5]
        catene_6 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 6]

        # Carica i cicli per cui l'utente ha già espresso interesse (escluse proposte scadute)
        from .models import RispostaProposta
        from django.utils import timezone
        cicli_interessati = set(
            str(cid) for cid in RispostaProposta.objects.filter(
                utente=request.user,
                risposta='interessato',
                proposta__stato__in=ACTIVE_CHAIN_PROPOSAL_STATES,
                proposta__data_scadenza__gt=timezone.now()  # Solo proposte non scadute
            ).values_list('proposta__ciclo_id', flat=True)
        )

        context = {
            'catene_alta_qualita': catene_alta_qualita,
            'catene_generiche': catene_generiche,
            'catene_preferite': catene_preferite,
            'totale_catene': len(catene_uniche),
            'totale_scambi_diretti': len(catene_2),
            'totale_catene_lunghe': len(catene_uniche) - len(catene_2),
            'totale_specifiche': len(catene_alta_qualita),
            'totale_generiche': len(catene_generiche),
            'ricerca_eseguita': True,
            'personalizzato': True,
            'miei_annunci': annunci_utente,
            'annuncio_selezionato': annuncio_selezionato,
            'catene_specifiche': catene_specifiche,
            'catene_2': catene_2,
            'catene_3': catene_3,
            'catene_4': catene_4,
            'catene_5': catene_5,
            'catene_6': catene_6,
            'cicli_interessati': cicli_interessati,  # Set di cicli dove l'utente ha espresso interesse
            'caricamento_db': True,  # Flag per indicare caricamento dal DB
        }

        return render(request, 'scambi/catene_scambio.html', context)

    elif cerca_nuove and ha_annunci:
        # Import delle funzioni di matching
        from .matching import trova_catene_scambio, trova_scambi_diretti, filtra_catene_per_utente, trova_catene_per_annuncio_ottimizzato

        if annuncio_selezionato:
            logger.debug(f"🔍 RICERCA CATENE per annuncio_id={annuncio_selezionato.id}")
        else:
            logger.debug(f"🔍 RICERCA LE MIE CATENE per user_id={request.user.id}")

        try:
            start_time = time.time()
            timeout_seconds = 15  # 15 secondi di timeout (ultra-sicuro)

            # Se è specificato un annuncio, usa la ricerca ottimizzata per annuncio
            if annuncio_selezionato:
                logger.debug(f"⏰ Ricerca ottimizzata per annuncio_id={annuncio_selezionato.id}")
                tutte_catene = trova_catene_per_annuncio_ottimizzato(
                    annuncio_selezionato,
                    max_lunghezza=6,
                    includi_generiche=True
                )
                elapsed = time.time() - start_time
                messages.success(request, f'Ricerca ottimizzata completata in {elapsed:.1f} secondi. Trovate {len(tutte_catene)} catene per "{annuncio_selezionato.titolo}"!')
            else:
                # Esegui ricerca con limitazioni per evitare timeout
                logger.debug("⏰ Inizio ricerca scambi diretti...")
                scambi_diretti = trova_scambi_diretti_ottimizzato()

                if time.time() - start_time > timeout_seconds:
                    messages.error(request, 'Ricerca interrotta per timeout. Troppi dati da elaborare.')
                    tutte_catene = scambi_diretti
                else:
                    logger.debug("⏰ Inizio ricerca catene lunghe...")
                    try:
                        # Ricerca tutte le catene disponibili nel database
                        catene = trova_catene_scambio_ottimizzato()

                        if time.time() - start_time > timeout_seconds:
                            messages.warning(request, 'Ricerca parziale completata (timeout raggiunto). Mostrando solo scambi diretti.')
                            tutte_catene = scambi_diretti
                        else:
                            # Separa catene per qualità
                            catene_alta_qualita = [c for c in catene if c.get('categoria_qualita') == 'alta']
                            catene_generiche = [c for c in catene if c.get('categoria_qualita') == 'generica']

                            # Filtra tutto per l'utente attuale
                            scambi_diretti_utente, catene_lunghe_utente = filtra_catene_per_utente_ottimizzato(
                                scambi_diretti, catene_alta_qualita + catene_generiche, request.user
                            )

                            # Ricomponi le catene filtrate
                            tutte_catene = scambi_diretti_utente + catene_lunghe_utente

                            elapsed = time.time() - start_time
                            messages.success(request, f'Ricerca completata in {elapsed:.1f} secondi. Trovate {len(tutte_catene)} opportunità di scambio per te!')
                    except Exception:
                        logger.exception(
                            'Errore durante la ricerca delle catene lunghe user_id=%s',
                            request.user.id,
                        )
                        tutte_catene = scambi_diretti
                        messages.warning(request, 'Errore nella ricerca catene lunghe. Mostrando solo scambi diretti.')

        except Exception:
            logger.exception(
                'Errore generale durante la ricerca catene user_id=%s',
                request.user.id,
            )
            messages.error(request, 'Errore durante la ricerca delle catene. Riprova più tardi.')
            tutte_catene = []

        # Rimuovi duplicati e organizza
        catene_uniche = []
        combinazioni_viste = set()

        for catena in tutte_catene:
            utenti_ordinati = tuple(sorted(catena['utenti']))
            if utenti_ordinati not in combinazioni_viste:
                combinazioni_viste.add(utenti_ordinati)
                catene_uniche.append(catena)

        # UNIFICATO: Tratta tutte le catene (2-6) allo stesso modo
        # Ordina per qualità
        catene_alta_qualita = [c for c in catene_uniche if c.get('categoria_qualita') == 'alta']
        catene_generiche = [c for c in catene_uniche if c.get('categoria_qualita') == 'generica']

        # Ordina per lunghezza e punteggio
        catene_alta_qualita.sort(key=lambda x: (len(x.get('utenti', [])), -x.get('punteggio_qualita', 0)))
        catene_generiche.sort(key=lambda x: (len(x.get('utenti', [])), -x.get('punteggio_qualita', 0)))

        # Carica una sola volta i preferiti: evita una query per ogni catena.
        hash_catene_preferite = (
            get_hash_catene_preferite(request.user)
            if catene_alta_qualita or catene_generiche else set()
        )

        # Aggiungi flag per i preferiti, hash e fasce pari
        for catena in catene_alta_qualita + catene_generiche:
            catena['fasce_pari'] = chain_is_equal(catena)

            if request.user.is_authenticated:
                catena_hash = genera_hash_catena(catena)
                catena['is_favorita'] = catena_hash in hash_catene_preferite
                catena['hash_catena'] = catena_hash
                # Converti la catena in JSON string per il template
                catena['json_data'] = json.dumps(catena, default=str)

        # Ottieni le catene preferite dell'utente
        catene_preferite_qs = CatenaPreferita.objects.filter(utente=request.user).order_by('-data_aggiunta')
        catene_preferite = processa_catene_preferite(catene_preferite_qs)

        # Template compatibility: unisci le liste
        catene_specifiche = catene_alta_qualita + catene_generiche

        # UNIFICATO: Raggruppa TUTTE le catene (2-6) per numero di partecipanti
        catene_2 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 2]
        catene_3 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 3]
        catene_4 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 4]
        catene_5 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 5]
        catene_6 = [c for c in catene_specifiche if len(c.get('utenti', [])) == 6]

        # Carica i cicli per cui l'utente ha già espresso interesse (escluse proposte scadute)
        from .models import RispostaProposta
        from django.utils import timezone
        cicli_interessati = set(
            str(cid) for cid in RispostaProposta.objects.filter(
                utente=request.user,
                risposta='interessato',
                proposta__stato__in=ACTIVE_CHAIN_PROPOSAL_STATES,
                proposta__data_scadenza__gt=timezone.now()  # Solo proposte non scadute
            ).values_list('proposta__ciclo_id', flat=True)
        )

        context = {
            'catene_alta_qualita': catene_alta_qualita,
            'catene_generiche': catene_generiche,
            'catene_preferite': catene_preferite,
            'totale_catene': len(catene_uniche),
            'totale_scambi_diretti': len(catene_2),
            'totale_catene_lunghe': len(catene_uniche) - len(catene_2),
            'totale_specifiche': len(catene_alta_qualita),
            'totale_generiche': len(catene_generiche),
            'ricerca_eseguita': True,
            'personalizzato': True,
            'miei_annunci': annunci_utente,
            'annuncio_selezionato': annuncio_selezionato,
            # Variabili per template
            'catene_specifiche': catene_specifiche,
            'catene_2': catene_2,
            'catene_3': catene_3,
            'catene_4': catene_4,
            'catene_5': catene_5,
            'catene_6': catene_6,
            'cicli_interessati': cicli_interessati,  # Set di cicli dove l'utente ha espresso interesse
        }

    elif cerca_nuove and not ha_annunci:
        # Utente ha cercato ma non ha annunci
        # Ottieni le catene preferite dell'utente
        catene_preferite_qs = CatenaPreferita.objects.filter(utente=request.user).order_by('-data_aggiunta')
        catene_preferite = processa_catene_preferite(catene_preferite_qs)

        context = {
            'scambi_diretti_alta': [],
            'scambi_diretti_generici': [],
            'catene_alta_qualita': [],
            'catene_generiche': [],
            'catene_preferite': catene_preferite,
            'totale_catene': 0,
            'totale_scambi_diretti': 0,
            'totale_catene_lunghe': 0,
            'ricerca_eseguita': True,
            'personalizzato': True,
            'nessun_annuncio': True,
            'miei_annunci': annunci_utente,
            'cicli_interessati': set(),  # Set vuoto - nessuna catena
        }
        messages.warning(request, 'Non hai annunci attivi! Pubblica un annuncio per trovare opportunità di scambio.')
    else:
        # Prima visita - mostra interfaccia vuota
        # Ottieni le catene preferite dell'utente
        catene_preferite_qs = CatenaPreferita.objects.filter(utente=request.user).order_by('-data_aggiunta')
        catene_preferite = processa_catene_preferite(catene_preferite_qs)

        context = {
            'ricerca_eseguita': False,
            'personalizzato': True,
            'ha_annunci': ha_annunci,
            'catene_preferite': catene_preferite,
            'miei_annunci': annunci_utente,
            'cicli_interessati': set(),  # Set vuoto - nessuna catena
        }

    return render(request, 'scambi/catene_scambio.html', context)


# === HELPER FUNCTIONS PER CATENE PREFERITE ===
import hashlib
import json

def converti_ciclo_a_catena(ciclo):
    """
    Converte un oggetto CicloScambio dal DB nel formato catena per il template
    Returns: dict con struttura catena
    """
    from django.contrib.auth.models import User

    # Estrai dettagli dal JSON
    dettagli = ciclo.dettagli

    # Costruisci la lista utenti con i loro annunci
    utenti_data = []
    if 'utenti' in dettagli:
        for utente_info in dettagli['utenti']:
            user = User.objects.filter(id=utente_info['user']['id']).first()
            if user:
                utenti_data.append({
                    'user': user,
                    'richiede': utente_info.get('richiede'),
                    'offerta': utente_info.get('offerta')
                })

    # Costruisci la catena nel formato template
    catena = {
        'id_ciclo': ciclo.id,
        'utenti': utenti_data,
        'punteggio_qualita': dettagli.get('punteggio_qualita', 0),
        'categoria_qualita': dettagli.get('categoria_qualita', 'generica'),
        'tipo': 'scambio_diretto' if ciclo.lunghezza == 2 else 'catena_lunga',
        'usa_sinonimi': dettagli.get('usa_sinonimi', False),
        'hash_catena': ciclo.hash_ciclo,
    }

    return catena

def processa_catene_preferite(catene_preferite):
    """
    Processa una queryset di catene preferite, gestendo eventuali dati JSON corrotti.
    I record non validi vengono ignorati, mai eliminati automaticamente.
    """
    catene_preferite_valide = []
    for catena_preferita in catene_preferite:
        try:
            # Assicurati che catena_data sia un dict per il template
            if isinstance(catena_preferita.catena_data, str):
                catena_preferita.catena_data = json.loads(catena_preferita.catena_data)
            if not isinstance(catena_preferita.catena_data, dict):
                raise TypeError('catena_data deve essere un oggetto JSON')
            # Aggiungi anche la versione JSON per il JavaScript
            catena_preferita.json_data = json.dumps(catena_preferita.catena_data, default=str)
            catene_preferite_valide.append(catena_preferita)
        except (json.JSONDecodeError, TypeError, ValueError, RecursionError):
            logger.warning(
                "Catena preferita ignorata perché non valida id=%s",
                catena_preferita.id,
            )
    return catene_preferite_valide

def riordina_catena_per_utente(catena, utente):
    """
    Riordina la catena in modo che inizi dall'utente specificato.
    Mantiene l'ordine circolare dello scambio, ruotando solo il punto di partenza.
    """
    utenti = catena.get('utenti', [])
    if not utenti:
        return

    # Trova l'indice dell'utente nella lista
    user_index = None
    for i, u in enumerate(utenti):
        if u['user'].id == utente.id:
            user_index = i
            break

    if user_index is None or user_index == 0:
        return  # User not in chain or already first

    # Ruota la lista utenti per far iniziare dall'utente
    catena['utenti'] = utenti[user_index:] + utenti[:user_index]

    # Riordina annunci_coinvolti: ogni utente ha una coppia (offre, cerca)
    # quindi dobbiamo ruotare le COPPIE, non i singoli elementi
    annunci = catena.get('annunci_coinvolti', [])
    if annunci and user_index > 0 and len(annunci) % 2 == 0:
        # Raggruppa annunci in coppie
        coppie = [(annunci[i], annunci[i+1]) for i in range(0, len(annunci), 2)]

        # Ruota le coppie
        coppie_ruotate = coppie[user_index:] + coppie[:user_index]

        # Riappiattisci in lista singola
        catena['annunci_coinvolti'] = [item for coppia in coppie_ruotate for item in coppia]

def genera_hash_catena(catena_data):
    """Genera un hash univoco per una catena basato sui partecipanti e annunci"""
    # Crea una rappresentazione stabile della catena
    # Ordina per ID utente invece di oggetti utente completi
    utenti_data = catena_data.get('utenti', [])
    if utenti_data and isinstance(utenti_data[0], dict):
        # Nuovo formato ottimizzato con dizionari
        utenti = sorted([u['user'].id for u in utenti_data])
    else:
        # Formato legacy con oggetti User diretti
        utenti = sorted([u.id if hasattr(u, 'id') else u for u in utenti_data])
    annunci = []
    for item in catena_data.get('annunci_coinvolti', []):
        # Gestisce sia oggetti Annuncio che dizionari
        annuncio = item.get('annuncio')
        if hasattr(annuncio, 'id'):
            # È un oggetto Annuncio
            annuncio_id = annuncio.id
        elif isinstance(annuncio, dict):
            # È un dizionario
            annuncio_id = annuncio.get('id')
        else:
            # È probabilmente già un ID
            annuncio_id = annuncio

        annunci.append({
            'annuncio_id': annuncio_id,
            'utente': item.get('utente'),
            'ruolo': item.get('ruolo')
        })
    annunci = sorted(annunci, key=lambda x: (x['annuncio_id'], x['utente']))

    # Crea stringa per hash - converte ID in stringhe
    hash_string = f"{'-'.join(map(str, utenti))}:{json.dumps(annunci, sort_keys=True)}"
    return hashlib.md5(hash_string.encode()).hexdigest()

def is_catena_preferita(user, catena_data):
    """Controlla se una catena è già nei preferiti dell'utente"""
    if not user.is_authenticated:
        return False
    catena_hash = genera_hash_catena(catena_data)
    return CatenaPreferita.objects.filter(utente=user, catena_hash=catena_hash).exists()


def get_hash_catene_preferite(user):
    """Carica con una sola query gli hash delle catene preferite dell'utente."""
    if not user.is_authenticated:
        return set()
    return set(
        CatenaPreferita.objects.filter(utente=user).values_list(
            'catena_hash',
            flat=True,
        )
    )


MAX_CHAIN_FAVORITE_REQUEST_BYTES = 64 * 1024
MAX_CHAIN_FAVORITE_SNAPSHOT_BYTES = 256 * 1024
MAX_CHAIN_FAVORITES_PER_USER = 100
CHAIN_FAVORITE_HASH_RE = re.compile(r'^(?:[0-9a-fA-F]{32}|[0-9a-fA-F]{64})$')


def _canonical_chain_favorite(ciclo):
    """Costruisce lo snapshot da dati server-side, senza fidarsi del browser."""
    from .matching import converti_ciclo_db_a_view_format

    catena = converti_ciclo_db_a_view_format(ciclo)
    if not catena:
        return None, None

    catena_hash = genera_hash_catena(catena)
    catena['hash_catena'] = catena_hash
    catena['tipo'] = (
        'scambio_diretto' if ciclo.lunghezza == 2 else 'catena_lunga'
    )

    # JSONField deve ricevere solo tipi JSON nativi. User, Annuncio e datetime
    # presenti nella struttura di visualizzazione diventano snapshot testuali.
    serialized = json.dumps(
        catena,
        default=str,
        ensure_ascii=False,
        separators=(',', ':'),
    )
    if len(serialized.encode('utf-8')) > MAX_CHAIN_FAVORITE_SNAPSHOT_BYTES:
        return None, None

    return json.loads(serialized), catena_hash


def _accepted_chain_favorite_hashes(ciclo, canonical_hash):
    """Accetta solo identificatori ricostruibili dai formati server storici."""
    accepted_hashes = {canonical_hash}

    cycle_hash = str(ciclo.hash_ciclo).strip().lower()
    if CHAIN_FAVORITE_HASH_RE.fullmatch(cycle_hash):
        accepted_hashes.add(cycle_hash)

    try:
        legacy_hash = genera_hash_catena(converti_ciclo_a_catena(ciclo))
    except (KeyError, TypeError, ValueError, AttributeError):
        legacy_hash = None
    if legacy_hash:
        accepted_hashes.add(legacy_hash)

    return accepted_hashes


# === SISTEMA NOTIFICHE E PREFERITI ===

from django.contrib.auth.decorators import login_required
from django.http import JsonResponse
from django.shortcuts import get_object_or_404
from django.contrib import messages
from .models import Preferiti, Notifica, PropostaScambio, CatenaPreferita
from .notifications import (
    notifica_preferito_aggiunto,
    conta_notifiche_non_lette,
    ottieni_notifiche_recenti,
    segna_tutte_come_lette,
    notifica_benvenuto
)


@login_required
@require_POST
def aggiungi_preferito(request, annuncio_id):
    """Vista AJAX per aggiungere/rimuovere un annuncio dai preferiti"""
    annuncio = get_object_or_404(
        Annuncio,
        id=annuncio_id,
        attivo=True,
        pubblicato_at__gt=Annuncio.cutoff_scadenza(),
    )

    # Non può aggiungere i propri annunci ai preferiti
    if annuncio.utente == request.user:
        return JsonResponse({
            'success': False,
            'error': 'Non puoi aggiungere i tuoi annunci ai preferiti'
        })

    preferito, created = Preferiti.objects.get_or_create(
        utente=request.user,
        annuncio=annuncio
    )

    if created:
        # Aggiunto ai preferiti - crea notifica
        notifica_preferito_aggiunto(annuncio, request.user)
        action = 'added'
        message = f'Annuncio "{annuncio.titolo}" aggiunto ai preferiti'
    else:
        # Già nei preferiti - rimuovi
        preferito.delete()
        action = 'removed'
        message = f'Annuncio "{annuncio.titolo}" rimosso dai preferiti'

    return JsonResponse({
        'success': True,
        'action': action,
        'message': message
    })


@login_required
def lista_preferiti(request):
    """Vista per mostrare gli annunci preferiti dell'utente"""
    preferiti = Preferiti.objects.filter(
        utente=request.user,
        annuncio__attivo=True,
        annuncio__pubblicato_at__gt=Annuncio.cutoff_scadenza(),
    ).select_related('annuncio', 'annuncio__utente')

    saved_chains = processa_catene_preferite(
        CatenaPreferita.objects.filter(utente=request.user).order_by('-data_aggiunta')
    )
    for saved in saved_chains:
        saved.preview = saved_chain_preview(saved.catena_data, request.user)

    context = {
        'preferiti': preferiti,
        'total_preferiti': preferiti.count(),
        'catene_salvate': saved_chains,
    }

    return render(request, 'scambi/lista_preferiti.html', context)


@login_required
@require_POST
def aggiungi_catena_preferita(request):
    """Aggiunge/rimuove preferiti usando il ciclo server-side come autorità."""
    content_length = request.META.get('CONTENT_LENGTH')
    try:
        if content_length and int(content_length) > MAX_CHAIN_FAVORITE_REQUEST_BYTES:
            return JsonResponse({
                'success': False,
                'error': 'Richiesta troppo grande',
            }, status=413)
    except (TypeError, ValueError):
        return JsonResponse({
            'success': False,
            'error': 'Dimensione richiesta non valida',
        }, status=400)

    try:
        raw_body = request.body
        if len(raw_body) > MAX_CHAIN_FAVORITE_REQUEST_BYTES:
            return JsonResponse({
                'success': False,
                'error': 'Richiesta troppo grande',
            }, status=413)

        # Mantiene compatibilità sia con il client JSON sia con eventuali form.
        if request.content_type == 'application/json':
            data = json.loads(raw_body.decode('utf-8'))
            if not isinstance(data, dict):
                return JsonResponse({
                    'success': False,
                    'error': 'Dati catena non validi',
                }, status=400)
            catena_data_json = data.get('catena_data')
            catena_hash_diretto = data.get('catena_hash')
        else:
            catena_data_json = request.POST.get('catena_data')
            catena_hash_diretto = request.POST.get('catena_hash')

        catena_hash = None
        if catena_hash_diretto is not None:
            if not isinstance(catena_hash_diretto, str):
                return JsonResponse({
                    'success': False,
                    'error': 'Hash catena non valido',
                }, status=400)
            catena_hash = catena_hash_diretto.strip().lower()
            if not CHAIN_FAVORITE_HASH_RE.fullmatch(catena_hash):
                return JsonResponse({
                    'success': False,
                    'error': 'Hash catena non valido',
                }, status=400)

            # La rimozione resta possibile anche se il ciclo non è più valido.
            # La query è sempre limitata ai preferiti dell'utente autenticato.
            catena_esistente = CatenaPreferita.objects.filter(
                utente=request.user,
                catena_hash__iexact=catena_hash,
            ).first()
            if catena_esistente:
                catena_esistente.delete()
                return JsonResponse({
                    'success': True,
                    'action': 'removed',
                    'message': 'Catena rimossa dai preferiti'
                })

        if isinstance(catena_data_json, str):
            catena_data_ricevuta = json.loads(catena_data_json)
        else:
            catena_data_ricevuta = catena_data_json
        if not isinstance(catena_data_ricevuta, dict):
            return JsonResponse({
                'success': False,
                'error': 'Dati catena non validi',
            }, status=400)

        ciclo_id_raw = catena_data_ricevuta.get('id_ciclo')
        if isinstance(ciclo_id_raw, bool):
            ciclo_id_raw = None
        try:
            ciclo_id = int(ciclo_id_raw)
        except (TypeError, ValueError):
            return JsonResponse({
                'success': False,
                'error': 'Identificativo catena non valido',
            }, status=400)
        if ciclo_id <= 0:
            return JsonResponse({
                'success': False,
                'error': 'Identificativo catena non valido',
            }, status=400)

        ciclo = CicloScambio.objects.filter(id=ciclo_id, valido=True).first()
        if not ciclo:
            return JsonResponse({
                'success': False,
                'error': 'Catena non disponibile',
            }, status=404)

        user_ids = ciclo.users
        if (
            not isinstance(user_ids, list)
            or not 2 <= len(user_ids) <= 6
            or any(
                isinstance(user_id, bool) or not isinstance(user_id, int)
                for user_id in user_ids
            )
            or len(set(user_ids)) != len(user_ids)
            or ciclo.lunghezza != len(user_ids)
            or request.user.id not in user_ids
        ):
            return JsonResponse({
                'success': False,
                'error': 'Catena non disponibile',
            }, status=404)

        catena_data, expected_hash = _canonical_chain_favorite(ciclo)
        if not catena_data:
            return JsonResponse({
                'success': False,
                'error': 'Catena non disponibile',
            }, status=404)

        accepted_hashes = _accepted_chain_favorite_hashes(
            ciclo,
            expected_hash,
        )
        if catena_hash and catena_hash not in accepted_hashes:
            return JsonResponse({
                'success': False,
                'error': 'I dati della catena non corrispondono',
            }, status=400)
        catena_hash = expected_hash

        # Compatibilità con il vecchio client che inviava solo catena_data:
        # se il preferito esiste già, il toggle deve poterlo rimuovere anche
        # quando l'utente ha raggiunto il limite massimo.
        catena_esistente = CatenaPreferita.objects.filter(
            utente=request.user,
            catena_hash=catena_hash,
        ).first()
        if catena_esistente:
            catena_esistente.delete()
            return JsonResponse({
                'success': True,
                'action': 'removed',
                'message': 'Catena rimossa dai preferiti',
            })

        if (
            CatenaPreferita.objects.filter(utente=request.user).count()
            >= MAX_CHAIN_FAVORITES_PER_USER
        ):
            return JsonResponse({
                'success': False,
                'error': f'Puoi salvare al massimo {MAX_CHAIN_FAVORITES_PER_USER} catene',
            }, status=400)

        catena_preferita, created = CatenaPreferita.objects.get_or_create(
            utente=request.user,
            catena_hash=catena_hash,
            defaults={
                'catena_data': catena_data,
                'tipo_catena': catena_data.get('tipo', 'catena_lunga'),
                'categoria_qualita': catena_data.get('categoria_qualita', 'generica'),
            }
        )

        if created:
            action = 'added'
            message = 'Catena aggiunta ai preferiti!'
        else:
            # Rimuovi dai preferiti
            catena_preferita.delete()
            action = 'removed'
            message = 'Catena rimossa dai preferiti'

        return JsonResponse({
            'success': True,
            'action': action,
            'message': message
        })

    except RequestDataTooBig:
        return JsonResponse({
            'success': False,
            'error': 'Richiesta troppo grande',
        }, status=413)
    except (json.JSONDecodeError, UnicodeDecodeError, RecursionError):
        return JsonResponse({
            'success': False,
            'error': 'Dati catena non validi',
        }, status=400)
    except Exception:
        logger.exception("Errore nella gestione di una catena preferita")
        return JsonResponse({
            'success': False,
            'error': 'Errore del server. Riprova più tardi.',
        }, status=500)


@login_required
def lista_notifiche(request):
    """Vista per mostrare le notifiche dell'utente"""
    notifiche = Notifica.objects.filter(utente=request.user).select_related('annuncio_collegato', 'utente_collegato')

    context = {
        'notifiche': notifiche,
        'total_notifiche': notifiche.count(),
        'non_lette': notifiche.filter(letta=False).count()
    }

    return render(request, 'scambi/lista_notifiche.html', context)


@login_required
@require_POST
def segna_notifica_letta(request, notifica_id):
    """Vista AJAX per segnare una notifica come letta"""
    notifica = get_object_or_404(Notifica, id=notifica_id, utente=request.user)
    notifica.mark_as_read()

    return JsonResponse({
        'success': True,
        'message': 'Notifica segnata come letta'
    })


@login_required
@require_POST
def segna_tutte_notifiche_lette(request):
    """Vista AJAX per segnare tutte le notifiche come lette"""
    count = segna_tutte_come_lette(request.user)

    return JsonResponse({
        'success': True,
        'message': f'{count} notifiche segnate come lette'
    })


@login_required
def notifica_click_redirect(request, notifica_id):
    """Vista per segnare una notifica come letta e reindirizzare alla destinazione"""
    from django.utils.http import url_has_allowed_host_and_scheme

    notifica = get_object_or_404(Notifica, id=notifica_id, utente=request.user)

    # Segna come letta
    if not notifica.letta:
        notifica.mark_as_read()

    # SECURITY: valida url_azione per impedire open redirect.
    # Le notifiche sono create solo internamente con reverse(), quindi
    # url_azione dovrebbe essere sempre un path interno — questo è un
    # safety net contro futuri bug o injection.
    if notifica.url_azione and url_has_allowed_host_and_scheme(
        notifica.url_azione,
        allowed_hosts={request.get_host()},
        require_https=request.is_secure(),
    ):
        redirect_url = notifica.url_azione
    else:
        # Fallback alla lista notifiche
        redirect_url = reverse('lista_notifiche')

    return redirect(redirect_url)


def context_processor_notifiche(request):
    """Context processor per aggiungere dati notifiche e chat a tutti i template"""
    if request.user.is_authenticated:
        from .notifications import conta_conversazioni_non_lette, ottieni_preview_conversazioni
        return {
            'notifiche_non_lette': conta_notifiche_non_lette(request.user),
            'notifiche_recenti': ottieni_notifiche_recenti(request.user, 5),
            'conversazioni_non_lette': conta_conversazioni_non_lette(request.user),
            'conversazioni_recenti': ottieni_preview_conversazioni(request.user, 15)
        }
    return {}


# === SISTEMA PROPOSTE DI SCAMBIO ===

from .notifications import notifica_proposta_scambio
from django.utils import timezone


@login_required
def crea_proposta_scambio(request, annuncio_offerto_id, annuncio_richiesto_id):
    """Vista per creare una proposta di scambio"""
    cutoff_scadenza = Annuncio.cutoff_scadenza()
    annuncio_offerto = get_object_or_404(
        Annuncio,
        id=annuncio_offerto_id,
        attivo=True,
        pubblicato_at__gt=cutoff_scadenza,
    )
    annuncio_richiesto = get_object_or_404(
        Annuncio,
        id=annuncio_richiesto_id,
        attivo=True,
        pubblicato_at__gt=cutoff_scadenza,
    )

    # Verifica che l'utente sia proprietario dell'annuncio offerto
    if annuncio_offerto.utente != request.user:
        messages.error(request, "Puoi proporre solo i tuoi annunci per uno scambio.")
        return redirect('dettaglio_annuncio', annuncio_id=annuncio_richiesto_id)

    # Verifica che non stia proponendo a se stesso
    if annuncio_richiesto.utente == request.user:
        messages.error(request, "Non puoi proporti uno scambio con te stesso.")
        return redirect('dettaglio_annuncio', annuncio_id=annuncio_richiesto_id)

    if request.method == 'POST':
        messaggio = request.POST.get('messaggio', '')

        with transaction.atomic():
            # Il lock sugli annunci, sempre nello stesso ordine, serializza
            # richieste simultanee per la stessa coppia senza una migrazione.
            annunci_bloccati = {
                annuncio.id: annuncio
                for annuncio in (
                    Annuncio.objects.select_for_update()
                    .select_related('utente')
                    .filter(id__in=[annuncio_offerto_id, annuncio_richiesto_id])
                    .order_by('id')
                )
            }
            annuncio_offerto = annunci_bloccati.get(annuncio_offerto_id)
            annuncio_richiesto = annunci_bloccati.get(annuncio_richiesto_id)

            # Ricontrolla proprietà e stato dopo l'acquisizione dei lock: un
            # annuncio potrebbe essere stato modificato tra GET e POST.
            if not annuncio_offerto or not annuncio_richiesto:
                raise Http404
            if (
                not annuncio_offerto.attivo
                or not annuncio_richiesto.attivo
                or annuncio_offerto.is_scaduto
                or annuncio_richiesto.is_scaduto
            ):
                messages.error(request, "Uno degli annunci non è più attivo.")
                return redirect(
                    'dettaglio_annuncio',
                    annuncio_id=annuncio_richiesto_id,
                )
            if annuncio_offerto.utente_id != request.user.id:
                messages.error(
                    request,
                    "Puoi proporre solo i tuoi annunci per uno scambio.",
                )
                return redirect(
                    'dettaglio_annuncio',
                    annuncio_id=annuncio_richiesto_id,
                )
            if annuncio_richiesto.utente_id == request.user.id:
                messages.error(
                    request,
                    "Non puoi proporti uno scambio con te stesso.",
                )
                return redirect(
                    'dettaglio_annuncio',
                    annuncio_id=annuncio_richiesto_id,
                )

            proposta_esistente = PropostaScambio.objects.filter(
                richiedente=request.user,
                destinatario=annuncio_richiesto.utente,
                annuncio_offerto=annuncio_offerto,
                annuncio_richiesto=annuncio_richiesto,
                stato='in_attesa',
            ).exists()
            if proposta_esistente:
                messages.warning(
                    request,
                    "Hai già una proposta di scambio in attesa per questi annunci.",
                )
                return redirect(
                    'dettaglio_annuncio',
                    annuncio_id=annuncio_richiesto_id,
                )

            proposta = PropostaScambio.objects.create(
                richiedente=request.user,
                destinatario=annuncio_richiesto.utente,
                annuncio_offerto=annuncio_offerto,
                annuncio_richiesto=annuncio_richiesto,
                messaggio=messaggio,
            )
            notifica_proposta_scambio(proposta)

        messages.success(request, f"Proposta di scambio inviata a {annuncio_richiesto.utente.username}!")
        return redirect('dettaglio_annuncio', annuncio_id=annuncio_richiesto_id)

    # Controllo usato dalla pagina di conferma GET. Il POST ripete questo
    # controllo dentro la transazione, dove non soffre di race condition.
    proposta_esistente = PropostaScambio.objects.filter(
        richiedente=request.user,
        destinatario=annuncio_richiesto.utente,
        annuncio_offerto=annuncio_offerto,
        annuncio_richiesto=annuncio_richiesto,
        stato='in_attesa',
    ).exists()
    if proposta_esistente:
        messages.warning(request, "Hai già una proposta di scambio in attesa per questi annunci.")
        return redirect('dettaglio_annuncio', annuncio_id=annuncio_richiesto_id)

    context = {
        'annuncio_offerto': annuncio_offerto,
        'annuncio_richiesto': annuncio_richiesto,
    }

    return render(request, 'scambi/crea_proposta_scambio.html', context)


@login_required
def lista_proposte_scambio(request):
    """Vista per mostrare le proposte di scambio dell'utente"""
    proposte_ricevute = PropostaScambio.objects.filter(
        destinatario=request.user
    ).select_related('richiedente', 'annuncio_offerto', 'annuncio_richiesto').order_by('-data_creazione')

    proposte_inviate = PropostaScambio.objects.filter(
        richiedente=request.user
    ).select_related('destinatario', 'annuncio_offerto', 'annuncio_richiesto').order_by('-data_creazione')

    context = {
        'proposte_ricevute': proposte_ricevute,
        'proposte_inviate': proposte_inviate,
        'total_ricevute': proposte_ricevute.count(),
        'total_inviate': proposte_inviate.count(),
    }

    return render(request, 'scambi/lista_proposte_scambio.html', context)


@login_required
@require_POST
def rispondi_proposta_scambio(request, proposta_id):
    """Vista AJAX per rispondere a una proposta di scambio"""
    azione = request.POST.get('azione')
    if azione not in ['accetta', 'rifiuta']:
        return JsonResponse({
            'success': False,
            'error': 'Azione non valida'
        }, status=400)

    with transaction.atomic():
        proposta = get_object_or_404(
            PropostaScambio.objects.select_for_update().select_related(
                'richiedente'
            ),
            id=proposta_id,
            destinatario=request.user,
        )

        if proposta.stato != 'in_attesa':
            return JsonResponse({
                'success': False,
                'error': 'Questa proposta è già stata gestita'
            })

        if azione == 'accetta':
            proposta.stato = 'accettata'
            messaggio = f"Proposta di scambio accettata! Ora puoi contattare {proposta.richiedente.username} per organizzare lo scambio."
        else:
            proposta.stato = 'rifiutata'
            messaggio = "Proposta di scambio rifiutata."

        proposta.data_risposta = timezone.now()
        proposta.save(update_fields=['stato', 'data_risposta'])

    return JsonResponse({
        'success': True,
        'message': messaggio,
        'nuovo_stato': proposta.get_stato_display()
    })


@login_required
def dettaglio_proposta_scambio(request, proposta_id):
    """Vista per i dettagli di una proposta di scambio"""
    proposta = get_object_or_404(PropostaScambio, id=proposta_id)

    # Verifica che l'utente sia coinvolto nella proposta
    if request.user not in [proposta.richiedente, proposta.destinatario]:
        messages.error(request, "Non hai il permesso di visualizzare questa proposta.")
        return redirect('lista_proposte_scambio')

    context = {
        'proposta': proposta,
        'e_destinatario': request.user == proposta.destinatario,
        'e_richiedente': request.user == proposta.richiedente,
    }

    return render(request, 'scambi/dettaglio_proposta_scambio.html', context)


# === SISTEMA DI RICERCA ===

from django.db.models import Q
from .forms import RicercaAvanzataForm, RicercaVeloceForm


def ricerca_annunci(request):
    """Vista per la ricerca avanzata degli annunci"""
    form = RicercaAvanzataForm(request.GET or None)
    annunci = Annuncio.objects.filter(
        attivo=True,
        pubblicato_at__gt=Annuncio.cutoff_scadenza(),
    ).select_related('utente', 'categoria', 'utente__userprofile__provincia_obj')

    # Parametri di ricerca per il template
    ricerca_effettuata = False
    query_originale = ""

    if form.is_valid():
        # Campo di ricerca principale
        q = form.cleaned_data.get('q')
        if q:
            ricerca_effettuata = True
            query_originale = q
            # Cerca nel titolo e nella descrizione
            annunci = annunci.filter(
                Q(titolo__icontains=q) | Q(descrizione__icontains=q)
            )

        # Filtro per tipo
        tipo = form.cleaned_data.get('tipo')
        if tipo:
            ricerca_effettuata = True
            annunci = annunci.filter(tipo=tipo)

        # Filtro per categoria
        categoria = form.cleaned_data.get('categoria')
        if categoria:
            ricerca_effettuata = True
            annunci = annunci.filter(categoria=categoria)

        # Filtro per condizione
        condizione = form.cleaned_data.get('condizione')
        if condizione:
            ricerca_effettuata = True
            annunci = annunci.filter(condizione=condizione)

        # Filtro per città
        citta = form.cleaned_data.get('citta')
        if citta:
            ricerca_effettuata = True
            annunci = annunci.filter(utente__userprofile__citta__icontains=citta)

        # Filtro per regione
        regione = form.cleaned_data.get('regione')
        if regione:
            ricerca_effettuata = True
            annunci = annunci.filter(utente__userprofile__provincia_obj__regione__icontains=regione)

        # Filtro per fascia di prezzo dichiarata nell'annuncio
        fascia_prezzo = form.cleaned_data.get('fascia_prezzo')
        if fascia_prezzo:
            ricerca_effettuata = True
            annunci = annunci.filter(Q(fascia_prezzo=fascia_prezzo) | Q(fascia_secondaria=fascia_prezzo))

        # Filtro per spedizione
        spedizione = form.cleaned_data.get('spedizione')
        if spedizione == 'si':
            ricerca_effettuata = True
            # Annunci che accettano spedizione
            annunci = annunci.filter(metodo_scambio__in=['entrambi', 'spedizione'])
        elif spedizione == 'no':
            ricerca_effettuata = True
            # Solo scambio a mano
            annunci = annunci.filter(metodo_scambio='mano')

        # Filtro per distanza massima
        distanza_max = form.cleaned_data.get('distanza_max')
        if distanza_max is not None and request.user.is_authenticated:
            ricerca_effettuata = True
            from .models import Provincia
            user_profile = UserProfile.objects.select_related('provincia_obj').filter(user=request.user).first()
            if user_profile and user_profile.provincia_obj_id:
                province_vicine = [
                    provincia.pk
                    for provincia in Provincia.objects.all()
                    if user_profile.get_distanza_km(UserProfile(provincia_obj=provincia)) <= distanza_max
                ]
                annunci = annunci.filter(utente__userprofile__provincia_obj_id__in=province_vicine)

        # Ordinamento
        ordinamento = form.cleaned_data.get('ordinamento', '-pubblicato_at')
        if ordinamento in ('valore_asc', 'valore_desc'):
            annunci = order_by_value_band(annunci, descending=ordinamento == 'valore_desc')
        elif ordinamento:
            annunci = annunci.order_by(ordinamento)

    # Se non è stata effettuata nessuna ricerca, mostra gli annunci più recenti
    if not ricerca_effettuata and not (form.is_valid() and form.cleaned_data.get('ordinamento')):
        annunci = annunci.order_by('-pubblicato_at')

    # Paginazione
    from django.core.paginator import Paginator
    paginator = Paginator(annunci, 12)  # 12 annunci per pagina
    page_number = request.GET.get('page')
    page_obj = paginator.get_page(page_number)
    phone_form = RicercaAvanzataForm(request.GET or None, auto_id='pg_mobile_%s')
    phone_form.fields['q'].widget.attrs.update(placeholder='Oggetto o marca')
    phone_form.fields['distanza_max'].widget.attrs.update(step='1')
    phone_form.fields['ordinamento'].widget.attrs['data-pg-search-sort'] = 'true'
    phone_form.fields['fascia_prezzo'].choices = [
        ('', 'Tutte le fasce'),
        ('Fasce attuali', [(code, label) for code, label, _interval in BANDS]),
        ('Fasce precedenti', [(code, label) for code, label in Annuncio.FASCIA_PREZZO_CHOICES if not code.startswith('v')]),
    ]
    filters_count = sum(bool(request.GET.get(key, '').strip()) for key in (
        'tipo', 'categoria', 'condizione', 'fascia_prezzo', 'spedizione', 'citta', 'regione', 'distanza_max',
    ))
    search_query = request.GET.copy()
    search_query.pop('page', None)
    search_query = search_query.urlencode()

    context = {
        'form': form,
        'phone_form': phone_form,
        'phone_filters_count': filters_count,
        'phone_search_query': f'{search_query}&' if search_query else '',
        'annunci': page_obj,
        'ricerca_effettuata': ricerca_effettuata,
        'query_originale': query_originale,
        'total_risultati': annunci.count(),
        'paginator': paginator,
        'page_obj': page_obj,
    }

    return render(request, 'scambi/ricerca_annunci.html', context)


def ricerca_veloce(request):
    """Vista per la ricerca veloce dalla navbar"""
    query = request.GET.get('q', '').strip()

    if query:
        # Redirect alla ricerca avanzata con il parametro q
        from urllib.parse import urlencode
        url = reverse('ricerca_annunci')
        params = urlencode({'q': query})
        return redirect(f"{url}?{params}")
    else:
        # Se non c'è query, vai alla pagina di ricerca vuota
        return redirect('ricerca_annunci')


# === SISTEMA MESSAGGISTICA ===

from .models import Conversazione, Messaggio, LetturaMessaggio, CatenaScambio
from django.db.models import Q, Prefetch


@login_required
def lista_messaggi(request):
    """Vista per mostrare tutte le conversazioni dell'utente"""
    try:
        ultimo_messaggio_prefetch = Prefetch(
            'messaggi',
            queryset=Messaggio.objects.select_related('mittente').order_by('-data_invio')[:1],
            to_attr='ultimo_messaggio_list',
        )
        conversazioni = Conversazione.objects.filter(
            utenti=request.user,
            attiva=True
        ).prefetch_related(
            'utenti',
            ultimo_messaggio_prefetch,
        ).order_by('-ultimo_messaggio')
        conversazioni = decorate_conversations_for_user(
            conversazioni,
            request.user,
        )

        from django.db.models import Count
        non_letti = dict(
            Messaggio.objects.filter(conversazione_id__in=[chat.pk for chat in conversazioni])
            .exclude(mittente=request.user).exclude(letto_da=request.user).order_by()
            .values('conversazione_id').annotate(totale=Count('pk'))
            .values_list('conversazione_id', 'totale')
        )
        for chat in conversazioni:
            chat.phone_unread = non_letti.get(chat.pk, 0)
        context = {
            'conversazioni': conversazioni,
            'unread_conversations': len(non_letti),
        }
        return render(request, 'scambi/lista_messaggi.html', context)

    except Exception:
        logger.exception(
            'Errore nel caricamento della lista messaggi user_id=%s',
            request.user.id,
        )
        # Fallback semplice
        conversazioni = Conversazione.objects.filter(
            utenti=request.user,
            attiva=True
        ).prefetch_related('utenti').order_by('-ultimo_messaggio')
        conversazioni = decorate_conversations_for_user(
            conversazioni,
            request.user,
        )

        context = {
            'conversazioni': conversazioni,
        }
        return render(request, 'scambi/lista_messaggi.html', context)


@login_required
@ratelimit(
    group='message-send-minute',
    key='user',
    rate='20/m',
    method='POST',
    block=False,
)
@ratelimit(
    group='message-send-hour',
    key='user',
    rate='200/h',
    method='POST',
    block=False,
)
def chat_conversazione(request, conversazione_id):
    """Vista per visualizzare e inviare messaggi in una conversazione"""
    if request.method == 'POST' and getattr(request, 'limited', False):
        messages.error(
            request,
            'Hai inviato troppi messaggi. Attendi qualche minuto e riprova.',
        )
        return redirect(
            'chat_conversazione',
            conversazione_id=conversazione_id,
        )

    conversazione = get_object_or_404(
        Conversazione,
        id=conversazione_id,
        utenti=request.user,
        attiva=True
    )
    conversation_display = get_conversation_display(
        conversazione,
        request.user,
    )

    # Segna tutti i messaggi come letti
    messaggi_non_letti = conversazione.messaggi.exclude(letto_da=request.user)
    for messaggio in messaggi_non_letti:
        messaggio.mark_as_read(request.user)

    # Invia nuovo messaggio
    if request.method == 'POST':
        contenuto = request.POST.get('contenuto', '').strip()

        # SECURITY: Validazione max_length per prevenire abusi e spam
        MAX_MESSAGE_LENGTH = 2000
        if contenuto:
            if len(contenuto) > MAX_MESSAGE_LENGTH:
                messages.error(request, f'Messaggio troppo lungo. Massimo {MAX_MESSAGE_LENGTH} caratteri.')
                return redirect('chat_conversazione', conversazione_id=conversazione.id)

            messaggio = Messaggio.objects.create(
                conversazione=conversazione,
                mittente=request.user,
                contenuto=contenuto
            )

            # Aggiorna timestamp conversazione
            conversazione.ultimo_messaggio = timezone.now()
            conversazione.save()

            # Non creiamo più notifiche per i messaggi - il badge sulla chat è sufficiente

            messages.success(request, 'Messaggio inviato!')
            return redirect('chat_conversazione', conversazione_id=conversazione.id)

    # Carica messaggi
    messaggi = conversazione.messaggi.select_related('mittente').prefetch_related('letto_da').order_by('data_invio')
    phone_message_subject = ''
    if conversazione.tipo == 'privata':
        reference = conversazione.messaggi.filter(
            contenuto__startswith="Riguardo all'annuncio '"
        ).order_by('-data_invio').values_list('contenuto', flat=True).first()
        if reference:
            phone_message_subject = reference.removeprefix("Riguardo all'annuncio '").partition("':\n\n")[0][:100]

    context = {
        'conversazione': conversazione,
        'conversation_display': conversation_display,
        'phone_message_subject': phone_message_subject,
        'messaggi': messaggi,
        'altri_utenti': conversazione.get_altri_utenti(request.user),
    }

    # === Feedback post-scambio (solo chat di gruppo legate a una catena) ===
    if conversazione.tipo == 'gruppo' and conversazione.catena_scambio_id:
        from .models import ValutazioneScambio

        ciclo = conversation_display['ciclo']

        proposta = None
        if ciclo:
            proposta = PropostaCatena.objects.filter(
                ciclo=ciclo,
                stato__in=['tutti_interessati', 'completata', 'annullata', 'rifiutata']
            ).order_by('-data_creazione').first()

        if proposta and proposta.stato in ('tutti_interessati', 'completata'):
            # Valutazioni già date dall'utente corrente in questa catena
            mie_valutazioni = {
                v.valutato_id: v
                for v in ValutazioneScambio.objects.filter(proposta=proposta, valutatore=request.user)
            }
            partecipanti_feedback = [
                {'utente': u, 'valutazione': mie_valutazioni.get(u.id)}
                for u in conversazione.get_altri_utenti(request.user)
            ]

            context.update({
                'fb_proposta': proposta,
                'fb_ciclo': ciclo,
                'fb_count_totale': proposta.get_count_totale(),
                'fb_count_conferme': proposta.get_count_conferme(),
                'fb_ho_confermato': proposta.ha_confermato(request.user),
                'fb_is_completata': proposta.is_completata,
                'fb_partecipanti': partecipanti_feedback,
                'fb_range': [1, 2, 3, 4, 5],
            })

    return render(request, 'scambi/chat_conversazione.html', context)


@login_required
@require_POST
def inizia_conversazione(request, username):
    """Avvia una conversazione privata solo dopo una richiesta POST esplicita."""
    destinatario = get_object_or_404(User, username=username)

    if destinatario == request.user:
        messages.error(request, "Non puoi avviare una conversazione con te stesso.")
        return redirect('lista_messaggi')

    conversazione, created = get_or_create_private_conversation(
        request.user,
        destinatario,
    )

    if created:
        messages.success(request, f'Conversazione avviata con {destinatario.username}')
    return redirect('chat_conversazione', conversazione_id=conversazione.id)


@login_required
def lista_catene_attivabili(request):
    """Vista per mostrare le catene che l'utente può attivare"""
    # Trova le catene in stato "proposta" che coinvolgono l'utente
    catene_attivabili = CatenaScambio.objects.filter(
        stato='proposta',
        partecipanti=request.user
    ).prefetch_related('partecipanti').order_by('-data_creazione')

    context = {
        'catene_attivabili': catene_attivabili,
        'total_catene': catene_attivabili.count(),
    }

    return render(request, 'scambi/lista_catene_attivabili.html', context)


@login_required
@require_POST
def attiva_catena(request, catena_id):
    """Vista per attivare una catena di scambio"""
    try:
        with transaction.atomic():
            # Il lock impedisce a due richieste simultanee di creare due chat.
            catena = get_object_or_404(
                CatenaScambio.objects.select_for_update(),
                catena_id=catena_id,
            )
            if not catena.partecipanti.filter(pk=request.user.pk).exists():
                raise Http404

            if catena.stato != 'proposta':
                return JsonResponse({
                    'success': False,
                    'error': 'Questa catena non può essere attivata'
                })

            # Il metodo gestisce creazione chat e notifiche.
            catena.attiva_catena(request.user)

        return JsonResponse({
            'success': True,
            'message': f'Catena "{catena.nome}" attivata con successo!',
            'chat_url': reverse('chat_conversazione', kwargs={'conversazione_id': catena.conversazione.id}) if catena.conversazione else None
        })

    except Http404:
        raise
    except Exception:
        logger.exception("Errore nell'attivazione della catena %s", catena_id)
        return JsonResponse({
            'success': False,
            'error': 'Errore durante l\'attivazione. Riprova più tardi.'
        }, status=500)


@login_required
def dettaglio_catena(request, catena_id):
    """Vista per visualizzare i dettagli di una catena di scambio"""
    catena = CatenaScambio.objects.filter(catena_id=catena_id, partecipanti=request.user).first()
    if catena is None:
        if not (catena_id.isascii() and catena_id.isdigit() and len(catena_id) < 19):
            raise Http404
        chat = Conversazione.objects.filter(
            tipo='gruppo', attiva=True, utenti=request.user,
            catena_scambio_id=catena_id, nome=f'Catena di scambio #{catena_id}',
        ).order_by('pk').first()
        if chat is None:
            raise Http404
        ciclo = get_object_or_404(CicloScambio, pk=int(catena_id))
        if not isinstance(ciclo.users, list) or request.user.pk not in ciclo.users:
            raise Http404
        proposta = PropostaCatena.objects.filter(
            ciclo=ciclo, stato__in=['tutti_interessati', 'completata', 'annullata', 'rifiutata'],
        ).order_by('-data_creazione').first()
        if proposta is None:
            raise Http404
        exchanges = proposal_exchange_rows(proposta) or []
        incoming = {row['receiver'].pk: row['giving_ad'] for row in exchanges}
        rows = _phone_chain_order([
            {'user': row['giver'], 'offered_ad': row['giving_ad'], 'received_ad': incoming.get(row['giver'].pk)}
            for row in exchanges
        ], request.user.pk)
        return render(request, 'scambi/cycle_detail.html', {
            'standalone_chain': True,
            'phone_chain_rows': rows,
            'phone_me': next((row for row in rows if row['user'] == request.user), None),
            'phone_receiver': next((row['receiver'] for row in exchanges if row['giver'] == request.user), None),
            'phone_chain_size': ciclo.lunghezza,
            'phone_chain_status': {'completata': 'Conclusa', 'tutti_interessati': 'In corso', 'annullata': 'Annullata', 'rifiutata': 'Annullata'}[proposta.stato],
            'phone_chat_id': chat.pk,
            'phone_created': proposta.data_creazione,
            'phone_activator': proposta.iniziatore,
        })

    # Ottieni le partecipazioni per mostrare i dettagli degli scambi
    partecipazioni = catena.partecipazionescambio_set.select_related(
        'utente', 'annuncio_da_dare__categoria', 'annuncio_da_dare__utente',
        'annuncio_da_ricevere__categoria', 'annuncio_da_ricevere__utente',
    ).all()
    rows = [
        {'user': part.utente, 'offered_ad': part.annuncio_da_dare, 'received_ad': part.annuncio_da_ricevere}
        for part in partecipazioni
    ]
    phone_rows = _phone_chain_order(rows, request.user.pk)

    context = {
        'catena': catena,
        'partecipazioni': partecipazioni,
        'e_attivatore': catena.utente_attivatore == request.user,
        'puo_attivare': catena.stato == 'proposta',
        'phone_chain_rows': phone_rows,
        'phone_me': next((row for row in phone_rows if row['user'] == request.user), None),
        'phone_receiver': phone_rows[1]['user'] if len(phone_rows) > 1 and phone_rows[0]['user'] == request.user else None,
        'phone_chain_size': len(phone_rows),
        'phone_chain_status': {'attiva': 'In corso', 'completata': 'Conclusa'}.get(catena.stato, catena.get_stato_display()),
        'phone_chat_id': catena.conversazione_id if catena.stato in ('attiva', 'completata') else None,
        'phone_created': catena.data_creazione,
        'phone_activated': catena.data_attivazione,
        'phone_activator': catena.utente_attivatore,
    }

    return render(request, 'scambi/dettaglio_catena.html', context)


@login_required
def verifica_conversazione_esistente(request, user_id):
    """API endpoint per verificare se esiste già una conversazione con un utente"""
    if request.method != 'GET':
        return JsonResponse({'error': 'Metodo non supportato'}, status=405)

    try:
        destinatario = get_object_or_404(User, id=user_id)

        if destinatario == request.user:
            return JsonResponse({'error': 'Non puoi avviare una conversazione con te stesso'}, status=400)

        conversazione_esistente = find_private_conversation(
            request.user,
            destinatario,
        )

        if conversazione_esistente:
            return JsonResponse({
                'conversazione_esistente': True,
                'conversazione_id': conversazione_esistente.id
            })
        else:
            return JsonResponse({
                'conversazione_esistente': False
            })

    except Exception as e:
        return JsonResponse({'error': 'Errore del server'}, status=500)


@login_required
@ratelimit(
    group='message-send-minute',
    key='user',
    rate='20/m',
    method='POST',
    block=False,
)
@ratelimit(
    group='message-send-hour',
    key='user',
    rate='200/h',
    method='POST',
    block=False,
)
def invia_messaggio_da_annuncio(request):
    """API endpoint per inviare un messaggio riguardo a un annuncio"""
    if request.method != 'POST':
        return JsonResponse({'error': 'Metodo non supportato'}, status=405)

    if getattr(request, 'limited', False):
        return JsonResponse({
            'error': 'Hai inviato troppi messaggi. Attendi qualche minuto e riprova.'
        }, status=429)

    try:
        data = json.loads(request.body)
        if not isinstance(data, dict):
            return JsonResponse({'error': 'Dati JSON non validi'}, status=400)

        try:
            destinatario_id = int(data.get('destinatario_id'))
            annuncio_id = int(data.get('annuncio_id'))
        except (TypeError, ValueError):
            return JsonResponse({'error': 'Dati messaggio non validi'}, status=400)

        messaggio_raw = data.get('messaggio', '')
        if not isinstance(messaggio_raw, str):
            return JsonResponse({'error': 'Dati messaggio non validi'}, status=400)
        messaggio_testo = messaggio_raw.strip()

        if not messaggio_testo:
            return JsonResponse({'error': 'Il messaggio non può essere vuoto'}, status=400)

        # SECURITY: limite lunghezza per prevenire abusi/DoS (allineato a chat_conversazione)
        MAX_MESSAGE_LENGTH = 2000
        if len(messaggio_testo) > MAX_MESSAGE_LENGTH:
            return JsonResponse({
                'error': f'Messaggio troppo lungo. Massimo {MAX_MESSAGE_LENGTH} caratteri.'
            }, status=400)

        annuncio = Annuncio.objects.select_related('utente').filter(
            id=annuncio_id,
            attivo=True,
        ).first()
        if not annuncio:
            return JsonResponse({'error': 'Annuncio non disponibile'}, status=404)

        # Il destinatario arriva dal browser e quindi non è attendibile. Deve
        # coincidere con il proprietario dell'annuncio indicato.
        if annuncio.utente_id != destinatario_id:
            return JsonResponse({
                'error': 'Il destinatario non corrisponde al proprietario dell’annuncio'
            }, status=400)

        destinatario = annuncio.utente

        if destinatario == request.user:
            return JsonResponse({'error': 'Non puoi inviare un messaggio a te stesso'}, status=400)

        conversazione, _ = get_or_create_private_conversation(
            request.user,
            destinatario,
        )

        # Crea il messaggio con riferimento all'annuncio
        messaggio_contenuto = f"Riguardo all'annuncio '{annuncio.titolo}':\n\n{messaggio_testo}"

        messaggio = Messaggio.objects.create(
            conversazione=conversazione,
            mittente=request.user,
            contenuto=messaggio_contenuto
        )

        # Aggiorna timestamp conversazione
        conversazione.ultimo_messaggio = timezone.now()
        conversazione.save()

        # Non creiamo più notifiche per i messaggi - il badge sulla chat è sufficiente

        return JsonResponse({
            'success': True,
            'conversazione_id': conversazione.id,
            'messaggio': 'Messaggio inviato con successo!'
        })

    except json.JSONDecodeError:
        return JsonResponse({'error': 'Dati JSON non validi'}, status=400)
    except Exception as exc:
        logger.error(
            'Announcement message failed sender_id=%s error_type=%s',
            request.user.id,
            type(exc).__name__,
        )
        return JsonResponse({'error': 'Errore del server'}, status=500)


# === SISTEMA PROPOSTE CATENE MVP ===

def _cancel_chain_proposal_locked(proposta, risposta, actor, *, state='annullata'):
    """Cancel this proposal under the cycle/proposal locks; keep chat/history."""
    risposta.risposta = 'non_interessato'
    risposta.data_risposta = timezone.now()
    risposta.save(update_fields=['risposta', 'data_risposta'])
    proposta.stato = state
    proposta.save(update_fields=['stato', 'data_ultimo_aggiornamento'])
    cycle_id = proposta.ciclo_id
    chat = Conversazione.objects.filter(
        tipo='gruppo', attiva=True, nome=f'Catena di scambio #{cycle_id}',
        catena_scambio_id=str(cycle_id), utenti=actor,
    ).order_by('pk').first()
    message = f'{actor.username} ha ritirato la partecipazione. La proposta di catena #{cycle_id} è stata annullata per tutti.'
    if chat:
        Messaggio.objects.create(conversazione=chat, mittente=actor, contenuto=message, is_sistema=True)
        Conversazione.objects.filter(pk=chat.pk).update(ultimo_messaggio=timezone.now())
    url = reverse('chat_conversazione', args=[chat.pk]) if chat else reverse('mie_proposte_catene')
    Notifica.objects.bulk_create([
        Notifica(utente=participant, tipo='proposta_rifiutata', titolo=f'Catena #{cycle_id} annullata',
                 messaggio=message, utente_collegato=actor, url_azione=url)
        for participant in proposta.get_utenti_coinvolti().exclude(pk=actor.pk)
    ])


@login_required
@require_POST
def ritira_interesse_catena(request, proposta_id):
    """Explicit, proposal-specific withdrawal from Le mie catene."""
    reference = get_object_or_404(PropostaCatena.objects.only('ciclo_id'), pk=proposta_id)
    with transaction.atomic():
        ciclo = get_object_or_404(CicloScambio.objects.select_for_update(), pk=reference.ciclo_id)
        if request.user.pk not in ciclo.users:
            raise Http404
        proposta = get_object_or_404(PropostaCatena.objects.select_for_update(), pk=proposta_id, ciclo=ciclo)
        risposta = get_object_or_404(RispostaProposta.objects.select_for_update(), proposta=proposta, utente=request.user)
        if (proposta.stato not in ACTIVE_CHAIN_PROPOSAL_STATES or risposta.risposta != 'interessato'
                or (proposta.stato == 'in_attesa' and proposta.data_scadenza and proposta.is_scaduta())):
            messages.info(request, 'Questa proposta non è più attiva oppure non risulti interessato.')
        else:
            _cancel_chain_proposal_locked(proposta, risposta, request.user)
            messages.success(request, 'Interesse ritirato. La proposta è stata annullata per tutti i partecipanti.')
    return redirect('mie_proposte_catene')


@login_required
@require_POST
def rinomina_catena(request, ciclo_id):
    ciclo = get_object_or_404(CicloScambio, pk=ciclo_id)
    if not isinstance(ciclo.users, list) or request.user.pk not in ciclo.users:
        raise Http404
    nome = ' '.join(request.POST.get('nome', '').split())
    chat_id = request.POST.get('chat_id', '')
    chat = None
    if chat_id.isascii() and chat_id.isdigit() and len(chat_id) < 19:
        chat = Conversazione.objects.filter(pk=int(chat_id), tipo='gruppo', attiva=True, utenti=request.user,
            nome=f'Catena di scambio #{ciclo.pk}', catena_scambio_id=str(ciclo.pk)).first()
    if len(nome) > 60:
        messages.error(request, 'Il nome può contenere al massimo 60 caratteri.')
    elif nome:
        NomeCatenaPersonale.objects.update_or_create(utente=request.user, ciclo=ciclo, defaults={'nome': nome})
        messages.success(request, 'Nome personale salvato. Lo vedi soltanto tu.')
    else:
        NomeCatenaPersonale.objects.filter(utente=request.user, ciclo=ciclo).delete()
        messages.success(request, 'Nome personale rimosso.')
    if chat:
        return redirect('chat_conversazione', conversazione_id=chat.pk)
    return redirect('mie_proposte_catene')


@login_required
@require_POST
def proponi_catena(request, ciclo_id):
    """Vista AJAX per proporre/annullare interesse a una catena di scambio (toggle)"""
    raw_selection = None
    payload = {}
    if request.content_type == 'application/json' and request.body:
        try:
            payload = json.loads(request.body)
        except (json.JSONDecodeError, UnicodeDecodeError):
            return JsonResponse({
                'success': False,
                'error': 'Dati della proposta non validi.',
            }, status=400)
        if not isinstance(payload, dict):
            return JsonResponse({
                'success': False,
                'error': 'Dati della proposta non validi.',
            }, status=400)
        raw_selection = payload.get('selezione_annunci')

    try:
        with transaction.atomic():
            # Tutte le modifiche a una proposta vengono serializzate sul ciclo.
            ciclo = get_object_or_404(
                CicloScambio.objects.select_for_update(),
                id=ciclo_id,
                valido=True,
            )

            if request.user.id not in ciclo.users:
                return JsonResponse({
                    'success': False,
                    'error': 'Non fai parte di questa catena'
                }, status=403)

            proposta = (
                PropostaCatena.objects.select_for_update()
                .filter(ciclo=ciclo).filter(
                    Q(stato='tutti_interessati') | Q(stato='in_attesa', data_scadenza__gt=timezone.now())
                )
                .first()
            )

            withdraw = payload.get('ritira_interesse') is True
            if withdraw and (not proposta or str(payload.get('proposta_id')) != str(proposta.pk)):
                return JsonResponse({'success': False, 'error': 'La proposta non è più quella che stai visualizzando. Aggiorna la pagina.'}, status=409)

            if not proposta:
                try:
                    selection = normalize_chain_selection(
                        ciclo,
                        raw_selection=raw_selection,
                        require_equal=payload.get('alla_pari') is True,
                    )
                except ChainSelectionError as exc:
                    return JsonResponse({
                        'success': False,
                        'error': str(exc),
                        'requires_selection': exc.requires_selection,
                    }, status=409 if exc.requires_selection else 400)

                proposta = PropostaCatena.objects.create(
                    ciclo=ciclo,
                    iniziatore=request.user,
                    selezione_annunci=selection,
                )
                utenti_coinvolti = list(
                    User.objects.filter(id__in=ciclo.users).order_by('id')
                )
                for utente in utenti_coinvolti:
                    RispostaProposta.objects.create(
                        proposta=proposta,
                        utente=utente,
                        risposta=(
                            'interessato'
                            if utente == request.user
                            else 'in_attesa'
                        ),
                    )

                from .notifications import notifica_proposta_catena
                altri_utenti = [
                    utente for utente in utenti_coinvolti
                    if utente.pk != request.user.pk
                ]
                for utente in altri_utenti:
                    notifica_proposta_catena(utente, proposta, request.user)

                return JsonResponse({
                    'success': True,
                    'action': 'added',
                    'message': f'Proposta inviata a {len(altri_utenti)} utenti!',
                    'proposta_id': proposta.id,
                    'count_interessati': 1,
                    'count_totale': len(ciclo.users),
                    'selezione_annunci': proposta.selezione_annunci,
                    'proposal_active': True,
                })

            risposta_obj = (
                RispostaProposta.objects.select_for_update()
                .filter(proposta=proposta, utente=request.user)
                .first()
            )

            if risposta_obj and risposta_obj.risposta == 'interessato':
                if not withdraw:
                    return JsonResponse({'success': False, 'requires_withdrawal_confirmation': True,
                        'proposta_id': proposta.pk, 'error': 'Conferma il ritiro dell’interesse.'}, status=409)
                _cancel_chain_proposal_locked(proposta, risposta_obj, request.user)

                return JsonResponse({
                    'success': True,
                    'action': 'removed',
                    'message': 'Proposta annullata per tutti',
                    'count_interessati': 0,
                    'count_totale': proposta.get_count_totale(),
                    'selezione_annunci': proposta.selezione_annunci,
                    'proposal_active': False,
                })

            if withdraw:
                return JsonResponse({'success': False, 'error': 'Non risulti più interessato a questa proposta.'}, status=409)

            if payload.get('alla_pari') is True:
                try:
                    normalize_chain_selection(ciclo, proposta.selezione_annunci or None, require_equal=True)
                except ChainSelectionError as exc:
                    return JsonResponse({'success': False, 'error': str(exc)}, status=400)

            # Prima di accettare una proposta già esistente, ricontrolla che
            # la combinazione scelta sia ancora presente nel ciclo e che gli
            # annunci siano attivi/non scaduti. Le proposte legacy senza una
            # selezione salvata mantengono il vecchio comportamento.
            if proposta.selezione_annunci:
                try:
                    normalize_chain_selection(
                        ciclo,
                        raw_selection=proposta.selezione_annunci,
                    )
                except ChainSelectionError:
                    proposta.stato = 'annullata'
                    proposta.save(update_fields=[
                        'stato',
                        'data_ultimo_aggiornamento',
                    ])
                    return JsonResponse({
                        'success': False,
                        'error': (
                            'La combinazione proposta non è più disponibile. '
                            'La proposta è stata annullata; aggiorna le catene.'
                        ),
                        'proposal_active': False,
                    }, status=409)

            if risposta_obj:
                risposta_obj.risposta = 'interessato'
                risposta_obj.data_risposta = timezone.now()
                risposta_obj.save(update_fields=['risposta', 'data_risposta'])
            else:
                RispostaProposta.objects.create(
                    proposta=proposta,
                    utente=request.user,
                    risposta='interessato',
                    data_risposta=timezone.now(),
                )

            count_interessati = proposta.get_count_interessati()
            count_totale = proposta.get_count_totale()
            tutti_interessati = count_interessati == count_totale
            conversazione = None

            if tutti_interessati:
                stato_cambiato = proposta.stato != 'tutti_interessati'
                if stato_cambiato:
                    proposta.stato = 'tutti_interessati'
                    proposta.save(update_fields=[
                        'stato',
                        'data_ultimo_aggiornamento',
                    ])

                conversazione, _, utenti_coinvolti = (
                    get_or_create_cycle_group_conversation(ciclo, request.user)
                )
                if stato_cambiato:
                    from .notifications import notifica_tutti_interessati
                    for utente in utenti_coinvolti:
                        notifica_tutti_interessati(utente, proposta)

            response_data = {
                'success': True,
                'action': 'added',
                'message': 'Interesse confermato!',
                'count_interessati': count_interessati,
                'count_totale': count_totale,
                'tutti_interessati': tutti_interessati,
                'selezione_annunci': proposta.selezione_annunci,
                'proposal_active': True,
                'proposta_id': proposta.pk,
            }
            if conversazione:
                response_data.update({
                    'chat_creata': True,
                    'chat_id': conversazione.id,
                    'redirect_url': reverse('lista_messaggi'),
                })
            return JsonResponse(response_data)

    except Http404:
        raise
    except Exception:
        logger.exception("Errore nella proposta per il ciclo %s", ciclo_id)
        return JsonResponse({
            'success': False,
            'error': 'Errore del server. Riprova più tardi.'
        }, status=500)


@login_required
@require_POST  
def rispondi_proposta_catena(request, proposta_id):
    """Vista AJAX per rispondere a una proposta di catena (MVP)"""
    azione = request.POST.get('azione')
    if azione not in {'interessato', 'non_interessato'}:
        return JsonResponse({
            'success': False,
            'error': 'Azione non valida'
        }, status=400)

    try:
        proposta_riferimento = get_object_or_404(
            PropostaCatena.objects.only('id', 'ciclo_id'),
            id=proposta_id,
        )

        with transaction.atomic():
            ciclo = get_object_or_404(
                CicloScambio.objects.select_for_update(),
                id=proposta_riferimento.ciclo_id,
            )
            proposta = get_object_or_404(
                PropostaCatena.objects.select_for_update(),
                id=proposta_id,
                ciclo=ciclo,
            )
            risposta_obj = get_object_or_404(
                RispostaProposta.objects.select_for_update(),
                proposta=proposta,
                utente=request.user,
            )

            if proposta.stato not in ACTIVE_CHAIN_PROPOSAL_STATES or (
                proposta.stato == 'in_attesa' and proposta.data_scadenza and proposta.is_scaduta()
            ):
                return JsonResponse({'success': False, 'error': 'Questa proposta non è più attiva.'}, status=409)

            risposta_cambiata = risposta_obj.risposta != azione
            if risposta_cambiata:
                risposta_obj.risposta = azione
                risposta_obj.data_risposta = timezone.now()
                risposta_obj.save(update_fields=['risposta', 'data_risposta'])

            if azione == 'interessato':
                count_interessati = proposta.get_count_interessati()
                count_totale = proposta.get_count_totale()
                tutti_interessati = count_interessati == count_totale
                stato_cambiato = (
                    tutti_interessati
                    and proposta.stato != 'tutti_interessati'
                )

                if stato_cambiato:
                    proposta.stato = 'tutti_interessati'
                    proposta.save(update_fields=[
                        'stato',
                        'data_ultimo_aggiornamento',
                    ])

                if tutti_interessati:
                    get_or_create_cycle_group_conversation(ciclo, request.user)
                    if stato_cambiato:
                        from .notifications import notifica_tutti_interessati
                        for utente in proposta.get_utenti_coinvolti():
                            notifica_tutti_interessati(utente, proposta)
                    message = (
                        '🎉 Tutti sono interessati! '
                        'Contattatevi per organizzare lo scambio.'
                    )
                else:
                    message = 'Hai confermato il tuo interesse!'
                    if risposta_cambiata:
                        from .notifications import notifica_risposta_proposta
                        utenti = proposta.get_utenti_coinvolti().exclude(
                            id=request.user.id
                        )
                        for utente in utenti:
                            notifica_risposta_proposta(
                                utente,
                                proposta,
                                request.user,
                                True,
                            )
            else:
                count_interessati = proposta.get_count_interessati()
                count_totale = proposta.get_count_totale()
                message = 'Proposta rifiutata'
                if risposta_cambiata:
                    _cancel_chain_proposal_locked(proposta, risposta_obj, request.user, state='rifiutata')

            return JsonResponse({
                'success': True,
                'message': message,
                'stato': proposta.stato,
                'count_interessati': count_interessati,
                'count_totale': count_totale,
            })

    except Http404:
        raise
    except Exception:
        logger.exception("Errore nella risposta alla proposta %s", proposta_id)
        return JsonResponse({
            'success': False,
            'error': 'Errore del server. Riprova più tardi.'
        }, status=500)


@login_required
@require_POST
def conferma_completamento_catena(request, ciclo_id):
    """
    Un partecipante conferma che lo scambio della catena è andato a buon fine.
    Disponibile solo dopo che tutti hanno messo 'mi interessa' (proposta in stato
    'tutti_interessati'). Quando TUTTI confermano, la proposta diventa
    'completata' e si sbloccano le valutazioni reciproche.
    """
    from .models import ConfermaCompletamento, Conversazione, Messaggio

    # Conversazione di gruppo collegata (per il redirect di ritorno)
    conversazione = Conversazione.objects.filter(
        tipo='gruppo', catena_scambio_id=str(ciclo_id)
    ).first()

    def _back():
        if conversazione:
            return redirect('chat_conversazione', conversazione_id=conversazione.id)
        return redirect('lista_messaggi')

    with transaction.atomic():
        # Il ciclo e la proposta vengono bloccati nello stesso ordine usato
        # dagli altri endpoint delle catene. Solo l'ultima conferma effettua
        # la transizione e crea il messaggio di sistema.
        ciclo = get_object_or_404(
            CicloScambio.objects.select_for_update(),
            id=ciclo_id,
        )

        if request.user.id not in ciclo.users:
            messages.error(request, 'Non fai parte di questa catena.')
            return _back()

        proposta = (
            PropostaCatena.objects.select_for_update()
            .filter(
                ciclo=ciclo,
                stato__in=['tutti_interessati', 'completata'],
            )
            .order_by('-data_creazione')
            .first()
        )
        if not proposta:
            messages.error(request, 'Puoi confermare il completamento solo quando tutti i partecipanti sono interessati alla catena.')
            return _back()

        _, created = ConfermaCompletamento.objects.get_or_create(
            proposta=proposta,
            utente=request.user,
        )
        if not created:
            messages.info(request, 'Avevi già confermato il completamento.')
            return _back()

        completata_ora = proposta.check_tutti_confermato()
        if completata_ora:
            if conversazione:
                Messaggio.objects.create(
                    conversazione=conversazione,
                    mittente=request.user,
                    contenuto="✅ Tutti i partecipanti hanno confermato il completamento dello scambio! Ora potete lasciarvi una valutazione.",
                    is_sistema=True,
                )

    if completata_ora:
        messages.success(request, '✅ Scambio completato da tutti! Ora puoi valutare gli altri partecipanti.')
    else:
        messages.success(request, 'Hai confermato il completamento dello scambio. In attesa degli altri partecipanti.')

    return _back()


@login_required
@require_POST
def valuta_scambio(request, proposta_id, valutato_id):
    """
    Lascia (o aggiorna) una valutazione a un altro partecipante della catena,
    su 3 criteri da 1 a 5. Disponibile solo dopo che la catena è 'completata'.
    """
    from .models import ValutazioneScambio, Conversazione

    proposta = get_object_or_404(PropostaCatena, id=proposta_id)
    ciclo = proposta.ciclo

    conversazione = Conversazione.objects.filter(
        tipo='gruppo', catena_scambio_id=str(ciclo.id)
    ).first()

    def _back():
        if conversazione:
            return redirect('chat_conversazione', conversazione_id=conversazione.id)
        return redirect('lista_messaggi')

    # Solo a catena completata e solo per i partecipanti
    if not proposta.is_completata:
        messages.error(request, 'Puoi lasciare una valutazione solo dopo che tutti hanno confermato il completamento.')
        return _back()
    if request.user.id not in ciclo.users:
        messages.error(request, 'Non fai parte di questa catena.')
        return _back()
    if valutato_id == request.user.id or valutato_id not in ciclo.users:
        messages.error(request, 'Destinatario della valutazione non valido.')
        return _back()

    valutato = get_object_or_404(User, id=valutato_id)

    # Parsing e validazione punteggi (1-5)
    try:
        descrizione = int(request.POST.get('descrizione_oggetto'))
        comunicazione = int(request.POST.get('comunicazione'))
        velocita = int(request.POST.get('velocita_risposta'))
    except (TypeError, ValueError):
        messages.error(request, 'Punteggi non validi.')
        return _back()

    if any(v < 1 or v > 5 for v in (descrizione, comunicazione, velocita)):
        messages.error(request, 'I punteggi devono essere compresi tra 1 e 5.')
        return _back()

    commento = (request.POST.get('commento') or '').strip()[:1000]

    ValutazioneScambio.objects.update_or_create(
        proposta=proposta, valutatore=request.user, valutato=valutato,
        defaults={
            'descrizione_oggetto': descrizione,
            'comunicazione': comunicazione,
            'velocita_risposta': velocita,
            'commento': commento,
        }
    )
    messages.success(request, f'Valutazione per {valutato.username} salvata. Grazie!')
    return _back()


@login_required
@never_cache
@require_http_methods(['GET'])
def stato_proposta_catena(request, ciclo_id):
    """Restituisce lo stato solo ai partecipanti della catena."""
    ciclo = get_object_or_404(CicloScambio, id=ciclo_id, valido=True)

    # SECURITY: lo stato della proposta contiene nomi utente, conteggi e date.
    # Il semplice possesso dell'ID del ciclo non deve renderlo visibile a un
    # utente estraneo. Rispondiamo con 404 per non confermare nemmeno
    # l'esistenza di una catena privata.
    if request.user.id not in ciclo.users:
        raise Http404

    try:
        # Cerca proposta per questa catena (solo NON scadute)
        proposta = PropostaCatena.objects.filter(ciclo=ciclo).filter(
            Q(stato='tutti_interessati') | Q(stato='in_attesa', data_scadenza__gt=timezone.now())
        ).first()

        if not proposta:
            return JsonResponse({
                'has_proposta': False
            })
        
        # Ottieni la risposta dell'utente corrente
        mia_risposta = None
        try:
            risposta_obj = RispostaProposta.objects.get(
                proposta=proposta,
                utente=request.user
            )
            mia_risposta = risposta_obj.risposta
        except RispostaProposta.DoesNotExist:
            pass
        
        return JsonResponse({
            'has_proposta': True,
            'proposta_id': proposta.id,
            'iniziatore': proposta.iniziatore.username,
            'stato': proposta.stato,
            'count_interessati': proposta.get_count_interessati(),
            'count_totale': proposta.get_count_totale(),
            'mia_risposta': mia_risposta,
            'giorni_scadenza': proposta.giorni_alla_scadenza() if proposta.stato == 'in_attesa' and proposta.data_scadenza else None,
            'data_scadenza': proposta.data_scadenza.isoformat() if proposta.stato == 'in_attesa' and proposta.data_scadenza else None,
            'selezione_annunci': proposta.selezione_annunci,
        })

    except Exception:
        logger.exception(
            "Errore nel recupero dello stato della proposta ciclo_id=%s",
            ciclo_id,
        )
        return JsonResponse({
            'success': False,
            'error': 'Errore del server. Riprova più tardi.'
        }, status=500)


def _phone_chain_order(rows, user_id):
    """Keep the viewer first, then follow each offered object to its receiver."""
    remaining = list(rows)
    start = next((row for row in remaining if row['user'].pk == user_id), None)
    if start is None:
        return remaining
    remaining.remove(start)
    ordered = [start]
    while remaining:
        offered = ordered[-1]['offered_ad']
        incoming = next(
            (row for row in remaining if offered and row['received_ad'] and row['received_ad'].pk == offered.pk),
            remaining[0],
        )
        ordered.append(incoming)
        remaining.remove(incoming)
    return ordered


@login_required
def mie_proposte_catene(request):
    """
    Mostra tutte le catene a cui l'utente ha mostrato interesse
    con lo stato di avanzamento dei partecipanti
    """
    if request.GET.get('tab') == 'nascoste':
        return render(request, 'scambi/mie_proposte_catene.html', _hidden_chains_context(request))

    # Trova tutte le risposte dell'utente dove ha mostrato interesse
    mie_risposte = RispostaProposta.objects.filter(
        utente=request.user,
        risposta__in=['interessato', 'in_attesa']
    ).select_related('proposta', 'proposta__ciclo', 'proposta__iniziatore')
    mie_risposte = list(mie_risposte)
    nomi_personali = dict(NomeCatenaPersonale.objects.filter(
        utente=request.user, ciclo_id__in={row.proposta.ciclo_id for row in mie_risposte},
    ).values_list('ciclo_id', 'nome'))
    chat_ids = {}
    for chat_id, cycle_id in Conversazione.objects.filter(
        utenti=request.user, tipo='gruppo', attiva=True,
        catena_scambio_id__in={str(row.proposta.ciclo_id) for row in mie_risposte},
    ).order_by('pk').values_list('pk', 'catena_scambio_id'):
        chat_ids.setdefault(cycle_id, chat_id)
    from .models import ConfermaCompletamento
    from django.db.models import Count
    confirmations = {
        row['proposta_id']: (row['total'], bool(row['mine']))
        for row in ConfermaCompletamento.objects.filter(
            proposta_id__in={row.proposta_id for row in mie_risposte},
        ).values('proposta_id').annotate(
            total=Count('pk'), mine=Count('pk', filter=Q(utente=request.user))
        )
    }

    # Raggruppa per proposta/ciclo
    catene_info = []
    for risposta in mie_risposte:
        proposta = risposta.proposta
        ciclo = proposta.ciclo

        # Salta proposte annullate o rifiutate
        if proposta.stato in ['annullata', 'rifiutata']:
            continue

        # Salta proposte scadute
        scaduta = bool(proposta.data_scadenza and proposta.is_scaduta())
        if scaduta and proposta.stato not in ('tutti_interessati', 'completata'):
            continue

        # Calcola stato avanzamento
        count_interessati = proposta.get_count_interessati()
        count_totale = proposta.get_count_totale()
        percentuale = int((count_interessati / count_totale) * 100) if count_totale > 0 else 0

        # Determina lo stato testuale
        if proposta.stato == 'confermata':
            stato_display = 'Confermata'
            stato_class = 'success'
        elif proposta.stato == 'in_attesa':
            if count_interessati == count_totale:
                stato_display = 'Tutti interessati!'
                stato_class = 'success'
            else:
                stato_display = f'In attesa ({count_interessati}/{count_totale})'
                stato_class = 'warning'
        else:
            stato_display = proposta.stato.title()
            stato_class = 'secondary'

        # Ottieni gli scambi dal campo dettagli del ciclo e costruisci il formato atteso dal template
        exchanges = proposal_exchange_rows(proposta)
        if exchanges is None:
            exchanges = []
        if not proposta.selezione_annunci and ciclo and ciclo.dettagli and 'scambi' in ciclo.dettagli:
            from django.contrib.auth.models import User

            for scambio in ciclo.dettagli['scambi']:
                da_user_id = scambio.get('da_user')
                a_user_id = scambio.get('a_user')

                # Ottieni gli utenti
                try:
                    giver = User.objects.get(id=da_user_id)
                    receiver = User.objects.get(id=a_user_id)
                except User.DoesNotExist:
                    continue

                # Processa ogni oggetto scambiato
                for oggetto in scambio.get('oggetti', []):
                    offerto_data = oggetto.get('offerto', {})
                    richiesto_data = oggetto.get('richiesto', {})

                    # Ottieni gli annunci
                    try:
                        giving_ad = Annuncio.objects.get(id=offerto_data.get('id'))
                        receiving_ad = Annuncio.objects.get(id=richiesto_data.get('id'))

                        # Crea l'oggetto exchange nel formato atteso dal template
                        exchange = type('Exchange', (), {
                            'giver': giver,
                            'receiver': receiver,
                            'giving_ad': giving_ad,
                            'receiving_ad': receiving_ad,
                        })()
                        exchanges.append(exchange)
                    except Annuncio.DoesNotExist:
                        continue

        # La pagina "Le mie catene" è centrata sui partecipanti, non sulle
        # singole frecce: per ogni utente mostra ciò che offre e ciò che riceve
        # dallo scambio entrante precedente nel ciclo.
        def exchange_value(exchange, key):
            return exchange.get(key) if isinstance(exchange, dict) else getattr(exchange, key, None)

        incoming_by_user = {
            exchange_value(exchange, 'receiver').id: exchange
            for exchange in exchanges
            if exchange_value(exchange, 'receiver')
        }
        participant_rows = []
        for exchange in exchanges:
            participant = exchange_value(exchange, 'giver')
            if not participant:
                continue
            incoming = incoming_by_user.get(participant.id)
            if not incoming:
                continue
            participant_rows.append({
                'user': participant,
                'offered_ad': exchange_value(exchange, 'giving_ad'),
                'received_ad': exchange_value(incoming, 'giving_ad'),
                'requested_ad': exchange_value(incoming, 'receiving_ad'),
            })

        phone_state = {'completata': 'closed', 'tutti_interessati': 'active', 'confermata': 'active'}.get(proposta.stato, 'pending')
        phone_confirmations, phone_confirmed = confirmations.get(proposta.id, (0, False))
        catene_info.append({
            'proposta': proposta,
            'ciclo': ciclo,
            'nome_personale': nomi_personali.get(ciclo.pk, ''),
            'puo_ritirare': (
                risposta.risposta == 'interessato' and proposta.stato in ACTIVE_CHAIN_PROPOSAL_STATES
                and (proposta.stato == 'tutti_interessati' or not scaduta)
            ),
            'exchanges': exchanges,
            'participant_rows': participant_rows,
            'phone_rows': _phone_chain_order(participant_rows, request.user.pk),
            'phone_me': next((row for row in participant_rows if row['user'] == request.user), None),
            'phone_state': phone_state,
            'phone_state_label': {'closed': 'Conclusa', 'active': 'In corso', 'pending': 'In attesa'}[phone_state],
            'phone_chat_id': chat_ids.get(str(ciclo.id)),
            'phone_confirmations': phone_confirmations,
            'phone_confirmed': phone_confirmed,
            'phone_history_only': scaduta,
            'mia_risposta': risposta.risposta,
            'count_interessati': count_interessati,
            'count_totale': count_totale,
            'percentuale': percentuale,
            'stato_display': stato_display,
            'stato_class': stato_class,
            'giorni_scadenza': proposta.giorni_alla_scadenza() if proposta.stato == 'in_attesa' and proposta.data_scadenza else None,
            'stato_ordinamento': 0 if proposta.stato == 'tutti_interessati' else (1 if proposta.stato == 'in_attesa' else 2)
        })

    # Ordina per stato (tutti_interessati, in_attesa, altro) e poi per data creazione
    catene_info.sort(key=lambda x: (x['stato_ordinamento'], -x['proposta'].data_creazione.timestamp()))
    phone_catene_info = catene_info
    catene_info = [row for row in phone_catene_info if not row['phone_history_only'] or row['phone_state'] == 'active']

    # Raggruppa per numero di partecipanti (per il layout con poligoni)
    catene_2 = [c for c in catene_info if c['count_totale'] == 2]
    catene_3 = [c for c in catene_info if c['count_totale'] == 3]
    catene_4 = [c for c in catene_info if c['count_totale'] == 4]
    catene_5 = [c for c in catene_info if c['count_totale'] == 5]
    catene_6 = [c for c in catene_info if c['count_totale'] == 6]

    context = {
        'chains_tab': 'seguite',
        'catene_info': catene_info,
        'phone_catene_info': phone_catene_info,
        'catene_2': catene_2,
        'catene_3': catene_3,
        'catene_4': catene_4,
        'catene_5': catene_5,
        'catene_6': catene_6,
        'total_catene': len(catene_info),
    }

    return render(request, 'scambi/mie_proposte_catene.html', context)


# === PIANI ACCOUNT ===

def pricing(request):
    """Mostra il piano gratuito attualmente disponibile."""
    return render(request, 'scambi/pricing.html', {'limite_annunci': UserProfile.MAX_ANNUNCI_ATTIVI_PER_TIPO})


def regolamento(request):
    """Pagina del regolamento e linee guida"""
    from datetime import date
    return render(request, 'scambi/regolamento.html', {
        'today': date.today()
    })


def come_funziona(request):
    """Pagina informativa su come funziona l'algoritmo e ottimizzazione ricerche"""
    return render(request, 'scambi/come_funziona.html')


def premium_unavailable(request):
    """Compatibilità per i vecchi URL Premium, senza modificare l'account."""
    messages.info(
        request,
        'Il piano Premium non è attualmente disponibile. Il tuo account resta invariato.'
    )
    return redirect('pricing')

# ======================
# WEBHOOK CLOUDINARY MODERATION
# ======================

from django.views.decorators.csrf import csrf_exempt
from django.http import JsonResponse, HttpResponse
from .moderation import (
    apply_cloudinary_moderation_result,
    get_announcement_by_cloudinary_public_id,
)
import json

@csrf_exempt
def cloudinary_moderation_webhook(request):
    """
    Webhook per ricevere risultati di moderazione da Cloudinary
    Chiamato automaticamente da Cloudinary quando completa l'analisi
    """
    if request.method != 'POST':
        return HttpResponse(status=405)  # Method not allowed

    # SECURITY: verifica firma Cloudinary + anti-replay attack.
    # Usiamo verify_notification_signature dell'SDK Cloudinary che implementa
    # la spec ufficiale (sha1 di body+timestamp+api_secret, NON HMAC) e
    # rifiuta richieste più vecchie di valid_for secondi.
    signature = request.META.get('HTTP_X_CLD_SIGNATURE')
    timestamp_raw = request.META.get('HTTP_X_CLD_TIMESTAMP')
    if not signature or not timestamp_raw:
        logger.warning("Cloudinary webhook missing signature or timestamp")
        return HttpResponse(status=401)

    try:
        timestamp = int(timestamp_raw)
    except (ValueError, TypeError):
        logger.warning("Cloudinary webhook has invalid timestamp")
        return HttpResponse(status=400)

    import cloudinary
    from cloudinary.utils import verify_notification_signature
    if not cloudinary.config().api_secret:
        logger.error("Cloudinary API secret is not configured")
        return HttpResponse(status=500)

    try:
        # valid_for=300s (5 min): rifiuta richieste vecchie/replay attack.
        # Cloudinary di default consente 2 ore, ma per webhook real-time
        # 5 minuti sono ampi e bloccano replay più aggressivamente.
        body_str = request.body.decode('utf-8')
        is_valid = verify_notification_signature(
            body=body_str,
            timestamp=timestamp,
            signature=signature,
            valid_for=300,
        )
    except Exception as exc:
        logger.error(
            "Cloudinary webhook signature validation failed error_type=%s",
            type(exc).__name__,
        )
        return HttpResponse(status=400)

    if not is_valid:
        logger.warning("Cloudinary webhook signature rejected")
        return HttpResponse(status=403)

    try:
        # Parse il payload JSON
        payload = json.loads(request.body)

        logger.info("Cloudinary moderation webhook received")

        # Estrai informazioni necessarie
        public_id = payload.get('public_id')
        if not isinstance(public_id, str) or not public_id:
            logger.warning("Cloudinary moderation webhook has invalid public_id")
            return JsonResponse({'error': 'public_id invalid'}, status=400)

        try:
            annuncio = get_announcement_by_cloudinary_public_id(public_id)
        except ValueError:
            logger.warning("Cloudinary moderation webhook has invalid public_id")
            return JsonResponse({'error': 'public_id invalid'}, status=400)
        except Annuncio.DoesNotExist:
            logger.warning("Cloudinary moderation asset not mapped to an announcement")
            return JsonResponse({'error': 'annuncio not found'}, status=404)
        except Annuncio.MultipleObjectsReturned:
            logger.error("Cloudinary moderation asset maps to multiple announcements")
            return JsonResponse({'error': 'ambiguous asset mapping'}, status=409)

        # Ricontrolla l'immagine sotto lock: un webhook arrivato in ritardo non
        # deve moderare una nuova immagine caricata dopo la prima ricerca.
        annuncio_aggiornato = apply_cloudinary_moderation_result(
            annuncio.pk,
            public_id,
            payload,
        )
        if annuncio_aggiornato is None:
            logger.info(
                "Cloudinary moderation ignored for replaced asset annuncio_id=%s",
                annuncio.pk,
            )
            return JsonResponse({'status': 'ignored', 'reason': 'asset replaced'})

        logger.info(
            "Cloudinary moderation processed annuncio_id=%s",
            annuncio_aggiornato.id,
        )
        return JsonResponse({
            'status': 'success',
            'annuncio_id': annuncio_aggiornato.id,
            'moderation_status': annuncio_aggiornato.moderation_status
        })

    except json.JSONDecodeError:
        logger.warning("Cloudinary moderation webhook contains invalid JSON")
        return JsonResponse({'error': 'invalid JSON'}, status=400)
    except Exception as exc:
        logger.error(
            "Cloudinary moderation webhook failed error_type=%s",
            type(exc).__name__,
        )
        return JsonResponse({'error': 'Errore del server. Riprova più tardi.'}, status=500)


# ============================================================
# MODERAZIONE MANUALE
# ============================================================

MODERATION_LINK_MAX_AGE = 24 * 60 * 60


def _get_announcement_from_moderation_token(token, action):
    """Valida un token di moderazione e restituisce il relativo annuncio."""
    from django.core.signing import BadSignature, TimestampSigner

    signer = TimestampSigner(salt=f'moderation-{action}')
    unsigned = signer.unsign(token, max_age=MODERATION_LINK_MAX_AGE)
    prefix = f'{action}_'
    announcement_id = unsigned[len(prefix):] if unsigned.startswith(prefix) else ''

    if not announcement_id.isdecimal():
        raise BadSignature('Token non valido')

    return Annuncio.objects.select_related('utente', 'categoria').get(
        id=int(announcement_id),
    )


def _moderation_error_response(request, message, status):
    messages.error(request, f'❌ {message}')
    return render(
        request,
        'scambi/moderazione_result.html',
        {'error': message},
        status=status,
    )


@never_cache
@require_http_methods(['GET', 'POST'])
def moderazione_approve(request, token):
    """
    Mostra la conferma via GET e approva soltanto via POST protetto da CSRF.
    """
    from django.core.signing import BadSignature, SignatureExpired
    from .moderation import approve_announcement

    try:
        annuncio = _get_announcement_from_moderation_token(token, 'approve')

        if request.method == 'GET':
            if annuncio.moderation_status == 'rejected':
                return render(request, 'scambi/moderazione_result.html', {
                    'action': 'bloccato',
                    'annuncio': annuncio,
                })
            if annuncio.moderation_status == 'approved':
                return render(request, 'scambi/moderazione_result.html', {
                    'action': 'approvato',
                    'annuncio': annuncio,
                    'already_processed': True,
                })
            return render(request, 'scambi/moderazione_result.html', {
                'confirmation_action': 'approve',
                'annuncio': annuncio,
            })

        decision = approve_announcement(annuncio.id, notify_user=True)
        annuncio = decision.annuncio

        if decision.blocked:
            messages.warning(
                request,
                f'L\'annuncio "{annuncio.titolo}" è già stato rifiutato. '
                'Può essere riapprovato soltanto dal pannello di amministrazione.',
            )
            action = 'bloccato'
        elif not decision.changed:
            messages.info(request, f'L\'annuncio "{annuncio.titolo}" era già stato approvato.')
            action = 'approvato'
        else:
            messages.success(request, f'✅ Annuncio "{annuncio.titolo}" approvato con successo!')
            logger.info("Announcement approved via email annuncio_id=%s", annuncio.id)
            action = 'approvato'

        return render(request, 'scambi/moderazione_result.html', {
            'action': action,
            'annuncio': annuncio,
            'already_processed': not decision.changed,
        })

    except SignatureExpired:
        return _moderation_error_response(request, 'Link scaduto (24h)', 410)
    except BadSignature:
        return _moderation_error_response(request, 'Link non valido', 400)
    except Annuncio.DoesNotExist:
        return _moderation_error_response(request, 'Annuncio non trovato', 404)
    except Exception as exc:
        logger.error(
            "Email moderation approval failed error_type=%s",
            type(exc).__name__,
        )
        return _moderation_error_response(
            request,
            'Errore del server. Riprova più tardi.',
            500,
        )


@never_cache
@require_http_methods(['GET', 'POST'])
def moderazione_reject(request, token):
    """
    Mostra la conferma via GET e rifiuta soltanto via POST protetto da CSRF.
    """
    from django.core.signing import BadSignature, SignatureExpired
    from .moderation import reject_announcement

    try:
        annuncio = _get_announcement_from_moderation_token(token, 'reject')

        if request.method == 'GET':
            if annuncio.moderation_status == 'rejected':
                return render(request, 'scambi/moderazione_result.html', {
                    'action': 'rifiutato',
                    'annuncio': annuncio,
                    'already_processed': True,
                    'strike_applied': False,
                })
            return render(request, 'scambi/moderazione_result.html', {
                'confirmation_action': 'reject',
                'annuncio': annuncio,
            })

        decision = reject_announcement(annuncio.id)
        annuncio = decision.annuncio

        if not decision.changed:
            messages.info(request, f'L\'annuncio "{annuncio.titolo}" era già stato rifiutato.')
        else:
            messages.success(
                request,
                f'❌ Annuncio "{annuncio.titolo}" rifiutato. '
                f'Strike {decision.strike_count}/3 applicato a '
                f'{annuncio.utente.username}.',
            )
            logger.info(
                "Announcement rejected via email annuncio_id=%s strike_count=%s",
                annuncio.id,
                decision.strike_count,
            )

        return render(request, 'scambi/moderazione_result.html', {
            'action': 'rifiutato',
            'annuncio': annuncio,
            'already_processed': not decision.changed,
            'strike_applied': decision.strike_applied,
            'strike_count': decision.strike_count,
        })

    except SignatureExpired:
        return _moderation_error_response(request, 'Link scaduto (24h)', 410)
    except BadSignature:
        return _moderation_error_response(request, 'Link non valido', 400)
    except Annuncio.DoesNotExist:
        return _moderation_error_response(request, 'Annuncio non trovato', 404)
    except Exception as exc:
        logger.error(
            "Email moderation rejection failed error_type=%s",
            type(exc).__name__,
        )
        return _moderation_error_response(
            request,
            'Errore del server. Riprova più tardi.',
            500,
        )


# ==================== PAGINE INFORMATIVE ====================

def chi_siamo(request):
    """Pagina Chi Siamo"""
    return render(request, 'scambi/chi_siamo.html')

def contatti(request):
    """Pagina Contatti"""
    return render(request, 'scambi/contatti.html')

def faq(request):
    """Pagina FAQ - Domande Frequenti"""
    from .info_content import faq_sections
    return render(request, 'scambi/faq.html', {'faq_sections': faq_sections()})

def guida_catene_scambio(request):
    """Guida alle Catene di Scambio"""
    return render(request, 'scambi/guida_catene_scambio.html')

def guida_annunci(request):
    """Guida Come Creare un Buon Annuncio"""
    return render(request, 'scambi/guida_annunci.html')

def consigli_scambi_sicuri(request):
    """Consigli per Scambi Sicuri"""
    return render(request, 'scambi/consigli_scambi_sicuri.html')

def sistema_moderazione(request):
    """Informazioni sul Sistema di Moderazione"""
    return render(request, 'scambi/sistema_moderazione.html')


# ==================== PAGINE LEGALI ====================

def termini_condizioni(request):
    """Termini e Condizioni d'Uso"""
    return render(request, 'scambi/termini_condizioni.html')

def privacy_policy(request):
    """Informativa sulla Privacy"""
    return render(request, 'scambi/privacy_policy.html')

def cookie_policy(request):
    """Cookie Policy"""
    return render(request, 'scambi/cookie_policy.html')

def note_legali(request):
    """Note Legali"""
    return render(request, 'scambi/note_legali.html')


# === NEWSLETTER UNSUBSCRIBE ===

def newsletter_unsubscribe(request, token):
    """
    Gestisce la disiscrizione dalla newsletter tramite token firmato
    URL: /newsletter/unsubscribe/<token>/
    """
    from django.core.signing import Signer, BadSignature
    from django.contrib.auth.models import User
    from .models import UserProfile
    from django.shortcuts import render, redirect

    try:
        # Verifica il token
        signer = Signer()
        user_id = signer.unsign(token)

        # Trova l'utente
        user = User.objects.get(id=user_id)
        profile = user.userprofile

        # Disabilita newsletter
        profile.newsletter_enabled = False
        profile.save()

        return render(request, 'scambi/newsletter_unsubscribe_success.html', {
            'user': user,
        })

    except (BadSignature, User.DoesNotExist, UserProfile.DoesNotExist):
        return render(request, 'scambi/newsletter_unsubscribe_error.html', {
            'error': 'Link non valido o scaduto'
        })
