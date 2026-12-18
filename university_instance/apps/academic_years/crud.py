"""Academic years, semesters, lesson times and calendar events (all under the 'Administration' menu)."""
from django import forms
from django.http import JsonResponse
from django.urls import path
from django.views.decorators.http import require_POST

from apps.core.crud import Column, Crud, Filter
from apps.core.decorators import permission_required
from apps.core.forms import BootstrapFormMixin, date_widget, time_widget

from . import services
from .models import AcademicYear, CalendarEvent, Semester, TimeSlot
from django.utils.translation import gettext as _, gettext_lazy

PERM = "settings.manage"


class AcademicYearForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = AcademicYear
        fields = ["name", "start_date", "end_date", "is_current"]
        widgets = {"start_date": date_widget(), "end_date": date_widget()}
        labels = {"is_current": gettext_lazy("This is the current academic year")}


class SemesterForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = Semester
        fields = ["academic_year", "term", "start_date", "end_date", "is_current"]
        widgets = {"start_date": date_widget(), "end_date": date_widget()}
        labels = {"is_current": gettext_lazy("This is the current semester")}


class TimeSlotForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = TimeSlot
        fields = ["number", "start_time", "end_time"]
        widgets = {"start_time": time_widget(), "end_time": time_widget()}
        labels = {"number": gettext_lazy("Lesson number")}


class CalendarEventForm(BootstrapFormMixin, forms.ModelForm):
    class Meta:
        model = CalendarEvent
        fields = ["title", "kind", "semester", "start_date", "end_date"]
        widgets = {"start_date": date_widget(), "end_date": date_widget()}


def _make_current_hook(obj, created, user, form):
    if obj.is_current:
        services.make_current(obj)


ACADEMIC_YEAR = Crud(
    key="academicyear", prefix="academic-years", model=AcademicYear, form_class=AcademicYearForm, title=gettext_lazy("Academic years"), singular=gettext_lazy("academic year"),
    icon="bi-calendar3", view_perm=PERM, manage_perm=PERM, after_save=_make_current_hook,
    columns=[Column(gettext_lazy("Year"), "name", badge=True), Column(gettext_lazy("Starts"), "start_date"), Column(gettext_lazy("Ends"), "end_date"), Column(gettext_lazy("Current"), "is_current", boolean=True),
             Column(gettext_lazy("Semesters"), lambda o: o.semesters.count())],
    search_fields=["name"], header_links=[(gettext_lazy("Semesters"), "semester_list", "bi-calendar2-range")],
)
SEMESTER = Crud(
    key="semester", prefix="semesters", model=Semester, form_class=SemesterForm, title=gettext_lazy("Semesters"), singular=gettext_lazy("semester"), icon="bi-calendar2-range",
    view_perm=PERM, manage_perm=PERM, after_save=_make_current_hook, select_related=("academic_year",),
    columns=[Column(gettext_lazy("Academic year"), "academic_year.name"), Column(gettext_lazy("Term"), "term", badge=True), Column(gettext_lazy("Starts"), "start_date"), Column(gettext_lazy("Ends"), "end_date"),
             Column(gettext_lazy("Weeks"), "weeks"), Column(gettext_lazy("Current"), "is_current", boolean=True)],
    search_fields=["academic_year__name"],
    filters=[Filter("year", gettext_lazy("Year"), "academic_year_id", lambda u: [(y.pk, y.name) for y in AcademicYear.objects.all()])],
    header_links=[(gettext_lazy("Academic years"), "academicyear_list", "bi-calendar3")],
)
TIMESLOT = Crud(
    key="timeslot", prefix="lesson-times", model=TimeSlot, form_class=TimeSlotForm, title=gettext_lazy("Lesson times"), singular=gettext_lazy("lesson time"), icon="bi-clock",
    subtitle=gettext_lazy("The numbered lessons ('para') of a day. Numbers must run 1, 2, 3 … without gaps."), view_perm=PERM, manage_perm=PERM,
    columns=[Column(gettext_lazy("Lesson"), "number", badge=True), Column(gettext_lazy("Starts"), lambda o: o.start_time.strftime("%H:%M")),
             Column(gettext_lazy("Ends"), lambda o: o.end_time.strftime("%H:%M"))],
    per_page=50, header_links=[(gettext_lazy("Settings"), "settings_page", "bi-sliders")],
    header_actions=[(gettext_lazy("Rebuild from settings"), "timeslot_rebuild", "bi-arrow-repeat", gettext_lazy("Rebuild all lesson times from the settings? Manual changes are replaced."))],
)
CALENDAR_EVENT = Crud(
    key="calendarevent", prefix="calendar", model=CalendarEvent, form_class=CalendarEventForm, title=gettext_lazy("Academic calendar"), singular=gettext_lazy("calendar event"),
    icon="bi-calendar-event", view_perm=PERM, manage_perm=PERM, select_related=("semester", "semester__academic_year"),
    columns=[Column(gettext_lazy("Event"), "title"), Column(gettext_lazy("Kind"), "kind", badge=True), Column(gettext_lazy("Semester"), lambda o: str(o.semester) if o.semester else "—"),
             Column(gettext_lazy("From"), "start_date"), Column(gettext_lazy("To"), "end_date")],
    search_fields=["title"], filters=[Filter("kind", gettext_lazy("Kind"), "kind", CalendarEvent.Kind.choices)],
)


@permission_required(PERM)
@require_POST
def rebuild_timeslots(request):
    n = services.rebuild_timeslots(request.user)
    return JsonResponse({"ok": True, "message": _("%(n)s lesson times rebuilt from the settings.") % {"n": n}})


urlpatterns = (ACADEMIC_YEAR.urlpatterns() + SEMESTER.urlpatterns() + TIMESLOT.urlpatterns() + CALENDAR_EVENT.urlpatterns()
               + [path("lesson-times/rebuild/", rebuild_timeslots, name="timeslot_rebuild")])
