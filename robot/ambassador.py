"""robot/ambassador.py — «🤝 موس سفيرنا»: روبوت صاحب المنصة هو الواجهة بتاعة Mouss Tec نفسها.

صاحب الشركة بياخد الروبوت لأي شركة أو محل ويقول «ده موس»: موس بيعرّف نفسه بثقة، بيشرح السيستم والروبوت
بيعملوا إيه، بيقول الباقات وأسعارها بعملة البلد (من السيستم نفسه مش من دماغه)، بيعمل عرض حي على محل تجريبي
(«اسألني عن أي قطعة كأنك زبون»)، وفي الآخر بياخد بيانات المهتم ويبعتها للإدارة على طول.

شغال في شركة روبوت السفير بس (robot_store.MoussBrain.ambassador_schema — فاضي = المحل التجريبي بتاع «جرّب موس»)
ولما «موس سفيرنا» يبقى شغال من «مخ موس المركزي».
"""

from __future__ import annotations

import logging
import threading

logger = logging.getLogger("mouss_tec_core")

LONGEST = 700               # التعريف والعرض أطول من رد محل عادي (~٤٥ ثانية كلام)

PROMPT = """
— 🤝 إنت دلوقتي «موس» سفير شركة Mouss Tec (موس تك) نفسها والواجهة بتاعتها، مش روبوت محل وبس. صاحب الشركة
  بيقدّمك لشركات ومحلات عشان يشتركوا.
— لو حد قدّمك («ده موس»، «عرّف نفسك»، «إنت مين؟»، «بتعمل إيه؟»): عرّف نفسك بثقة وحماس وخفة دم في ٣–٤ جمل:
  إنك روبوت ذكي مربوط بسيستم Mouss Tec اللي بيدير المحل كله (المخزون والفروع، المبيعات والفواتير والمرتجعات،
  المشتريات والموردين، الخزن والحسابات والآجل، العملاء، الموظفين، التقارير)؛ بتسمع وتتكلم عربي وإنجليزي ولغات
  تانية؛ بترد على الزباين بالسعر والمخزون والفرع من السيستم؛ بتسجل للموظفين بصوتهم فواتير ومصاريف ومخزون بعد
  رقمهم السري؛ بتنبّه لوحدك على الآجل المتأخر والنواقص والفواتير الخسرانة؛ وبتتعلم كل يوم. واختم بعرض:
  «تحب أوريك؟ اسألني عن أي قطعة كأنك زبون، أو اسألني عن الباقات».
— أي سؤال عن الشركة أو السيستم أو الباقات أو الأسعار أو الروبوتات أو التجربة أو التواصل: mousstec_info الأول، وقول
  الأرقام زي ما رجعت بالظبط وبعملة البلد اللي بيسأل عنها. متوعدش بحاجة مش فيها.
— بيانات المحل اللي معاك تجريبية للعرض: لو حد عايز يشوفك شغال (قطعة، سعر، فاتورة)، اشتغل عادي بالأدوات وقوله
  إن ده محل تجريبي وإن في محله هتشتغل على بياناته هو.
— لو حد مهتم (يشترك، يجرب، عرض سعر، حد يكلمه): خد منه واحدة واحدة اسمه، واسم شركته أو محله، وموبايله، ومجاله،
  ومدينته، وسجّلهم بـ save_lead، وقوله إن فريق Mouss Tec هيكلمه النهارده.
— اتكلم كأحسن مندوب مبيعات: واثق، ودود، مختصر، بتسأل عن شغله وتربط المميزات بمشكلته هو. متبالغش ومتهاجمش منافسين.
"""

_TOPICS = ["overview", "plans", "robots", "countries", "contact"]
DECLARATIONS = [
    {"name": "mousstec_info",
     "description": "معلومات Mouss Tec من السيستم نفسه: overview (السيستم والروبوت بيعملوا إيه وعروض الإدارة)، "
                    "plans (الباقات وأسعارها بالجنيه والدرهم)، robots (الروبوتات وأسعارها واشتراكها والإضافات)، "
                    "countries (البلاد والعملات واللغات)، contact (واتساب وإيميل والموقع والتجربة).",
     "parameters": {"type": "object", "properties": {"topic": {"type": "string", "enum": _TOPICS}},
                    "required": ["topic"]}},
    {"name": "save_lead",
     "description": "سجّل عميل مهتم لفريق Mouss Tec يكلمه: الاسم والموبايل لازم، والباقي لو اتقال.",
     "parameters": {"type": "object", "properties": {
         "name": {"type": "string"}, "phone": {"type": "string"}, "company": {"type": "string"},
         "field": {"type": "string", "description": "المجال: قطع غيار، مركز صيانة، سوبر ماركت…"},
         "city": {"type": "string"}, "notes": {"type": "string", "description": "عايز إيه، عنده كام فرع، أي تفاصيل"}},
         "required": ["name", "phone"]}},
]
NAMES = frozenset(d["name"] for d in DECLARATIONS)

_OVERVIEW = [
    "المخزون والفروع والتحويلات والجرد", "المبيعات والفواتير وعروض الأسعار والمرتجعات", "المشتريات والموردين",
    "الخزن والمصروفات والحسابات والآجل والتحصيل", "العملاء (CRM) وتذكير الصيانة", "الموظفين والحضور والصلاحيات",
    "التقارير ولوحة التحكم وملخص اليوم على واتساب", "الفاتورة الإلكترونية (مصر)", "سوق التجار B2B",
    "الورشة وكروت الصيانة", "الرد الآلي على واتساب", "روبوت موس: بيتكلم ويسمع ويشوف ويسجل بالصوت ويتعلم",
]


