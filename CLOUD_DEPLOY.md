# دليل تشغيل Vox Publisher سحابياً (24/7) مع Google Drive

الآن يمكنك رفع الفيديوهات من **Vox Studio 3** على جهازك إلى **Google Drive** بضغطة زر، وجعل **Vox Publisher** يعمل سحابياً 24/7 ليقرأ من Google Drive وينشر يومياً حتى لو كان اللابتوب مغلقاً!

---

## الخطوة 1: تفعيل Google Drive API (مرة واحدة — 30 ثانية)
1. افتح نفس مشروعك في [Google Cloud Console](https://console.cloud.google.com/apis/library/drive.googleapis.com?project=vox-studio-3).
2. اضغط **Enable** لتفعيل **Google Drive API**.
3. افتح **Vox Publisher** ← تبويب **⚙️ الإعدادات** ← اضغط **🔗 ربط حساب يوتيوب** مرة واحدة لإعطاء صلاحية **Google Drive** بجانب YouTube (نفس الحساب ونفس المفاتيح!).

---

## الخطوة 2: رفع الفيديوهات الجديدة إلى Google Drive
- بعد ما تصنع فيديوهاتك في **Vox Studio 3** (مثلاً 4 فيديوهات جديدة)، اضغط زر **☁️ رفع لـ Google Drive** (موجود داخل **Vox Studio 3** وأيضاً داخل **Vox Publisher**).
- سيتم رفع الفيديوهات غير المنشورة فقط + ملف `ui_videos.json` (العناوين والأوصاف) إلى مجلد باسم **`Vox Studio 3`** في Google Drive الخاص بك.

---

## الخطوة 3: تشغيل Vox Publisher على السحابة (24/7)
ارفع مجلد `vox-publisher` على GitHub ثم انشره على **Render** أو **Railway** أو أي **VPS** باستخدام `Dockerfile` و `render.yaml`:
1. بعد التشغيل على السحابة، افتح رابط موقعك السحابي (مثلاً `https://vox-publisher.onrender.com`).
2. في تبويب **⚙️ الإعدادات**:
   - غيّر **مصدر قراءة الفيديوهات** إلى **☁️ سحابي — Google Drive**.
   - غيّر **Base URL** إلى رابط موقعك السحابي.
   - اربط **YouTube/Google** و **TikTok** وأضف رابط موقعك في Redirect URIs.
   - أوقف **الوضع التجريبي (Dry-Run)** وفعّل جدولك اليومي (`17:00`).

وبس! من هذه اللحظة يمكنك إطفاء اللابتوب تماماً، وسيقوم السيرفر السحابي يومياً الساعة `17:00` بسحب أقدم فيديو غير منشور من Google Drive ونشره على يوتيوب وتيك توك وتعليمه كـ **✅ تم النشر** تلقائياً!
