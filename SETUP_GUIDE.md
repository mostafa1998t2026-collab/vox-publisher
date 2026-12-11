# دليل تشغيل وإعداد Vox Publisher

**Vox Publisher** هي أداة محلية (وقابلة للرفع على سيرفر عبر Docker) تقرأ فيديوهات مشروع **Vox Studio 3** تلقائياً (`C:\Projects\vox-studio-3`) مع العنوان والوصف المخصص ليوتيوب وتيك توك، وتنشرها بانتظام وفي الأوقات التي تحددها.

---

## 1. التشغيل المحلي (على جهازك)

شغّل الملف `start_publisher.bat` بالنقر المزدوج عليه، أو من الطرفية:

```powershell
.venv\Scripts\python.exe run.py
```

سيفتح المتصفح تلقائياً على:
`http://127.0.0.1:4390`

---

## 2. الاختبار الفوري (الوضع التجريبي Dry-Run)

الأداة تبدأ افتراضياً في **الوضع التجريبي (Dry-Run)** حتى تتمكن من:
- معاينة آخر فيديو تم إنشاؤه في **Vox Studio 3** مع العنوان ووصف يوتيوب ووصف تيك توك.
- اختبار زر **نشر آخر فيديو الآن** أو **الجدول المنتظم** دون رفع فعلي.
- مراجعة سجل العمليات في تبويب **سجل النشر**.

عندما تجهز حسابات الربط، أوقف **الوضع التجريبي** من الزر العلوي للانتقال إلى **النشر الحقيقي (Live)**.

---

## 3. ربط YouTube Data API v3 (مجاني)

1. افتح [Google Cloud Console](https://console.cloud.google.com/) وأنشئ مشروعاً جديداً (مثلاً `Vox Publisher`).
2. من القائمة: **APIs & Services → Library** ← ابحث عن **YouTube Data API v3** ← اضغط **Enable**.
3. اذهب إلى **OAuth consent screen**:
   - اختر **External**.
   - املأ اسم التطبيق وبريدك الإلكتروني.
   - في قسم **Test users** أضف بريدك الإلكتروني المرتبط بقناة اليوتيوب.
4. اذهب إلى **Credentials → Create Credentials → OAuth client ID**:
   - اختر **Web application**.
   - أضف في **Authorized redirect URIs**:
     `http://127.0.0.1:4390/auth/youtube/callback`
5. انسخ **Client ID** و **Client Secret** وضعهما في تبويب **الإعدادات** داخل Vox Publisher، اضغط **حفظ** ثم **ربط حساب يوتيوب**.

---

## 4. ربط TikTok Content Posting API

1. افتح [TikTok for Developers](https://developers.tiktok.com/) وأنشئ تطبيقاً جديداً (**Web**).
2. أضف المنتجين:
   - **Login Kit**
   - **Content Posting API**
3. أضف رابط التحويل (**Redirect URI**):
   `http://127.0.0.1:4390/auth/tiktok/callback`
4. انسخ **Client Key** و **Client Secret** وضعهما في تبويب **الإعدادات**، اضغط **حفظ** ثم **ربط حساب تيك توك**.

> **ملاحظة مهمة حول تيك توك:**
> قبل أن يوافق تيك توك على مراجعة تطبيقك (App Review)، يتيح لك تيك توك وضع **Inbox Draft** (الافتراضي في الأداة)، حيث يُرفع الفيديو تلقائياً إلى صندوق المسودات في تطبيق تيك توك على جوالك بضغطة زر. وبعد قبول التطبيق يمكنك التحويل من الإعدادات إلى **Direct Post** للنشر العام المباشر.

---

## 5. الرفع على سيرفر سحابي لاحقاً (24/7)

المشروع يحتوي على `Dockerfile` و `docker-compose.yml` جاهزين. لتشغيله على أي سيرفر VPS:

```bash
docker compose up -d --build
```

وحدّث `Base URL` في الإعدادات وروابط Redirect URI في Google و TikTok إلى رابط السيرفر الخاص بك (HTTPS).
