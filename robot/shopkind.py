"""robot/shopkind.py — «نوع المحل»: الروبوت بيتباع لأي محل، مش BMW بس.

كل روبوت (RobotDevice.shop_kind + shop_brands) بيقول هو في محل إيه: قطع غيار سيارات (بماركاته: «BMW و MINI»،
«هيونداي وكيا»)، سوبر ماركت، صيدلية، إلكترونيات، ملابس، أو محل عام. ومن النوع ده:
* تعليمات المخ (Gemini والمخ بأدوات والفهم والتدريب) بتتكتب لمحله هو — `fit(text)` بيبدّل جملة «محل قطع غيار
  BMW و MINI» المكتوبة في التعليمات بوصف المحل الحقيقي؛
* بنود الصنف الجديد اللي بيسأل عليها (`asks(...)`): العربية و«جديد ولا استيراد» للسيارات بس.
"""

from __future__ import annotations

KINDS = {
    "car_parts": ("قطع غيار سيارات", "car parts"),
    "supermarket": ("سوبر ماركت", "supermarket"),
    "pharmacy": ("صيدلية", "pharmacy"),
    "electronics": ("إلكترونيات وموبايلات", "electronics and phones"),
    "clothing": ("ملابس", "clothing"),
    "general": ("محل", "shop"),
}
CHOICES = [(k, v[0]) for k, v in KINDS.items()]
DEFAULT_BRANDS = "BMW و MINI"

# البنود اللي بيسأل عليها للصنف الجديد، حسب النوع
_ASKS = {"car_parts": ("car_model", "condition")}


def current(device=None):
    """(kind, brands) of the robot talking — or the shop's first robot."""
    if device is None:
        try:
            from .models import RobotDevice
            device = RobotDevice.objects.order_by("id").only("shop_kind", "shop_brands").first()
        except Exception:  # noqa: BLE001
            device = None
    kind = getattr(device, "shop_kind", "")
    kind = kind if isinstance(kind, str) and kind else "car_parts"
    brands = getattr(device, "shop_brands", "")
    brands = brands.strip() if isinstance(brands, str) else ""          # (a test's stand-in robot)
    if kind == "car_parts" and not brands:
        brands = DEFAULT_BRANDS
    return (kind if kind in KINDS else "general"), brands


def phrase(device=None, lang: str = "ar") -> str:
    """«محل قطع غيار BMW و MINI»، «سوبر ماركت»، «صيدلية»…"""
    kind, brands = current(device)
    ar, en = KINDS[kind]
    if lang == "en":
        return f"{brands} {en} shop".strip() if kind == "car_parts" else f"{en}"
    if kind == "car_parts":
        return f"محل قطع غيار {brands}".strip()
    if kind == "general":
        return f"محل {brands}".strip() if brands else "محل"
    return f"{ar} ({brands})" if brands else ar


def fit(text: str, device=None) -> str:
    """The prompt written for «محل قطع غيار BMW و MINI», for this shop."""
    if not text or "BMW" not in text:
        return text
    kind, brands = current(device)
    if kind == "car_parts" and brands == DEFAULT_BRANDS:
        return text                                   # what it was written for
    shop = phrase(device)
    out = text.replace("محل قطع غيار BMW و MINI", shop)
    out = out.replace("لقطع غيار BMW و MINI", f"({shop})" if kind != "car_parts" else f"لقطع غيار {brands}")
    out = out.replace("BMW/MINI car-parts shop", phrase(device, "en"))
    out = out.replace("BMW و MINI", brands or shop)
    return out


def asks(item: str, device=None) -> bool:
    """Does a new item of this shop ask for `item` (car_model, condition)?"""
    return item in _ASKS.get(current(device)[0], ())
