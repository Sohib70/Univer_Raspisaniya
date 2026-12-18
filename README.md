# UniSchedule — universitetlar uchun dars jadvalini avtomatlashtirish (SaaS)

Bitta **markaziy platforma** har bir universitet uchun **mustaqil** nusxa va **alohida PostgreSQL bazasi** yaratadi. Universitet o'z ma'lumotini Excel'dan yuklaydi,
OR-Tools CP-SAT generatori to'qnashuvsiz jadval tuzadi, versiyalaydi, e'lon qiladi va PDF/Excel'ga chiqaradi. To'liq talablar: `docs/SPEC_uz.md`.

```
central_platform/      markaziy Django (universitetlar reestri, provisioning, monitoring, zaxira, obuna, yangilash, support access)
university_instance/   bitta universitetning Django ilovasi (akademik CRUD, import, generator, jadval, eksport) — har universitet uchun alohida nusxa
deploy/                Dockerfile'lar, docker-compose, nginx shablonlari, PostgreSQL init, operator skriptlari, systemd
docs/                  SPEC_uz.md · DEPLOYMENT.md · OPERATIONS.md · I18N.md · PROGRESS.md
```

* O'rnatish va ishga tushirish: **`docs/DEPLOYMENT.md`** · kundalik ish, yangilash, tiklash, sinash: **`docs/OPERATIONS.md`**
* Har modulning README fayli o'z papkasida (`apps/<modul>/README.md`); umumiy ko'rinish: `central_platform/README.md`, `university_instance/README.md`.
* **Tillar:** ikkala ilova ham oʻzbekcha (lotin) · русский · English; til almashtirgich, import, bildirishnomalar, PDF/Excel — hammasi uch tilda. Qoʻllanma: **`docs/I18N.md`**.
* Ish holati va ma'lum cheklovlar: `docs/PROGRESS.md`.
