"""What can be imported, column by column.

One ``Spec`` per entity. A spec knows its columns (for the template and the hint sheet), how to check ONE row (``clean``: pure
reading + lookups, never writes) and how to store a checked row (``apply``). The pipeline around it lives in ``services.py``.

Conventions
-----------
* Header cells are matched by their normalised text (``Faculty code *`` -> ``faculty_code``), so column order does not matter.
* An EMPTY cell means "keep the current value" when the row updates an existing record, and "use the default" when it creates one.
* Every row is an upsert by the entity's natural key (code / name / student ID / e-mail ...).
* References (a department's faculty, a group's programme ...) must already exist: import in the order shown on the Import page.
* All lookups honour the importing user's data scope: a record outside it is reported as "not found", never leaked.
"""
from collections import defaultdict
from dataclasses import dataclass, field
from typing import Any

from django.conf import settings
from django.core.exceptions import ValidationError as DjangoValidationError
from django.core.validators import validate_email

from apps.accounts import scope as S
from apps.core import scoping
from apps.core.models import WEEKDAYS

from . import validators as V
from .parsers import normalise_header
from django.utils import translation
from django.utils.translation import gettext as _, gettext_lazy, gettext_noop

OUT_OF_SCOPE = gettext_noop("belongs to a part of the university you are not allowed to change.")
ALL_DAYS_HINT = gettext_noop("Mon-Sat, Mon, Wed, Fri or 1-5 (1 = Monday)")


def norm_code(value):
    return value.strip().upper()


def fold(value):
    return value.strip().casefold()


@dataclass(frozen=True)
class Col:
    label: str
    required: bool = False
    example: str = ""
    help: str = ""
    allowed: tuple = ()
    aliases: tuple = ()
    as_text: bool = False          # codes / IDs: the template formats the column as text so Excel keeps leading zeros

    @property
    def name(self):
        """The internal key. Always derived from the English label, so it never changes with the interface language."""
        return normalise_header(self.label)

    @property
    def display(self):
        """The label in the current interface language."""
        return _(self.label)

    @property
    def names(self):
        """Every header text accepted for this column: the English label, the label in each interface language, and aliases."""
        found = {self.name, *(normalise_header(a) for a in self.aliases)}
        for code, __ in settings.LANGUAGES:
            with translation.override(code):
                found.add(normalise_header(_(self.label)))
        return found

    @property
    def header(self):
        return f"{self.display} *" if self.required else self.display


@dataclass
class Cleaned:
    key: Any                       # natural key, used to detect the same record twice in one file
    data: dict                     # model field -> clean value (only what the row provided)
    existing: Any = None           # the record this row updates, or None when it creates one
    extra: dict = field(default_factory=dict)


class Reader:
    """Typed access to one row. Problems are collected (not raised) so a row reports everything that is wrong with it."""

    def __init__(self, spec, values):
        self.spec = spec
        self.values = values
        self.problems = []
        self.bad = []

    @property
    def ok(self):
        return not self.problems

    def fail(self, name, message):
        self.problems.append(f"{self.spec.col(name).display}: {message}")
        if name not in self.bad:
            self.bad.append(name)

    def fail_row(self, message):
        self.problems.append(message)

    def _read(self, name, fn, *args):
        value = self.values.get(name)
        if V.is_blank(value):
            if self.spec.col(name).required:
                self.fail(name, _("is required."))
            return None
        try:
            return fn(value, *args)
        except V.CellError as exc:
            self.fail(name, str(exc))
            return None

    def text(self, name, max_len=255):
        return self._read(name, V.clean_text, max_len)

    def code(self, name, max_len=30):
        value = self._read(name, V.clean_text, max_len)
        return norm_code(value) if value else None

    def integer(self, name, lo=None, hi=None):
        return self._read(name, V.to_int, lo, hi)

    def boolean(self, name):
        return self._read(name, V.to_bool)

    def choice(self, name, choices):
        return self._read(name, V.to_choice, choices)

    def weekdays(self, name):
        return self._read(name, V.to_weekdays)

    def codes(self, name):
        value = self.values.get(name)
        try:
            return V.split_codes(value)
        except V.CellError as exc:
            self.fail(name, str(exc))
            return []

    def email(self, name):
        value = self.text(name, 254)
        if value:
            try:
                validate_email(value)
            except DjangoValidationError:
                self.fail(name, _("'%(value)s' is not a valid e-mail address.") % {"value": value})
                return None
        return value


def put(data, key, value):
    """Record a value only when the cell provided one (blank = keep / default)."""
    if value is not None:
        data[key] = value


def eff(data, existing, model, name):
    """The value a field will have after this row: the row's value, else the current one, else the model default."""
    if name in data:
        return data[name]
    if existing is not None:
        return getattr(existing, name)
    return model._meta.get_field(name).get_default()


