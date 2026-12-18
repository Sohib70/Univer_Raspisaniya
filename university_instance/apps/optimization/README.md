# `apps.optimization` — avtomatik jadval generatori (OR-Tools CP-SAT)

Dars talablaridan (`apps.workloads`) to'liq jadval variantlarini hisoblaydi, har birini mustaqil validator bilan tekshiradi va
`apps.scheduling` ga **qoralama versiya** sifatida saqlaydi. E'lon qilish alohida (tasdiqlash → e'lon) bosqich.

## Qatlamlar

| Fayl | Vazifasi |
|---|---|
| `models.py` | `ScheduleRun` — bitta ishga tushirish: holat, bosqich, foiz, log, variantlar, joylanmagan darslar, to'qnashuvlar |
| `builder.py` | DB → toza `engine.Problem` (guruhlar, o'qituvchilar, xonalar, band vaqtlar, qulflangan nagruzka, o'zgartirilmaydigan darslar) |
| `diagnostics.py` | Solverdan **oldin** aniq muammolar: o'qituvchi yo'q, xona yo'q/sig'maydi, boshlanish vaqti yo'q, ortiqcha yuklangan odam |
| `engine.py`, `greedy.py` | CP-SAT modeli (qattiq qoidalar + maqsad funksiyasi), greedy boshlang'ich yechim, `evaluate` (variantlarni solishtirish) |
| `services.py` | `start_run`, `preflight`, `request_cancel`, `execute_run` (idempotent, heartbeat), `active_run` |
| `tasks.py` | Celery: `optimization.run_generator` |
| `selectors.py`, `forms.py`, `views.py`, `urls.py` | UI qatlami (faqat `schedule.generate` ruxsati) |

## Ishlash tartibi

1. **Start kartasi** (`/generator/`): semestr, "hamma guruh" yoki "tanlangan guruhlar" (qidiruv + fakultet filtri), umumiy hisoblash vaqti (5…3600 s), variantlar soni (1…5), seed.
   Tanlangan guruhlar rejimida boshqa guruhlar **e'lon qilingan versiyadagi** darslarini saqlab qoladi.
2. **Oldindan tekshiruv** (`POST /generator/preflight/`): hech narsa yozmaydi; nechta dars/guruh/o'qituvchi/xona va hal bo'lmaydigan muammolar (`NO_TEACHER`, `NO_ROOM`, `TEACHER_OVERLOAD`…) ni oddiy tilda ko'rsatadi.
3. **Boshlash** (`POST /generator/start/`): bir semestrda bir vaqtda faqat bitta faol run. Run navbatga qo'yiladi (Celery), foydalanuvchi `/generator/runs/<id>/` sahifasiga o'tadi.
4. **Jonli progress**: sahifa `/generator/runs/<id>/status/` ni har 1,5 s da so'raydi (sahifa yashirin bo'lsa kamroq): bosqich, foiz, o'tgan vaqt, topilgan yechimlar soni, log. Tugagach sahifa o'zi qayta yuklanadi.
5. **To'xtatish** (`POST .../cancel/`): navbatdagi run darhol bekor bo'ladi; ishlayotgani solver tomonidan to'xtatiladi va **shu paytgacha topilgan eng yaxshi natija saqlanadi**.
6. **Natija**: har bir variant (Balanced / Compact for students / Compact for teachers) uchun holat, sifat bali, qoidabuzarlik soni, "Recommended" belgisi, timetable va versiya tafsilotiga havola; joylanmagan darslar jadvali (sababi bilan); "nima to'sqinlik qildi" (pre-check / solver / validator); to'liq log.

Hech bir to'liq yechim topilmasa, solver "qisman" rejimda qayta ishlaydi: qaysi darslar joylanmaganini ko'rsatadigan qoralama saqlanadi, lekin u **hech qachon tasdiqlanmaydi**.

## Ishonchlilik

* Celery task idempotent: tugagan run qayta ishlamaydi, ishlayotganini ikkinchi worker olmaydi, "o'lgan" (heartbeat eskirgan) run davom ettiriladi.
* Broker ishlamasa run "Failed" bo'ladi va logda sababi yoziladi (cheksiz "queued" qolmaydi).
* Run tugaganda bildirishnoma: muvaffaqiyatsiz/INFEASIBLE bo'lsa barcha jadval mas'ullariga (`generator_failed`), muvaffaqiyatli bo'lsa ishga tushirgan odamga.
* Har bir start/bekor qilish auditga yoziladi (`generator.start`, `generator.cancel`, `generator.finish`).

## Testlar

```bash
cd university_instance
DB_NAME=uni_dev_test python -m pytest -q -p no:cacheprovider -W ignore tests/test_generator.py tests/test_generator_views.py tests/test_perf_generator.py
TT_SHOTS=/tmp/shots DB_NAME=uni_dev_test python -m pytest -q -p no:cacheprovider -W ignore tests/test_generator_browser.py   # Playwright
```

* `test_generator.py` — servis: qattiq qoidalar saqlanishi, variantlar, INFEASIBLE tushuntirishi, idempotentlik, bildirishnoma.
* `test_generator_views.py` — ruxsatlar (rektor ham generatsiya qila olmaydi), CSRF, kiritish xatolari, pre-check, start, status JSON, to'xtatish, natija sahifalari.
* `test_perf_generator.py` — 16 guruh / ~100+ dars: pre-check tezligi va so'rovlar soni; 30 s byudjet ichida yechim.
* `test_generator_browser.py` — haqiqiy brauzer: guruh tanlash, pre-check, boshlash, jonli progress (worker o'rnini bajaruvchi oqim bilan), to'xtatish, telefon.

## Cheklovlar

* Interfeys tili hozircha inglizcha.
* Maksimal hisoblash vaqti 3600 s, variantlar 5 tagacha (`services.MAX_TIME_LIMIT`, `MAX_VARIANTS`).
