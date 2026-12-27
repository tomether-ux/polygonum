from django.http import HttpResponse, HttpResponseBadRequest


MAX_PHOTO_BYTES = 10 * 1024 * 1024
# Allow room for the rest of the form and the multipart framing.
MAX_MULTIPART_BYTES = MAX_PHOTO_BYTES + 1024 * 1024


class MultipartSizeLimitMiddleware:
    """Reject oversized multipart bodies before CSRF/form parsing."""

    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        if request.content_type == 'multipart/form-data':
            length = request.META.get('CONTENT_LENGTH')
            if length:
                try:
                    length = int(length)
                except ValueError:
                    return HttpResponseBadRequest('Dimensione del caricamento non valida.')
                if length < 0:
                    return HttpResponseBadRequest('Dimensione del caricamento non valida.')
                if length > MAX_MULTIPART_BYTES:
                    return HttpResponse(
                        'Caricamento troppo grande. Scegli una foto da massimo 10 MB e riprova.',
                        status=413,
                        content_type='text/plain; charset=utf-8',
                    )
        return self.get_response(request)