# ------------------------------------------------------------------------------------------------ context
class Context:
    """Per-import caches: lookup tables loaded once, the user's scope, and counters for rules that span rows."""

    def __init__(self, user):
        self.user = user
        self._idx = {}
        self._scoped = {}
        self.claims = {}
        self.pending = defaultdict(int)

    def index(self, name, loader):
        if name not in self._idx:
            self._idx[name] = loader()
        return self._idx[name]

    def visible(self, obj):
        model = type(obj)
        if model not in self._scoped:
            registered = model in scoping.registry()
            self._scoped[model] = (set(scoping.scoped(self.user, model._default_manager.all()).values_list("pk", flat=True))
                                   if registered else None)
        ids = self._scoped[model]
        return ids is None or obj.pk in ids

    def is_global(self):
        return S.kind(self.user) == "all"

    def claim(self, space, value, owner):
        """First row to use a unique value owns it; a different record asking for the same value is a conflict."""
        return self.claims.setdefault((space, value), owner) == owner

    def ref(self, r, column, raw, index, norm, what):
        """Resolve a code/name cell to a record inside the user's scope, or report it as not found."""
        if raw is None:
            return None
        obj = index.get(norm(raw))
        if obj is None or not self.visible(obj):
            r.fail(column, _("%(what)s '%(raw)s' was not found. Import or create it first.") % {"what": what, "raw": raw})
            return None
        return obj

    # ---- lookup tables (unscoped on purpose: an existing record outside the scope must be recognised, then refused) ----
    def faculties(self):
        from apps.faculties.models import Faculty
        return self.index("faculty", lambda: {norm_code(f.code): f for f in Faculty.objects.all()})

    def faculty_names(self):
        return self.index("faculty_name", lambda: {fold(f.name): f for f in self.faculties().values()})

    def departments(self):
        from apps.departments.models import Department
        return self.index("department", lambda: {norm_code(d.code): d for d in Department.objects.select_related("faculty")})

    def programs(self):
        from apps.departments.models import Program
        return self.index("program", lambda: {norm_code(p.code): p for p in Program.objects.select_related("department")})

    def campuses(self):
        from apps.buildings.models import Campus
        return self.index("campus", lambda: {fold(c.name): c for c in Campus.objects.all()})

    def buildings(self):
        """code -> [buildings] (a code is unique per campus only)."""
        from apps.buildings.models import Building

        def load():
            out = defaultdict(list)
            for b in Building.objects.select_related("campus"):
                out[norm_code(b.code)].append(b)
            return out
        return self.index("building", load)

    def room_types(self):
        from apps.classrooms.models import RoomType
        return self.index("roomtype", lambda: {fold(t.name): t for t in RoomType.objects.all()})

    def classrooms(self):
        from apps.classrooms.models import Classroom
        return self.index("classroom", lambda: {(c.building_id, c.number): c for c in Classroom.objects.all()})

    def subjects(self):
        from apps.subjects.models import Subject
        return self.index("subject", lambda: {norm_code(s.code): s for s in Subject.objects.all()})

    def teachers_by_email(self):
        from apps.teachers.models import Teacher
        return self.index("teacher_email", lambda: {t.email.lower(): t for t in Teacher.objects.exclude(email="").order_by("-pk")})

    def teachers_by_name(self):
        from apps.teachers.models import Teacher
        return self.index("teacher_name", lambda: {(fold(t.full_name), t.department_id): t for t in Teacher.objects.order_by("-pk")})

    def groups(self):
        from apps.groups.models import Group
        return self.index("group", lambda: {fold(g.name): g for g in Group.objects.select_related("faculty", "program__department")})

    def groups_with_students(self):
        from apps.students.models import Student
        return self.index("group_students", lambda: set(Student.objects.exclude(group=None).values_list("group_id", flat=True)))

    def students(self):
        from apps.students.models import Student
        return self.index("student", lambda: {fold(s.student_id): s for s in Student.objects.all()})

    def semesters(self):
        from apps.academic_years.models import Semester
        return self.index("semester", lambda: {(fold(s.academic_year.name), s.term): s for s in Semester.objects.select_related("academic_year")})

    def curriculum(self):
        from apps.curriculum.models import CurriculumItem
        return self.index("curriculum", lambda: {(c.semester_id, c.program_id, c.course, c.subject_id): c
                                                 for c in CurriculumItem.objects.select_related("program", "subject")})

    def active_in_group(self, group):
        from apps.students.models import Student
        base = self.index("active_count", dict)
        if group.pk not in base:
            base[group.pk] = Student.objects.filter(group=group, status=Student.Status.ACTIVE).count()
        return base[group.pk] + self.pending[group.pk]


# --------------------------------------------------------------------------------------------------- base
class Spec:
    key = ""
    label = ""
    singular = ""
    icon = "bi-table"
    perm = ""                  # the manage permission of the data, on top of import.run
    description = ""
    key_label = ""             # what identifies a row, for the duplicate message
    model = None
    columns = ()

    @classmethod
    def col(cls, name):
        return cls._by_name()[name]

    @classmethod
    def _by_name(cls):
        cache = cls.__dict__.get("_cols")
        if cache is None:
            cache = cls._cols = {c.name: c for c in cls.columns}
        return cache

    @classmethod
    def header_map(cls):
        """Every accepted header (canonical or alias) -> canonical column name."""
        return {n: c.name for c in cls.columns for n in c.names}

    def clean(self, r, ctx):
        raise NotImplementedError

    def apply(self, c, ctx):
        obj = c.existing if c.existing is not None else model_of(self)()
        for k, v in c.data.items():
            setattr(obj, k, v)
        obj.save()
        self.after_apply(obj, c, ctx)
        return obj, c.existing is None

    def after_apply(self, obj, c, ctx):
        pass


def _scope_existing(r, ctx, existing, column):
    """An existing record the user may not change is refused with a neutral message."""
    if existing is not None and not ctx.visible(existing):
        r.fail(column, _(OUT_OF_SCOPE))
        return False
    return True


