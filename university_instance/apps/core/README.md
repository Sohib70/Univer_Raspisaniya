# `apps.core` — umumiy qatlam

* **`crud.py`** — deklarativ CRUD dvigateli: `Crud(key, prefix, model, form_class, columns, filters, search_fields, view_perm, manage_perm, …)` ro'yxat, jadval (AJAX), yaratish/tahrirlash (modal),
  o'chirish (tasdiq) endpointlarini hosil qiladi. Har endpoint ruxsat va qator doirasini tekshiradi, o'zgarishni auditga yozadi, javob `{"ok": bool, "message": str}`.
  `base_filter` kancasi ro'yxatdan yozuvlarni yashirish uchun (masalan support foydalanuvchilari).
* **`scoping.py`** — "kim nimani ko'ra oladi": querysetni foydalanuvchi doirasiga toraytiradi.
* **`decorators.py`** — `permission_required(code)`; ruxsat yo'q bo'lsa 403 (AJAX uchun JSON).
* **`availability.py`** — haftalik bandlik jadvali: o'qituvchi (band / afzal) va xona (mavjud emas); bir sahifa, katakni bosib holat almashtiriladi, "Saqlash" egasining barcha qatorlarini bitta tranzaksiyada almashtiradi va auditga yozadi.
* **`models.py`** — `UniversityProfile` (nomi, logo, aloqa), `InstanceSettings` (bitta qator: ish kunlari, para jadvali — boshlanish, davomiylik, tanaffus, uzun tanaffus; binolar/kampuslar orasidagi standart o'tish vaqti; guruhning kunlik darslar chegarasi va generator standartlari).
* **`uploads.py`** — rasm (logo) yuklashni tekshirish: hajm chegarasi, kengaytma ro'yxati (png/jpg/jpeg/webp), haqiqiy rasm ekanligi; SVG skript tashishi mumkinligi uchun rad etiladi.
* **`internal.py`** — `GET /internal/stats/`: markaz uchun **faqat sonlar** (foydalanuvchi, o'qituvchi, talaba, guruh). `X-Stats-Time` + HMAC `X-Stats-Signature` talab qilinadi,
  aks holda `404`; nginx bu yo'lni internetga chiqarmaydi. Support foydalanuvchilari hisobga kirmaydi.
* **`navigation.py`, `context_processors.py`, `templatetags/`** — yon menyu (ruxsatga qarab), banner va yordamchi filtrlar.

Testlar: `tests/test_crud_pagination.py`, `tests/test_internal_stats.py` (11 ta), umumiy `tests/test_instance.py`.
