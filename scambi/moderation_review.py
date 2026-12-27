"""Staff-only manual moderation. Email URLs are pointers, not credentials."""

import hashlib
import json

from django.conf import settings
from django.contrib.admin.models import CHANGE, LogEntry
from django.contrib.auth.views import redirect_to_login
from django.core import signing
from django.core.exceptions import PermissionDenied
from django.db import transaction
from django.shortcuts import get_object_or_404, redirect, render
from django.urls import reverse
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django.views.decorators.http import require_http_methods, require_safe

from .models import Annuncio
from .moderation import approve_announcement, reject_announcement


CONFIRMATION_SALT = 'polygonum-moderation-confirmation-v1'
CONFIRMATION_MAX_AGE = 15 * 60


def moderation_review_urls(announcement_id):
    base = settings.SITE_URL.rstrip('/')
    return tuple(
        base + reverse(f'moderazione_{action}', args=[announcement_id])
        for action in ('approve', 'reject')
    )


def _confirmation_data(annuncio, actor, action):
    reviewed = json.dumps([
        annuncio.last_modified.isoformat(),
        annuncio.utente_id,
        annuncio.titolo,
        annuncio.descrizione,
        annuncio.categoria_id,
        str(annuncio.immagine or ''),
        annuncio.attivo,
        annuncio.moderation_status,
    ], ensure_ascii=False)
    return {
        'announcement': annuncio.pk,
        'actor': actor.pk,
        'action': action,
        'revision': hashlib.sha256(reviewed.encode('utf-8')).hexdigest(),
    }


def _render(request, *, status=200, **context):
    response = render(request, 'scambi/moderazione_result.html', context, status=status)
    response['Referrer-Policy'] = 'no-referrer'
    return response


@never_cache
@require_http_methods(['GET', 'POST'])
@csrf_protect
def review_announcement(request, annuncio_id, action):
    if not request.user.is_authenticated:
        return redirect_to_login(request.path, login_url=reverse('admin:login'))
    if not (
        request.user.is_active
        and request.user.is_staff
        and request.user.has_perm('scambi.change_annuncio')
    ):
        raise PermissionDenied

    if request.method == 'GET':
        annuncio = get_object_or_404(
            Annuncio.objects.select_related('utente', 'categoria'), pk=annuncio_id,
        )
        if annuncio.moderation_status != 'pending':
            return _render(request, error='Questo annuncio non è più in attesa di moderazione.', status=409)
        return _render(
            request,
            annuncio=annuncio,
            confirmation_action=action,
            confirmation=signing.dumps(
                _confirmation_data(annuncio, request.user, action), salt=CONFIRMATION_SALT,
            ),
        )

    confirmation = request.POST.get('confirmation', '')
    try:
        if not confirmation or len(confirmation) > 1024:
            raise signing.BadSignature
        reviewed = signing.loads(
            confirmation, salt=CONFIRMATION_SALT, max_age=CONFIRMATION_MAX_AGE,
        )
    except signing.BadSignature:
        return _render(
            request, status=409, review_url=request.path,
            error='Conferma non valida o scaduta. Riapri la revisione prima di decidere.',
        )

    with transaction.atomic():
        annuncio = get_object_or_404(Annuncio.objects.select_for_update(), pk=annuncio_id)
        if (
            annuncio.moderation_status != 'pending'
            or reviewed != _confirmation_data(annuncio, request.user, action)
        ):
            return _render(
                request, status=409, review_url=request.path,
                error='L’annuncio è cambiato o è già stato moderato. Controlla prima di decidere.',
            )
        if action == 'approve':
            decision = approve_announcement(annuncio.pk, notify_user=True)
            outcome = 'approvato'
        else:
            decision = reject_announcement(annuncio.pk)
            outcome = 'rifiutato'
        LogEntry.objects.log_actions(
            user_id=request.user.pk,
            queryset=[decision.annuncio],
            action_flag=CHANGE,
            change_message=f'Annuncio {outcome} dalla conferma di moderazione.',
        )

    return _render(
        request,
        action=outcome,
        annuncio=decision.annuncio,
        strike_applied=decision.strike_applied,
        strike_count=decision.strike_count,
    )


@never_cache
@require_safe
def retired_review_link(request, obsolete):
    # Older emails and an out-of-date cron can still contain legacy links.
    # Never authorize or forward the old token; guide staff to their queue.
    response = redirect('admin:scambi_annuncio_changelist')
    response['Referrer-Policy'] = 'no-referrer'
    return response
