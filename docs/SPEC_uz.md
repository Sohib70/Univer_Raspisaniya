UNISCHEDULE — O‘ZBEKISTON UNIVERSITETLARI UCHUN YAGONA AVTOMATIK DARS JADVALI PLATFORMASI

1. LOYIHA MAQSADI

O‘zbekiston Respublikasidagi barcha davlat, nodavlat va xorijiy oliy ta'lim tashkilotlari foydalanishi mumkin bo‘lgan UniSchedule nomli professional dars jadvalini avtomatlashtirish platformasini yarat.

Platformaning asosiy vazifasi — universitetlarning o‘quv rejalari, fanlari, guruhlari, o‘qituvchilari, auditoriyalari va mavjud vaqtlarini tahlil qilib, to‘liq avtomatik dars jadvali yaratish.

Eng muhim arxitektura talabi:

HAR BIR UNIVERSITET UCHUN ALOHIDA DJANGO PROJECT, ALOHIDA DATABASE VA ALOHIDA ADMINISTRATIV MUHIT BO‘LISHI SHART.

Bu oddiy Multi-Tenant shared database loyihasi emas.

Bu Database-per-University va Instance-per-University arxitekturasiga ega markazlashgan SaaS platforma bo‘ladi.

2. UMUMIY ARXITEKTURA

Tizim ikki asosiy qismdan tashkil topadi.

A. CENTRAL PLATFORM

Bu butun O‘zbekiston bo‘yicha universitetlarni boshqaradigan markaziy tizim.

Domen misoli:

- unischedule.uz

Markaziy platformada quyidagi imkoniyatlar bo‘lsin:

1. Universitetlarni ro‘yxatdan o‘tkazish.
2. Yangi universitet uchun alohida Django instance yaratish.
3. Har bir universitet uchun alohida PostgreSQL database yaratish.
4. Universitet uchun subdomain yaratish.
5. Universitet administratorini avtomatik yaratish.
6. Universitetning holatini boshqarish.
7. Universitetning server resurslarini kuzatish.
8. Universitetning tizim holatini monitoring qilish.
9. Universitetni vaqtincha bloklash yoki faollashtirish.
10. Umumiy statistikani ko‘rish.
11. Backup va tiklash jarayonlarini boshqarish.
12. Universitetlarning dasturiy versiyalarini boshqarish.

Markaziy administrator universitetning ichki akademik ma'lumotlarini odatiy holatda ko‘rmasligi kerak. Texnik yordam uchun maxsus audit qilinadigan va ruxsat bilan amalga oshiriladigan kirish mexanizmi bo‘lsin.

B. UNIVERSITY INSTANCE

Har bir universitet uchun mustaqil Django loyihasi ishga tushiriladi.

Misol:

- tdiu.unischedule.uz
- tatu.unischedule.uz
- samdu.unischedule.uz

Har bir instance quyidagilarga ega bo‘lsin:

- Alohida Django project.
- Alohida PostgreSQL database.
- Alohida media storage hududi.
- Alohida administrator.
- Alohida foydalanuvchilar.
- Alohida fakultetlar.
- Alohida kafedralar.
- Alohida talabalar.
- Alohida o‘qituvchilar.
- Alohida fanlar.
- Alohida guruhlar.
- Alohida auditoriyalar.
- Alohida dars jadvali.
- Alohida sozlamalar.
- Alohida audit loglari.
- Alohida backup.

Bir universitet boshqa universitetning ma'lumotlariga hech qanday usul bilan kira olmasin.

Har bir universitetning instance'i mustaqil ishlashi kerak. Bitta universitetdagi nosozlik boshqa universitet faoliyatiga ta'sir qilmasin.

3. TEXNOLOGIYALAR

Backend:

- Python
- Django 5.2 LTS
- Django REST Framework
- PostgreSQL

Frontend:

- Django Templates
- Bootstrap 5
- HTML5
- CSS3
- JavaScript ES6+
- AJAX
- Fetch API
- Chart.js
- SweetAlert2
- Bootstrap Icons
- Responsive Design

Optimization:

- Google OR-Tools
- CP-SAT Solver
- Python Constraint Programming

