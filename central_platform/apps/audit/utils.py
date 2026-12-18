from django.conf import settings


def client_ip(request):
    """Caller's address. Behind our own nginx the first X-Forwarded-For hop is trusted (TRUST_PROXY_HEADERS=1); otherwise REMOTE_ADDR."""
    if request is None:
        return None
    if getattr(settings, "TRUST_PROXY_HEADERS", False):
        fwd = request.META.get("HTTP_X_FORWARDED_FOR", "")
        if fwd:
            return fwd.split(",")[0].strip() or request.META.get("REMOTE_ADDR")
    return request.META.get("REMOTE_ADDR")
