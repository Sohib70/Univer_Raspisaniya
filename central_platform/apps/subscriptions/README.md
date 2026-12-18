# `apps.subscriptions` — universitet obunalari va ularni majburan qo'llash

Har bir universitetning **obuna tarixi** (`Subscription` qatorlari) bor; faqat BITTASI `is_active` (joriysi). Obunaning **holati saqlanmaydi**, har
safar bugungi sanadan hisoblanadi (`services.state_of`), shuning uchun u eskirib qolmaydi.

| Holat | Ma'nosi |
|---|---|
| `active` | tugash sanasi yo'q yoki `SUBSCRIPTION_WARN_DAYS` (14) kundan ko'p qolgan |
| `expiring` | 14 kundan kam qolgan |
| `grace` | tugagan, lekin `SUBSCRIPTION_GRACE_DAYS` (7) kundan oshmagan — universitet ishlaydi, administrator ogohlantiriladi |
| `expired` | grace tugagan → `enforce` universitetni to'xtatadi (`SUBSCRIPTION_ENFORCE=1` bo'lsa) |
| `none` | joriy obuna qatori umuman yo'q (`expired` kabi) |

## Majburlash (enforce)

`subscriptions.enforce` (Celery beat: har soatning 15-daqiqasi). Standart holatda **dry-run** (`SUBSCRIPTION_ENFORCE=0`): faqat nima qilishini loglaydi.
Ishlab chiqarishda `.env` ga `SUBSCRIPTION_ENFORCE=1` yozing.

* To'xtatgan narsa `UniversityRegistry.suspended_by = "subscription"` deb belgilanadi. Obuna yangilanishi bilan job uni **o'zi qayta yoqadi**.
* Odam (`suspended_by = "admin"`) to'xtatgan universitetni job HECH QACHON o'zi yoqmaydi.
* Ro'yxatdan o'tkazilganda `start_trial` avtomatik `SUBSCRIPTION_TRIAL_DAYS` (30) kunlik sinov obunasini yaratadi (0 = tugash sanasi yo'q).

## Ekranlar (`@login_required`, har qanday PlatformAdmin)

| Manzil | Nima qiladi |
|---|---|
| `GET /subscriptions/` | hamma universitetlar, holat bo'yicha filtr, "tez tugaydiganlar" |
| `POST /universities/<slug>/subscription/` | tarifni / sanalarni o'zgartirish (eskisi tarixda qoladi) |
| `POST /universities/<slug>/subscription/extend/` | N kunga uzaytirish |

Har bir o'zgarish `PlatformAuditLog` ga yoziladi (`subscription.change`, `subscription.extend`, `subscription.suspend`, `subscription.activate`).

## Sozlamalar

`SUBSCRIPTION_ENFORCE`, `SUBSCRIPTION_WARN_DAYS`, `SUBSCRIPTION_GRACE_DAYS`, `SUBSCRIPTION_TRIAL_DAYS` (`config/settings.py`).

## Test

`tests/test_subscriptions.py` (30 ta): holatlar chegaralari, grace, dry-run, to'xtatish/qayta yoqish, qo'lda to'xtatilganini tegmaslik,
tarixning saqlanishi, "beat jadvalidagi har bir vazifa ro'yxatdan o'tgan".
