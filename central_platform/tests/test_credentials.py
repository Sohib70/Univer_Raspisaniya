from datetime import timedelta

import pytest
from django.utils import timezone

from apps.provisioning import services
from apps.provisioning.models import ProvisioningJob
from apps.universities.models import UniversityRegistry
from config.crypto import encrypt

pytestmark = pytest.mark.django_db


@pytest.fixture
def job_with_link(db):
    uni = UniversityRegistry.objects.create(
        full_name="U", short_name="U", code="CRED", slug="cred", university_type="state", region="r", city="c", address="a",
        phone="+998 71 111 11 11", email="u@u.uz", admin_full_name="A B", admin_email="a@u.uz", admin_phone="+998 90 111 11 11")
    job = ProvisioningJob.objects.create(university=uni, initial_admin_password_enc=encrypt("Secret-Pw-123"))
    raw = job.issue_credential_token()
    job.save()
    return job, raw


def test_only_hash_of_token_is_stored(job_with_link):
    job, raw = job_with_link
    job.refresh_from_db()
    assert job.credential_token != raw and job.credential_token == ProvisioningJob.hash_token(raw)
    assert len(job.credential_token) == 64


def test_get_does_not_reveal_or_consume(client, job_with_link):
    job, raw = job_with_link
    r = client.get(f"/credentials/{raw}/")
    assert r.status_code == 200 and b"Secret-Pw-123" not in r.content and b"Show my password" in r.content
    job.refresh_from_db()
    assert job.initial_admin_password_enc  # link prefetchers (mail scanners) cannot burn the password


def test_post_reveals_once_then_wipes(client, job_with_link):
    job, raw = job_with_link
    r = client.post(f"/credentials/{raw}/")
    assert r.status_code == 200 and b"Secret-Pw-123" in r.content
    assert "no-cache" in r["Cache-Control"] or "no-store" in r["Cache-Control"]
    job.refresh_from_db()
    assert job.initial_admin_password_enc == "" and job.credential_token == ""
    assert client.post(f"/credentials/{raw}/").status_code == 404
    assert client.get(f"/credentials/{raw}/").status_code == 404


def test_reveal_is_audited_without_password(client, job_with_link):
    from apps.audit.models import PlatformAuditLog

    _, raw = job_with_link
    client.post(f"/credentials/{raw}/")
    row = PlatformAuditLog.objects.get(action="credentials.revealed")
    assert "Secret-Pw-123" not in str(row.meta) and row.target == "cred"


def test_expired_link_rejected(client, job_with_link):
    job, raw = job_with_link
    ProvisioningJob.objects.filter(pk=job.pk).update(credential_token_expires=timezone.now() - timedelta(minutes=1))
    assert client.get(f"/credentials/{raw}/").status_code == 404
    assert client.post(f"/credentials/{raw}/").status_code == 404
    job.refresh_from_db()
    assert job.initial_admin_password_enc  # not wiped by a failed attempt


@pytest.mark.parametrize("token", ["", "x", "A" * 43, "../../etc/passwd"])
def test_garbage_tokens_rejected(client, job_with_link, token):
    assert client.post(f"/credentials/{token}/").status_code in (404,)
    assert services.consume_credentials(token) is None


def test_stored_hash_cannot_be_used_as_token(client, job_with_link):
    job, _ = job_with_link
    assert client.post(f"/credentials/{job.credential_token}/").status_code == 404