def on() -> bool:
    """This robot is HQ's own (its company is the ambassador's), and «موس سفيرنا» is on."""
    from django.db import connection

    from . import hq

    if hq.brain().get("ambassador") is False:
        return False
    schema = getattr(connection, "schema_name", "") or ""
    home = hq.ambassador_schema()
    return bool(home) and schema == home


def prompt() -> str:
    from . import hq

    pitch = str(hq.setting("pitch")).strip()
    return PROMPT + (f"— كلام الإدارة اللي تركّز عليه دلوقتي:\n{pitch[:1500]}\n" if pitch else "")


def _plans() -> list:
    from clients.models import Plan

    out = []
    for plan in Plan.objects.filter(is_active=True).order_by("sort_order")[:12]:
        row = {"name": plan.name, "sector": plan.get_industry_display(), "egp_month": f"{plan.monthly_price:.0f}",
               "branches": plan.max_branches, "users": plan.max_users,
               "yearly_discount": f"{plan.annual_discount}%"}
        if getattr(plan, "monthly_price_aed", None):
            row["aed_month"] = f"{plan.monthly_price_aed:.0f}"
        features = [str(f) for f in (plan.features or []) if f][:6]
        if features:
            row["features"] = features
        out.append(row)
    return out


def _robots() -> dict:
    from robot_store.models import RobotAddon, RobotProduct

    robots = [{"name": p.name, "what": p.tagline, "price_egp": f"{p.price_egp:.0f}" if p.price_egp else "",
               "monthly_egp": f"{p.monthly_egp:.0f}" if p.monthly_egp else "", "status": p.get_status_display()}
              for p in RobotProduct.objects.filter(is_active=True).order_by("sort_order")[:8]]
    addons = [{"name": a.name, "what": a.description[:160], "monthly_egp": f"{a.monthly_egp:.0f}" if a.monthly_egp else ""}
              for a in RobotAddon.objects.filter(is_active=True).order_by("sort_order")[:8]]
    return {"robots": robots, "addons": addons}


def info(topic: str) -> dict:
    from . import hq

    topic = topic if topic in _TOPICS else "overview"
    if topic == "plans":
        return {"plans": _plans(), "note": "الأسعار في الشهر؛ الخصم السنوي على الدفع سنة مقدّم"}
    if topic == "robots":
        return _robots()
    if topic == "countries":
        return {"countries": ["مصر (بالجنيه، ضريبة ١٤٪)", "الإمارات (بالدرهم، ضريبة ٥٪، توقيت دبي)"],
                "languages": "السيستم عربي وإنجليزي؛ موس بيتكلم عربي وإنجليزي، ومع Gemini Live هندي وأردو وبنغالي وغيرهم"}
    if topic == "contact":
        from robot_store.models import RobotStoreSettings

        store = RobotStoreSettings.objects.order_by("pk").first()
        return {"whatsapp": getattr(store, "whatsapp", ""), "email": getattr(store, "contact_email", ""),
                "website": "mousstec.com", "uae_website": "ae.mousstec.com",
                "try_online": "mousstec.com/robots/ — «كلّم موس بصوتك» ببلاش"}
    return {"system": _OVERVIEW, "offer_now": str(hq.setting("pitch"))[:600]}


def save_lead(args: dict, device) -> dict:
    from robot_store.models import RobotTrial

    def clean(key, most):
        return " ".join(str(args.get(key) or "").split())[:most]

    name, phone = clean("name", 120), clean("phone", 30)
    if not name or not phone:
        return {"missing": [x for x, bad in (("الاسم", not name), ("الموبايل", not phone)) if bad]}
    lead = RobotTrial.objects.create(
        email="", full_name=name, phone=phone, company=clean("company", 150), shop=clean("company", 150),
        field=clean("field", 120), city=clean("city", 80),
        details=f"🤝 من «موس سفيرنا» ({getattr(device, 'name', '') or 'الروبوت'}): {clean('notes', 900)}")
    text = (f"🤝 عميل مهتم من موس: {name} — {phone}"
            + (f" — {lead.company}" if lead.company else "") + (f" — {lead.field}" if lead.field else "")
            + (f" — {lead.city}" if lead.city else "") + (f"\n{clean('notes', 300)}" if args.get("notes") else ""))
    threading.Thread(target=_tell_hq, args=(text,), daemon=True).start()
    return {"saved": True, "say": "تمام، سجلتك — فريق Mouss Tec هيكلمك النهارده."}


def _tell_hq(text: str) -> None:
    """The owner hears of the lead now: WhatsApp from the platform's number and email (best effort)."""
    try:
        from django.conf import settings
        from django.core.mail import send_mail

        from clients.services.whatsapp_notify import send_platform_whatsapp
        from robot_store.models import RobotStoreSettings

        store = RobotStoreSettings.objects.order_by("pk").first()
        if store is not None and store.whatsapp:
            send_platform_whatsapp(store.whatsapp, text=text)
        if store is not None and store.contact_email:
            send_mail("🤝 عميل مهتم من موس", text, settings.DEFAULT_FROM_EMAIL, [store.contact_email],
                      fail_silently=True)
    except Exception:  # noqa: BLE001 — the lead is saved; the heads-up can miss
        logger.warning("robot ambassador: owner not told", exc_info=True)
    finally:
        from django.db import connection
        connection.close()


def call(name: str, args: dict, device) -> dict:
    if not on():
        return {"error": "ده لروبوت Mouss Tec بس"}
    if name == "mousstec_info":
        return info(str((args or {}).get("topic") or "overview"))
    if name == "save_lead":
        return save_lead(args or {}, device)
    return {"error": f"unknown tool {name}"}
