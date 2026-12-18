# `apps.monitoring` — boshqaruv paneli (dashboard), sog'liq tekshiruvlari va statistika

## Sog'liq tekshiruvi

`monitoring.check_all` (Celery beat: har 5 daqiqada) har bir `active` universitetni tekshiradi: web javob beradimi, Celery worker tirikmi, baza ulanishi, disk,
javob vaqti, kod versiyasi. Natija `InstanceHealth` ga yoziladi. `AUTO_RESTART_WORKER=1` bo'lsa, o'lgan worker qayta ishga tushiriladi.
Qo'lda: `POST /health/check-all/`, `POST /universities/<slug>/health/`.

## Foydalanish statistikasi (faqat sonlar)

Markaz nusxadan **faqat hisoblar**ni oladi (`/internal/stats/`: foydalanuvchilar, o'qituvchilar, talabalar, guruhlar, …). Hech qanday ism, jadval yoki shaxsiy ma'lumot o'tmaydi.
So'rov HMAC bilan imzolanadi (`X-Stats-Time`, `X-Stats-Signature`, `stats:<slug>:<ts>`); imzo noto'g'ri/eski bo'lsa nusxa `404` qaytaradi.
Nusxaning nginx'i `/internal/` ni internetga **chiqarmaydi** (qarang: `deploy/`).

## Boshqaruv paneli (`GET /`)

Universitetlar soni/holati, jami foydalanuvchi/o'qituvchi/talaba/guruh, har bir universitet uchun oxirgi sog'liq, worker holati va foydalanuvchilar soni,
hamda **"Needs attention"** paneli: javob bermayotgan nusxa, o'lik worker, `BACKUP_STALE_DAYS` kundan beri zaxirasi yo'q, muddati tugayotgan/tugagan obuna.

## Saqlash

`monitoring.prune` (har kuni 03:30) `HEALTH_RETENTION_DAYS` (30) kundan eski tekshiruvlarni o'chiradi.

## Test

`tests/test_monitoring.py`, `tests/test_dashboard.py` (12 ta, haqiqiy nusxa bilan).
