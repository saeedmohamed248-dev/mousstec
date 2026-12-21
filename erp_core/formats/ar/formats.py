# 🔢 تنسيق الأرقام في الواجهة العربي (بيتقري قبل django/conf/locale/ar/formats.py — الباقي من هناك).
#
# 🐛 [FIX]: Django بيعرض العشري في العربي بفاصلة («4500,00 ج.م» / «520,52») وفاصل الآلاف نقطة —
#    في مصر الفلوس بتتكتب «4,500.00». أي رقم كان بيتعرض من غير فلتر ``amount`` (لوحة المشرف،
#    سوق القطع، الأدمن، رسوم التحويل في سوق المطابع) كان بيطلع بالفاصلة — والعميل ممكن يقرا
#    «520,52» خمسين ألف — ولو اتحط في ``value=""`` لخانة رقم كان بيفضّيها.
DECIMAL_SEPARATOR = "."
THOUSAND_SEPARATOR = ","

# 🐛 [QA] التواريخ كانت بتطلع بشكل إنجليزي: «ديسمبر 21, 2026, 9:41 م» — الشهر عربي والترتيب
# إنجليزي (شهر/يوم/سنة) والفاصلة إنجليزية. السبب إن Django في الـar مابيعرّفش DATETIME_FORMAT
# فبيرجع للافتراضي الإنجليزي "N j, Y, P". التعريف هنا بيغطي كل الأدمن والتقارير لأنه الملف
# الوحيد اللي بيتقرأ قبل django/conf/locale/ar/formats.py (FORMAT_MODULE_PATH).
DATE_FORMAT = "j F Y"
TIME_FORMAT = "g:i A"
DATETIME_FORMAT = "j F Y، g:i A"
SHORT_DATE_FORMAT = "j/n/Y"
SHORT_DATETIME_FORMAT = "j/n/Y g:i A"
YEAR_MONTH_FORMAT = "F Y"
MONTH_DAY_FORMAT = "j F"
