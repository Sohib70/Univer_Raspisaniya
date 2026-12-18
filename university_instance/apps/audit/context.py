"""Request-scoped actor (set by middleware) so services can audit without passing the request around."""
from contextvars import ContextVar

_actor = ContextVar("audit_actor", default=None)
_ip = ContextVar("audit_ip", default=None)


def set_context(user, ip):
    return _actor.set(user), _ip.set(ip)


def reset_context(tokens):
    _actor.reset(tokens[0])
    _ip.reset(tokens[1])


def current_actor():
    return _actor.get()


def current_ip():
    return _ip.get()
