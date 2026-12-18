# `apps.audit` va `apps.accounts` — markaziy audit jurnali, kirish himoyasi

## Audit jurnali (`PlatformAuditLog`)

Markaziy platformadagi har bir muhim amal bitta joyga yoziladi: `apps.audit.services.record(action, *, actor=None, target="", request=None, **meta)`.
Kalitlari `password`, `secret`, `token`, `db_password` bo'lgan qiymatlar **maskalanadi**. IP manzil `utils.client_ip` orqali olinadi
(`TRUST_PROXY_HEADERS=1` bo'lsagina `X-Forwarded-For` ga ishoniladi — aks holda soxtalashtirish mumkin).

Ko'rish: `GET /audit/` (qidiruv `q`, `action`, `from`, `to`, 30 tadan sahifalash; noto'g'ri sana tushuntiriladi va e'tiborsiz qoldiriladi) va
`GET /audit/export.csv` (xuddi shu filtr; ko'pi bilan 10 000 qator; `=`, `+`, `-`, `@` bilan boshlanadigan qiymatlar formula bo'lib ketmasligi uchun neytrallanadi).
Ekranda **o'zgartirish ham, o'chirish ham yo'q**.

## Kirish (`apps.accounts`)

* `PlatformAdmin` — markaziy administrator (universitet foydalanuvchilari bilan hech qanday aloqasi yo'q).
* **Bruteforce'dan himoya:** bir foydalanuvchi nomiga `LOGIN_MAX_FAILURES` (5) ta xato urinishdan keyin, yoki bitta IP dan 4 baravar ko'p urinishdan keyin
  `LOGIN_LOCK_MINUTES` (10) daqiqaga bloklanadi. To'g'ri parol o'sha paytda ham o'tmaydi. Muvaffaqiyatli kirish hisoblagichni nolga qaytaradi.
  Foydalanuvchi nomi katta-kichik harfga e'tiborsiz sanaladi. Xabar foydalanuvchi mavjudligini **oshkor qilmaydi**.
* Audit: `login`, `logout`, `login.failed`, `login.locked`.

## Ishlab chiqarish sozlamalari (`DJANGO_DEBUG=0` bo'lganda)

`SESSION_COOKIE_SECURE`, `CSRF_COOKIE_SECURE`, HSTS, `SECURE_SSL_REDIRECT`. Nginx orqasida: `TRUST_PROXY_HEADERS=1` (→ `SECURE_PROXY_SSL_HEADER`) va
`CSRF_TRUSTED_ORIGINS=https://central.example.uz`.

## Test

`tests/test_security.py` (15 ta): bloklash, IP bo'yicha bloklash, hisoblagich tozalanishi, xabar bir xilligi, audit filtrlari, sahifalash, CSV, ishlab chiqarish sozlamalari.
