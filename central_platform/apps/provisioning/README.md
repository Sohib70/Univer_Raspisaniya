# `apps.provisioning` — yangi universitet uchun nusxa va baza yaratish (idempotent, qayta urinish mumkin)

Universitet ro'yxatdan o'tganda (`apps.universities.services.register_university`) `ProvisioningJob` yaratiladi va Celery vazifasi **9 qadamni** ketma-ket bajaradi.
Har qadam o'z natijasini jobga yozadi (parollarsiz); yiqilgan qadamdan keyin "Retry" aynan o'sha qadamdan davom etadi, avval bajarilganlarni buzmaydi.

| # | Qadam | Nima qiladi |
|---|---|---|
| 1 | `allocate` | subdomen, bo'sh port (`INSTANCE_PORT_START..END`), kod versiyasi (default release yoki `INSTANCE_CODE_VERSION`) |
| 2 | `create_db_role` | universitetga **alohida** PostgreSQL roli (`NOSUPERUSER NOCREATEDB NOCREATEROLE NOREPLICATION`), parol markazda shifrlangan saqlanadi |
| 3 | `create_database` | **alohida** baza, egasi shu rol; `PUBLIC` dan CONNECT olib tashlanadi; klaster yopilganini tekshiradi |
| 4 | `write_env` | nusxaning `.env` fayli (mode 600): faqat o'ziga kerakli qiymatlar — markaz kalitlari yoki boshqa universitet ma'lumoti **yo'q** |
| 5 | `migrate` | nusxa migratsiyalari faqat o'z bazasiga |
| 6 | `bootstrap` | rollar, ruxsatlar matritsasi, universitet administratori |
| 7 | `configure_routing` | nginx vhost (`TLS_MODE`: none / wildcard / certbot), reload |
| 8 | `start_instance` | web + worker (jarayon yoki Docker konteyner), sog'liq tekshiruvi |
| 9 | `deliver_credentials` | administratorga **bir martalik** havola e-mail bilan; parol e-mailda ham, logda ham yo'q |

## PostgreSQL huquqlari (muhim)

Ishlab chiqarishda provisioning roli **superuser emas** (`CREATEDB CREATEROLE`; `createrole_self_grant='set, inherit'` — PG16 da `CREATE DATABASE ... OWNER` va o'chirish uchun shart).
`deploy/postgres/init/01-roles-and-hardening.sh` klaster yaratilganda buni bir marta qiladi: `postgres`, `template1` va markaziy bazani hamma rollarga yopadi.
Dastur har ishga tushishda (`db.harden_cluster`) holatni **tekshiradi** va yopilmagan bo'lsa jimgina o'tkazib yubormay, aniq xato bilan to'xtaydi.
`ensure_role` ham: superuser bo'lmagan provisioner roli mavjud rolning atributlarini o'zgartira olmaydi, shuning uchun faqat parolni almashtiradi va atributlarni **tekshiradi** (xavfli rol topilsa — rad etadi).

## Testlar

`tests/test_provisioning.py` (haqiqiy rol, baza, jarayon), `tests/test_provisioner_privileges.py` (superuser bo'lmagan rol bilan haqiqiy PG16),
`tests/test_isolation.py`, `tests/test_deploy.py` (init skripti toza klasterda). Butun markaziy to'plam superuser bo'lmagan provisioner bilan ham o'tadi (docs/OPERATIONS.md, "Sinash").