Background:

- Celery
- Redis

Infrastructure:

- Docker
- Docker Compose
- Nginx
- Gunicorn
- Linux Server
- Object Storage
- Automated Backup

4. CENTRAL PLATFORM MODULLARI

4.1 Central Dashboard

Markaziy boshqaruv panelida quyidagilar ko‘rinsin:

- Jami universitetlar.
- Faol universitetlar.
- Faol bo‘lmagan universitetlar.
- Jami instance'lar.
- Database holati.
- Server yuklamasi.
- CPU va RAM ishlatilishi.
- Disk hajmi.
- Umumiy foydalanuvchilar statistikasi.
- Universitetlar bo‘yicha tizim holati.
- Oxirgi yaratilgan universitetlar.
- Xatoliklar va monitoring.

4.2 University Registration

Yangi universitet yaratish formasi:

- Universitetning to‘liq nomi.
- Qisqa nomi.
- Universitet kodi.
- Universitet turi.
- Viloyati.
- Shahar yoki tumani.
- Rasmiy manzili.
- Telefon raqami.
- Email.
- Logotipi.
- Administratorning F.I.Sh.
- Administrator emaili.
- Administrator telefon raqami.

Formani yuborgandan keyin avtomatik ravishda:

1. Universitet uchun unique slug yaratiladi.
2. Alohida database yaratiladi.
3. Database credentials xavfsiz yaratiladi.
4. Alohida Django instance provision qilinadi.
5. Migrations bajariladi.
6. Boshlang‘ich konfiguratsiya o‘rnatiladi.
7. Superuser yaratiladi.
8. Subdomain sozlanadi.
9. SSL sertifikat sozlanadi.
10. Universitetga kirish ma'lumotlari xavfsiz tarzda yetkaziladi.

Bu jarayon background Celery task orqali bajarilsin.

Provisioning jarayoni xatolik bilan tugasa, yaratilgan resurslar holati qayd etilsin va xavfsiz qayta urinish imkoniyati bo‘lsin.

Hech qachon administrator parollarini oddiy matn ko‘rinishida loglarda saqlama.

5. UNIVERSITY INSTANCE MODULLARI

Har bir universitet ichida quyidagi modullar bo‘lsin.

5.1 University Administration

- Universitet profili.
- Universitet logotipi.
- O‘quv yili.
- Semestr.
- Haftalik ish kunlari.
- Dars boshlanish vaqti.
- Para davomiyligi.
- Tanaffuslar.
- Akademik taqvim.
- Universitet sozlamalari.

5.2 Faculties

Fakultetlarni CRUD orqali boshqarish.

Maydonlar:

- Nomi.
- Kodi.
- Dekan.
- Fakultet tavsifi.
- Holati.

5.3 Departments

Kafedralar:

- Kafedra nomi.
- Fakultet.
- Kafedra mudiri.
- Mutaxassisliklar.
- O‘qituvchilar.

5.4 Teachers

O‘qituvchilar:

- F.I.Sh.
- Telefon.
- Email.
- Ilmiy daraja.
- Lavozim.
- Kafedra.
- Mutaxassislik.
- O‘qitadigan fanlar.
- Haftalik yuklama.
- Kunlik maksimal dars.
- Ish vaqti.
- Band bo‘lgan vaqtlar.
- Afzal ko‘rgan vaqtlar.

O‘qituvchining yuklamasi va fan bo‘yicha malakasi avtomatik tekshirilsin.

5.5 Students

Talabalar:

- F.I.Sh.
- Talaba ID.
- Fakultet.
- Yo‘nalish.
- Guruh.
- Kurs.
- Ta'lim shakli.
- Ta'lim tili.
- Holati.

Excel orqali ommaviy import qilish imkoniyati bo‘lsin.

5.6 Groups

Guruhlar:

- Guruh nomi.
- Fakultet.
- Yo‘nalish.
- Kurs.
- Semestr.
- Talabalar soni.
- Ta'lim shakli.
- Ta'lim tili.
- Guruhning dars kunlari.

Bir guruhga tegishli talabalar soni auditoriya sig‘imidan oshmasligi kerak.

