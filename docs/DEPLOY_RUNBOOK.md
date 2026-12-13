# 🔁 دليل النشر اليومي — Mouss Tec

الخطوات اللي بتتعمل بعد دمج أي PR على `main`.

## 🚀 النشر الأوتوماتيك (مرة واحدة وبعدها كله لوحده)

بعد التفعيل: دمج في `main` + CI أخضر ⇒ GitHub بيشغّل `deploy/deploy.sh` على السيرفر لوحده
(`.github/workflows/deploy.yml`)، وبينسخ فيرموير الروبوت اللي اتبنى في CI، فالبريدج والكاميرا
بيحدّثوا نفسهم، و«مخ موس» بياخد المخ الجديد. التفعيل:

```bash
# على جهازك: مفتاح مخصوص للنشر (من غير باسورد)
ssh-keygen -t ed25519 -N "" -f mousstec_deploy -C "github-deploy"
# المفتاح العام على السيرفر
ssh-copy-id -i mousstec_deploy.pub root@IP-السيرفر
```

وبعدين في GitHub: **Settings ⇒ Secrets and variables ⇒ Actions ⇒ New repository secret**:
- `DEPLOY_HOST` = IP السيرفر
- `DEPLOY_SSH_KEY` = محتوى ملف `mousstec_deploy` (المفتاح الخاص كله)
- اختياري: `DEPLOY_USER` (root)، `DEPLOY_PORT` (22)، `DEPLOY_PATH` (`/root/mousstec/mousstec`)

تجربة: Actions ⇒ «🚀 نشر أوتوماتيك» ⇒ Run workflow. لو حاجة وقعت، النشر بيرجع للنسخة القديمة
لوحده (زي `deploy.sh`) واللوج في الـ Actions. لوقف تحديث بوردات الروبوت: `ROBOT_FIRMWARE_OTA=0` في `.env`.

> 🔒 **الريبو private:** السيرفر مالوش صلاحية على GitHub لوحده — الـ workflow بيبعتله توكن مؤقت
> (قراءة بس) وقت النشر. يعني **أسهل نشر يدوي = Actions ⇒ «🚀 نشر أوتوماتيك» ⇒ Run workflow**.
> `bash deploy/deploy.sh` من السيرفر نفسه هيقع عند `git pull` إلا لو اديت السيرفر deploy key
> (GitHub ⇒ Settings ⇒ Deploy keys، قراءة بس) وغيّرت الـ remote لـ `git@github.com:saeedmohamed248-dev/mousstec.git`.
> لو مش عايز تعمل كده: `bash deploy/deploy.sh --no-pull` بيبني الكود اللي على السيرفر زي ما هو.

النشر اليدوي تحت لسه شغال زي ما هو (لو الأوتوماتيك مش متفعّل، أو عايز تنشر من السيرفر نفسه).
لإعداد سيرفر جديد من الصفر (Droplet + DNS + أول فرع ومدير) شوف [`DEPLOY_DIGITALOCEAN.md`](DEPLOY_DIGITALOCEAN.md).

> ⚠️ **أهم نقطة:** الكود متنسخ جوه صورة الدوكر نفسها (`COPY . .` في الـ Dockerfile).
> يعني `git pull` لوحده مش بيغيّر حاجة، و`docker compose restart` هيرجّع نفس الكود القديم.
> **لازم `--build`.**

---

## 1️⃣ النشر المعتاد

> ✅ **قبل أي نشر:** آخر commit على `main` لازم يكون عليه علامة ✅ «CI أخضر» في GitHub
> (تبويب Actions) — يعني السويت كاملة (~٢٣٠٠ اختبار) واختبارات المتصفح عربي وإنجليزي عدّت.
> لو أحمر: ماتنشرش، افتح الـ job اللي وقع وشوف السبب.

```bash
ssh root@IP-السيرفر
cd ~/mousstec/mousstec

# باكب الأول — دقيقة بتوفّر يوم
bash deploy/backup.sh

bash deploy/deploy.sh
```

**`deploy/deploy.sh` = نشر من غير ما الموقع يقف:** بيعمل `git pull` ← يبني الصورة الجديدة والموقع شغال ←
المهاجرات مرة واحدة ← يبدّل نسخ الويب (٢) واحدة واحدة: نسخة جديدة ← تستنى `/healthz/` يقول سليم ← القديمة تتقفل.
لو النسخة الجديدة مابقتش سليمة، **بتتشال لوحدها والموقع بيفضل شغال بالقديمة** والسكربت بيطبع آخر سطور اللوج.

