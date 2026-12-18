"""Celery entry points of the generator. The heavy lifting (and all idempotency rules) live in ``services.execute_run``."""
from celery import shared_task
from django.db import OperationalError

from . import services


@shared_task(name="optimization.run_generator", acks_late=True, autoretry_for=(OperationalError,), retry_backoff=5, max_retries=3)
def run_generator(run_id):
    """Run one generator run. Re-delivery after a worker crash is safe: a finished run is a no-op, a stale one is resumed."""
    return services.execute_run(run_id).pk
