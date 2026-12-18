# UniSchedule — ish holati (davom ettirish uchun)

Bu fayl ish uzilib qolsa (masalan 5 soatlik limit) aynan qaerdan davom etishni ko'rsatadi.
**Qoida:** yangi sessiya avval shu faylni o'qiydi. Rejadagi barcha bosqichlar bajarilgan; qolgani — pastdagi "Ochiq masalalar". Mavjud kodni qayta yozmaydi.
To'liq talablar: `docs/SPEC_uz.md`.

## Holat jadvali
| Qism | Holat |
|---|---|
| Phase 1-2: markaziy platforma, provisioning, instance/DB ajratish | TAYYOR |
| Phase 3: akademik CRUD, dars talablari | TAYYOR |
| Phase 4: Excel import (`apps/imports`) | TAYYOR (shablon, preview, commit, tarix, xatolar hisoboti) |
| Phase 5: OR-Tools generator + UI (`apps/optimization`) | TAYYOR (pre-check, jonli progress, to'xtatish, natija) |
| Phase 6: validator, versiyalash, e'lon qilish, jadval ko'rinishlari (`apps/scheduling`) | TAYYOR |
| PDF/Excel eksport (`apps/exports`) | TAYYOR |
| Markaziy: obunalar (`subscriptions`) | TAYYOR: holatlar, sinov, grace, `subscriptions.enforce` (dry-run standart) |
| Markaziy: zaxira / atomik tiklash (`backups`) | TAYYOR: haqiqiy pg_dump/pg_restore bilan testlangan |
| Markaziy: release / yangilash / avtomatik rollback | TAYYOR: haqiqiy nusxada testlangan |
| Markaziy + instance: support access | TAYYOR: imzolangan 90 s token, faqat o'qish, ikki tomonlama audit |
| Markaziy: dashboard, foydalanish sonlari, sog'liq tarixi | TAYYOR |
| Markaziy: kirish bloklash, audit UI, `/django-admin/login/` yo'naltirilishi | TAYYOR |
| Phase 9: Dockerfile, compose, nginx, PostgreSQL init, skriptlar, systemd, DEPLOYMENT/OPERATIONS | TAYYOR, **Docker demonsiz** tekshirilgan (pastga qarang) |
| README (har modul, o'zbekcha) | TAYYOR |
| **Uch tilli interfeys (uz / ru / en)** — ikkala ilova, til almashtirgich, import, bildirishnomalar, universitet tili (`UniversityRegistry.language` → nusxa `DEFAULT_LANGUAGE`) | TAYYOR (`docs/I18N.md`) |
| Dars talablari / o'qituvchi yuklamasi sahifalari (`templates/workloads/`, `workloads.css/js`) | TAYYOR (avvalgi topshirishda shablonlar yo'q edi — `/requirements/` 500 berardi; tuzatildi va testlandi) |

## Testlar (oxirgi to'liq o'tish)
* Markaziy: **315 test o'tadi** (`central_platform/tests`). Superuser bo'lmagan provisioner roli bilan (ishlab chiqarishga o'xshash toza klaster) ham o'tadi; superuser talab qiladigan 7 test o'tkazib yuboriladi.
* Instance: **433** (brauzer va perf'siz) + **16** brauzer/perf testlari (jumladan uz/ru da yon tomonga "oshib ketmaslik" tekshiruvi) — hammasi o'tadi. Bitta jarayonda butun to'plam ham o'tadi. **OR-Tools 9.15 xatosi (tuzatilgan):** `repair_hint` bir nechta worker bilan ichki `CHECK` (`heuristics.fixed_search != nullptr`) ni buzib, butun jarayonni `SIGABRT` bilan o'ldirardi (kichik modelda ~70 ta solve'dan keyin; ishlab chiqarishda ham worker > 1 bo'lsa ro'y berishi mumkin edi). `engine.py` da endi `repair_hint` faqat bitta worker bilan yoqiladi (3000 ta solve'da 0 xato). OR-Tools versiyasini yangilaganda shu joyni qayta tekshiring (`deploy/constraints-instance.txt` da 9.15.6755 qotirilgan).
* `tests/test_deploy.py` haqiqiy `docker compose config`, `nginx -t`, `shellcheck`, PostgreSQL 16 `initdb`, `pg_dump/pg_restore`, `rsync`, `gpg` bilan ishlaydi.

## Ochiq masalalar / cheklovlar (halol ro'yxat)
1. **Docker demon bu muhitda yo'q edi:** image build va konteynerlarni haqiqatan ishga tushirish tekshirilmagan. `docs/DEPLOYMENT.md` 7-bo'lim — birinchi o'rnatishdagi qo'lda tekshiruv ro'yxati. Falokatdan tiklash (OPERATIONS.md, 6) ham haqiqiy serverda hali o'tilmagan.
2. **Tillar:** interfeys uch tilda. Ataylab tarjima qilinmagan: texnik audit/provisioning identifikatorlari, generator jurnal qatorlari, Docker/PostgreSQL xato matnlari, Excel shablonidagi `Data`/`Help` varaq nomlari. **Mavjud nusxalar** `.env` ga `DEFAULT_LANGUAGE=uz` qo'shilmaguncha inglizcha qoladi (`docs/OPERATIONS.md`, 10).
3. **Redis umumiy:** hamma universitetlar bitta Redis parolini biladi (navbat nomi = slug). Akademik ma'lumot Redis'da emas, lekin qat'iy izolyatsiya uchun universitetga alohida Redis/ACL kerak.
4. **`FIELD_ENCRYPTION_KEY` almashtirib bo'lmaydi** (qayta shifrlash vositasi yo'q); `REDIS_PASSWORD` almashtirilganda universitetlarning `.env` fayllari qo'lda yangilanadi.
5. **Dev markaziy baza (`unischedule_central`) uchun `migrate` kerak** (yangi migratsiyalar: universities 0002 va **0003_university_language**, monitoring 0003, accounts 0002, support 0001) — egasi qo'lda ishga tushiradi; men tegmadim.
6. `SUBSCRIPTION_ENFORCE` standart `0` (dry-run) — ishlab chiqarishda ongli ravishda `1` qiling.

## Muhit (har yangi sessiyada tekshirish)
```bash
pg_isready -h 127.0.0.1 || su postgres -c "/usr/lib/postgresql/16/bin/pg_ctl -D /home/claude/pgdata -l /home/claude/pgdata/server.log -w start"
redis-cli ping || redis-server --daemonize yes --dir /tmp
```
Dev bazalariga (`uni_dev`, `uni_tdiu`, `uni_tatu`, `unischedule_central`) tegilmaydi. Test buyruqlari: `docs/OPERATIONS.md`, 9-bo'lim.

## Qoidalar (loyiha uslubi)
- Business logic `services.py`, so'rovlar `selectors.py`, view'lar yupqa; ruxsat `permission_required`, doira `apps.core.scoping`.
- Manba til inglizcha (`msgid`), tarjimalar `locale/` da (`.po` + `.mo` birga); yagona dizayn tizimi (`static/css/app.css`), modul CSS/JS alohida fayl.
- `urls.py` har doim OXIRIDA yoziladi (view import xatosi butun instance'ni buzmasligi uchun).
- Soxta tugma yo'q: har bir tugma/forma/filtr haqiqatan ishlashi shart.
- Interfeys tillari: uz (lotin, oʻ/gʻ — U+02BB), ru, en. Qoidalar va jarayon: `docs/I18N.md`.

## Qaror/izohlar
- Brauzer testlari: `tests/browser.py` (umumiy yordamchilar; ORM faqat `in_thread` ichida), skrinshotlar `$TT_SHOTS` ga.
- CRUD ro'yxatlaridagi `previous_page_number` xatosi (20+ yozuvda 1-sahifa 500) tuzatildi: `tests/test_crud_pagination.py`.
- Subagent'lar 5 soatlik limitga tez-tez urildi; ish ketma-ket, asosiy suhbatda bajariladi.
- `test_login_and_home` yangilandi: o'qituvchi bosh sahifadan `/timetable/` ga yo'naltiriladi.
