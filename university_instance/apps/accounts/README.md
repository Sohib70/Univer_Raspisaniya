# `apps.accounts` — foydalanuvchilar, rollar, ruxsatlar, kirish himoyasi, support access

## Rollar va ruxsatlar

Rol (`User.Role`) + **ruxsatlar matritsasi** (`RolePermission`): qaysi rol nima qila oladi. Standart qiymatlar `permissions.py` da; universitet administratori matritsani
`/permissions/` sahifasida tahrirlaydi. Administratorning o'zi qulflab qo'yilmasligi uchun `PROTECTED` ruxsatlar (`permission.manage`, `user.manage`, `support.manage`) olib tashlanmaydi.
Ko'rinish doirasi (`scope.py`): administrator, rektor, prorektor, o'quv bo'limi — hamma; dekan — o'z fakulteti; kafedra mudiri — o'z kafedrasi; o'qituvchi va talaba — faqat o'zi (o'z jadvali). Fakultet/kafedrasi biriktirilmagan dekan/mudir hech narsa ko'rmaydi (xavfsiz standart).
Har view `apps.core.decorators.permission_required` bilan, har so'rov esa doira bilan cheklanadi.

## Kirish himoyasi

`LoginAttempt`: xato urinishlar foydalanuvchi nomi (katta-kichik harfga e'tiborsiz) bo'yicha 5 tadan, IP bo'yicha 20 tadan keyin 10 daqiqaga bloklanadi; blok paytida to'g'ri parol ham o'tmaydi
(tekshiruv parol tekshiruvidan **oldin**). Muvaffaqiyatli kirish hisoblagichni tozalaydi. Parolni administrator tiklaydi (`/users/<id>/reset-password/`), foydalanuvchi o'zi almashtiradi (`/account/password/`).

## Support access (texnik yordam kirishi)

Markaziy platforma xodimi universitetning akademik ma'lumotini **faqat shu universitet administratori ruxsat bergandagina** ko'ra oladi.

1. Administrator `/support/` da ruxsat beradi (`support.manage`): muddat (1, 4 yoki 24 soat) va sabab. `SupportGrant` yaratiladi va **bir martalik 16 belgili kod** (`XXXX-XXXX-XXXX-XXXX`) ko'rsatiladi; bazada faqat uning hash'i, kod ishlatilgach grant "iste'mol qilinadi".
2. Kodni yordam muhandisiga o'zi aytadi. Muhandis markazda kodni kiritadi → markaz **imzolangan 90 soniyalik token** yasaydi (`v, u, code, eng, iat, exp, n`; HMAC, kalit — universitetning `SUPPORT_SIGNING_KEY`).
3. `/support/enter/` tokenni tekshiradi (imzo, muddat, universitet nomi, bir martalik `n`, kod, ruxsat hali amalda) va cheklangan `support` rolidagi sessiya ochadi.

Cheklovlar: rol qat'iy `directory.view, schedule.view_all, analytics.view, audit.view` (faqat o'qish); `SupportSessionMiddleware` har bir `POST/PUT/PATCH/DELETE` ni to'sadi
(faqat `/support/end/` mumkin), har so'rovda ruxsat tirikligini tekshiradi; muddat tugasa yoki administrator qaytarib olsa sessiya darhol yopiladi;
foydalanuvchilar ro'yxatida support foydalanuvchilari ko'rinmaydi; har ko'rish `support.view`/`support.blocked` sifatida audit jurnaliga tushadi. Banner har sahifada ko'rinadi.

## Testlar

`tests/test_instance.py` (kirish/rollar/ruxsatlar), `tests/test_support_access.py` (31 ta: token, muddat, bir martalik, faqat o'qish, qaytarib olish, audit).
