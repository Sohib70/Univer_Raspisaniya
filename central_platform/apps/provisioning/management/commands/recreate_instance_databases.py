"""Disaster recovery: after the central database was restored on a NEW server, the PostgreSQL role and the (empty) database of every
university have to exist again before its backup can be restored into it (Universities -> Backups -> Restore).

    python manage.py recreate_instance_databases              # every university
    python manage.py recreate_instance_databases --slug tdiu  # one

It uses the credentials stored (encrypted) in the central registry, so the university's own .env file keeps working. It is idempotent: a role or
database that already exists is left as it is (the password is reset to the registered one). It NEVER drops or empties anything."""
from django.core.management.base import BaseCommand, CommandError

from apps.instance_manager.models import InstanceRegistry
from apps.provisioning import db


class Command(BaseCommand):
    help = "Create the PostgreSQL role and an empty database for every registered university that lacks them (never drops anything)."

    def add_arguments(self, parser):
        parser.add_argument("--slug", help="only this university")

    def handle(self, *args, **options):
        qs = InstanceRegistry.objects.select_related("university").order_by("university__slug")
        if options["slug"]:
            qs = qs.filter(university__slug=options["slug"])
            if not qs.exists():
                raise CommandError(f"no university '{options['slug']}'")
        done = 0
        for inst in qs:
            with db.admin_cursor() as cur:
                cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (inst.db_name,))
                existed = bool(cur.fetchone())
            db.ensure_role(inst.db_user, inst.db_password)
            db.ensure_database(inst.db_name, inst.db_user)
            self.stdout.write(f"{inst.university.slug}: role {inst.db_user} ready, database {inst.db_name} "
                              f"{'already existed (left as it is)' if existed else 'created EMPTY - now restore its backup'}")
            done += 1
        db.harden_cluster()
        self.stdout.write(f"{done} universit{'y' if done == 1 else 'ies'} checked")
