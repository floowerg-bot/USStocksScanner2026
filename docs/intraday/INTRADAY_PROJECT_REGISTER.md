# سجل مشروع Intraday Intelligence
**الإصدار:** 1.5 | **آخر تحديث:** 2026-12-06  
**المستودع:** floowerg-bot/USStocksScanner2026  
**الخدمة:** `intraday-engine` — https://intraday-engine.onrender.com  
**ملف التشغيل:** `intraday_app.py`، ومحرك ODR في `intraday_odr.py`

## الوثيقة الهندسية
- [INTRADAY_ENGINEERING_ARCHITECTURE.md](INTRADAY_ENGINEERING_ARCHITECTURE.md) — خريطة الملفات والاعتماديات وتدفق البيانات وقواعد التحقق.

## نطاق المشروع
محرك أسهم أمريكية لحظي. يبقى مستقلاً عن Swing. وحدة ODR موثقة في سجل منفصل مرتبط بهذا المشروع.

## البنية المعروفة
- Render service ID: `srv-dc81tce8bjmc73d7ap7g`
- Render workspace: `tea-dc3sp959el5s739hl2ng`
- Production branch: `intraday-production`
- Neon project: `cool-river-23469215`
- Neon branch: `br-summer-queen-aroap7fw`
- الخدمة على Free plan حسب آخر معلومات موثقة؛ تحقق من الحالة الحالية قبل أي نشر.

## قرارات استراتيجية ثابتة
- Long-only: BUY / STRONG BUY فقط.
- الخروج فقط عند الهدف أو وقف الخسارة المحددين.
- لا أوامر تداول آلية؛ التشغيل الافتراضي READ_ONLY.
- لا تغيير للاستراتيجية دون موافقة صريحة.

## مهام وقرارات موثقة
| ID | البند | الحالة | ملاحظات |
|---|---|---|---|
| I-001 | فصل مشروع Intraday عن Swing | معتمد | تقارير ونتائج مستقلة |
| I-002 | ODR كوحدة مستقلة | معتمد | لا تدمج في الإشارات الأساسية دون موافقة |
| I-003 | سجل المهام في Neon والتنبيهات المختصرة | منفذ في PR #13 حسب سجل المحادثة | جدول `chatgpt_task_registry`؛ تحقق من البيئة قبل الاعتماد التشغيلي |
| I-004 | حماية نافذة SIP التاريخية من حد Basic | مدمج في PR #14 حسب سجل المحادثة | خصم 16 دقيقة لطلبات SIP التاريخية؛ IEX دون تغيير |
| I-005 | التحقق من سلامة حفظ نتائج ODR لكل سهم | مفتوح | راجع سجل ODR؛ لا تعتبر مهمة backtest مكتملة قبل التحقق من صفوف النتائج |

## آلية التحقق قبل النشر
- تحقق من حالة أي backtest طويل في Neon.
- لا تنشر أثناء تشغيله قبل تقييم أثر النشر.
- افحص Render logs وحالة deploy بعد النشر.
- تحقق من نتيجة كل سهم في `intraday_odr_backtest_symbols`، لا من سجل المهمة الإجمالي فقط.
- تحقق من تغطية البيانات، عدد الجلسات، عدد الصفقات، ومفاتيح سيناريوهات الخروج المطلوبة.

## سجل الإصدارات
- 1.0 — 2026-12-05: إنشاء سجل Intraday مستقل وربطه بالسجل المركزي.
- 1.1 — 2026-12-05: ربط الوثيقة الهندسية المستقلة وتحديث خريطة الملفات.


## تحديث تنفيذ V15 — 2026-12-05
- PR #16 `Fail ODR jobs when per-symbol persistence is incomplete` مفتوح كمسودة على `intraday-production`؛ فرع العمل `intraday-maintenance-offline-20261205`.
- آخر commit في فرع الصيانة: `aeca09e5ce16bf4d9ecd2312f3828477bc19300e`.
- أضيفت إعادة محاولة واحدة لحفظ نتيجة كل سهم؛ وإذا فشل الحفظ مرتين تصبح المهمة `failed` بدلاً من إعلان اكتمال غير موثوق، مع حفظ تفاصيل الأسهم التي فشل تخزينها.
- CI الأخير ناجح: Intraday V1.5 run `47551142418` وODR tests run `47551151213`.
- التغيير غير مدمج وغير منشور. لا تُجرِ merge/deploy/restart ولا تستعلم من Neon قبل رفع قيد ODR المحمي صراحة.
- ظهر فشل في Neon round-trip workflow على commit وسيط بسبب غياب جدول `intraday_sessions`. لم يتم تنفيذ أي تعديل على قاعدة البيانات؛ سجل المعالجة في IN-022 ضمن V15.

## سجل الإصدارات
- 1.2 — 2026-12-05: توثيق PR #16 كإصلاح offline-only مع CI ناجح، وتسجيل شرط عدم الدمج أو النشر أثناء حماية ODR.


## تحديث V33 — مهام التحقق التشغيلي (2026-12-06)

