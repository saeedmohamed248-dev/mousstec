"""🛡️ عدّاد محاولات ذرّي (atomic) لأكواد التحقق.

🐛 [FIX]: أكواد استرجاع الحساب / نسيت كلمة السر كانت بتقرا عدد المحاولات وبعدين تكتبه تاني
في خطوتين منفصلتين — فلو المهاجم بعت مئات التخمينات في نفس اللحظة كلها بتشوف «٠ محاولات»
والحد (٥ محاولات) مابيشتغلش، والكود ٦ أرقام بيتخمّن. هنا الزيادة بتحصل في Redis مرة واحدة
(cache.incr) قبل المقارنة، فكل طلب بياخد رقم مختلف.
"""
from django.core.cache import cache


def count_attempt(key: str, timeout: int):
    """يزوّد العدّاد ويرجّع رقم المحاولة دي (1، 2، ...). None لو الكاش مش شغّال — اعتبرها مرفوضة."""
    try:
        cache.add(key, 0, timeout=timeout)
        n = cache.incr(key)
    except ValueError:            # المفتاح خلص بين add و incr — نبدأ من أول
        try:
            cache.add(key, 0, timeout=timeout)
            n = cache.incr(key)
        except Exception:  # noqa: BLE001
            return None
    except Exception:  # noqa: BLE001
        return None
    return n if isinstance(n, int) else None
