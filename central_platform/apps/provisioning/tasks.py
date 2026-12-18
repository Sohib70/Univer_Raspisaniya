from celery import shared_task

from . import services


@shared_task(bind=True, acks_late=True, name="provisioning.run")
def run_provisioning(self, job_id):
    """Idempotent: re-delivery (acks_late) resumes from the last completed step."""
    job = services.run_job(job_id)
    return job.status