5.7 Subjects

Fanlar:

- Fan nomi.
- Fan kodi.
- Kredit.
- Ma'ruza soatlari.
- Amaliyot soatlari.
- Laboratoriya soatlari.
- Haftalik dars miqdori.
- Qaysi guruhlarga tegishli.
- Qaysi o‘qituvchilar o‘qitishi mumkin.
- Kerakli auditoriya turi.
- Dars davomiyligi.

5.8 Curriculum

O‘quv rejasi:

- O‘quv yili.
- Semestr.
- Ta'lim yo‘nalishi.
- Kurs.
- Fan.
- Kredit.
- Ma'ruza yuklamasi.
- Amaliyot yuklamasi.
- Laboratoriya yuklamasi.
- Haftalik darslar soni.

O‘quv rejasi asosida avtomatik dars talablari yaratilishi kerak.

5.9 Classrooms

Auditoriyalar:

- Auditoriya raqami.
- Bino.
- Qavat.
- Sig‘im.
- Auditoriya turi.
- Jihozlar.
- Laboratoriya imkoniyati.
- Mavjud vaqtlar.
- Holati.

5.10 Buildings and Campuses

Universitetning bir nechta binosi va kampusi bo‘lishi mumkin.

Ularni mustaqil boshqarish kerak.

Bir binodan boshqasiga o'tish uchun zarur vaqtni ham hisobga oladigan konfiguratsiya bo‘lsin.

6. AUTOMATIC TIMETABLE GENERATOR

Bu loyihaning eng asosiy moduli.

Dars jadvali to‘liq avtomatik yaratilishi kerak.

Foydalanuvchi faqat:

- O‘quv yilini tanlaydi.
- Semestrni tanlaydi.
- Guruhlarni tanlaydi yoki barcha guruhlarni belgilaydi.
- Generatorni ishga tushiradi.

Qolgan ishni algoritm bajaradi.

6.1 Input Data

Generator quyidagilarni oladi:

- O‘quv rejasi.
- Fanlar.
- Guruhlar.
- Talabalar soni.
- O‘qituvchilar.
- O‘qituvchilarning fan bo‘yicha malakasi.
- Auditoriyalar.
- Auditoriya sig‘imi.
- Dars davomiyligi.
- Para vaqtlari.
- Haftalik ish kunlari.
- O‘qituvchi bandligi.
- Maxsus auditoriya talablari.

6.2 HARD CONSTRAINTS

Quyidagi shartlar hech qachon buzilmasin:

1. Bir o‘qituvchi bir vaqtda ikki darsda bo‘lmasin.
2. Bir guruh bir vaqtda ikki darsda bo‘lmasin.
3. Bir auditoriyada bir vaqtda ikki dars bo‘lmasin.
4. Auditoriya sig‘imi yetarli bo‘lsin.
5. O‘qituvchi tegishli fan bo‘yicha dars bera olsin.
6. Laboratoriya maxsus auditoriyada o‘tilsin.
7. Dars davomiyligi saqlansin.
8. O‘qituvchi mavjud bo‘lmagan vaqt band qilinmasin.
9. Darslar haftalik yuklama talablariga mos joylashtirilsin.
10. Bir guruh uchun dars vaqtlari to‘qnashmasin.
11. Bir vaqtda turli kampuslarda dars berish talabi yuzaga kelmasin.
12. Majburiy darslar sababsiz tashlab ketilmasin.

6.3 SOFT CONSTRAINTS

Quyidagilar imkon qadar optimallashtirilsin:

- Guruhlarning bo‘sh vaqtlarini kamaytirish.
- O‘qituvchilarning bo‘sh vaqtlarini kamaytirish.
- Kunlik yuklamani muvozanatlash.
- Fanlarni hafta bo‘yicha teng taqsimlash.
- Bir xil fan guruhlarini imkon qadar turli vaqtlarga joylashtirish.
- Ketma-ket darslarni qulay joylashtirish.
- Auditoriyalardan samarali foydalanish.
- O‘qituvchi afzalliklarini hisobga olish.
- Kampuslar orasidagi harakat vaqtini hisobga olish.

