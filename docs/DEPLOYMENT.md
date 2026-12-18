# UniSchedule — serverga o'rnatish (Phase 9)

Bitta Linux serverda to'liq tizim: **markaziy platforma** + har bir universitet uchun **alohida** web+worker konteyneri va **alohida** PostgreSQL bazasi.
Hamma narsa `docker compose` bilan ishga tushadi; universitet konteynerlarini markaziy platformaning o'zi yaratadi.

> Haqiqat: bu fayllar (compose, nginx, skriptlar, init) haqiqiy `docker compose config`, `nginx -t`, PostgreSQL 16 `initdb`, `pg_dump/pg_restore`, `rsync`, `gpg`
> bilan tekshirilgan (`central_platform/tests/test_deploy.py`). **Docker demon (konteynerlarni haqiqatan ishga tushirish va image build) bu yerda sinalmagan** —
> birinchi o'rnatishda 7-bo'limdagi tekshiruv ro'yxatidan o'ting.

## 1. Talablar

* Ubuntu 22.04/24.04 (yoki shunga o'xshash), 4 vCPU / 8 GB RAM / 100 GB SSD dan boshlab (har universitet ≈ 0.8 GB RAM, `DOCKER_MEMORY`).
* Docker Engine va `docker compose` v2 plagini (compose faylida `depends_on: condition` ishlatiladi — v2.20+ tavsiya etiladi), `openssl`, `python3`, `curl`; ixtiyoriy: `rsync`, `gpg`.
* DNS: `unischedule.uz` va `*.unischedule.uz` → server IP.
* TLS: **wildcard sertifikat** (`*.unischedule.uz` + `unischedule.uz`) — tavsiya etiladi; yoki `certbot` rejimi (har subdomen uchun alohida).
* Ochiq portlar: faqat 80 va 443 (+ SSH). PostgreSQL, Redis va universitet portlari faqat `127.0.0.1` da.

## 2. O'rnatish (birinchi marta)

```bash
git clone <repo> /opt/unischedule && cd /opt/unischedule
deploy/scripts/init-env.sh                    # .env yaratadi, sirlarni o'zi generatsiya qiladi (mode 600), mavjud .env ni hech qachon bosib yozmaydi
nano .env                                     # domen, DATA_DIR, SMTP, CSRF_TRUSTED_ORIGINS, DJANGO_ALLOWED_HOSTS ni to'ldiring
sudo deploy/scripts/prepare-host.sh           # $DATA_DIR daraxti va egalari (uid 10001)
sudo cp fullchain.pem privkey.pem $DATA_DIR/tls/ && sudo chmod 600 $DATA_DIR/tls/privkey.pem
deploy/scripts/build-images.sh 0.1.0          # unischedule/instance:0.1.0 va unischedule/central:latest
docker compose -f deploy/docker-compose.yml --env-file .env up -d
deploy/scripts/status.sh                      # hammasi "ok" bo'lishi kerak
```

`FIELD_ENCRYPTION_KEY` ni serverdan **tashqarida** saqlang: usiz markaziy bazadagi universitet parollari o'qilmaydi.

### Nima ishga tushadi

| Servis | Vazifasi | Tarmoq |
|---|---|---|
| `postgres` | bitta klaster: markaziy baza + har universitet uchun alohida baza/rol. Birinchi ishga tushishda `deploy/postgres/init/` rollarni yaratadi va umumiy bazalarni yopadi | `unischedule` tarmog'i + `127.0.0.1:5432` |
| `redis` | Celery broker (parol bilan) | `unischedule` + `127.0.0.1:6379` |
| `central-web` | gunicorn `127.0.0.1:8000`; start'da `migrate` va (bo'lmasa) birinchi administrator | host |
| `central-worker` | provisioning, zaxira, yangilash, sog'liq tekshiruvi | host |
| `central-beat` | jadval (tungi zaxira, obuna, sog'liq) — **faqat bitta** bo'lishi shart | host |
| `nginx` | 80/443; markaz + har universitetning vhost'i (`$DATA_DIR/nginx-sites`) | host |
| `unischedule-<slug>-web/-worker` | universitet (markaz yaratadi) | `unischedule`, `127.0.0.1:<port>` |

## 3. Birinchi kirish va universitet qo'shish

1. `https://unischedule.uz/` → `.env` dagi `PLATFORM_ADMIN_USERNAME` / `PLATFORM_ADMIN_PASSWORD`. Kirgach parolni almashtiring va `.env` dan `PLATFORM_ADMIN_PASSWORD` qatorini o'chiring.
2. *Universities → New*: forma → 9 qadamli provisioning (jonli jurnal). Tugagach universitet administratoriga bir martalik havola yuboriladi (SMTP sozlangan bo'lishi shart).
3. `https://<kod>.unischedule.uz/` ochiladi. Obuna sinov muddati bilan boshlanadi (`SUBSCRIPTION_TRIAL_DAYS`).

## 4. Sozlamalar (`.env`)

Hammasi `deploy/env.central.example` da izohlangan. Ishlab chiqarish uchun muhim:

| O'zgaruvchi | Qiymat |
|---|---|
| `DJANGO_DEBUG` | `0` |
| `TLS_MODE` | `wildcard` (yoki `certbot`); `none` faqat laptop sinovi uchun |
| `SUBSCRIPTION_ENFORCE` | `1` bo'lganda muddati o'tgan universitet **to'xtatiladi**; `0` = faqat jurnalga yozadi (dry-run). Birinchi haftada `0` da kuzating |
| `DEFAULT_LANGUAGE` / `INSTANCE_DEFAULT_LANGUAGE` | `uz` (standart) · `ru` · `en`: platformaning boshlang'ich tili / yangi universitet formasidagi oldindan tanlangan til (`docs/I18N.md`) |
| `NGINX_RATE_LIMIT` | compose'da `1`: har bir universitet vhost'ida kirish va umumiy so'rov cheklovi |
| `CENTRAL_BACKUP_GPG_RECIPIENT` | berilsa markaziy zaxira arxivi gpg bilan shifrlanadi |
| `OFFSITE_TARGET` | boshqa mashinaga nusxa (`user@host:/path`) — `offsite-sync.sh` |

## 5. TLS

* **wildcard** (tavsiya): `fullchain.pem` + `privkey.pem` → `$DATA_DIR/tls/`. Yangilanganda fayllarni almashtiring va `docker exec unischedule-nginx nginx -s reload`.
* **certbot**: markaziy image'ni `--build-arg WITH_CERTBOT=1` bilan quring (`deploy/Dockerfile.central`), `.env` da `TLS_MODE=certbot`, `CENTRAL_TLS_CERT/KEY=/etc/letsencrypt/live/<domen>/...`.
  Har universitetning sertifikatini platforma provisioning vaqtida so'raydi. Markaz domeni uchun sertifikatni birinchi marta qo'lda oling
  (`certbot certonly --webroot -w $DATA_DIR/certbot-www -d unischedule.uz`), so'ng `nginx` ni ishga tushiring.
* nginx sertifikat fayli yo'q bo'lsa **ishga tushmaydi** va sababini yozadi (`docker logs unischedule-nginx`).

## 6. Xavfsizlik qarorlari (bilib qo'ying)

* **Docker soketi.** Markaziy konteynerlar universitet konteynerlarini yaratishi uchun `/var/run/docker.sock` ga ega — bu serverda root huquqiga teng. Shuning uchun markaz
  `cap_drop: ALL`, `no-new-privileges`, faqat `127.0.0.1` ga bog'langan gunicorn, kirishda blokirovka (`apps/accounts`) va nginx cheklovlari bilan himoyalangan.
  Markaziy administrator hisoblarini kam sonda va kuchli parol bilan saqlang.
* **Baza izolyatsiyasi.** Har universitet — o'z roli va bazasi; `postgres`, `template1` va markaziy bazaga `CONNECT` yopiq. Provisioner `superuser` emas.
* **Redis umumiy.** Barcha universitetlar bitta Redis parolini biladi (navbat nomi = slug). Universitet konteyneri buzilsa, boshqa universitetlarning **vazifa navbatlari**ga
  yetish mumkin; akademik ma'lumot esa Redis'da emas, har birining o'z bazasida. Qat'iy izolyatsiya kerak bo'lsa — universitet uchun alohida Redis (yoki ACL) keyingi qadam.
* **`/internal/`** (markaz → nusxa statistikasi) har universitet vhost'ida `404` — faqat markaz ichki manzil orqali oladi.
* **Support access:** universitet administratori ruxsat bermaguncha markaz o'quv ma'lumotini ko'rmaydi; ruxsat muddatli, faqat o'qish, ikki tomonda auditga yoziladi (`central_platform/apps/support/README.md`).
* Mijoz manzili: nginx `X-Forwarded-For` ni **almashtiradi** (qo'shmaydi) — kirish bloklashi soxtalashtirib aylanib o'tilmaydi.

## 7. Birinchi o'rnatishdan keyingi tekshiruv ro'yxati

Docker demon bu loyihani yaratish vaqtida mavjud emasdi, shuning uchun quyidagilarni **bir marta qo'lda** tasdiqlang:

- [ ] `deploy/scripts/status.sh` — hammasi `ok`.
- [ ] `docker compose ... logs central-web | head` — `migrate` va "platform administrator ... created".
- [ ] `docker exec unischedule-postgres psql -U postgres -c '\du'` — `unischedule_provision` (Create role, Create DB), `unischedule_central`; superuser faqat `postgres`.
- [ ] Sinov universitetini qo'shing; `docker ps` da `unischedule-<slug>-web` va `-worker`; `https://<slug>.unischedule.uz/login/` ochiladi.
- [ ] Universitet sahifasida *Create backup* → muvaffaqiyatli; *Check health* → yashil.
- [ ] `curl -sk https://<slug>.unischedule.uz/internal/stats/` → `404`.
- [ ] `deploy/scripts/backup-central.sh` ishlaydi; `deploy/scripts/offsite-sync.sh` (agar `OFFSITE_TARGET` bor).
- [ ] Serverni qayta ishga tushiring (`sudo deploy/scripts/install-systemd.sh` dan keyin) — hammasi o'zi ko'tariladi.

Qo'shimcha: kundalik ishlar, yangilash, tiklash — `docs/OPERATIONS.md`.
