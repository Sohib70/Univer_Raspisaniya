# `university_instance` — BITTA universitetning mustaqil Django ilovasi

Markaziy platforma (`../central_platform`) har bir universitet uchun shu kodning **alohida nusxasini** (alohida jarayon/konteyner, alohida PostgreSQL bazasi, alohida `.env`) ishga tushiradi.
Bitta nusxa boshqa universitetning ma'lumotini ko'rmaydi: bazaga ulanish faqat o'z rolining paroli bilan, markaz kalitlari `.env` ga yozilmaydi.

## Tuzilma

| Papka | Vazifasi |
|---|---|
| `config/` | sozlamalar (`.env` yoki `INSTANCE_ENV_FILE` orqali), URL, Celery |
| `apps/core/` | umumiy: CRUD dvigateli (`crud.py`), ko'rinish doirasi (`scoping.py`), dekoratorlar, universitet profili/sozlamalari, `/internal/stats/` (markaz uchun sonlar) |
| `apps/accounts/` | foydalanuvchilar, rollar, ruxsatlar matritsasi, kirish bloklash, **support access** |
| `apps/*` (akademik) | fakultet, kafedra/yo'nalish, bino/xona, o'qituvchi, guruh/talaba, fan, o'quv reja, yuklama — pastdagi jadval |
| `apps/imports/` | Excel import (README bor) |
| `apps/optimization/` | OR-Tools CP-SAT generator + UI (README bor) |
| `apps/scheduling/` | jadval ko'rinishlari, versiyalar, validator, e'lon qilish (README bor) |
| `apps/exports/` | PDF/Excel eksport (README bor) |
| `apps/audit/`, `apps/notifications/`, `apps/analytics/` | audit jurnali, bildirishnomalar (qo'ng'iroqcha + e-mail), boshqaruv paneli raqamlari |
| `tests/` | pytest (har bir modul uchun); brauzer testlari Playwright bilan |

## Akademik modullar (hammasi bir xil `Crud` dvigateli ustida)

Ro'yxat + qidiruv + filtr + sahifalash (`/<prefix>/`, `/<prefix>/table/`, `new/`, `<id>/edit/`, `<id>/delete/`), har endpoint **ruxsat + qator doirasi** tekshiradi va auditga yozadi.
O'chirish — tasdiqlash oynasi (SweetAlert2) orqali; boshqa yozuvlar bog'liq bo'lsa `409` va tushunarli xabar bilan rad etiladi ("it is still used by …").

| Modul | URL prefiksi | Modellar | Yozish ruxsati |
|---|---|---|---|
| `faculties` | `/faculties/` | Faculty | `faculty.manage` |
| `departments` | `/departments/`, `/programs/` | Department, Program | `department.manage` |
| `buildings` | `/campuses/`, `/buildings/`, `/building-transfers/` | Campus, Building, BuildingTransfer (binolar orasidagi o'tish vaqti) | `building.manage` |
| `classrooms` | `/room-types/`, `/classrooms/` (+ `<id>/availability/`) | RoomType, Classroom, ClassroomUnavailability | `classroom.manage` |
| `teachers` | `/teachers/` (+ `<id>/availability/`) | Teacher, TeacherSubject, TeacherSlot | `teacher.manage` |
| `groups` | `/groups/` | Group | `group.manage` |
| `students` | `/students/` | Student | `student.manage` |
| `subjects` | `/subjects/` | Subject | `subject.manage` |
| `curriculum` | `/curriculum/` | CurriculumItem (semestr × yo'nalish × kurs × fan; haftalik darslar soni) | `curriculum.manage` |
| `academic_years` | `/academic-years/`, `/semesters/`, `/lesson-times/`, `/calendar/` | AcademicYear, Semester, TimeSlot (juftliklar), CalendarEvent | `settings.manage` |
| `workloads` | `/requirements/…` | LessonRequirement (generatorning kirishi), Workload — o'quv rejadan avto-hosil qilish, qo'lda/ommaviy tahrir, o'qituvchi biriktirish | `workload.manage` |
| `notifications` | `/notifications/` | Notification | (har kim o'zinikini) |
| `audit` | `/audit-log/` | AuditLog — faqat qo'shiladi, tahrirlash/o'chirish yo'q | `audit.view` (ko'rish) |

> Ruxsat nomlari `apps/accounts/permissions.py` da; rollar: `university_admin, rector, pro_rector, study_department, dean, department_head, teacher, student`
> (+ ichki `support` — odam emas, markaz yordam xodimining vaqtinchalik, faqat o'qish identifikatori).

## Tillar (uz / ru / en)

`LocaleMiddleware` + til almashtirgich (tanlov cookie'da va foydalanuvchi hisobida: `User.language`); boshlangʻich til — `.env` dagi `DEFAULT_LANGUAGE`.
Tarjimalar: `locale/{uz,ru}/LC_MESSAGES/django.po` va `djangojs.po` (JS matnlari, `/jsi18n/`), `.mo` repozitoriyda turadi. Excel importi uch tildagi sarlavha/qiymatlarni tushunadi
(`apps/imports/parsers.py`). Model maydon nomlari: `python manage.py extract_field_labels`. Toʻliq qoʻllanma: `../docs/I18N.md`.

## Ishga tushirish (dev)

```bash
cd university_instance
cp ../deploy/env.instance.example .env      # DB_*, SECRET_KEY ni to'ldiring
python manage.py migrate && python manage.py runserver
celery -A config.celery worker -Q <slug> -l info      # generator va importlar uchun
```
Ishlab chiqarishda buni platforma o'zi qiladi (`docs/DEPLOYMENT.md`). Testlar: `DB_NAME=uni_ttb python -m pytest -q -p no:cacheprovider -W ignore` (docs/OPERATIONS.md, "Sinash").