# ---------------------------------------------------------------------------------------------- faculties
class FacultySpec(Spec):
    key, label, singular, icon, perm = "faculty", gettext_lazy("Faculties"), gettext_lazy("faculty"), "bi-bank", "faculty.manage"
    description = gettext_lazy("Top-level academic units. Imported by code.")
    key_label = gettext_lazy("faculty code")
    columns = (Col(gettext_noop("Name"), True, "Faculty of Economics", as_text=True), Col(gettext_noop("Code"), True, "ECON", "Unique, letters/digits", as_text=True),
               Col(gettext_noop("Description"), example="Business and economics"), Col(gettext_noop("Active"), example="yes", help=gettext_noop("yes / no"), allowed=("yes", "no")))

    def clean(self, r, ctx):
        from apps.faculties.models import Faculty

        name, code = r.text("name", 200), r.code("code", 20)
        desc, active = r.text("description", 2000), r.boolean("active")
        if not r.ok:
            return None
        existing = ctx.faculties().get(code)
        if existing is None and not ctx.is_global():
            r.fail("code", _("new faculties can only be imported by university-wide users."))
        _scope_existing(r, ctx, existing, "code")
        clash = ctx.faculty_names().get(fold(name))
        if clash and (existing is None or clash.pk != existing.pk):
            r.fail("name", _("is already used by faculty %(code)s.") % {"code": clash.code})
        elif not ctx.claim("faculty.name", fold(name), code):
            r.fail("name", _("is used by another row of this file."))
        if not r.ok:
            return None
        data = {"name": name, "code": code}
        put(data, "description", desc)
        put(data, "is_active", active)
        return Cleaned(code, data, existing)


# -------------------------------------------------------------------------------------------- departments
class DepartmentSpec(Spec):
    key, label, singular, icon, perm = "department", gettext_lazy("Departments"), gettext_lazy("department"), "bi-diagram-3", "department.manage"
    description = gettext_lazy("Kafedras. Each belongs to a faculty (by faculty code). Imported by code.")
    key_label = gettext_lazy("department code")
    columns = (Col(gettext_noop("Name"), True, "Finance"), Col(gettext_noop("Code"), True, "FIN", as_text=True), Col(gettext_noop("Faculty code"), True, "ECON", as_text=True),
               Col(gettext_noop("Active"), example="yes", allowed=("yes", "no")))

    def clean(self, r, ctx):
        from apps.departments.models import Department

        name, code, fcode, active = r.text("name", 200), r.code("code", 20), r.code("faculty_code", 20), r.boolean("active")
        if not r.ok:
            return None
        faculty = ctx.ref(r, "faculty_code", fcode, ctx.faculties(), norm_code, _("Faculty"))
        existing = ctx.departments().get(code)
        _scope_existing(r, ctx, existing, "code")
        if faculty is not None:
            owner = (faculty.pk, fold(name))
            clash = next((d for d in ctx.departments().values() if d.faculty_id == faculty.pk and fold(d.name) == fold(name)), None)
            if clash and (existing is None or clash.pk != existing.pk):
                r.fail("name", _("is already used by department %(code)s of this faculty.") % {"code": clash.code})
            elif not ctx.claim("department.name", owner, code):
                r.fail("name", _("is used by another row of this file for the same faculty."))
        if not r.ok:
            return None
        data = {"name": name, "code": code, "faculty": faculty}
        put(data, "is_active", active)
        return Cleaned(code, data, existing)


class ProgramSpec(Spec):
    key, label, singular, icon, perm = "program", gettext_lazy("Programmes"), gettext_lazy("programme"), "bi-mortarboard", "department.manage"
    description = gettext_lazy("Study programmes (yo'nalish) of a department. Imported by code.")
    key_label = gettext_lazy("programme code")
    columns = (Col(gettext_noop("Code"), True, "5230100", as_text=True), Col(gettext_noop("Name"), True, "Economics"), Col(gettext_noop("Department code"), True, "FIN", as_text=True),
               Col(gettext_noop("Level"), example="bachelor", allowed=("bachelor", "master")), Col(gettext_noop("Years"), example="4", help=gettext_noop("1-6")),
               Col(gettext_noop("Active"), example="yes", allowed=("yes", "no")))

    def clean(self, r, ctx):
        from apps.departments.models import Program

        code, name, dcode = r.code("code", 30), r.text("name", 200), r.code("department_code", 20)
        level, years, active = r.choice("level", Program.Level.choices), r.integer("years", 1, 6), r.boolean("active")
        if not r.ok:
            return None
        department = ctx.ref(r, "department_code", dcode, ctx.departments(), norm_code, _("Department"))
        existing = ctx.programs().get(code)
        _scope_existing(r, ctx, existing, "code")
        if not r.ok:
            return None
        data = {"code": code, "name": name, "department": department}
        put(data, "level", level)
        put(data, "years", years)
        put(data, "is_active", active)
        return Cleaned(code, data, existing)


# ----------------------------------------------------------------------------- campuses / buildings / rooms
class CampusSpec(Spec):
    key, label, singular, icon, perm = "campus", gettext_lazy("Campuses"), gettext_lazy("campus"), "bi-buildings", "building.manage"
    description = gettext_lazy("Sites of the university. Imported by name.")
    key_label = gettext_lazy("campus name")
    columns = (Col(gettext_noop("Name"), True, "Main campus"), Col(gettext_noop("Address"), example="1 University street"))

    def clean(self, r, ctx):
        name, address = r.text("name", 150), r.text("address", 255)
        if not r.ok:
            return None
        data = {"name": name}
        put(data, "address", address)
        return Cleaned(fold(name), data, ctx.campuses().get(fold(name)))


