# السجل الرئيسي للمشاريع والمهام
**الإصدار:** 1.2  
**آخر تحديث:** 2026-12-05  
**المرجع الإجرائي:** [دليل تشغيل وتطوير المشاريع](PROJECT_OPERATING_MANUAL.md)

> هذا فهرس مركزي. الجدول التراكمي الكامل لجميع مهام Intraday وSwing والمهام المشتركة موجود في [Master Task Register V13](MASTER_TASK_REGISTER_V13.md). تفاصيل القرارات الفنية الخاصة بكل بوت تبقى في سجله المستقل. الحالات التشغيلية يجب إعادة التحقق منها قبل التصرف.

## خريطة السجلات

| المرجع | الملف | الغرض |
|---|---|---|
| الجدول الرئيسي التراكمي | [MASTER_TASK_REGISTER_V13.md](MASTER_TASK_REGISTER_V13.md) | جميع المهام والمعرفات والحالات والأولويات والأدلة وسجل الإصدارات |
| دليل التشغيل | [PROJECT_OPERATING_MANUAL.md](PROJECT_OPERATING_MANUAL.md) | قواعد العمل والاختبار والنشر والاستئناف |
| فهرس الهندسة | [ARCHITECTURE_OVERVIEW.md](ARCHITECTURE_OVERVIEW.md) | خرائط البنية والاعتماديات وتدفق البيانات ونقاط الفشل |
| هندسة Intraday | [INTRADAY_ENGINEERING_ARCHITECTURE.md](intraday/INTRADAY_ENGINEERING_ARCHITECTURE.md) | بنية محرك Intraday وتكاملاته |
| هندسة ODR | [ODR_ENGINEERING_ARCHITECTURE.md](intraday/ODR_ENGINEERING_ARCHITECTURE.md) | حدود التحقق والبنية الموثقة لوحدة ODR |
| هندسة Swing | [SWING_ENGINEERING_ARCHITECTURE.md](swing/SWING_ENGINEERING_ARCHITECTURE.md) | بنية بوت Swing ودورة التوصيات |
| Intraday Intelligence | [INTRADAY_PROJECT_REGISTER.md](intraday/INTRADAY_PROJECT_REGISTER.md) | سجل البوت اللحظي |
| ODR | [ODR_PROJECT_REGISTER.md](intraday/ODR_PROJECT_REGISTER.md) | سجل وحدة ODR واختباراتها |
| Swing / US Stocks Scanner | [SWING_PROJECT_REGISTER.md](swing/SWING_PROJECT_REGISTER.md) | سجل بوت السوينغ |
| COMEX Gold & Silver Swing | يضاف سجل مستقل عند بدء التنفيذ | مشروع مخطط |

## قرارات عامة معتمدة
- فصل كامل بين Intraday وSwing وتقاريرهما.
- Intraday شراء فقط؛ الخروج عند الهدف أو وقف الخسارة فقط.
- لا تنفيذ تداول حي أو آلي دون موافقة صريحة.
- لا تغيير للاستراتيجية ضمن إصلاح تقني دون موافقة.
- لا إعلان نجاح دون دليل فعلي.
- لا نشر قد يقطع اختباراً تاريخياً جارياً قبل التحقق.
- حفظ المهام المكتملة وعدم حذف تاريخها.
- عند بدء أي مهمة: مراجعة الدليل والسجل الرئيسي وسجل البوت المعني؛ ثم توثيق القرارات والنتائج بعد التحقق.

## سجل تغييرات السجل الرئيسي
- 1.0 — 2026-12-05: إنشاء السجل المركزي وروابط السجلات المنفصلة.
- 1.1 — 2026-12-05: ربط الجدول التراكمي الكامل V13 وإضافة قاعدة الرجوع إلى السجلات الثلاثة عند بدء كل مهمة.
- 1.2 — 2026-12-05: إضافة فهرس وثلاث وثائق هندسية مستقلة لـIntraday وODR وSwing وربطها بالمستودع.
