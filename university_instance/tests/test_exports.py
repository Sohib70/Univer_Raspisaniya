"""PDF / Excel export of the timetable against a REAL generated timetable.

The export must show exactly what the screen shows (scope, draft invisibility, modes), never leak other people's lessons,
never turn a malicious subject name into a spreadsheet formula, and tell the person what to change when there is nothing to export.
"""
import io
import subprocess
from types import SimpleNamespace

import pytest
from django.test import Client
from django.urls import reverse
from openpyxl import load_workbook
from pypdf import PdfReader

from apps.audit.models import AuditLog
from apps.exports import services, xlsx
from apps.optimization import services as opt
from apps.scheduling import services as sched
from apps.scheduling.models import ScheduleVersion
from tests import factories as F

pytestmark = pytest.mark.django_db(transaction=True)
S = ScheduleVersion.Status


def login(user):
    c = Client()
    c.force_login(user)
    return c


@pytest.fixture
def uni(world, planner):
    run = opt.start_run(planner, world["semester"], time_limit=10)
    run.refresh_from_db()
    version = run.versions.order_by("variant").first()
    assert version is not None and version.sessions.count() > 0
    return SimpleNamespace(world=world, planner=planner, version=version, c=login(planner))


def publish(uni):
    assert uni.version.status == S.VALIDATED, uni.version.validation_errors
    sched.approve(uni.version, uni.planner)
    published, _ = sched.publish(uni.version, uni.planner)
    return published


def url(fmt):
    return reverse("timetable_export", kwargs={"fmt": fmt})


def pdf_text(resp):
    reader = PdfReader(io.BytesIO(resp.content))
    return "\n".join(p.extract_text() or "" for p in reader.pages), len(reader.pages)


def workbook(resp):
    return load_workbook(io.BytesIO(resp.content))


def subject_names(uni):
    return {s.subject.name for s in uni.version.sessions.select_related("subject")}


# ------------------------------------------------------------------------------------------------ PDF
def test_pdf_of_the_whole_timetable(uni):
    resp = uni.c.get(url("pdf"), {"version": uni.version.pk})
    assert resp.status_code == 200
    assert resp["Content-Type"] == "application/pdf" and resp.content.startswith(b"%PDF-")
    assert resp["Content-Disposition"].startswith("attachment; filename=\"timetable-") and resp["Content-Disposition"].endswith(".pdf\"")
    assert resp["X-Content-Type-Options"] == "nosniff" and "no-store" in resp["Cache-Control"]
    text, pages = pdf_text(resp)
    assert pages >= 1
    assert all(n in text for n in subject_names(uni)), "every subject of the version is printed"
    assert "Page 1 of" in text


def test_a_draft_pdf_is_watermarked_and_a_published_one_is_not(uni):
    draft, _ = pdf_text(uni.c.get(url("pdf"), {"version": uni.version.pk}))
    assert "NOT PUBLISHED" in draft
    publish(uni)
    final, _ = pdf_text(uni.c.get(url("pdf")))
    assert "NOT PUBLISHED" not in final and "Published" in final


def test_uzbek_letters_survive_in_pdf_and_excel(uni):
    session = uni.version.sessions.select_related("subject").first()
    subject = session.subject
    subject.name = "Oʻzbek tili: ўқув ғоя ҳаёт №1"
    subject.save()
    text, _ = pdf_text(uni.c.get(url("pdf"), {"version": uni.version.pk}))
    assert "Oʻzbek tili" in text and "ўқув ғоя ҳаёт" in text
    wb = workbook(uni.c.get(url("xlsx"), {"version": uni.version.pk}))
    flat = " ".join(str(c.value) for ws in wb for row in ws.iter_rows() for c in row if c.value)
    assert "Oʻzbek tili: ўқув ғоя ҳаёт №1" in flat


def test_pdf_survives_hostile_text(uni):
    subject = uni.version.sessions.select_related("subject").first().subject
    subject.name = "<b>Bold</b> & <para>x</para> <font color='red'>"
    subject.save()
    resp = uni.c.get(url("pdf"), {"version": uni.version.pk})
    assert resp.status_code == 200
    text, _ = pdf_text(resp)
    assert "<b>Bold</b>" in text                      # printed literally, not interpreted as markup