class BuildingSpec(Spec):
    key, label, singular, icon, perm = "building", gettext_lazy("Buildings"), gettext_lazy("building"), "bi-building", "building.manage"
    description = gettext_lazy("Buildings of a campus (by campus name). Imported by campus + code.")
    key_label = gettext_lazy("building code in the campus")
    columns = (Col(gettext_noop("Code"), True, "A", as_text=True), Col(gettext_noop("Name"), True, "Building A"), Col(gettext_noop("Campus"), True, "Main campus"),
               Col(gettext_noop("Floors"), example="4", help=gettext_noop("1-40")))

    def clean(self, r, ctx):
        from apps.buildings.models import Building

        code, name, campus_name, floors = r.code("code", 20), r.text("name", 150), r.text("campus", 150), r.integer("floors", 1, 40)
        if not r.ok:
            return None
        campus = ctx.campuses().get(fold(campus_name))
        if campus is None:
            r.fail("campus", _("campus '%(campus_name)s' was not found. Import or create it first.") % {"campus_name": campus_name})
            return None
        existing = next((b for b in ctx.buildings().get(code, []) if b.campus_id == campus.pk), None)
        data = {"code": code, "name": name, "campus": campus}
        put(data, "floors", floors)
        return Cleaned((campus.pk, code), data, existing)


class RoomTypeSpec(Spec):
    key, label, singular, icon, perm = "roomtype", gettext_lazy("Room types"), gettext_lazy("room type"), "bi-tags", "classroom.manage"
    description = gettext_lazy("Kinds of rooms (lecture hall, computer lab ...). Laboratory types can host lab sessions. Imported by name.")
    key_label = gettext_lazy("room type name")
    columns = (Col(gettext_noop("Name"), True, "Computer lab"), Col(gettext_noop("Laboratory"), example="yes", help=gettext_noop("yes if lab sessions can be held here"), allowed=("yes", "no")))

    def clean(self, r, ctx):
        name, lab = r.text("name", 100), r.boolean("laboratory")
        if not r.ok:
            return None
        data = {"name": name}
        put(data, "is_lab", lab)
        return Cleaned(fold(name), data, ctx.room_types().get(fold(name)))


class ClassroomSpec(Spec):
    key, label, singular, icon, perm = "classroom", gettext_lazy("Classrooms"), gettext_lazy("classroom"), "bi-door-open", "classroom.manage"
    description = gettext_lazy("Rooms. Building resolved by its code (add the campus when two campuses share a code); type by name. Imported by building + number.")
    key_label = gettext_lazy("room number in the building")
    columns = (Col(gettext_noop("Building code"), True, "A", as_text=True), Col(gettext_noop("Campus"), help=gettext_noop("Only needed when a building code exists on several campuses")),
               Col(gettext_noop("Number"), True, "101", as_text=True), Col(gettext_noop("Floor"), example="1", help=gettext_noop("0 up to the building's floors")),
               Col(gettext_noop("Capacity"), True, "60", help=gettext_noop("1-1000")), Col(gettext_noop("Room type"), True, "Lecture hall", "Name of an existing room type"),
               Col(gettext_noop("Equipment"), example="projector, whiteboard"), Col(gettext_noop("Status"), example="active", allowed=("active", "maintenance")))

    def clean(self, r, ctx):
        from apps.classrooms.models import Classroom

        bcode, campus_name, number = r.code("building_code", 20), r.text("campus", 150), r.text("number", 20)
        floor, capacity = r.integer("floor", 0, 200), r.integer("capacity", 1, 1000)
        rtype, equipment, status = r.text("room_type", 100), r.text("equipment", 300), r.choice("status", Classroom.Status.choices)
        if not r.ok:
            return None
        candidates = ctx.buildings().get(bcode, [])
        if campus_name:
            candidates = [b for b in candidates if fold(b.campus.name) == fold(campus_name)]
        if not candidates:
            if campus_name:
                r.fail("building_code", _("building '%(bcode)s' on campus '%(campus)s' was not found. Import or create it first.")
                       % {"bcode": bcode, "campus": campus_name})
            else:
                r.fail("building_code", _("building '%(bcode)s' was not found. Import or create it first.") % {"bcode": bcode})
        elif len(candidates) > 1:
            r.fail("campus", _("building code '%(bcode)s' exists on several campuses. Fill in the Campus column.") % {"bcode": bcode})
        room_type = ctx.room_types().get(fold(rtype))
        if room_type is None:
            r.fail("room_type", _("room type '%(rtype)s' was not found. Import or create it first.") % {"rtype": rtype})
        if not r.ok:
            return None
        building = candidates[0]
        if floor is not None and floor > building.floors:
            r.fail("floor", _("%(name)s has %(floors)s floor(s).") % {"name": building.name, "floors": building.floors})
            return None
        existing = ctx.classrooms().get((building.pk, number))
        data = {"building": building, "number": number, "capacity": capacity, "room_type": room_type}
        put(data, "floor", floor)
        put(data, "equipment", equipment)
        put(data, "status", status)
        return Cleaned((building.pk, number), data, existing)


