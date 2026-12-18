# UniSchedule — kundalik ish, yangilash, tiklash, sinash

Hamma buyruq repozitoriy ildizidan (`/opt/unischedule`). O'rnatish: `docs/DEPLOYMENT.md`.

## 1. Har kuni nimaga qarash kerak

* Markaziy panel (`/`): **"Needs attention"** — javob bermayotgan nusxa, o'lik worker, `BACKUP_STALE_DAYS` kundan beri zaxirasi yo'q, obunasi tugayotgan/tugagan universitetlar.
* `deploy/scripts/status.sh` — konteynerlar, login sahifasi, Redis va markaziy zaxira yoshi; `0` yoki `1` qaytaradi (cron/monitoring uchun).
* Audit jurnali (`/audit/`): kirishlar, bloklashlar, to'xtatish/yoqish, tiklash, yangilash, support kirishi. CSV ko'rinishida yuklab olish mumkin.
* Disk: `$DATA_DIR/instances/*/backups` va `postgres` o'sadi (`df -h`, `du -sh $DATA_DIR/*`).

## 2. Zaxira nusxalar — nima, qayerda, kim qiladi

| Nima | Kim | Qachon | Qayerda |
|---|---|---|---|
| Har universitetning bazasi (`pg_dump -Fc`) + media (`tar.gz`) | platforma (Celery beat) | har tun `BACKUP_HOUR` (02:00) | `$DATA_DIR/instances/<slug>/backups/` |
| Tiklashdan oldingi *safety* va yangilashdan oldingi *pre-upgrade* nusxa | platforma | avtomatik | o'sha papka |
| Markaziy baza + `.env` fayllari (kalitlar!) | `backup-central.sh` (systemd taymer 04:00) | har tun | `$DATA_DIR/central-backups/` |
| Boshqa mashinaga nusxa | `offsite-sync.sh` (taymer ichida) | har tun | `OFFSITE_TARGET` |

Saqlash: universitet zaxiralari `BACKUP_RETENTION_DAYS` (14) kun, lekin har turdan eng yangi `BACKUP_KEEP_LAST` (3) tasi doim qoladi; qo'lda olinganlar o'chirilmaydi.
Markaziy arxivlar `CENTRAL_BACKUP_KEEP_DAYS` (30), eng yangi 3 tasi doim qoladi.
**Haftada bir marta** biror zaxirani boshqa joyga tiklab ko'ring: tiklanmagan zaxira — zaxira emas.

## 3. Bitta universitetni tiklash (UI)

*Universities → <universitet> → Backups → Restore*; universitet kodini (slug) terib tasdiqlaysiz. Platforma: avval joriy holatning *safety* nusxasini oladi, dump'ni vaqtinchalik bazaga tiklaydi
va faqat to'liq muvaffaqiyatli bo'lsa nomlarni almashtiradi — xato bo'lsa jonli baza tegilmagan qoladi. Boshqa universitetlarga ta'sir qilmaydi.

## 4. Universitet versiyasini yangilash / qaytarish (UI)

1. Yangi image quring: `deploy/scripts/build-images.sh 0.2.0` (`unischedule/instance:0.2.0`).
2. *Releases → New*: versiya `0.2.0` (docker runner'da image bo'sh qolsa `unischedule/instance:<versiya>`). Sinash uchun avval bitta universitetni yangilang; keyin *Make default*.
3. *Universities → <universitet> → Versions → Upgrade*. Tartib: to'xtatish → *pre-upgrade* zaxira → release almashtirish → `migrate` → ishga tushirish → **yangi versiya** javob berishini kutish.
   Istalgan qadam yiqilsa platforma **o'zi** eski release va zaxiradagi bazani tiklaydi (`UpgradeRecord` da sababi yoziladi).
4. Qo'lda qaytarish: *Versions → Rollback* (slug terib tasdiqlanadi) — oxirgi muvaffaqiyatli yangilanishni bekor qiladi.

## 5. Platformani yangilash