# ------------------------------------------------------------------------------------------------ Excel
def test_excel_has_a_grid_sheet_and_a_flat_lesson_list(uni):
    resp = uni.c.get(url("xlsx"), {"version": uni.version.pk})
    assert resp.status_code == 200 and "spreadsheetml" in resp["Content-Type"] and resp.content[:2] == b"PK"
    wb = workbook(resp)
    assert wb.sheetnames[-1] == "Lessons" and len(wb.sheetnames) == 2
    lessons = wb["Lessons"]
    assert lessons.max_row - 1 == uni.version.sessions.count()
    header = [c.value for c in lessons[1]]
    assert header[:3] == ["Section", "Day", "Lesson"]
    grid = wb[wb.sheetnames[0]]
    printed = " ".join(str(c.value) for row in grid.iter_rows() for c in row if c.value)
    assert all(n in printed for n in subject_names(uni))
    assert "NOT PUBLISHED" in printed                 # draft banner on the sheet as well


def test_excel_never_turns_text_into_formulas(uni):
    subject = uni.version.sessions.select_related("subject").first().subject
    subject.name = '=HYPERLINK("http://evil.example","click")'
    subject.save()
    wb = workbook(uni.c.get(url("xlsx"), {"version": uni.version.pk}))
    for ws in wb:
        for row in ws.iter_rows():
            for c in row:
                assert c.data_type != "f", f"{ws.title}!{c.coordinate} is a formula: {c.value!r}"
    flat = [c.value for ws in wb for row in ws.iter_rows() for c in row if isinstance(c.value, str)]
    assert any("HYPERLINK" in v for v in flat)         # shown as text, quoted


def test_sheet_titles_are_valid_and_unique():
    used = set()
    a = xlsx.sheet_title("Group: A/B [1]?*", used)
    b = xlsx.sheet_title("Group: A/B [1]?*", used)
    c = xlsx.sheet_title("x" * 80, used)
    assert not set(a) & set("[]*?/\\:") and len(c) == 31
    assert a != b and a.lower() != b.lower() and len(b) <= 31
    assert xlsx.sheet_title("", used)


# ------------------------------------------------------------------------------------------------ one entity / everything
def test_single_group_pdf_and_excel_contain_only_that_group(uni):
    group = uni.world["groups"][0]
    entries = uni.version.sessions.filter(groups=group).select_related("subject")
    assert entries.exists()
    q = {"version": uni.version.pk, "mode": "group", "entity": group.pk}
    wb = workbook(uni.c.get(url("xlsx"), q))
    lessons = wb["Lessons"]
    assert lessons.max_row - 1 == entries.count()
    assert all(group.name in (row[11] or "") for row in lessons.iter_rows(min_row=2, values_only=True))
    assert group.name in wb.sheetnames[0] or group.name in str(wb[wb.sheetnames[0]]["A1"].value)


def test_export_everything_makes_one_section_per_entity_that_has_lessons(uni):
    from apps.groups.models import Group

    q = {"version": uni.version.pk, "mode": "group", "all": "1"}
    wb = workbook(uni.c.get(url("xlsx"), q))
    with_lessons = Group.objects.filter(sessions__version=uni.version).distinct().count()
    assert with_lessons > 1
    assert len(wb.sheetnames) == with_lessons + 1
    text, pages = pdf_text(uni.c.get(url("pdf"), q))
    assert pages >= with_lessons                        # one page (or more) per group
    # the flat list holds each lesson once per group it is taught to
    total = sum(uni.version.sessions.filter(groups=g).count() for g in Group.objects.filter(sessions__version=uni.version).distinct())
    assert wb["Lessons"].max_row - 1 == total


def test_export_everything_respects_the_cap(uni, monkeypatch):
    monkeypatch.setattr(services, "MAX_SECTIONS", 1)
    resp = uni.c.get(url("pdf"), {"version": uni.version.pk, "mode": "group", "all": "1"})
    assert resp.status_code == 422 and "at most 1" in resp.content.decode()


def test_teacher_room_and_faculty_modes_export_everything(uni):
    for mode in ("teacher", "room", "faculty", "department"):
        resp = uni.c.get(url("xlsx"), {"version": uni.version.pk, "mode": mode, "all": "1"})
        assert resp.status_code == 200, mode
        assert len(workbook(resp).sheetnames) >= 2, mode