# -------------------------------------------------------------------------------------------------- subjects
class SubjectSpec(Spec):
    key, label, singular, icon, perm = "subject", gettext_lazy("Subjects"), gettext_lazy("subject"), "bi-journal-bookmark", "subject.manage"
    description = gettext_lazy("Subjects with their hours and weekly lessons. Imported by code.")
    key_label = gettext_lazy("subject code")
    columns = (Col(gettext_noop("Code"), True, "MATH101", as_text=True), Col(gettext_noop("Name"), True, "Calculus"), Col(gettext_noop("Department code"), example="MATH", as_text=True),
               Col(gettext_noop("Credits"), example="5"), Col(gettext_noop("Lecture hours"), example="32", help=gettext_noop("Per semester")), Col(gettext_noop("Practice hours"), example="32"),
               Col(gettext_noop("Lab hours"), example="0"), Col(gettext_noop("Lectures per week"), example="1", help=gettext_noop("Lessons ('para') per week")),
               Col(gettext_noop("Practices per week"), example="1"), Col(gettext_noop("Labs per week"), example="0"),
               Col(gettext_noop("Session length"), example="1", help=gettext_noop("Lessons per session: 1 or 2"), allowed=("1", "2")),
               Col(gettext_noop("Lecture room type")), Col(gettext_noop("Practice room type")), Col(gettext_noop("Lab room type"), help=gettext_noop("Must be a laboratory type")),
               Col(gettext_noop("Active"), example="yes", allowed=("yes", "no")))

    def clean(self, r, ctx):
        from apps.subjects.models import Subject

        code, name, dcode = r.code("code", 30), r.text("name", 200), r.code("department_code", 20)
        credits, active = r.integer("credits", 0, 60), r.boolean("active")
        hours = {k: r.integer(f"{k}_hours", 0, 2000) for k in ("lecture", "practice", "lab")}
        weekly = {k: r.integer(f"{k}s_per_week", 0, 40) for k in ("lecture", "practice", "lab")}
        pairs = r.integer("session_length", 1, 2)
        rooms = {k: r.text(f"{k}_room_type", 100) for k in ("lecture", "practice", "lab")}
        if not r.ok:
            return None
        department = None
        if dcode:
            department = ctx.departments().get(dcode)
            if department is None:
                r.fail("department_code", _("department '%(dcode)s' was not found. Import or create it first.") % {"dcode": dcode})
        data = {"code": code, "name": name}
        if department is not None:
            data["department"] = department
        for k in ("lecture", "practice", "lab"):
            put(data, f"{k}_hours", hours[k])
            put(data, f"{k}s_per_week", weekly[k])
            if rooms[k]:
                rt = ctx.room_types().get(fold(rooms[k]))
                if rt is None:
                    r.fail(f"{k}_room_type", _("room type '%(item)s' was not found.") % {"item": rooms[k]})
                elif rt.is_lab != (k == "lab"):
                    r.fail(f"{k}_room_type", _("must be a laboratory type.") if k == "lab" else _("must not be a laboratory type."))
                else:
                    data[f"{k}_room_type"] = rt
        put(data, "credits", credits)
        put(data, "lesson_pairs", pairs)
        put(data, "is_active", active)
        existing = ctx.subjects().get(code)
        if r.ok:
            fields = ("lecture_hours", "practice_hours", "lab_hours", "lectures_per_week", "practices_per_week", "labs_per_week")
            if not any(eff(data, existing, Subject, f) for f in fields):
                r.fail_row(_("Give the subject at least some hours or weekly lessons."))
            size = eff(data, existing, Subject, "lesson_pairs")
            for k in ("lecture", "practice", "lab"):
                per = eff(data, existing, Subject, f"{k}s_per_week")
                if per % size:
                    r.fail(f"{k}s_per_week", _("must be a multiple of the session length (%(size)s).") % {"size": size})
        if not r.ok:
            return None
        return Cleaned(code, data, existing)