| عايز | الأمر |
|---|---|
| ارجع للنسخة اللي قبل آخر نشر | `bash deploy/deploy.sh --rollback` |
| نشر من غير `git pull` | `bash deploy/deploy.sh --no-pull` |
| عدد نسخ الويب (الافتراضي ٢) | `WEB_REPLICAS=3` في `.env` |

> الطريقة القديمة (`git pull && docker compose --env-file .env up -d --build`) لسه شغالة، بس الويب كله
> بيتعمل من جديد مرة واحدة فالموقع بيقف دقيقة.

> المجلد الصح هو اللي جواه `docker-compose.yml`. لو المسار عندك مختلف، لاقيه بـ `find ~ -maxdepth 3 -name docker-compose.yml` واستخدمه في كل الأوامر.

استنى السطر ده في اللوج — هو علامة إن كل حاجة قبله (المهاجرات، الستاتيك، الترجمة) عدّت:

```
🌐 تشغيل خادم ASGI (daphne) على المنفذ 8000...
```

اطلع بـ `Ctrl+C` — ده بيوقف متابعة اللوج بس، الخدمة بتفضل شغّالة.

| الحالة | الأمر |
|---|---|
| غيّرت `.env` بس من غير كود | `docker compose --env-file .env up -d` (الـ `restart` مش بيعيد قراءة `.env`) |
| تنضيف الصور القديمة بعد كام نشر | `docker image prune -f` |

---

## 2️⃣ المهاجرات

**في النشر المعتاد مفيش خطوة يدوية.** خدمة `migrate` (`deploy/entrypoint.migrate.sh`) بتشتغل **مرة واحدة** قبل نسخ الويب
(`deploy.sh` بيشغّلها، و`docker compose up` بيستناها قبل الويب) وبتعمل بالترتيب:

انتظار Postgres ← `migrate_schemas --shared` ← `migrate_schemas --tenant` (بالتوازي: `MIGRATE_PROCESSES` عملية، افتراضي 4 — `MIGRATE_EXECUTOR=standard` يرجّعها بالترتيب) ← `refresh_tenant_template` ← فحص القوالب ← `collectstatic`.
وكل نسخة ويب (`deploy/entrypoint.web.sh`) بتعمل `compilemessages` ← daphne بس.

> ⚡ `refresh_tenant_template` بيحدّث schema اسمها `tenant_template` — الشركة الجديدة بتتنسخ منها
> في ثواني بدل ما تشغّل كل المهاجرات (~دقيقة). لو فشل، التسجيل بيرجع للمهاجرات العادية (أبطأ بس شغّال).
> **ماتمسحهاش** — ولو اتمسحت أول تسجيل بيعملها تاني.

شغّلها بإيدك بس لو حاوية `web` وقعت وسط المهاجرات وعايز تشوف الخطأ كامل، أو لو ضفت فرع جديد واتأخّرت مهاجراته:

```bash
docker compose exec web python manage.py migrate_schemas --shared
docker compose exec web python manage.py migrate_schemas --tenant --executor=multiprocessing
```

> 🛑 **متستخدمش `manage.py migrate` أبداً** — المشروع multi-tenant و`manage.py` نفسه بيرفض الأمر ده.
> الفرع الجديد لما بيتعمل بـ `Client(...).save()` بيعمل السكيمة ويطبّق مهاجراته تلقائياً.

### 📒 دفتر المطابع المحاسبي (مرة واحدة بعد نشر دورات المطابع)

شركات الطباعة بقت بتتقيّد قيود يومية بالاستحقاق. الأرصدة القديمة (الخزائن، الخامات، الطلبات والدفعات
اللي قبل النشر) بتتقيّد أول مرة حد يفتح «قائمة الدخل» أو «الدفاتر المحاسبية» — بس الأحسن تتعمل مرة
بعد النشر عشان أول فتحة ماتبقاش بطيئة:

```bash
docker compose exec web python manage.py printing_ledger_sync          # كل شركات الطباعة
docker compose exec web python manage.py printing_ledger_sync --force  # مراجعة وتصليح أي فرق (آمن يتعاد)
```

كل سطر بيطبع اسم الشركة و«trial balance balanced» — لو طلع `NOT BALANCED` ابعت اللوج.

