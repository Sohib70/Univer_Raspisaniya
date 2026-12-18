# `apps.universities` — universitetlarni ro'yxatdan o'tkazish va boshqarish ekranlari

* `UniversityRegistry` — markaziy reestr (nomi, kodi, turi, hudud, aloqa, administrator, holat `pending/provisioning/active/suspended/failed`, `suspended_by`).
  **Akademik ma'lumot (guruh, dars, o'qituvchi) bu yerda yo'q** — u faqat universitetning o'z bazasida.
* `services.register_university(form)` — bitta tranzaksiyada reestr yozuvi + provisioning job (boshlang'ich parol shifrlangan) + `Subscription` (sinov muddati) + audit; Celery faqat commit'dan keyin ishga tushadi.
* `forms.py` / `validators.py` — kod (2–30 belgi: harf, raqam, `-`, `_`), telefon, e-mail. Subdomen/slug koddan `make_unique_slug` bilan olinadi (band bo'lsa `-2`, `-3` qo'shiladi).
* Ekranlar (`@login_required`): `GET /universities/` (qidiruv, holat filtri, sahifalash), `GET|POST /universities/new/`, `GET /universities/<slug>/` (holat, provisioning jurnali,
  sog'liq, obuna, zaxiralar, versiya, yordam kirishi kartalari). To'xtatish/yoqish: `POST /universities/<slug>/status/` (`apps.instance_manager`).
* Hamma yozish amallari `PlatformAuditLog` ga tushadi.

Testlar: `tests/test_registration.py`.