6.4 ADVANCED SCHEDULING RULES

Ayniqsa quyidagi holatlarni to‘g‘ri hal qil:

1. Bir fan 9 ta guruhda o‘tilsa, barcha guruhlarni bir vaqtda joylashtirma.
2. Bir kunda 6 ta para bo‘lsa, mavjud vaqtlarni hisobga olib guruhlarni taqsimla.
3. Bir guruhda bir fan ketma-ket 2 para o‘tilishi kerak bo‘lsa, uni bitta uzluksiz blok sifatida joylashtir.
4. O‘qituvchining bir vaqtda boshqa guruhda darsi bo‘lsa, qayta tayinlama.
5. Auditoriya band bo‘lsa, boshqa mos auditoriyani qidir.
6. Bir nechta mos o‘qituvchi bo‘lsa, yuklamasi va mavjud vaqtiga qarab tanla.
7. Eng qiyin joylashtiriladigan darslarni birinchi hisobga ol.
8. Darslarni faqat bitta kunga yig‘ib qo‘yma.
9. Ma'ruza, amaliyot va laboratoriyani alohida hisobga ol.
10. Mavjud cheklovlar bilan to‘liq jadval tuzish imkoni bo‘lmasa, muammoni aniq ko‘rsat.

6.5 OPTIMIZATION ENGINE

Google OR-Tools CP-SAT dan foydalan.

Generator quyidagi statuslarni qaytarsin:

- OPTIMAL
- FEASIBLE
- INFEASIBLE
- UNKNOWN

Har bir hisoblash uchun quyidagilar saqlansin:

- Boshlanish vaqti.
- Tugash vaqti.
- Hisoblash davomiyligi.
- Solver status.
- Objective score.
- Yaratilgan darslar soni.
- Joylashtirilmagan darslar.
- Konfliktlar.
- Hisoblash loglari.

Bir nechta variant yaratish imkoniyati bo‘lsin.

Natijalar orasidan eng yaxshi valid yechim tanlansin.

6.6 GENERATOR INTERFACE

Generator sahifasi zamonaviy bo‘lsin.

Unda:

- Semestr tanlash.
- Guruhlar tanlash.
- Hisoblash vaqtini belgilash.
- Generatorni boshlash.
- Jonli progress.
- Hisoblash bosqichlari.
- Natijalarni ko‘rish.
- Konfliktlar hisoboti.
- Jadval variantlarini solishtirish.

Hisoblash tugagach, natija draft jadvalga saqlansin.

Mustaqil validator barcha cheklovlarni qayta tekshirsin.

Faqat valid jadval tasdiqlashga chiqarilsin.

7. TIMETABLE MANAGEMENT

Jadval quyidagi ko‘rinishlarda bo‘lsin:

- Haftalik jadval.
- Guruh bo‘yicha jadval.
- O‘qituvchi bo‘yicha jadval.
- Auditoriya bo‘yicha jadval.
- Fakultet bo‘yicha jadval.
- Kafedra bo‘yicha jadval.

Har bir jadvalni:

- Ko‘rish.
- PDF yuklash.
- Excel yuklash.
- Chop etish.
- Filtrlash.
- Qidirish.
- E'lon qilish.

imkoniyati bo‘lsin.

Jadvalni qo‘lda tahrirlash zarurati tug‘ilganda barcha cheklovlar qayta tekshirilsin.

8. SCHEDULE VERSIONING

Har bir jadval versiyasi alohida saqlansin.

Statuslar:

- DRAFT
- VALIDATED
- APPROVED
- PUBLISHED
- ARCHIVED

Yangi jadval yaratish eski e'lon qilingan jadvalni avtomatik o‘chirib yubormasin.

Jadvalni qayta yaratishda oldingi versiya saqlansin.

Jadval o‘zgarishlari tarixi ko‘rsatilsin.

9. USER ROLES

Har bir universitetda:

- University Admin
- Rector
- Pro-Rector
- Study Department
- Dean
- Department Head
- Teacher
- Student

rollari bo‘lsin.

Har bir rol uchun alohida permission tizimi yaratilishi kerak.

Teacher faqat o‘z jadvalini ko‘rsin.

