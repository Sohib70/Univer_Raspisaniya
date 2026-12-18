from apps.core.utils import client_ip

from .context import reset_context, set_context


class AuditContextMiddleware:
    def __init__(self, get_response):
        self.get_response = get_response

    def __call__(self, request):
        user = request.user if getattr(request, "user", None) and request.user.is_authenticated else None
        tokens = set_context(user, client_ip(request))
        try:
            return self.get_response(request)
        finally:
            reset_context(tokens)
