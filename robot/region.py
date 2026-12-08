"""robot/region.py — «🌍 الروبوت في أي بلد»: العملة اللي بيقولها، اسم البلد، لهجته — من دولة المحل نفسه
(Client.country ⇒ erp_core.localization).

قبل كده الروبوت كان مصري بس: «450 جنيه» حتى في محل في دبي بيبيع بالدرهم، و«إنت في محل في مصر وبتتكلم
مصري» في برومبت المخ. دلوقتي محل في الإمارات بيسمع «450 درهم»، والمخ عارف إنه في الإمارات.
"""

from __future__ import annotations

# (the unit, its hundredth) as the robot says them
MONEY_WORDS = {
    "EGP": ("جنيه", "قرش"), "AED": ("درهم", "فلس"), "SAR": ("ريال", "هللة"), "QAR": ("ريال", "درهم"),
    "KWD": ("دينار", "فلس"), "OMR": ("ريال", "بيسة"), "BHD": ("دينار", "فلس"), "USD": ("دولار", "سنت"),
    "GBP": ("جنيه استرليني", "بنس"), "EUR": ("يورو", "سنت"),
}
# 🐛 [FIX]: any of them, heard or written — «سجل مصروف 200 درهم» was no amount at all (only «جنيه» was)
SAID_MONEY = (r"جنيهاً|جنيها|جنيهات|جنيه|جنية|ج\.?م|دراهم|درهم|ريالات|ريال|دنانير|دينار|"
              r"egp|aed|sar|dirhams?|pounds?|riyals?|dinars?")

_DIALECT = {"EG": "بالعامية المصرية الطبيعية"}
_GULF = "بعربي خليجي بسيط وواضح (أو مصري خفيف لو اللي قدامك مصري)"


def here() -> dict:
    """The shop's country: {"country", "currency", "name_ar"} — Egypt when it isn't known (the public
    schema, a test)."""
    from django.db import connection

    from erp_core.localization import country_config, resolve_tenant_localization

    tenant = getattr(connection, "tenant", None)
    try:
        local = resolve_tenant_localization(tenant)
    except Exception:  # noqa: BLE001
        local = resolve_tenant_localization(None)
    country = str(local.get("country") or "EG").upper()
    return {"country": country, "currency": str(local.get("currency") or "EGP").upper(),
            "name_ar": country_config(country)["name_ar"]}


def money() -> tuple:
    """(«جنيه», «قرش») / («درهم», «فلس») … for this shop's currency."""
    return MONEY_WORDS.get(here()["currency"], MONEY_WORDS["EGP"])


def amount(value) -> str:
    """«450 جنيه» / «450 درهم» — a whole amount, said."""
    return f"{float(value or 0):.0f} {money()[0]}"


def dialect() -> str:
    country = here()["country"]
    return _DIALECT.get(country, _GULF if country in ("AE", "SA", "QA", "KW", "OM", "BH") else "بعربي بسيط وواضح")


LANGUAGES = """
— لو اللي بيكلمك بيتكلم لغة غير العربي (إنجليزي، هندي، أردو، بنغالي، بشتو، فارسي…) رد عليه بالإنجليزي البسيط
  القصير (صوت الروبوت هنا عربي وإنجليزي بس)، وأسماء القطع والأرقام زي ما هي."""

LIVE_LANGUAGES = """
— رد بنفس لغة اللي بيكلمك: عربي، إنجليزي، هندي، أردو، بنغالي، بشتو، فارسي… ولو غيّر لغته غيّر معاه. أسماء
  القطع وأرقامها والأسعار زي ما الأدوات رجّعتها (السعر بعملته)."""