Student faqat o‘z guruhining jadvalini ko‘rsin.

Dean faqat o‘z fakulteti ma'lumotlarini boshqarsin.

Study Department barcha akademik jadval jarayonlarini boshqarsin.

10. MODERN FRONTEND

Frontend zamonaviy SaaS dashboard dizaynida bo‘lsin.

Dizayn talablari:

- Responsive.
- Premium professional ko‘rinish.
- Sidebar navigation.
- Top navigation.
- Dashboard cards.
- Interactive charts.
- Modern tables.
- Search.
- AJAX filters.
- Modal windows.
- Toast notifications.
- Loading states.
- Empty states.
- Dark mode.
- Light mode.
- Mobile-friendly design.

Dizayn barcha sahifalarda yagona design system asosida ishlasin.

Jadval interfeysi ayniqsa qulay, tez va tushunarli bo‘lishi kerak.

Bootstrap komponentlari to‘g‘ri ishlatilsin, ammo standart Bootstrap ko‘rinishi bilan cheklanib qolmasin.

Custom CSS orqali professional UI yaratilishi kerak.

11. IMPORT / EXPORT

Excel import:

- Universitet.
- Fakultet.
- Kafedra.
- O‘qituvchi.
- Talaba.
- Guruh.
- Fan.
- Auditoriya.
- O‘quv rejasi.

Importdan oldin ma'lumotlar tekshirilsin.

Xato qatorlar alohida ko‘rsatilsin.

PDF va Excel eksport bo‘lsin.

12. NOTIFICATIONS

Quyidagi holatlarda bildirishnoma yuborilsin:

- Yangi jadval e'lon qilinganda.
- Jadval o‘zgarganda.
- Dars vaqti o‘zgarganda.
- Auditoriya o‘zgarganda.
- O‘qituvchi tayinlanganda.
- Generator xatolik bilan tugaganda.

Email va keyinchalik Telegram integratsiyasini qo‘shish mumkin.

13. SECURITY

Majburiy talablar:

- HTTPS.
- Secure session.
- CSRF protection.
- XSS protection.
- SQL injection protection.
- Role-based access.
- Database isolation.
- Database backup.
- Audit logs.
- Secure file uploads.
- API throttling.
- Secrets management.

Markaziy platforma har bir universitetning database'iga faqat alohida himoyalangan texnik credential orqali ulansin.

Universitetlar bir-birining database credentiallarini bilmasin.

14. DATABASE ARCHITECTURE

Central database:

- UniversityRegistry
- InstanceRegistry
- ProvisioningJob
- PlatformAdmin
- PlatformAuditLog
- Subscription
- InstanceHealth

Har bir universitetning alohida database'i:

- Accounts
- Faculties
- Departments
- Teachers
- Students
- Groups
- Subjects
- Curriculum
- Classrooms
- Buildings
- AcademicYears
- Semesters
- TimeSlots
- Workloads
- LessonRequirements
- Schedules
- ScheduleRuns
- LessonSessions
- ScheduleVersions
- Notifications
- AuditLogs

Har bir universitetning database migratsiyalari mustaqil boshqarilsin.

15. DJANGO PROJECT STRUCTURE

Central:

central_platform/
config/
apps/
accounts/
universities/
provisioning/
instance_manager/
monitoring/
subscriptions/
audit/
templates/
static/
manage.py

University instance template:

university_instance/
config/
settings/
urls.py
celery.py
apps/
core/
accounts/
faculties/
departments/
teachers/
students/
groups/
subjects/
curriculum/
classrooms/
buildings/
academic_years/
workloads/
scheduling/
optimization/
notifications/
imports/
exports/
analytics/
audit/
templates/
static/
media/
tests/
manage.py

University instance template bir marta ishlab chiqiladi va yangi universitet uchun avtomatik provision qilinadi.

Har bir universitetga bir xil tekshirilgan kod versiyasi o‘rnatilsin.

16. TESTING

Quyidagi testlarni yarat:

- Central platform tests.
- Instance provisioning tests.
- Database isolation tests.
- User permission tests.
- Scheduling tests.
- Constraint validation tests.
- API tests.
- Frontend tests.
- Performance tests.
- Backup recovery tests.

