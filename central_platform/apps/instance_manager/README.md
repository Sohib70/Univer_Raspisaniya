# `apps.instance_manager` — universitet nusxalarini ishga tushirish, versiyalar, yangilash va orqaga qaytarish

Har bir universitet — **o'zining** Django jarayoni (yoki Docker konteyneri) + Celery worker + o'z bazasi. Bu ilova ularni boshqaradi.

## Qismlar

| Fayl | Vazifasi |
|---|---|
| `runner.py` | `INSTANCE_RUNNER=process` — OS jarayonlari (dev / kichik server) |
| `docker_runner.py` | `INSTANCE_RUNNER=docker` — har bir universitet uchun alohida konteyner, xotira/CPU limiti (`DOCKER_MEMORY`, `DOCKER_CPUS`) |
| `routing.py` | subdomen → port/konteyner, nginx vhost yozish, `public_url` |
| `services.py` | `suspend(…, by="admin")`, `activate`, start/stop/restart |
| `releases.py` | versiyalarni ro'yxatga olish, yangilash va orqaga qaytarish mantig'i |
| `tasks.py` | `instances.upgrade`, `instances.rollback` (Celery) |

## Versiyalar (`CodeRelease`)

Release = kodning o'zgarmas nusxasi. `register_release` yo'lni **qat'iy tekshiradi**: faqat `RELEASES_ROOT` yoki `INSTANCE_TEMPLATE_DIR` ichida bo'lishi shart
(`../` bilan chiqib ketib bo'lmaydi). `set_default` yangi universitetlar qaysi versiya bilan boshlanishini belgilaydi.

## Yangilash (upgrade) — `execute_upgrade`

1. nusxani to'xtatish → 2. `pre_upgrade` zaxira → 3. release va `.env` dagi `CODE_VERSION` ni almashtirish → 4. `migrate` → 5. ishga tushirish →
6. `wait_healthy` (`UPGRADE_HEALTH_TIMEOUT` ichida **yangi versiya** javob berishi shart).

Istalgan qadam yiqilsa — **avtomatik orqaga qaytarish**: eski release + zaxiradagi baza tiklanadi, `UpgradeRecord` ga sabab yoziladi. Boshqa universitetlarga ta'sir qilmaydi.
`start_rollback` — qo'lda qaytarish (faqat oxirgi muvaffaqiyatli yangilanishni, `latest_rollbackable`), universitet slug'ini terib tasdiqlash bilan.

## Ekranlar

`GET /releases/` · `POST /releases/new/` · `POST /releases/<pk>/default/` · `GET /universities/<slug>/versions/` · `POST …/versions/upgrade/` ·
`POST …/versions/<pk>/rollback/` (confirm=slug). Hammasi auditga yoziladi (`release.register`, `instance.upgrade_*`, `instance.rollback_*`, …).

## Test

`tests/test_upgrades.py` (22 ta) — jumladan **haqiqiy** universitet nusxasida: muvaffaqiyatli yangilash, yiqilgan yangilash → avtomatik qaytarish, qo'lda qaytarish.
`tests/test_runner.py`, `tests/test_docker_runner.py` — ishga tushirish qatlami.
