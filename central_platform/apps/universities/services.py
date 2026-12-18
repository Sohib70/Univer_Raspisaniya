import secrets
import string

from django.db import transaction
from django.utils.text import slugify

from apps.audit.services import record
from config.crypto import encrypt

from .models import UniversityRegistry


def make_unique_slug(code: str) -> str:
    base = slugify(code).replace("_", "-")[:30].strip("-") or "uni"
    slug, i = base, 2
    while UniversityRegistry.objects.filter(slug=slug).exists():
        slug = f"{base[:26]}-{i}"
        i += 1
    return slug


def generate_password(length=20) -> str:
    alphabet = string.ascii_letters + string.digits + "!@#$%^*-_"
    while True:
        pw = "".join(secrets.choice(alphabet) for _ in range(length))
        if any(c.islower() for c in pw) and any(c.isupper() for c in pw) and any(c.isdigit() for c in pw):
            return pw


@transaction.atomic
def register_university(form, *, request=None):
    """Create registry row + provisioning job, then enqueue the Celery task after commit."""
    from apps.provisioning.models import ProvisioningJob
    from apps.provisioning.tasks import run_provisioning

    uni = form.save(commit=False)
    uni.slug = make_unique_slug(uni.code)
    uni.save()
    job = ProvisioningJob.objects.create(
        university=uni,
        initial_admin_password_enc=encrypt(generate_password()),
    )
    from apps.subscriptions.services import start_trial

    start_trial(uni)
    record("university.register", request=request, target=uni.slug, code=uni.code)
    transaction.on_commit(lambda: run_provisioning.delay(job.pk))
    return uni, job