Ayniqsa ikkita universitet bir-birining ma'lumotlariga kira olmasligini tekshiradigan xavfsizlik testlari majburiy bo‘lsin.

17. DEVELOPMENT RULES

Loyihani professional dasturchi sifatida ishlab chiq.

Quyidagi qoidalarga qat'iy amal qil:

1. Kod modullarga ajratilsin.
2. Har bir app alohida mas'uliyatga ega bo‘lsin.
3. Business logic views ichiga yozilmasin.
4. Service layer ishlatilsin.
5. Query logic selectors ichida bo‘lsin.
6. Validatsiya alohida yozilsin.
7. Django ORM ishlatilsin.
8. Keraksiz takroriy kod yozilmasin.
9. Har bir muhim funksiya test qilinsin.
10. Secret key va parollar .env orqali boshqarilsin.
11. Xatolar to‘g‘ri qayta ishlansin.
12. Database transaction ishlatilsin.
13. Celery vazifalari qayta bajarishga chidamli bo‘lsin.
14. Har bir modul uchun README yozilsin.
15. requirements.txt yoki dependency management fayllari to‘liq bo‘lsin.
16. Deployment hujjatlari yaratilishi kerak.

18. DEVELOPMENT PROCESS

Loyihani birdaniga yuzaki yozib chiqma.

Quyidagi ketma-ketlikda ishlab chiq:

PHASE 1:
Central platform va universitet ro‘yxatdan o‘tkazish.

PHASE 2:
Alohida Django instance va alohida PostgreSQL database yaratish.

PHASE 3:
University Administration va barcha akademik CRUD modullari.

PHASE 4:
Excel import va o‘quv rejalari.

PHASE 5:
OR-Tools asosida to‘liq avtomatik jadval generatori.

PHASE 6:
Jadvalni tekshirish, versiyalash va e'lon qilish.

PHASE 7:
Modern frontend va dashboard.

PHASE 8:
Xavfsizlik, testlar va performance.

PHASE 9:
Docker, Nginx, Gunicorn va production deployment.

Har bir bosqichda:

- Fayllarni yarat.
- Kodni to‘liq yoz.
- Migration yarat.
- Test yoz.
- Xatolarni tekshir.
- Ishga tushirish ko‘rsatmalarini ber.

Mavjud fayllarni tekshirmasdan ustidan yozib yuborma.

Ishlamaydigan demo yoki soxta tugmalar yaratma.

Har bir tugma, forma, filter, modal va API amalda ishlasin.

19. FINAL REQUIREMENTS

Yakuniy loyiha quyidagi natijaga erishishi shart:

1. O‘zbekiston bo‘yicha yangi universitetni markaziy platformadan qo‘shish mumkin.
2. Har bir universitet uchun alohida Django instance yaratiladi.
3. Har bir universitetning alohida PostgreSQL database'i bo‘ladi.
4. Universitetlar mustaqil ishlaydi.
5. Har bir universitet o‘z foydalanuvchilarini boshqaradi.
6. O‘quv rejalaridan avtomatik dars talablari yaratiladi.
7. Dars jadvali OR-Tools yordamida avtomatik tuziladi.
8. O‘qituvchi, guruh va auditoriya to‘qnashuvlariga yo‘l qo‘yilmaydi.
9. Jadvalning bir nechta variantini yaratish mumkin.
10. Jadvalni PDF va Excel shaklida olish mumkin.
11. Jadvalni e'lon qilish va o‘zgarishlar tarixini ko‘rish mumkin.
12. Platforma yangi universitetlar qo‘shilishiga mos ravishda kengayadi.

ASOSIY TAMOYIL:

ONE NATIONAL PLATFORM.
ONE SEPARATE DJANGO INSTANCE PER UNIVERSITY.
ONE SEPARATE POSTGRESQL DATABASE PER UNIVERSITY.
ONE INDEPENDENT UNIVERSITY ENVIRONMENT.

Platformani haqiqiy production darajasida, kengaytiriladigan, xavfsiz va professional tarzda ishlab chiq.