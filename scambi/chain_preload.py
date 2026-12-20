"""Short-lived, private pre-rendering for native mobile chain navigation.

The browser can animate the overlay while awaiting the existing view's
response. It then navigates normally and consumes that already-rendered
response, without evaluating fetched HTML or running the search twice.
"""
import hashlib
import secrets
from functools import wraps

from django.core.cache import caches
from django.http import HttpResponse, JsonResponse
from django.utils.cache import add_never_cache_headers

READY_PARAMETER = '_pg_ready'
PRELOAD_HEADER = 'X-Polygonum-Preload'
TTL = 45
MAX_HTML_BYTES = 4 * 1024 * 1024


def _private_response(response):
    add_never_cache_headers(response)
    return response


def _session_cache_key(request):
    return 'chain-preload:' + hashlib.sha256(
        f'{request.user.pk}:{request.session.session_key}'.encode()
    ).hexdigest()


def invalidate_chain_preload(request):
    """Do not serve an already-prepared result after a hide/restore action."""
    if request.user.is_authenticated and request.session.session_key:
        caches['chain_preloads'].delete(_session_cache_key(request))


def preload_chain_page(view):
    @wraps(view)
    def wrapped(request, *args, **kwargs):
        if (
            request.method != 'GET'
            or not request.user.is_authenticated
            or not request.session.session_key
        ):
            return view(request, *args, **kwargs)

        preload = request.headers.get(PRELOAD_HEADER) == '1'
        ready = request.GET.get(READY_PARAMETER)
        if not preload and not ready:
            return view(request, *args, **kwargs)

        query = request.GET.copy()
        query.pop(READY_PARAMETER, None)
        signature = query.urlencode()
        cache_key = _session_cache_key(request)
        cache = caches['chain_preloads']

        if ready and not preload:
            prepared = cache.get(cache_key)
            if (
                prepared
                and len(ready) <= 64
                and ready.isascii()
                and secrets.compare_digest(prepared['token'], ready)
                and prepared['path'] == request.path
                and prepared['query'] == signature
            ):
                cache.delete(cache_key)
                return _private_response(HttpResponse(
                    prepared['html'], content_type=prepared['content_type']
                ))
            # Another tab, expiry or restart: use the normal view, not someone
            # else's prepared HTML.
            return view(request, *args, **kwargs)

        response = view(request, *args, **kwargs)
        # A community refresh redirects to its clean URL. The same-origin
        # fetch follows that redirect and prepares the clean page instead.
        if (
            response.status_code != 200
            or response.streaming
            or not response.get('Content-Type', '').startswith('text/html')
            or len(response.content) > MAX_HTML_BYTES
        ):
            return response

        token = secrets.token_urlsafe(24)
        cache.set(cache_key, {
            'token': token,
            'path': request.path,
            'query': signature,
            'html': response.content,
            'content_type': response['Content-Type'],
        }, timeout=TTL)
        query[READY_PARAMETER] = token
        return _private_response(JsonResponse({
            'url': f'{request.path}?{query.urlencode()}',
        }))

    return wrapped