```bash
git pull
deploy/scripts/upgrade-central.sh     # zaxira → build → qayta ishga tushirish → "healthy" ni kutish; migratsiyalar central-web boshlanishida
```
Muvaffaqiyatsiz bo'lsa: `docker tag unischedule/central:previous unischedule/central:latest && docker compose -f deploy/docker-compose.yml --env-file .env up -d`.
Markaziy migratsiyalarni orqaga qaytarish avtomatik emas — shuning uchun `upgrade-central.sh` avval markaziy bazaning zaxirasini oladi.

## 6. Markaziy serverni noldan tiklash (falokat)

1. Yangi serverda `docs/DEPLOYMENT.md` 1–2 bo'limlari: **lekin** `init-env.sh` o'rniga eski `.env` ni arxivdan oling (`env/platform.env`) — kalitlar o'sha bo'lishi shart.
2. `prepare-host.sh`, sertifikatlar, `build-images.sh <ishlatilgan versiyalar>`, `docker compose up -d postgres redis`.
3. `deploy/scripts/restore-central.sh central-<vaqt>.tar --yes` — markaziy bazani tiklaydi (`.gpg` bo'lsa kalitingiz kerak).
4. Har universitet uchun arxivdagi `env/instance-<slug>.env` ni `$DATA_DIR/instances/<slug>/.env` ga qo'ying (mode 600, egasi `10001:10001`) va offsite nusxadan
   `instances/<slug>/backups/` ni qaytaring.
5. Universitetlarning rol va **bo'sh** bazalarini markaziy reestrdagi parollar bilan qayta yarating (hech narsani o'chirmaydi, qayta ishga tushirsa ham xavfsiz):
   `docker compose -f deploy/docker-compose.yml --env-file .env run --rm central-web manage recreate_instance_databases` (bitta universitet uchun `--slug <slug>` qo'shing).
   Keyin har universitet uchun *Backups → Restore* (oxirgi muvaffaqiyatli nusxa).
6. `docker compose ... up -d`. Universitet konteynerlari yangi serverda yo'q, shuning uchun har universitet uchun *Suspend → Activate* (Activate konteynerlarni yaratadi). Birinchisini tekshirib, keyin qolganlarini.

> Bu yo'l Docker demon bo'lgan haqiqiy serverda hali bir marta ham o'tilmagan. Birinchi jiddiy mijozdan oldin **o'zingizning test serveringizda mashq qiling**.

## 7. Tez-tez uchraydigan holatlar

| Belgisi | Sabab / yechim |
|---|---|
| Provisioning job `failed` | universitet sahifasida qaysi qadam yiqilgani va xabari ko'rinadi; sababni tuzating, *Retry* — o'sha qadamdan davom etadi |
| "database ... can still be entered by every role" | PostgreSQL klasteri `deploy/postgres/init` siz yaratilgan. Superuser sifatida: `REVOKE CONNECT ON DATABASE <nom> FROM PUBLIC;` |
| nginx reload xatosi | platforma vhost'ni yozadi, lekin `nginx -t` o'tmasa reload qilinmaydi: `docker exec unischedule-nginx nginx -t` xabarini o'qing |
| Worker o'lik (panelda) | `AUTO_RESTART_WORKER=1` bo'lsa sog'liq tekshiruvi o'zi qayta ishga tushiradi (5 daqiqada); bo'lmasa universitet sahifasida *Suspend → Activate* |
| Kirish "Too many failed attempts" | `LOGIN_LOCK_MINUTES` (10) kutish; to'g'ri parol ham shu vaqt ichida o'tmaydi |
| Universitet to'xtab qoldi | audit jurnalida kim/nima: `suspended_by=subscription` bo'lsa obuna yangilangach o'zi yoqiladi; `admin` bo'lsa faqat odam yoqadi |
| Obuna majburlanmayapti | `SUBSCRIPTION_ENFORCE=0` (dry-run): worker jurnalida `subscriptions.enforce` natijasi `'applied': False, 'suspended': N` — N ta universitet to'xtatilgan bo'lardi. Ro'yxatni *Subscriptions* sahifasida tekshirib, so'ng `1` qiling |

## 8. Sirlarni almashtirish

* `DJANGO_SECRET_KEY`: almashtirish barcha markaziy sessiyalarni tugatadi (zararsiz). `.env` → `docker compose up -d`.
* `REDIS_PASSWORD`: `.env` va Redis'da almashadi, **lekin** har universitetning `$DATA_DIR/instances/<slug>/.env` faylidagi `CELERY_BROKER_URL` ni ham qo'lda yangilab, universitetni *Suspend → Activate* qilish kerak (hozircha avtomatlashtirilmagan).
* `POSTGRES_PASSWORD`: faqat `.env` va `ALTER ROLE postgres PASSWORD ...`; `CENTRAL_DB_PASSWORD` / `PROVISION_DB_PASSWORD` — `.env` + `ALTER ROLE` va `docker compose up -d` (universitet parollari markaziy bazada saqlanadi, tegilmaydi).
* `FIELD_ENCRYPTION_KEY`: **almashtirib bo'lmaydi** (hozircha qayta shifrlash vositasi yo'q) — faqat zaxiralang.

