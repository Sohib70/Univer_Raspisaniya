from django.db import migrations


def grant(apps, schema_editor):
    """Universities provisioned before support access existed: the administrator gets the new right (and nobody else)."""
    RolePermission = apps.get_model("accounts", "RolePermission")
    if RolePermission.objects.filter(role="university_admin").exists():
        RolePermission.objects.get_or_create(role="university_admin", codename="support.manage")


class Migration(migrations.Migration):
    dependencies = [("accounts", "0003_support_grant")]
    operations = [migrations.RunPython(grant, migrations.RunPython.noop)]
