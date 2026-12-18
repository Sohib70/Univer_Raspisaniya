"""Keep ``Group.student_count`` in step with enrolments (also fires for the Excel import, which saves through the ORM)."""
from django.db.models.signals import post_delete, post_save, pre_save
from django.dispatch import receiver

from apps.groups.services import sync_student_count

from .models import Student


@receiver(pre_save, sender=Student)
def remember_old_group(sender, instance, **kwargs):
    instance._old_group_id = (Student.objects.filter(pk=instance.pk).values_list("group_id", flat=True).first() if instance.pk else None)


@receiver(post_save, sender=Student)
def sync_after_save(sender, instance, **kwargs):
    for gid in {instance.group_id, getattr(instance, "_old_group_id", None)}:
        sync_student_count(gid)


@receiver(post_delete, sender=Student)
def sync_after_delete(sender, instance, **kwargs):
    sync_student_count(instance.group_id)