> نفس الأمر بيتعاد بعد أي نشر بيغيّر شكل قيود المطابع (`LEDGER_VERSION` في `printing/ledger.py`) —
> زي نشر «حساب لكل خزنة + الأصول والإهلاك + الإشعارات الدائنة + الرواتب المستحقة» (النسخة 2) و«فرع
> لكل قيد + الأرصدة الافتتاحية + الشيكات والخصم من المنبع» (النسخة 3): من غير `--force` بيعيد مزامنة
> الشركات اللي دفترها على نسخة أقدم بس.

---

## 3️⃣ متغيرات البيئة

ملف `.env` بيقعد جنب `docker-compose.yml` على السيرفر ومش موجود في git. القالب: `.env.production.example`.

### إجبارية

| المتغير | ملاحظة |
|---|---|
| `SECRET_KEY` | مفيش قيمة افتراضية في `settings.py` — Django بيقع من غيره. ولّده بـ `python3 -c "import secrets;print(secrets.token_urlsafe(64))"` |
| `DEBUG` | `False` على السيرفر دايماً |
| `BASE_DOMAIN` | الدومين من غير `https`. منه بتتبني `ALLOWED_HOSTS` و`CSRF_TRUSTED_ORIGINS` وسَبدومينات الفروع |
| `ACME_EMAIL` | Caddy بيستخدمه في إصدار شهادات Let's Encrypt |
| `EXTRA_ALLOWED_HOSTS` | لازم يفضل `web` — Caddy بينادي `http://web:8000/internal/tls-check/` لشهادات الفروع |
| `POSTGRES_DB` / `POSTGRES_USER` / `POSTGRES_PASSWORD` | حاوية Postgres بتتعمل بيهم أول مرة بس |
| `DATABASE_URL` | `postgres://USER:PASS@db:5432/DB` — لازم يطابق الـ `POSTGRES_*` حرف بحرف، والمضيف `db` مش `localhost` |
| `REDIS_URL` / `CELERY_BROKER_URL` / `CELERY_RESULT_BACKEND` | المضيف `redis` مش `localhost`. لو فاضيين، `docker-compose.yml` بيحط القيم الصح تلقائياً |

### اختيارية

| المتغير | ملاحظة |
|---|---|
| `USE_S3` | `False` = الصور على قرص السيرفر في volume اسمه `media_data`. لو `True` املا مفاتيح `AWS_*` |
| `ENABLE_AI_PREDICTIONS` + `GEMINI_API_KEY` / `AI_VISION_API_KEY` | لو `False` مميزات الذكاء الاصطناعي بتتقفل والنظام بيشتغل عادي |
| `BREVO_API_KEY` | الإيميلات. لازم مفتاح API اللي بيبدأ بـ `xkeysib-` — مفتاح الـ SMTP (`xsmtpsib-`) مش بينفع. اتأكد بـ `bash deploy/check_brevo.sh` |
| `PAYMOB_*` | بوابة الدفع. زرار «ادفع بالكارت» للاشتراكات بيظهر بس لما `PAYMOB_CARD_SUBSCRIPTIONS=True` **و** `PAYMOB_HMAC_SECRET` متظبط — شوف `PAYMOB_SETUP.md` |
| `SIGNUP_EMAIL_VERIFICATION` | `auto` (الافتراضي): الشركة الجديدة بتتفعّل فوراً وصاحبها بيدخل سيستمه على طول (سيارات/مطابع)، وإيميل التأكيد بيتبعت في الخلفية. لو الإيميل شغّال: مهلة ٤٨ ساعة فيها شريط «أكّد إيميلك»، وبعدها الدخول بيتقفل لحد التأكيد (الشركات القديمة مش متأثرة). `required`: القفل الصارم — الرابط على الإيميل بس ومافيش دخول قبل التأكيد. `off`: من غير إيميل |
| `TENANT_TEMPLATE_SCHEMA` | اسم قالب تأسيس الشركات (الافتراضي `tenant_template`). فاضي = المهاجرات العادية |
| `FIXIT_SYNC_URL` / `FIXIT_SYNC_SECRET` | مزامنة المخزون والمرتجعات مع موقع FixIt |
| `OMNICHANNEL_SECRET_KEK` | مفتاح Fernet لتشفير توكنات واتساب/ماسنجر بتاعة الفروع |
| `SENTRY_DSN` | تتبّع الأخطاء |
| `META_PIXEL_ID` + `META_CAPI_TOKEN` | قياس إعلانات فيسبوك: الـ Pixel في الصفحات العامة + حدث «تسجيل» و«دفع» من السيرفر. النتايج في `/superadmin/marketing/`. `META_CAPI_TEST_CODE` للتجربة بس |
| `SUPPORT_INBOX_EMAIL` | تنبيهات الأخطاء بتوصل هنا: عطل 500 جديد، أو خطأ بيتكرر كتير، أو نفس الخطأ عند ٣ شركات (محتاج الإيميل متظبط) |
| `AUTOFIX_GITHUB_TOKEN` | 🤖 بوت التصليح — عطل 500 جديد ⇒ Claude يفتح PR بالتصليح واختبار (من غير نشر). توكن fine-grained على الريبو ده بس بصلاحية **Contents: Read and write**، ولازم secret اسمه `ANTHROPIC_API_KEY` في الريبو (Settings ⇒ Secrets and variables ⇒ Actions). `AUTOFIX_DAILY_LIMIT` (الافتراضي ٥ في اليوم). فاضي = البوت مقفول وزرار «اطلب تصليح» مش بيظهر |