def test_filters_apply_to_the_export_and_are_printed(uni):
    first = uni.version.sessions.select_related("subject").first()
    q = {"version": uni.version.pk, "q": first.subject.code}
    wb = workbook(uni.c.get(url("xlsx"), q))
    rows = list(wb["Lessons"].iter_rows(min_row=2, values_only=True))
    assert rows and all(first.subject.code in (r[5] or "") for r in rows)
    assert f"Search: {first.subject.code}" in str(wb[wb.sheetnames[0]]["A2"].value)


# ------------------------------------------------------------------------------------------------ refusals the person can act on
def test_nothing_to_export_says_why(uni):
    r = uni.c.get(url("pdf"), {"version": uni.version.pk, "q": "no-such-thing-xyz"})
    assert r.status_code == 422 and "no lesson matches" in r.content.decode()
    r = uni.c.get(url("xlsx"), {"version": uni.version.pk, "mode": "group"})
    assert r.status_code == 422 and "Choose a" in r.content.decode() and "export all" in r.content.decode()
    r = uni.c.get(url("pdf"), {"version": uni.version.pk, "mode": "teacher", "entity": 987654})
    assert r.status_code == 422                                          # tampered entity: nothing is queried


def test_no_version_at_all(world, planner):
    r = login(planner).get(url("pdf"))
    assert r.status_code == 422 and "no timetable" in r.content.decode().lower()


def test_unknown_format_method_and_anonymous(uni):
    assert uni.c.get(url("docx"), {"version": uni.version.pk}).status_code == 404
    assert uni.c.get(url("exe")).status_code == 404
    assert uni.c.post(url("pdf")).status_code == 405
    anonymous = Client().get(url("pdf"))
    assert anonymous.status_code == 302 and "login" in anonymous["Location"]


# ------------------------------------------------------------------------------------------------ scope: the export is never wider than the screen
def test_teacher_exports_only_own_lessons_and_only_when_published(uni):
    s = uni.version.sessions.select_related("teacher").first()
    user = F.make_user("teacher")
    s.teacher.user = user
    s.teacher.save(update_fields=["user"])
    c = login(user)
    assert c.get(url("xlsx")).status_code == 422                          # a draft does not exist for a teacher
    publish(uni)
    rows = list(workbook(c.get(url("xlsx")))["Lessons"].iter_rows(min_row=2, values_only=True))
    assert rows and all(r[8] == s.teacher.full_name for r in rows)
    other = uni.version.sessions.exclude(teacher=s.teacher).first().teacher
    tamper = c.get(url("xlsx"), {"mode": "teacher", "entity": other.pk})
    rows = list(workbook(tamper)["Lessons"].iter_rows(min_row=2, values_only=True)) if tamper.status_code == 200 else []
    assert all(r[8] == s.teacher.full_name for r in rows)
    assert c.get(url("xlsx"), {"mode": "teacher", "all": "1"}).status_code in (200, 422)
    wb = workbook(c.get(url("xlsx"), {"mode": "teacher", "all": "1"}))
    assert all(r[8] == s.teacher.full_name for r in wb["Lessons"].iter_rows(min_row=2, values_only=True))


def test_student_exports_only_the_own_group(uni):
    group = uni.world["groups"][0]
    user = F.make_user("student")
    F.make_student(group=group, user=user)
    publish(uni)
    c = login(user)
    rows = list(workbook(c.get(url("xlsx")))["Lessons"].iter_rows(min_row=2, values_only=True))
    assert rows and all(group.name in (r[11] or "") for r in rows)
    other = uni.world["groups"][1]
    tamper = c.get(url("xlsx"), {"mode": "group", "entity": other.pk})
    if tamper.status_code == 200:
        assert all(group.name in (r[11] or "") for r in workbook(tamper)["Lessons"].iter_rows(min_row=2, values_only=True))
    everything = c.get(url("pdf"), {"mode": "group", "all": "1"})
    assert everything.status_code in (200, 422)
    if everything.status_code == 200:
        text, _ = pdf_text(everything)
        assert other.name not in text or group.name in text


def test_dean_of_another_faculty_gets_nothing(uni):
    publish(uni)
    own = login(F.make_user("dean", faculty=uni.world["faculty"]))
    stranger = login(F.make_user("dean", faculty=F.make_faculty()))
    assert own.get(url("pdf")).status_code == 200
    r = stranger.get(url("pdf"))
    assert r.status_code == 422
    assert stranger.get(url("xlsx"), {"mode": "group", "all": "1"}).status_code == 422


