# `apps.support` — universitet ma'lumotiga **vaqtinchalik, faqat o'qish, auditga yoziladigan** texnik yordam kirishi

Markaziy administrator odatda universitetning o'quv ma'lumotini **ko'rmaydi**. Texnik yordam kerak bo'lsa, quyidagi yo'ldan boshqa yo'l yo'q:

1. Universitet administratori **o'z** nusxasida `Support access` (`/support/`) sahifasida ruxsat beradi (`SupportGrant`): necha soatga, nima uchun. Unga **bir martalik 16 belgili kod** ko'rsatiladi.
2. U kodni yordam muhandisiga o'zi aytadi (kod bazada ochiq saqlanmaydi — faqat hash; logga ham yozilmaydi).
3. Muhandis markaziy panelda `/universities/<slug>/support/` sahifasida **kodni va sababini** (5–200 belgi) kiritadi → `support.open_session` ushbu universitet uchun
   **imzolangan, 90 soniyalik** token yaratadi (HMAC, `v:1, u, code, eng, iat, exp, n`) va muhandisni universitet nusxasiga yo'naltiradi.
4. Nusxa tokenni tekshiradi (imzo, muddat, universitet, bir martalik `n`, kod, ruxsat hali amalda) va **cheklangan** `support` rolidagi sessiya ochadi.

## Nima cheklangan

* Rol qat'iy: `directory.view`, `schedule.view_all`, `analytics.view`, `audit.view` — **faqat ko'rish**. Foydalanuvchilar ro'yxatida yordam xodimlari ko'rinmaydi.
* `SupportSessionMiddleware` har qanday `POST/PUT/PATCH/DELETE` ni to'sadi (faqat "End session" mumkin) va har so'rovda ruxsat hali tirikligini tekshiradi.
* Ruxsat muddati tugasa yoki universitet administratori **qaytarib olsa** — sessiya darhol yopiladi.
* Har bir qadam **ikki tomonda ham** auditga yoziladi: markaziy `PlatformAuditLog` (`support.open`), universitet audit logi (`support.view`, `support.blocked`).
* Imzo kaliti — har bir universitet uchun alohida (`InstanceRegistry.support_key_enc`, shifrlangan); bitta universitetning tokeni boshqasida ishlamaydi.

## Test

`tests/test_support.py` (14 ta) — jumladan **haqiqiy** provayderlangan nusxa orqali to'liq zanjir. Nusxa tomoni: `university_instance/tests/test_support_access.py` (31 ta).