> ⚠️ لو غيّرت `POSTGRES_PASSWORD` بعد أول تشغيل: الحاوية مش بتغيّر الباسورد من نفسها — القيمة دي بتتقرأ مرة واحدة وقت إنشاء قاعدة البيانات. غيّرها جوه Postgres نفسه وعدّل `DATABASE_URL` بنفس القيمة.

---

## 4️⃣ التأكد إن كل حاجة قامت سليمة

### أ. حالة الخدمات

```bash
docker compose ps
```

٦ خدمات: `db` و`redis` بحالة **healthy** (عندهم healthcheck)، و`web` و`worker` و`beat` و`caddy` بحالة **Up**.
أي خدمة بتقول **Restarting** يعني بتقع وبتتعاد — شوف لوجها على طول: `docker compose logs --tail=60 <الاسم>`.

### ب. لوج الويب — الأسطر اللي تدوّر عليها

```bash
docker compose logs --tail=80 web
```

| السطر | معناه |
|---|---|
| `✅ قاعدة البيانات جاهزة` | الاتصال بـ Postgres تمام |
| `🔄 تطبيق مهاجرات ...` | المهاجرات اشتغلت. لو بعدها traceback، دي مشكلتك |
| `⚠️⚠️ فيه قالب/قوالب مكسورة` | النشر بيكمّل، بس الصفحات دي هتطلّع 500 للمستخدمين — راجع الأسطر فوقه |
| `⚠️ فشل compilemessages` | غير مُعطّل — الواجهة الإنجليزية ممكن تبان مخلوطة بالعربي |
| `🌐 تشغيل خادم ASGI (daphne)` | الويب قام. ده السطر الأخير المتوقّع |

### ج. Celery والموقع من بره

```bash
docker compose logs --tail=30 worker   # لازم يقول ready وسامع كل الطوابير
docker compose logs --tail=20 beat
curl -I https://الدومين-بتاعك/         # 200 أو 302
```

لو الـ worker مش سامع `heavy_ai_tasks`، الطيار الآلي وردود واتساب/ماسنجر هتقف في Redis من غير ما تشتغل.
لو `curl` رجّع خطأ شهادة أو مردّش: `docker compose logs --tail=50 caddy`.

### د. الفحص العميق

افتح `/system/health/` من المتصفح وانت داخل بحساب staff (الصفحة محمية بتسجيل الدخول، فـ`curl` عادي مش هيشوفها). بترجّع JSON:

- `status: operational` — كل حاجة تمام
- `status: degraded` — فيه agents واقعة أو circuit مفتوح؛ النظام شغّال بس فيه جزء متعطّل
- `status: critical` — قاعدة البيانات أو Redis مش رادّين

وكمان `db_latency_ms` — فوق ٥٠٠ ملي ثانية بتتحسب بطء وبتفعّل التشغيل المخفّف.

---

## 5️⃣ لو حاجة وقعت

### رجوع الكود لآخر نسخة شغّالة

```bash
git log --oneline -10
git checkout <الـ-commit-القديم>
docker compose --env-file .env up -d --build
```

لو الكود الجديد كان فيه مهاجرات، الرجوع للكود لوحده **مش** بيرجّع قاعدة البيانات لحالتها القديمة. لو المهاجرة هي المشكلة، استرجع الباكب.

