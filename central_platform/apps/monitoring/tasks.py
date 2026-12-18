from celery import shared_task

from . import services


@shared_task(name="monitoring.check_all")
def check_all_instances():
    return len(services.check_all())


@shared_task(name="monitoring.prune")
def prune_health():
    return services.prune_health()
