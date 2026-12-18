from celery import shared_task

from . import services


@shared_task(name="subscriptions.enforce")
def enforce():
    r = services.enforce()
    return {"applied": r["applied"], "suspended": len(r["suspended"]), "activated": len(r["activated"]), "errors": len(r["errors"])}
