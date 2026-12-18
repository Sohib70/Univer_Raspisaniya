# `central_platform` — UniSchedule markaziy platformasi

Yagona markaziy Django ilovasi. U universitetlarni ro'yxatdan o'tkazadi, har biri uchun **alohida nusxa** (jarayon yoki Docker konteyner) va **alohida PostgreSQL bazasi** yaratadi,
holatini kuzatadi, zaxiralaydi, yangilaydi va to'xtatadi. **Universitetning akademik ma'lumoti (guruh, dars, o'qituvchi, jadval) bu yerda yo'q** —
markaz faqat reestrni, sog'liqni va umumiy sonlarni biladi; o'quv ma'lumotiga faqat universitet administratori bergan, muddatli, faqat o'qish ruxsati bilan kirish mumkin.

## Modullar

| Modul | Vazifasi | README |
|---|---|---|
| `accounts`, `audit` | markaziy administratorlar, kirishni bloklash, audit jurnali (UI + CSV) | `apps/audit/README.md` |
| `universities` | reestr, ro'yxatdan o'tkazish, ro'yxat/kartochka ekranlari | `apps/universities/README.md` |
| `provisioning` | 9 qadamli yaratish (rol → baza → .env → migrate → routing → ishga tushirish → bir martalik kirish havolasi) | `apps/provisioning/README.md` |
| `instance_manager` | jarayon/Docker runner, nginx vhost, release'lar, yangilash va orqaga qaytarish | `apps/instance_manager/README.md` |
| `monitoring` | sog'liq tekshiruvlari, dashboard, foydalanish sonlari | `apps/monitoring/README.md` |
| `backups` | har universitet uchun zaxira / atomik tiklash / saqlash siyosati | `apps/backups/README.md` |
| `subscriptions` | obuna holatlari, sinov muddati, majburlash (suspend/activate) | `apps/subscriptions/README.md` |
| `support` | universitet ma'lumotiga vaqtinchalik, faqat o'qish, auditga yoziladigan texnik yordam kirishi | `apps/support/README.md` |

Fon vazifalari (`CELERY_BEAT_SCHEDULE`, `config/settings.py`): sog'liq tekshiruvi (5 daqiqa), tungi zaxira (`BACKUP_HOUR`), obuna majburlash (har soat :15), sog'liq tarixini tozalash (03:30).

## Tillar (uz / ru / en)

Interfeys uch tilda; til almashtirgich chap panelda (cookie `django_language`). Har bir universitetning **"Interfeys tili"** maydoni (`UniversityRegistry.language`, standart `uz`)
bor — provisioning uni nusxaning `.env` fayliga `DEFAULT_LANGUAGE` qilib yozadi va birinchi xatni shu tilda yuboradi. Tarjimalar: `locale/{uz,ru}/LC_MESSAGES/django.po` (+ `.mo`, repozitoriyda turadi).
Model maydon nomlari: `python manage.py extract_field_labels` (→ `config/field_labels.py`). Toʻliq qoʻllanma: `../docs/I18N.md`.

## Ishga tushirish (dev)

```bash
cd central_platform
export CENTRAL_DB_NAME=unischedule_central CENTRAL_DB_USER=unischedule CENTRAL_DB_PASSWORD=devpass   # yoki .env
python manage.py migrate && python manage.py createsuperuser
python manage.py runserver 8000
celery -A config.celery worker -l info & celery -A config.celery beat -l info
```
Dev'da `INSTANCE_RUNNER=process` (standart): universitet nusxasi OS jarayoni sifatida `../university_instance` kodidan ishga tushadi, `TLS_MODE=none`.
Ishlab chiqarish — Docker: `docs/DEPLOYMENT.md`. Barcha sozlamalar `config/settings.py` da (har biri `env()` orqali) va `deploy/env.central.example` da izohlangan.

## Xavfsizlik qoidalari (qisqacha)

* Universitet bazasi paroli markaziy bazada **shifrlangan** (`FIELD_ENCRYPTION_KEY`, Fernet); jurnalga, e-maillarga, audit'ga yozilmaydi (`audit.record` kalitlarni maskalaydi).
* Administratorga boshlang'ich parol e-mail bilan emas, **bir martalik havola** orqali beriladi.
* Har universitet — o'z roli (`NOSUPERUSER NOCREATEDB ...`) va bazasi; boshqa baza va `postgres`/markaziy bazaga `CONNECT` yopiq (`provisioning.db.harden_cluster` tekshiradi).
* `/django-admin/login/` markaziy kirish ko'rinishiga yo'naltiriladi, shuning uchun parolni bloklashsiz taxmin qilish mumkin emas.
* Xavfli amallar (tiklash, orqaga qaytarish) universitet kodini terib tasdiqlashni talab qiladi.

## Testlar

`python -m pytest -q -p no:cacheprovider -W ignore tests` — haqiqiy PostgreSQL rollari/bazalari, haqiqiy nusxa jarayonlari, haqiqiy `pg_dump/pg_restore`, `nginx -t`, `docker compose config`
(portlar 19000–19399, **bir vaqtda faqat bitta sessiya**). Ishlab chiqarishga o'xshash rejim (superuser bo'lmagan provisioner): `docs/OPERATIONS.md`, "Sinash".
