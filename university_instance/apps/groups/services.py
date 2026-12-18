from django.db.models import Count, Q


def sync_student_count(group_id):
    """Keep ``Group.student_count`` equal to the number of ACTIVE students once the group has any students at all.
    A group without students keeps the planned size entered by hand."""
    from .models import Group

    if not group_id:
        return
    row = Group.objects.filter(pk=group_id).annotate(
        total=Count("students"), active=Count("students", filter=Q(students__status="active"))).values("total", "active").first()
    if row and row["total"]:
        Group.objects.filter(pk=group_id).update(student_count=row["active"])
