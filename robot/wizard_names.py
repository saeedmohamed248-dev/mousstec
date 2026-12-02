"""أسماء الأصناف الجديدة بالصوت (robot/wizard.py): الاسم زي ما اتقال، من غير «عندك/الاسم»، والسؤال مش اسم."""
import re

# «منتج جديد اسمه طقم فانوس»، «اكتب صنف جديد اسمه …»، «اسمه …»: the new part's name, as said.
_NEW_NAMED = re.compile(r"(?:(?:منتج|صنف|قطع[ةه])\s+جديد[ةه]?\s+)?(?:اسمه|اسمها|باسم)\s+(.+)$")


def _new_name(text: str) -> str:
    found = _NEW_NAMED.search((text or "").strip())
    if not found:
        return ""
    return _clean_name(found.group(1))[:200]


# 🐛 [FIX]: من لوج المحل — «تابلوه E60» اتكتب «عندك تابلوه E60؟» (الفهم كتبه سؤال) والصنف الجديد اتسمّى «عندك تابلوه E60».
_NAME_LEAD = re.compile(r"^(?:(?:هو|هي|عندك|عندكم|عندكو|فيه|في|بتاع|اسمه|اسمها|الاسم)\s+)+")


def _clean_name(name: str) -> str:
    name = (name or "").strip(" ،,.!؟?:-«»\"")
    return _NAME_LEAD.sub("", name).strip(" ،,.!؟?:-«»\"")


_ASKING = frozenset("ايه إيه ايش كام فين امتى إمتى ليه مين هل انت إنت احنا إحنا".split())


def _not_a_name(name: str) -> bool:
    """A sentence, not a name («لا اعملها لي، حطها لي في المخزون…»): never read back to them.
    🐛 [FIX]: من لوج المحل — «ضفت إيه في المخزون من الساعة 5؟» وسط الإضافة بقت صنف جديد اسمه «ايه النواقص»:
    سؤال (أوله إيه/كام/فين/انت…) مش اسم."""
    words = name.split()
    return len(words) > 4 or bool(words and words[0] in _ASKING)
