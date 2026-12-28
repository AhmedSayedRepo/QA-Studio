# QA Studio على الويب (للآيفون / Safari)

نسخة من البرنامج بتشتغل على سيرفر وتفتح من أي متصفح. كل مستخدم له دخوله الخاص،
وبرنامج منفصل، وفولدر بيانات منفصل، فمحدش يشوف مفاتيح أو باسوردات التاني.
بعد دخول السيرفر بتسجل دخول QA Studio العادي.

## مرة واحدة: السيرفر (Oracle Always Free)

1. Compute ← Instances ← Create instance.
   - Image: **Canonical Ubuntu 24.04**
   - Shape: **VM.Standard.E2.1.Micro** (مكتوب عليها Always Free eligible)
   - Public IPv4 address: مفعّل. ونزّل مفتاح SSH.
   - لو ظهر `Out of capacity` جرّب Availability Domain تاني أو بعدين.
2. Networking ← الـ Subnet ← Security List ← Add Ingress Rules:
   Source `0.0.0.0/0`، ‏TCP، ‏Destination port ‏`80,443`.
3. في duckdns.org اعمل اسم جديد وحط فيه IP السيرفر.

## التركيب (من جهازك)

```
cd <فولدر المشروع>
git fetch origin
git switch feat/hosted-web
git archive --format=tar.gz -o qastudio-web.tar.gz HEAD
scp -i <المفتاح> qastudio-web.tar.gz ubuntu@<IP>:
ssh -i <المفتاح> ubuntu@<IP>
```

وبعدين على السيرفر:

```
rm -rf qa && mkdir qa && tar xzf qastudio-web.tar.gz -C qa
sudo bash qa/deploy/web/install.sh <الاسم>.duckdns.org
sudo qastudio-users add ahmed
```

آخر أمر بيسألك على باسورد (12 حرف على الأقل). افتح `https://<الاسم>.duckdns.org`
من Safari، وممكن Share ← Add to Home Screen.

التحديث: نفس خطوات التركيب من غير سطر `add`.

## المستخدمين

```
sudo qastudio-users list
sudo qastudio-users add <name>
sudo qastudio-users passwd <name>
sudo qastudio-users remove <name>          # البيانات بتفضل
sudo qastudio-users remove <name> --purge  # ومعاها البيانات
```

## الحدود

- الأتمتة (Automation) بتتشغل remote على GitHub Actions زي الموبايل، مش على السيرفر.
- اختبار الأداء بـ JMeter مش شغال (مفيش JMeter على السيرفر).
- التصدير بينزل كـ download في المتصفح.
- كل مستخدم بياخد حوالي 150 ميجا رام وهو فاتح. على سيرفر 1GB: اتنين أو تلاتة.
- لكل مستخدم جهاز واحد في المرة: فتح نفس الحساب من موبايل وكمبيوتر مع بعض
  ممكن يلخبط شكل الشاشة.
- Oracle ممكن يسحب سيرفر Always Free لو فضل شبه فاضي أسبوع.

## لو حاجة وقفت

```
systemctl status 'qastudio@*' qastudio-gate caddy
journalctl -u qastudio@ahmed -n 50
```
