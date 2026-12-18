# `apps.imports` — Excel (.xlsx) dan ommaviy import

Universitet ma'lumotlarini (fakultet, kafedra, yo'nalish, kampus, bino, xona turi, xona, fan, o'qituvchi, guruh, talaba, o'quv reja) Excel fayldan yuklash.
**Hech narsa tasdiqlanmaguncha saqlanmaydi**, xato bo'lsa butun import ortga qaytariladi.

## Oqim

```
Shablon yuklab olish → faylni to'ldirish → yuklash → TEKSHIRUV (yozmaydi) → qatorma-qator ko'rib chiqish → tasdiqlash (BITTA tranzaksiya) → tarix
```

| Qadam | Nima bo'ladi |
|---|---|
| Shablon (`/import/<kalit>/template/`) | `Data` varag'i faqat sarlavhalar (majburiy ustun `*` bilan; misol qator **yo'q**, chunki uni tasodifan import qilib yuborish mumkin) + `Help` varag'i (ustun, majburiy, misol, ruxsat etilgan qiymatlar). Kod ustunlari matn formatida, yes/no ustunlarda ochiladigan ro'yxat |
| Yuklash (`POST /import/<kalit>/upload/`) | kengaytma, hajm (`MAX_UPLOAD_BYTES`=5 MB), zip xavfsizligi (makros, parol, zip-bomba, ≤300 qism), ≤60 ustun, ≤`MAX_IMPORT_ROWS` (20 000) qator, sarlavhadan keyin ma'lumot bor; har bir qator tekshiriladi. Rad etilgan fayl **saqlanmaydi** |
| Ko'rib chiqish (`/import/jobs/<id>/`) | jami / to'g'ri / xatoli qatorlar; "xatoli / to'g'ri / hammasi" yorliqlari (AJAX, sahifalash); xato katak qizil, sabab yonida |
| Xatolar hisoboti (`errors.xlsx`) | faqat xatoli qatorlar + `Errors` ustuni; xuddi shu fayl tuzatilib qayta yuklanishi mumkin; formula inyeksiyasidan himoyalangan (`=`, `+`, `-`, `@` bilan boshlangan matn `'` bilan) |
| Tasdiqlash (`POST .../commit/`) | fayl **qayta** o'qiladi va joriy ma'lumotga nisbatan **qayta tekshiriladi**; xatoli qator bo'lsa faqat `valid_only=1` bilan (faqat to'g'ri qatorlar). Bitta tranzaksiya: biror qator yiqilsa hammasi qaytariladi, job `FAILED` bo'ladi, ichki xato matni foydalanuvchiga ko'rsatilmaydi |
| Tarix (`/import/history/`) | holat filtri, sahifalash; yozuvni o'chirish **import qilingan ma'lumotga tegmaydi** |

Mavjud yozuv (kod/e-mail/nom bo'yicha) **yangilanadi**, yangisi yaratiladi. Bo'sh qoldirilgan ixtiyoriy ustun mavjud qiymatni o'zgartirmaydi.

## Ruxsatlar va izolyatsiya

* Bo'lim uchun `import.run`, har bir ma'lumot turi uchun qo'shimcha o'zining `*.manage` ruxsati (masalan, fakultet — `faculty.manage`: o'quv bo'limi fakultet import qila olmaydi, kafedra/guruh/fanlarni qila oladi).
* Dekan/kafedra mudiri/o'qituvchi/talaba/rektor — `import.run` yo'q → 403. Dekan ruxsat matritsasi orqali berilsa, qidiruvlar uning doirasi bilan cheklanadi (`entities.Context`).
* Job'ni faqat yaratuvchi ko'radi; boshqasiga **404**. Universitet admini hammasini ko'radi.
* AJAX xatolari JSON (`{"ok": false, "message"}`), HTML 500 emas. Har bir amal auditga yoziladi (`import.validate/commit/failed/delete`).

## Fayllar

| Fayl | Vazifasi |
|---|---|
| `entities.py` | Har bir tur uchun `Spec`: ustunlar (`Col`), bitta qatorni tekshirish (`clean`), yozish (`apply`), `Context` (doira bilan qidiruvlar, fayl ichidagi band qiymatlar) |
| `parsers.py` | Xavfsiz o'qish (zip tekshiruvi, read-only, `data_only` — formula hisoblanmaydi) |
| `validators.py` | Katak tozalash (matn, son, ha/yo'q, tanlov, hafta kunlari), `escape_formula` |
| `services.py` | `start_job`, `commit_job`, `delete_job`, `rows_page`, `error_workbook`, `template_workbook`, `jobs_page` |
| `views.py`, `urls.py` | UI qatlami; `templates/imports/*`, `static/css/imports.css`, `static/js/imports.js` |

## Testlar

```bash
cd university_instance
DB_NAME=uni_dev_test python -m pytest -q -p no:cacheprovider -W ignore tests/test_imports.py
TT_SHOTS=/tmp/shots DB_NAME=uni_dev_test python -m pytest -q -p no:cacheprovider -W ignore tests/test_import_browser.py   # Playwright
```

`test_imports.py` (58): barcha 12 shablonning o'qilishi, tekshiruv yozmasligi, qator xatolari, begona/zararli fayllar (xls, csv, soxta zip, makros, zip-bomba, juda ko'p qator/ustun), commit (yaratish → yangilash, ikki marta import yo'q, `valid_only`, o'rtada yiqilganda to'liq rollback, preview'dan keyin o'zgargan ma'lumot), xatolar hisoboti formula-xavfsizligi, ruxsatlar, job izolyatsiyasi, CSRF/metod, to'liq HTTP oqimi.
`test_import_browser.py`: haqiqiy brauzerda fayl tanlash, noto'g'ri turni brauzerning o'zi rad etishi, xatolar/to'g'ri/hammasi yorliqlari, tasdiqlash oynasi, bekor qilish, hisobotni yuklab olish, telefon.

## Testlar topgan va tuzatilgan xatolar

* `parsers.read_table`: read-only rejimda openpyxl har qatorni `max_col` gacha to'ldiradi → **har bir haqiqiy fayl** "60 dan ortiq ustun" deb rad etilardi.
* `Spec.apply`: `self.model` hech qachon o'rnatilmagan (`None`) → **har bir commit** `TypeError` bilan yiqilardi.
* Faqat sarlavhali (ma'lumotsiz) fayl "0 qator" bilan jim qabul qilinardi — endi aniq xabar bilan rad etiladi.

## Cheklovlar

* Interfeys tili hozircha inglizcha. Kod ustunlari formatini (harf/raqam) model darajasida tekshirish yo'q — ilovaning boshqa yo'llari bilan bir xil.
