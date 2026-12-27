from django.contrib.admin import AdminSite
from django.contrib.admin.apps import AdminConfig
from django.http import HttpResponse
from django.utils.decorators import method_decorator
from django.views.decorators.cache import never_cache
from django.views.decorators.csrf import csrf_protect
from django_ratelimit.core import is_ratelimited


class PolygonumAdminSite(AdminSite):
    @method_decorator(never_cache)
    @method_decorator(csrf_protect)
    def login(self, request, extra_context=None):
        # Use the connection address, not client-controlled forwarding headers.
        # Behind a proxy the bucket can be shared; keep the cooldown short and
        # don't suspend the account or affect existing sessions.
        if request.method == 'POST' and not self.has_permission(request):
            limited = is_ratelimited(
                request=request,
                group='polygonum-admin-login',
                key='ip',
                rate='10/m',
                method='POST',
                increment=True,
            )
            if limited:
                return HttpResponse(
                    'Troppi tentativi di accesso. Riprova tra un minuto.',
                    status=429,
                    headers={'Retry-After': '60'},
                    content_type='text/plain; charset=utf-8',
                )
        return super().login(request, extra_context)


class PolygonumAdminConfig(AdminConfig):
    default_site = 'scambio_sito.admin_site.PolygonumAdminSite'
