# `apps.scheduling` — dars jadvali, versiyalar, tahrirlash

Tayyor (generatsiya qilingan) jadvalni **ko'rsatadi**, **tekshiradi**, **versiyalaydi**, **e'lon qiladi** va qo'lda **tahrirlashga** imkon beradi.
Jadvalni tuzish (OR-Tools) bu yerda emas — u `apps.optimization` da.

## Qatlamlar

| Fayl | Vazifasi |
|---|---|
| `models.py` | `ScheduleVersion`, `LessonSession`, `ScheduleChange` (o'zgarishlar tarixi) |
| `services.py` | Barcha yozuvlar: `validate_version`, `approve`, `revoke_approval`, `publish`, `archive`, `clone_version`, `edit_session`, `add_session`, `delete_session`. Konflikt bo'lsa `EditConflict` ko'taradi |
| `validator.py` | Qattiq qoidalar (guruh/o'qituvchi/xona to'qnashuvi, xona sig'imi va turi, o'qituvchi malakasi, band vaqt, haftalik limit, bo'shliqlar…) — butun versiya va bitta o'zgarish uchun |
| `selectors.py` | Faqat o'qish: `timetable_data` (doira — scope — shu yerda majburlanadi), `version_options`, `semester_choices`, `unplaced_requirements`, `conflict_ids` |
| `grid.py`, `presenters.py`, `reports.py` | Hafta setkasi, kartalar, tekshiruv hisoboti, solishtirish, tarix |
| `views.py` | Jadval sahifasi (`/timetable/`) + AJAX qismi (`_result.html`) |
| `version_views.py` | Versiyalar ro'yxati, tafsilot, tekshirish/tasdiqlash/e'lon/arxiv/klon, solishtirish |
| `edit_views.py` | Dars tahrirlash/qo'shish/o'chirish (modal formalar + drag-and-drop) |
| `urls.py` | `timetable`, `version_list`, `version_detail`, `version_compare|validate|approve|revoke|publish|archive|clone`, `session_add`, `session_form|edit|delete` |

## Versiya hayot sikli

```
DRAFT ──(qoidalar buzilmasa)──▶ VALIDATED ──▶ APPROVED ──▶ PUBLISHED ──▶ ARCHIVED
  ▲                                │              │
  └──────── tahrir/revoke ─────────┴──────────────┘
```

* Yangi e'lon qilingan versiya oldingisini **arxivlaydi** — hech narsa o'chirilmaydi.
* `APPROVED`/`PUBLISHED`/`ARCHIVED` versiyani tahrirlab bo'lmaydi (avval klonlanadi).
* O'qituvchi va talaba **faqat PUBLISHED** versiyani ko'radi; qoralamalar ularga ko'rinmaydi.
* Dars qo'lda o'zgartirilsa, o'zgarish **saqlanishidan oldin** barcha qoidalar bilan tekshiriladi; qoida buzilsa HTTP 409 + `conflict: true, errors: [...]` qaytadi va hech narsa saqlanmaydi.
* Har bir o'zgarish `ScheduleChange` ga yoziladi (kim, qachon, nima — oldin/keyin).

## Ruxsatlar

Ruxsat nomlari `apps/accounts/permissions.py` dagi rol matritsasidan olinadi:

| Amal | Ruxsat | Rollar |
|---|---|---|
| Barcha jadvallarni ko'rish (o'z doirasida) | `schedule.view_all` | admin, rektor, prorektor, o'quv bo'limi, dekan, kafedra mudiri |
| Faqat o'z jadvalini ko'rish | `schedule.view_own` | o'qituvchi, talaba |
| Tekshirish / tahrirlash / klon | `schedule.edit` | admin, o'quv bo'limi |
| Tasdiqlash | `schedule.approve` | admin, o'quv bo'limi, rektor, prorektor |
| E'lon qilish / arxivlash | `schedule.publish` | admin, o'quv bo'limi |
| Generatsiya | `schedule.generate` | admin, o'quv bo'limi |

Doira (`all` / `faculty` / `department` / `self`) `apps.core.scoping` orqali qo'llanadi: dekan faqat o'z fakulteti, o'qituvchi faqat o'z darslari, talaba faqat o'z guruhi.

## Ekranlar

* `/timetable/` — hafta setkasi (3 ta parallel qator), guruh/o'qituvchi/xona/fakultet/kafedra rejimi, qidiruv, kun va tur filtri (hammasi AJAX, URL yangilanadi), telefonda kun bo'yicha ro'yxat, bosib chiqarish (print CSS). `data-` atributlari bilan JS (`static/js/timetable.js`).
* `/versions/` — versiyalar jadvali (holat, sifat, tekshiruv natijasi, amallar).
* `/versions/<id>/` — tafsilot: tekshiruv hisoboti (har bir buzilish jadvaldagi darsga havola), sifat ko'rsatkichlari, kunlik yuklama diagrammasi (Chart.js), boshqa versiya bilan solishtirish, o'zgarishlar tarixi.

PDF/Excel tugmalari `timetable_export` URL mavjud bo'lgandagina chiqadi (`apps.exports`).

## Testlar

```bash
cd university_instance
DB_NAME=uni_dev_test python -m pytest -q -p no:cacheprovider -W ignore tests/test_timetable_views.py tests/test_validator.py
# brauzer (Playwright, Chromium):
TT_SHOTS=/tmp/shots DB_NAME=uni_dev_test python -m pytest -q -p no:cacheprovider -W ignore tests/test_timetable_browser.py
```

* `test_timetable_views.py` — **haqiqiy generatsiya qilingan** jadval ustida: rejimlar, filtrlar, doira izolyatsiyasi (o'qituvchi/talaba/dekan), qoralama yashirinligi, holat o'tishlari va ruxsatlar, e'lon arxivlashi, konflikt (409), tahrirlash tarixi, begona versiya 404.
* `test_timetable_browser.py` — haqiqiy brauzerda: qidiruv, tahrirlash oynasi, "o'zgarish yo'q" xabari, qorong'u rejim, versiyalar sahifalari, telefonda gorizontal siljish yo'qligi.
* `test_validator.py` — har bir qoida alohida.

## Cheklovlar / ochiq masalalar

* Interfeys tili hozircha inglizcha.
* Kartalarda uzun fan nomi 3 parallel qatorda qisqartiriladi (to'liq nomi `title` atributida va tahrirlash oynasida).