## 9. Sinash (ishlab chiquvchilar uchun)

```bash
pg_isready -h 127.0.0.1 || su postgres -c "/usr/lib/postgresql/16/bin/pg_ctl -D /home/claude/pgdata -l /home/claude/pgdata/server.log -w start"
redis-cli ping || redis-server --daemonize yes --dir /tmp

# universitet nusxasi (brauzer/perf testlarsiz ~433; brauzer va perf alohida)
cd university_instance && DB_NAME=uni_ttb python -m pytest -q -p no:cacheprovider -W ignore --tb=short \
    --ignore=tests/test_generator_browser.py --ignore=tests/test_import_browser.py --ignore=tests/test_timetable_browser.py --ignore=tests/test_perf_generator.py tests

# markaziy platforma (haqiqiy rol/baza/jarayon yaratadi; portlar 19000–19399 — bir vaqtda faqat bitta sessiya!)
cd central_platform && python -m pytest -q -p no:cacheprovider -W ignore --tb=short tests
```

**Ishlab chiqarishga o'xshash rejim**: butun markaziy to'plamni superuser bo'lmagan provisioner roli bilan ham o'tkazish mumkin. `deploy/postgres/init/01-roles-and-hardening.sh` bilan
toza klaster tayyorlang (misol: `central_platform/tests/test_deploy.py::pg` fixture'i), `test_<CENTRAL_DB_NAME>` bazasini markaziy rol nomiga oldindan yarating va yoping, so'ng
`CENTRAL_DB_*` / `PROVISION_DB_*` ni shu klasterga yo'naltirib `pytest --reuse-db` ishga tushiring. Superuser talab qiladigan testlar (`test_provisioner_privileges.py`) shunda o'tkazib yuboriladi.

## 10. Tillar (uz / ru / en)

* **Platformani yangilaganda** markaziy migratsiya `universities.0003_university_language` avtomatik bajariladi (`central-web` boshlanishida); mavjud universitetlar `uz` tilini oladi.
* **Mavjud nusxalar** `.env` da `DEFAULT_LANGUAGE` ga ega emas, shuning uchun inglizcha qoladi (foydalanuvchi tilni o'zi almashtira oladi). Hammasini o'zbekchaga o'tkazish: har bir
  `$DATA_DIR/instances/<slug>/.env` ga `DEFAULT_LANGUAGE=uz` qo'shib, universitetni *Suspend → Activate* qiling. Yangi universitetlar uchun bu avtomatik.
* Tarjimani tuzatish: `locale/<kod>/LC_MESSAGES/*.po` → `compilemessages` → `.po` va `.mo` birga saqlanadi (batafsil: `docs/I18N.md`). `.mo` eskirgan bo'lsa testlar yiqiladi.