### استرجاع قاعدة البيانات

```bash
ls -lh /root/mousstec-backups/
bash deploy/restore.sh /root/mousstec-backups/mousstec_db_XXXX.sql.gz
```

السكريبت بيدّيك ٥ ثواني تلغي بـ `Ctrl+C`، وبعد الاسترجاع بيعيد تشغيل `web` و`worker` و`beat` لوحده.

### استرجاع الملفات المرفوعة (صور، كشوف بنك، مستندات)

```bash
docker compose exec -T web tar xzf - -C /app/media < /root/mousstec-backups/mousstec_media_XXXX.tar.gz
```

> 🛑 **متعملش `docker compose down -v`** — `down` لوحده آمن (البيانات في volumes)، لكن `-v` بيمسح الـ volumes: قاعدة البيانات والميديا والشهادات كلها تروح.

### باكب دوري

بدّل المسار بمسار مجلد المشروع عندك:

```
0 3 * * * /root/mousstec/mousstec/deploy/backup.sh >> /var/log/mousstec-backup.log 2>&1
```

`deploy/backup.sh` بيكتب في `/root/mousstec-backups`: نسخة الداتابيز (بتتشال بعد ١٤ يوم) ونسخة
الملفات المرفوعة (بعد ٧ أيام — `KEEP_MEDIA_DAYS`).

#### ☁️ نسخة برّه السيرفر على DigitalOcean Spaces (مهم)

النسخ اللي على نفس السيرفر بتروح معاه لو القرص باظ أو الـ Droplet اتمسح.

**التكلفة:** Spaces بـ ٥ دولار في الشهر (فيها ٢٥٠ جيجا تخزين). السكربت بيمسح من Spaces أي نسخة أقدم
من ٣٠ يوم (`KEEP_REMOTE_DAYS`)، فالمساحة مش بتكبر للأبد.

١) من لوحة DigitalOcean: **Spaces Object Storage → Create Bucket** — نفس منطقة الـ Droplet، اسمه
`mousstec-backups`، و**File Listing: Restricted** (خاص).

٢) **API → Spaces Keys → Generate New Key** وخد الـ Access Key والـ Secret (السر بيظهر مرة واحدة).

٣) على السيرفر:

```bash
curl https://rclone.org/install.sh | bash
rclone config create spaces s3 provider=DigitalOcean \
  access_key_id=<ACCESS_KEY> secret_access_key=<SECRET> \
  endpoint=<REGION>.digitaloceanspaces.com acl=private
# مثال REGION: fra1 أو ams3 — نفس منطقة الـ bucket
bash -c 'BACKUP_RCLONE_REMOTE=spaces:mousstec-backups/prod bash deploy/backup.sh'   # تجربة
rclone ls spaces:mousstec-backups/prod                                             # لازم تشوف الملفات
```

٤) الكرون (`crontab -e`):

```
0 3 * * * BACKUP_RCLONE_REMOTE=spaces:mousstec-backups/prod /root/mousstec/mousstec/deploy/backup.sh >> /var/log/mousstec-backup.log 2>&1
```

لو النسخة فشلت (الداتابيز أو الملفات أو الرفع على Spaces) بيوصلك **إيميل تنبيه** تلقائياً.

**استرجاع من Spaces** (لو السيرفر نفسه راح):

```bash
rclone copy spaces:mousstec-backups/prod/mousstec_db_XXXX.sql.gz /root/mousstec-backups/
bash deploy/restore.sh /root/mousstec-backups/mousstec_db_XXXX.sql.gz
```

> جرّب الاسترجاع مرة كل شهر على Droplet تجريبي — النسخة اللي عمرها ما اتجرّبت ممكن تطلع بايظة وقت الحاجة.

### 🚨 تنبيهات السيرفر

Celery beat بيفحص كل ١٠ دقايق: قاعدة البيانات، Redis، الهارد (تنبيه من ٨٠٪)، والذاكرة (من ٨٥٪).
لو حاجة اتدهورت بيوصل إيميل، ونفس المشكلة مابتتكررش غير كل ٦ ساعات، ولما تتحل بيوصل «اتحلت».
المستلمين في `.env`:

```
OPS_ALERT_EMAILS=you@example.com,partner@example.com   # فاضي ⇒ إيميلات الـ superusers
```

تجربة الإيميل: `docker compose exec web python manage.py ops_alert "تجربة" "التنبيهات شغالة"`