# -------------------------------------------------------------------------------------------------- teachers
class TeacherSpec(Spec):
    key, label, singular, icon, perm = "teacher", gettext_lazy("Teachers"), gettext_lazy("teacher"), "bi-person-workspace", "teacher.manage"
    description = (gettext_lazy("Teachers with their qualifications (subject codes, comma separated). Imported by e-mail, or by name + department "
                   "when there is no e-mail. Filling any of the three subject columns replaces the teacher's qualifications."))
    key_label = gettext_lazy("teacher (e-mail or name + department)")
    columns = (Col(gettext_noop("Full name"), True, "Aliyev Vali Karimovich"), Col(gettext_noop("Email"), example="v.aliyev@uni.uz"), Col(gettext_noop("Phone"), example="+998901234567"),
               Col(gettext_noop("Academic degree"), example="phd", allowed=("phd", "dsc", "professor")),
               Col(gettext_noop("Position"), example="docent", allowed=("assistant", "senior_lecturer", "docent", "professor", "head")),
               Col(gettext_noop("Department code"), True, "FIN", as_text=True), Col(gettext_noop("Specialization")),
               Col(gettext_noop("Weekly load"), example="18", help=gettext_noop("Max lessons per week")), Col(gettext_noop("Max lessons per day"), example="4"),
               Col(gettext_noop("Work days"), example="Mon-Fri", help=ALL_DAYS_HINT), Col(gettext_noop("Works from lesson"), example="1"), Col(gettext_noop("Works until lesson"), example="6"),
               Col(gettext_noop("Lecture subjects"), example="MATH101, PHYS101", help=gettext_noop("Subject codes"), as_text=True),
               Col(gettext_noop("Practice subjects"), example="MATH101", as_text=True), Col(gettext_noop("Lab subjects"), as_text=True),
               Col(gettext_noop("Active"), example="yes", allowed=("yes", "no")))

    def clean(self, r, ctx):
        from apps.scheduling.grid import load_grid
        from apps.teachers.models import Teacher

        ns = len(load_grid().slots)
        name, email, phone = r.text("full_name", 200), r.email("email"), r.text("phone", 30)
        degree = r.choice("academic_degree", [(v, label) for v, label in Teacher.Degree.choices if v])
        position, dcode = r.choice("position", Teacher.Position.choices), r.code("department_code", 20)
        specialization, load = r.text("specialization", 200), r.integer("weekly_load", 1, 84)
        daily, days = r.integer("max_lessons_per_day", 1, ns), r.weekdays("work_days")
        w_from, w_to, active = r.integer("works_from_lesson", 1, ns), r.integer("works_until_lesson", 1, ns), r.boolean("active")
        quals = {k: r.codes(f"{k}_subjects") for k in ("lecture", "practice", "lab")}
        if not r.ok:
            return None
        department = ctx.ref(r, "department_code", dcode, ctx.departments(), norm_code, _("Department"))
        if department is None:
            return None
        existing = ctx.teachers_by_email().get(email.lower()) if email else ctx.teachers_by_name().get((fold(name), department.pk))
        _scope_existing(r, ctx, existing, "full_name")
        extra = None
        if any(quals.values()):
            extra = {}
            for k, codes in quals.items():
                unknown = [c for c in codes if norm_code(c) not in ctx.subjects()]
                if unknown:
                    r.fail(f"{k}_subjects", _("unknown subject code(s): %(codes)s.") % {"codes": ", ".join(unknown)})
                extra[k] = [ctx.subjects()[norm_code(c)] for c in codes if norm_code(c) in ctx.subjects()]
        data = {"full_name": name, "department": department}
        for field_name, value in (("email", email), ("phone", phone), ("academic_degree", degree), ("position", position),
                                  ("specialization", specialization), ("weekly_load", load), ("max_daily_lessons", daily),
                                  ("work_days", days), ("work_from_slot", w_from), ("work_to_slot", w_to), ("is_active", active)):
            put(data, field_name, value)
        a, b = eff(data, existing, Teacher, "work_from_slot"), eff(data, existing, Teacher, "work_to_slot")
        if a is not None and b is not None and a > b:
            r.fail("works_until_lesson", _("cannot be before the first lesson."))
        if not r.ok:
            return None
        key = ("e", email.lower()) if email else ("n", fold(name), department.pk)
        return Cleaned(key, data, existing, {"qualifications": extra})

    def after_apply(self, obj, c, ctx):
        from apps.teachers.models import TeacherSubject

        quals = c.extra.get("qualifications")
        if quals is None:
            return
        wanted = {}
        for kind, flag in (("lecture", "can_lecture"), ("practice", "can_practice"), ("lab", "can_lab")):
            for subject in quals[kind]:
                wanted.setdefault(subject.pk, {"can_lecture": False, "can_practice": False, "can_lab": False})[flag] = True
        TeacherSubject.objects.filter(teacher=obj).exclude(subject_id__in=wanted).delete()
        for sid, flags in wanted.items():
            TeacherSubject.objects.update_or_create(teacher=obj, subject_id=sid, defaults=flags)


# ---------------------------------------------------------------------------------------------- groups / students
class GroupSpec(Spec):
    key, label, singular, icon, perm = "group", gettext_lazy("Groups"), gettext_lazy("group"), "bi-collection", "group.manage"
    description = gettext_lazy("Study groups. Faculty and programme by code; the programme must belong to the faculty. Imported by name.")
    key_label = gettext_lazy("group name")
    columns = (Col(gettext_noop("Name"), True, "ECO-101", as_text=True), Col(gettext_noop("Faculty code"), True, "ECON", as_text=True),
               Col(gettext_noop("Programme code"), True, "5230100", aliases=("program code",), as_text=True), Col(gettext_noop("Course"), True, "1", help=gettext_noop("1 up to the programme's years")),
               Col(gettext_noop("Semester number"), example="1", help=gettext_noop("1-12, empty = any")), Col(gettext_noop("Student count"), example="25", help=gettext_noop("Planned size; follows enrolled students once there are any")),
               Col(gettext_noop("Study form"), example="full_time", allowed=("full_time", "part_time", "evening", "distance")),
               Col(gettext_noop("Language"), example="uz", allowed=("uz", "ru", "en", "other")), Col(gettext_noop("Class days"), example="Mon-Sat", help=ALL_DAYS_HINT),
               Col(gettext_noop("Active"), example="yes", allowed=("yes", "no")))

    def clean(self, r, ctx):
        from apps.groups import validators as gv
        from apps.groups.models import Group

        name, fcode, pcode = r.text("name", 50), r.code("faculty_code", 20), r.code("programme_code", 30)
        course, sem, size = r.integer("course", 1, 6), r.integer("semester_number", 1, 12), r.integer("student_count", 0, 5000)
        form, lang = r.choice("study_form", Group.StudyForm.choices), r.choice("language", Group.Language.choices)
        days, active = r.weekdays("class_days"), r.boolean("active")
        if not r.ok:
            return None
        faculty = ctx.ref(r, "faculty_code", fcode, ctx.faculties(), norm_code, _("Faculty"))
        program = ctx.ref(r, "programme_code", pcode, ctx.programs(), norm_code, _("Programme"))
        existing = ctx.groups().get(fold(name))
        _scope_existing(r, ctx, existing, "name")
        if faculty and program and program.department.faculty_id != faculty.pk:
            r.fail("programme_code", _("programme %(programme)s does not belong to faculty %(faculty)s.") % {"programme": program.code, "faculty": faculty.code})
        if program and course and course > program.years:
            r.fail("course", _("%(programme)s lasts %(years)s years.") % {"programme": program.code, "years": program.years})
        if size is not None and not (existing is not None and existing.pk in ctx.groups_with_students()):
            try:
                gv.validate_group_fits_rooms(size, _("Group %(name)s") % {"name": name})
            except DjangoValidationError as exc:
                r.fail("student_count", exc.messages[0])
        if not r.ok:
            return None
        data = {"name": name, "faculty": faculty, "program": program, "course": course}
        for field_name, value in (("semester_number", sem), ("study_form", form), ("language", lang), ("class_days", days), ("is_active", active)):
            put(data, field_name, value)
        if existing is None or existing.pk not in ctx.groups_with_students():     # enrolments own the size once they exist
            put(data, "student_count", size)
        return Cleaned(fold(name), data, existing)