- **IN-030 — PENDING:** التحقق في أول جلسة أمريكية مفتوحة من ظهور Daily P/L في تقرير Telegram، ثم تأكيد حفظ النتيجة في Neon بقراءة فقط. لا تغلق المهمة اعتماداً على اختبارات الكود أو بدء الخدمة وحدهما.
- **IN-031 — PENDING:** تنفيذ طلب تاريخي صغير فعلي إلى Alpaca باستخدام SIP للقراءة فقط، وتسجيل feed ونافذة الطلب وحالة الاستجابة وعدد الصفوف ونطاق timestamps. ترتبط بالمهمة الأم IN-005؛ اختبارات تمرير feed وخصم 16 دقيقة لا تغني عن الاستجابة الفعلية.
- تم تصحيح تعارض المعرفات: IN-008 وIN-009 مستخدمان بالفعل في سجل V32 لمهمتين مختلفتين؛ لذلك أُعطيت المهمتان الجديدتان المعرفين IN-030 وIN-031. لم يتم تغيير المهام التاريخية.
- لا تنفيذ أوامر تداول، ولا تغيير للاستراتيجية أو إعدادات المخاطر.
- 1.3 — 2026-12-06: ربط مهام التحقق الجديدة بسجل Intraday مع شروط إغلاق قائمة على دليل تشغيلي فعلي.


## تحديث V34 — مسار Analyze Stock وعزل الأوامر (2026-12-06)

- **IN-032 — PENDING:** زر Analyze Stock في Telegram يعرض رسالة أن الخدمة قيد الربط، وإرسال رمز بصيغة slash مثل `/ONCO` لا يُتعرف عليه.
- نطاق المعالجة Intraday فقط: فحص callback الزر ومسار استقبال الرمز وتوجيهه إلى محلّل Intraday المستقل، مع اختبارات مركزة للأوامر الحالية والمدخلات غير المعروفة.
- لا تُنسخ آلية Swing أو مخرجاتها إلى Intraday. لا تعديل لملفات Swing أو هويته أو مستخدميه أو صلاحياته أو بياناته أو webhook الخاص به.
- إذا كان تعديل تسجيل/توزيع الأوامر قد يؤثر في handlers أخرى أو استقرار البوت، يُترك التسجيل كما هو ويُوثق العائق ويُبحث عن مسار معزول أكثر أماناً.
- لم يُنفذ أي تعديل كود أو صلاحيات أو إعدادات إنتاج ضمن هذا التوثيق. لا تُغلق المهمة قبل اختبار Telegram الفعلي.
- 1.4 — 2026-12-06: إضافة IN-032 وربطها بالسجل الرئيسي V34 مع ضوابط عزل مسار الأوامر.


## تحديث V35 — تنفيذ Analyze Stock ونشره (2026-12-06)

- **IN-032 — DONE-IMPLEMENTED:** تم دمج PR #27 في فرع `intraday-production` بالالتزام `047a139927ee33e773f45d040815305937b05904`.
- تم إزالة رسالة placeholder من زر Analyze Stock واستبدالها بتعليمات إرسال رمز السهم.
- أصبح استقبال الرمز يدعم `ONCO` و`/ONCO` و`$ONCO` و`/ONCO@BotName`، ثم يوجه الرمز إلى محلل Intraday الموجود عبر `scan_watchlist` لسهم واحد.
- أضيفت اختبارات parser ضمن CI. نجح Intraday V1.5 run `47693488633` ونجح ODR regression run `47693488842`.
- Render deploy `dep-dcarng3bc2fs73espfs0` وصل إلى LIVE بعد نجاح البناء.
- لم تتغير ملفات Swing أو صلاحيات أي بوت أو قاعدة Neon أو الأسرار أو منطق إرسال الأوامر. بقي READ_ONLY وسياسة BUY-only كما هما.
- **التحقق المتبقي:** اختبار الرسائل فعلياً في Telegram. خارج ساعات السوق، من المتوقع ظهور حالة السوق المغلق/عدم توفر البيانات؛ يلزم اختبار أثناء جلسة مفتوحة للتأكد من بطاقة التحليل الفنية الكاملة.
- 1.5 — 2026-12-06: توثيق دمج ونشر IN-032، مع إبقاء تحقق Telegram الفعلي شرطاً قبل DONE-VERIFIED.


## IN-032 verification addendum — 2026-12-06

- Latest push CI: Intraday V1.5 run `47693561681` SUCCESS — 247 tests passed, including ticker parser cases.
- ODR regression run `47693561783` SUCCESS — 20 tests passed; no ODR source change was part of this repair.
- Render deploy `dep-dcarng3bc2fs73espfs0` is LIVE. Startup logs confirm webhook registration and service worker startup; `/health` returned HTTP 200 in Render request logs.
- No actual Telegram `/ONCO` message was sent by this verification, so keep IN-032 at DONE-IMPLEMENTED until the user confirms the button and ticker response. Full fresh-data analysis should be checked during an open US market session.
- 1.6 — 2026-12-06: append-only verification evidence added; no historical task IDs or entries removed.