def test_export_all_never_widens_what_a_person_may_see(uni):
    group = uni.world["groups"][0]
    user = F.make_user("student")
    F.make_student(group=group, user=user)
    publish(uni)
    r = login(user).get(url("xlsx"), {"mode": "teacher", "all": "1"})          # modes beyond "week" are not offered to a student
    assert r.status_code == 200
    wb = workbook(r)
    assert len(wb.sheetnames) == 2                                              # their own timetable, not one sheet per teacher
    assert all(group.name in (row[11] or "") for row in wb["Lessons"].iter_rows(min_row=2, values_only=True))


# ------------------------------------------------------------------------------------------------ audit
def test_every_download_is_audited(uni):
    before = AuditLog.objects.filter(action="timetable.export").count()
    uni.c.get(url("pdf"), {"version": uni.version.pk})
    uni.c.get(url("xlsx"), {"version": uni.version.pk, "mode": "group", "all": "1"})
    uni.c.get(url("pdf"), {"version": uni.version.pk, "q": "no-such-thing-xyz"})        # refused: nothing was handed out, nothing logged
    logs = list(AuditLog.objects.filter(action="timetable.export").order_by("id"))
    assert len(logs) == before + 2
    assert logs[-2].user_id == uni.planner.pk and logs[-2].changes["format"] == "pdf"
    assert logs[-1].changes["all"] is True and logs[-1].changes["sections"] > 1


# ------------------------------------------------------------------------------------------------ real rendering
def test_pdf_is_a_valid_document_for_poppler(uni, tmp_path):
    resp = uni.c.get(url("pdf"), {"version": uni.version.pk, "mode": "group", "all": "1"})
    path = tmp_path / "t.pdf"
    path.write_bytes(resp.content)
    info = subprocess.run(["pdfinfo", str(path)], capture_output=True, text=True)
    if info.returncode == 127:
        pytest.skip("poppler is not installed")
    assert info.returncode == 0, info.stderr
    assert "A4" in info.stdout or "842" in info.stdout                    # landscape A4
    fonts = subprocess.run(["pdffonts", str(path)], capture_output=True, text=True).stdout
    assert "DejaVu" in fonts and "yes" in fonts.split("\n", 2)[2]          # embedded (the person's printer has no such font)


def test_dump_files_for_a_visual_check(uni):
    """Writes the PDFs/xlsx to $TT_SHOTS when set (to look at them with pdftoppm); otherwise a plain smoke test."""
    import os
    from pathlib import Path

    out = os.environ.get("TT_SHOTS")
    group = uni.world["groups"][0]
    files = {"draft-all-groups.pdf": ({"mode": "group", "all": "1"}, "pdf"), "draft-week.pdf": ({}, "pdf"),
             "group.xlsx": ({"mode": "group", "entity": group.pk}, "xlsx")}
    for name, (query, fmt) in files.items():
        resp = uni.c.get(url(fmt), {"version": uni.version.pk, **query})
        assert resp.status_code == 200
        if out:
            Path(out).mkdir(parents=True, exist_ok=True)
            Path(out, name).write_bytes(resp.content)


# ------------------------------------------------------------------------------------------------ the interface language
@pytest.mark.parametrize("language, words, english", [
    ("ru", ["Лекция", "Страница 1 из", "Понедельник"], ["Lecture", "Practice", "Laboratory", "Page 1 of"]),
    ("uz", ["Maʼruza", "1-bet", "Dushanba"], ["Lecture", "Practice", "Laboratory", "Page 1 of"]),
])
def test_exports_follow_the_language_of_the_person(uni, language, words, english):
    uni.planner.language = language
    uni.planner.save()
    c = login(uni.planner)
    text, _ = pdf_text(c.get(url("pdf"), {"version": uni.version.pk, "kind": "lecture"}))
    assert all(w in text for w in words), text[:600]
    assert not any(e in text for e in english), [e for e in english if e in text]
    wb = workbook(c.get(url("xlsx"), {"version": uni.version.pk}))
    flat = " ".join(str(cell.value) for ws in wb for row in ws.iter_rows() for cell in row if cell.value)
    assert words[0] in flat and "generated" not in flat and not any(e in flat for e in english[:3])