class StudentSpec(Spec):
    key, label, singular, icon, perm = "student", gettext_lazy("Students"), gettext_lazy("student"), "bi-people", "student.manage"
    description = (gettext_lazy("Students. Give the group (then faculty, programme and course follow it) or the faculty + programme codes. "
                   "Imported by student ID. Accounts are not created by the import."))
    key_label = gettext_lazy("student ID")
    columns = (Col(gettext_noop("Student ID"), True, "2026001", as_text=True), Col(gettext_noop("Full name"), True, "Karimova Dilnoza"),
               Col(gettext_noop("Group"), help=gettext_noop("Group name; decides faculty, programme and course"), example="ECO-101", as_text=True),
               Col(gettext_noop("Faculty code"), help=gettext_noop("Only when there is no group"), as_text=True), Col(gettext_noop("Programme code"), help=gettext_noop("Only when there is no group"), aliases=("program code",), as_text=True),
               Col(gettext_noop("Course"), help=gettext_noop("Only when there is no group")), Col(gettext_noop("Study form"), example="full_time", allowed=("full_time", "part_time", "evening", "distance")),
               Col(gettext_noop("Language"), example="uz", allowed=("uz", "ru", "en", "other")),
               Col(gettext_noop("Status"), example="active", allowed=("active", "leave", "graduated", "expelled")))

    def clean(self, r, ctx):
        from apps.groups import validators as gv
        from apps.groups.models import Group
        from apps.students.models import Student

        sid, name, gname = r.text("student_id", 30), r.text("full_name", 200), r.text("group", 50)
        fcode, pcode, course = r.code("faculty_code", 20), r.code("programme_code", 30), r.integer("course", 1, 6)
        form, lang, status = r.choice("study_form", Group.StudyForm.choices), r.choice("language", Group.Language.choices), r.choice("status", Student.Status.choices)
        if not r.ok:
            return None
        existing = ctx.students().get(fold(sid))
        _scope_existing(r, ctx, existing, "student_id")
        group = faculty = program = None
        if gname:
            group = ctx.ref(r, "group", gname, ctx.groups(), fold, _("Group"))
            if group is not None:
                faculty, program, course = group.faculty, group.program, group.course
                if fcode and fcode != norm_code(faculty.code):
                    r.fail("faculty_code", _("group %(group)s belongs to faculty %(faculty)s.") % {"group": group.name, "faculty": faculty.code})
                if pcode and pcode != norm_code(program.code):
                    r.fail("programme_code", _("group %(group)s studies programme %(programme)s.") % {"group": group.name, "programme": program.code})
        elif existing is None and not (fcode and pcode):
            r.fail("group", _("give the group, or both the faculty and programme codes."))
        else:
            faculty = ctx.ref(r, "faculty_code", fcode, ctx.faculties(), norm_code, _("Faculty")) if fcode else (existing.faculty if existing else None)
            program = ctx.ref(r, "programme_code", pcode, ctx.programs(), norm_code, _("Programme")) if pcode else (existing.program if existing else None)
            if faculty and program and program.department.faculty_id != faculty.pk:
                r.fail("programme_code", _("programme %(programme)s does not belong to faculty %(faculty)s.") % {"programme": program.code, "faculty": faculty.code})
            if program and course and course > program.years:
                r.fail("course", _("%(programme)s lasts %(years)s years.") % {"programme": program.code, "years": program.years})
        counted = 0
        if r.ok and group is not None and eff({"status": status} if status else {}, existing, Student, "status") == Student.Status.ACTIVE:
            counted = 0 if (existing is not None and existing.group_id == group.pk and existing.status == Student.Status.ACTIVE) else 1
            try:
                gv.validate_group_fits_rooms(ctx.active_in_group(group) + counted, _("Group %(name)s") % {"name": group.name})
            except DjangoValidationError as exc:
                r.fail("group", exc.messages[0])
        if not r.ok:
            return None
        if group is not None:
            ctx.pending[group.pk] += counted
        data = {"student_id": sid, "full_name": name, "group": group, "faculty": faculty, "program": program}
        if group is None and gname is None and existing is not None:
            data.pop("group")
            data.pop("faculty", None) if faculty is existing.faculty else None
        put(data, "course", course)
        for field_name, value in (("study_form", form), ("language", lang), ("status", status)):
            put(data, field_name, value)
        return Cleaned(fold(sid), data, existing)


