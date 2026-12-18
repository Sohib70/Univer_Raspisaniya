# `apps.exports` — dars jadvalini PDF va Excel (.xlsx) ga eksport qilish

Ekrandagi jadvalning **aynan o'zi** fayl bo'lib yuklab olinadi. Eksport o'z qoidalarini o'ylab topmaydi: ma'lumotni
`apps.scheduling.views.build_context(request)` beradi, ya'ni ekrandagi bilan bir xil **ko'rinish doirasi** (o'qituvchi faqat o'zining,
talaba faqat o'z guruhining, dekan faqat o'z fakultetining darslarini oladi), bir xil **qoralama ko'rinmasligi** (e'lon qilinmagan
versiyani o'qituvchi/talaba ko'rmaydi → eksport ham yo'q) va bir xil rejimlar (hafta / guruh / o'qituvchi / xona / fakultet / kafedra).

## Manzil

`GET /timetable/export/<pdf|xlsx>/` + ekrandagi so'rov parametrlari (`version, mode, entity, q, day, kind`) + ixtiyoriy `all=1`.

| Holat | Natija |
|---|---|
| Parametrlar to'g'ri | `200`, `Content-Disposition: attachment`, `X-Content-Type-Options: nosniff`, `Cache-Control: private, no-store` |
| Tizimga kirmagan | `302` → login |
| `schedule.view_all` ham `schedule.view_own` ham yo'q | `403` |
| Noma'lum format (`docx`, `exe`…) | `404` |
| `POST` va boshqa metodlar | `405` |
| Eksport qiladigan narsa yo'q (versiya yo'q, filtr hech narsa topmadi, guruh tanlanmagan, begona `entity`) | `422` va **nima qilish kerakligi yozilgan sahifa** (masalan "Choose a group first, or export all of them.") |
| Kutilmagan xato | `500` + oddiy xabar, stack-trace brauzerga chiqmaydi (server logida bor) |

Har bir **muvaffaqiyatli** yuklab olish auditga yoziladi: `timetable.export` (format, rejim, bo'limlar soni, darslar soni, filtrlar, e'lon qilinganmi).

## "Hammasini" (`all=1`)

Guruh/o'qituvchi/xona/fakultet/kafedra rejimida "All groups ▾" menyusi: bitta PDF (har biri uchun alohida sahifa) yoki bitta Excel (har biri uchun alohida varaq).
Faqat `schedule.view_all` bo'lganlarga ko'rsatiladi; bo'lmasa (talaba, o'qituvchi) `all=1` e'tiborsiz qoldiriladi va ular faqat o'z jadvalini oladi.
Darsi yo'q obyektlar o'tkazib yuboriladi; bir martada ko'pi bilan `MAX_SECTIONS = 300` bo'lim (oshsa — "narrow it down").

## Fayllar

| Fayl | Vazifasi |
|---|---|
| `services.py` | `build_document(request, everything=False)` → `Document` (bo'limlar, filtrlar, holat). Yagona manba — PDF ham, Excel ham shundan chizadi |
| `pdf.py` | ReportLab, A4 landshaft, har bo'lim — sarlavha + haftalik setka; darslar turi bo'yicha ranglangan; ketma-ket 2 soatlik dars bitta katak; "Page x of y", universitet, vaqt, kim yaratgan; **e'lon qilinmagan** versiyada diagonal "NOT PUBLISHED" suv belgisi |
| `xlsx.py` | openpyxl, har bo'lim — bitta varaq (dars × kun), oxirida filtrlanadigan "Lessons" ro'yxati; landshaft, kenglikka moslab chop etish, qotirilgan sarlavha |
| `views.py` / `urls.py` | yuqoridagi jadval |
| `fonts/` | DejaVu Sans (Bitstream Vera litsenziyasi, `LICENSE-DejaVu.txt`) — PDF ga **joylanadi**, shuning uchun `Oʻ`, `Gʻ`, `ў қ ғ ҳ`, `№` har qanday printerda to'g'ri chiqadi |

## Xavfsizlik

* **Excel formula inyeksiyasi**: bazadan kelgan har bir matn `escape_formula` orqali yoziladi (`=HYPERLINK(...)` nomli fan fayl ichida **matn** bo'lib qoladi, test bor).
* **PDF markup inyeksiyasi**: ReportLab Paragraph `<b>`, `<para>`, `<font>` ni talqin qiladi — barcha matn `xml.sax.saxutils.escape` dan o'tadi (test: `<b>Bold</b>` PDF da shundayligicha chiqadi).
* Varaq nomlari Excel qoidalariga moslanadi (`[]*?/\:` olib tashlanadi, ≤31 belgi, takrorlanmaydi).
* Yuklab olish havolalari oddiy `<a>` (ekrandagi JS sozlaydi), shuning uchun JS o'chiq bo'lsa ham ishlaydi.

## Testlar

`tests/test_exports.py` (21 ta, haqiqiy CP-SAT bilan yaratilgan jadval), `tests/test_timetable_browser.py::test_export_buttons_download_real_files` (haqiqiy brauzerda PDF va Excel yuklanadi).
Ko'zdan kechirish uchun: `TT_SHOTS=/tmp/x DB_NAME=uni_ttb pytest tests/test_exports.py -k dump` → fayllar `/tmp/x` ga yoziladi, `pdftoppm -png` bilan rasmga aylantiring.