# ------------------------------------------------------------------------------------------------ curriculum
class CurriculumSpec(Spec):
    key, label, singular, icon, perm = "curriculum", gettext_lazy("Curriculum"), gettext_lazy("curriculum row"), "bi-journal-text", "curriculum.manage"
    description = (gettext_lazy("The study plan: which subject a programme/course studies in a semester and how many lessons per week. "
                   "Semester by academic year + term. Imported by semester + programme + course + subject. "
                   "Weekly counts left empty on a NEW row are taken from the subject."))
    key_label = gettext_lazy("semester + programme + course + subject")
    columns = (Col(gettext_noop("Academic year"), True, "2026-2027", "Name of an existing academic year"), Col(gettext_noop("Term"), True, "autumn", "autumn / spring (or 1 / 2)", allowed=("autumn", "spring")),
               Col(gettext_noop("Programme code"), True, "5230100", aliases=("program code",), as_text=True), Col(gettext_noop("Course"), True, "1", help=gettext_noop("1 up to the programme's years")),
               Col(gettext_noop("Subject code"), True, "MATH101", as_text=True), Col(gettext_noop("Credits"), example="5"),
               Col(gettext_noop("Lecture hours"), example="32", help=gettext_noop("Per semester")), Col(gettext_noop("Practice hours"), example="32"), Col(gettext_noop("Lab hours"), example="0"),
               Col(gettext_noop("Lectures per week"), example="1", help=gettext_noop("Lessons per week, a multiple of the block size")), Col(gettext_noop("Practices per week"), example="1"), Col(gettext_noop("Labs per week"), example="0"),
               Col(gettext_noop("Lecture block"), example="1", help=gettext_noop("Consecutive lessons per lecture session: 1 or 2"), allowed=("1", "2")),
               Col(gettext_noop("Practice block"), example="1", allowed=("1", "2")), Col(gettext_noop("Lab block"), example="1", allowed=("1", "2")),
               Col(gettext_noop("Joint lecture"), example="no", help=gettext_noop("yes = one lecture for all groups of the programme and course"), allowed=("yes", "no")))

    def clean(self, r, ctx):
        from apps.curriculum.models import CurriculumItem

        year, term = r.text("academic_year", 20), r.choice("term", [(1, "Autumn"), (2, "Spring")])
        pcode, course, scode = r.code("programme_code", 30), r.integer("course", 1, 6), r.code("subject_code", 30)
        credits = r.integer("credits", 0, 60)
        hours = {k: r.integer(f"{k}_hours", 0, 2000) for k in ("lecture", "practice", "lab")}
        weekly = {k: r.integer(f"{k}s_per_week", 0, 40) for k in ("lecture", "practice", "lab")}
        blocks = {k: r.choice(f"{k}_block", [(1, "1"), (2, "2")]) for k in ("lecture", "practice", "lab")}
        stream = r.boolean("joint_lecture")
        if not r.ok:
            return None
        semester = ctx.semesters().get((fold(year), term))
        if semester is None:
            if term == 1:
                r.fail("academic_year", _("no Autumn semester exists in academic year '%(year)s'. Create it under Administration first.") % {"year": year})
            else:
                r.fail("academic_year", _("no Spring semester exists in academic year '%(year)s'. Create it under Administration first.") % {"year": year})
        program = ctx.ref(r, "programme_code", pcode, ctx.programs(), norm_code, _("Programme"))
        subject = ctx.subjects().get(scode)
        if subject is None:
            r.fail("subject_code", _("subject '%(scode)s' was not found. Import or create it first.") % {"scode": scode})
        if not r.ok:
            return None
        existing = ctx.curriculum().get((semester.pk, program.pk, course, subject.pk))
        _scope_existing(r, ctx, existing, "programme_code")
        data = {"semester": semester, "program": program, "course": course, "subject": subject}
        put(data, "credits", credits)
        for k in ("lecture", "practice", "lab"):
            put(data, f"{k}_hours", hours[k])
            put(data, f"{k}s_per_week", weekly[k])
            put(data, f"{k}_block", blocks[k])
        put(data, "lecture_stream", stream)
        if existing is None and not any(weekly.values()):          # same defaulting as the curriculum form
            for k in ("lecture", "practice", "lab"):
                data[f"{k}s_per_week"] = getattr(subject, f"{k}s_per_week")
                data[f"{k}_hours"] = hours[k] if hours[k] is not None else getattr(subject, f"{k}_hours")
                if blocks[k] is None and subject.lesson_pairs == 2 and data[f"{k}s_per_week"] % 2 == 0:
                    data[f"{k}_block"] = 2
            data.setdefault("credits", subject.credits)
        probe = CurriculumItem(**{**{f.name: getattr(existing, f.name) for f in CurriculumItem._meta.concrete_fields
                                     if f.name != "id"}, **data}) if existing is not None else CurriculumItem(**data)
        try:
            probe.clean()
        except DjangoValidationError as exc:
            for message in exc.messages:
                r.fail_row(message)
        if not r.ok:
            return None
        return Cleaned((semester.pk, program.pk, course, subject.pk), data, existing)


SPECS = [FacultySpec, DepartmentSpec, ProgramSpec, CampusSpec, BuildingSpec, RoomTypeSpec, ClassroomSpec, SubjectSpec, TeacherSpec,
         GroupSpec, StudentSpec, CurriculumSpec]
for _i, _spec in enumerate(SPECS, start=1):
    _spec.order = _i
BY_KEY = {s.key: s for s in SPECS}
MODELS = {
    "faculty": "faculties.Faculty", "department": "departments.Department", "program": "departments.Program", "campus": "buildings.Campus",
    "building": "buildings.Building", "roomtype": "classrooms.RoomType", "classroom": "classrooms.Classroom", "subject": "subjects.Subject",
    "teacher": "teachers.Teacher", "group": "groups.Group", "student": "students.Student", "curriculum": "curriculum.CurriculumItem",
}


def get_spec(key):
    cls = BY_KEY.get(key)
    return cls() if cls else None


def model_of(spec):
    from django.apps import apps
    return apps.get_model(MODELS[spec.key])
