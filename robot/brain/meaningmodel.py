"""🧠 «موديل المعنى» بتاعنا — بيفهم الكلام من غير جوجل، بالشَبَه مش بالحروف.

التعلم القديم (robot/understand.learned_meanings) بيحتاج الجملة تتسمع **بنفس الحروف** مرتين. بس السمع على
الكمبيوتر بيكتب نفس الكلمة بأشكال كتير («تابلوه» ← «تضلوا»، «تقبلوا»، «طبلوا»)، فالتكرار المطابق قليل.

الموديل ده بيتبني من كل جملة Gemini فهمها قبل كده (اللي اتسمع ← المعنى والخانات)، وبيقارن بالصوت:
الحروف اللي بتتلخبط في السمع بتبقى حرف واحد (ض/د/ظ/ذ، ص/س/ث، ط/ت، ق/ك/أ…)، وبعدين ثلاثيات حروف وكلمات
(cosine). بيجاوب بس لما يبقى واثق: **أقرب جملتين شبهها متفقين على نفس المعنى** ومفيش قريبة معناها غير كده — غير كده Gemini.
الفلوس والأعداد: معنى فيه رقم بيتاخد بس لو الجملة هي هي بالظبط (مفيش «خمس سنوات» = «خمس تلاف» بالشَبَه).

بايثون بس (من غير مكتبات) علشان يشتغل على السيرفر وعلى مخ موس أوفلاين بنفس الطريقة.
"""

from __future__ import annotations

import math
import re
from collections import Counter

AGREE = 0.78         # أقرب جملتين فوق كده ومتفقين على نفس المعنى (ومفيش جملة قريبة معناها غير كده)
NEAREST = 3

_SOUND = str.maketrans({
    "ض": "د", "ظ": "د", "ذ": "د", "ز": "د",
    "ص": "س", "ث": "س", "ش": "س",
    "ط": "ت",
    "ق": "ك", "ء": "ا", "أ": "ا", "إ": "ا", "آ": "ا", "ؤ": "ا", "ئ": "ا", "ع": "ا", "ح": "ه", "خ": "ه",
    "ة": "ه", "ى": "ي", "ـ": "",
})
_NOT_LETTER = re.compile(r"[^\w\s]")


def sounded(text: str) -> str:
    """The sentence as it sounds: letters the ears mix up become one («صقلوا» = «سكلو»)."""
    text = _NOT_LETTER.sub(" ", (text or "").lower()).translate(_SOUND)
    return " ".join(re.sub(r"وا$", "و", w) for w in text.split())


def skeleton(word: str) -> str:
    """The consonants: long vowels the ears add or drop («تابلوه» = «تبلوه»)."""
    return word[:1] + re.sub(r"[اوي]", "", word[1:])


def features(text: str) -> Counter:
    out = Counter()
    for word in sounded(text).split():
        out["w:" + word] += 1
        for form, tag in ((word, ""), (skeleton(word), "s")):
            padded = f" {form} "
            for n in (2, 3):
                for i in range(len(padded) - n + 1):
                    out[tag + padded[i:i + n]] += 1
    return out


def _norm(vec: Counter) -> float:
    return math.sqrt(sum(v * v for v in vec.values())) or 1.0


_CODE = re.compile(r"[A-Za-z]+\d+[A-Za-z]*")      # E60، F30، G20: عربية مش رقم


def has_number(label: dict) -> bool:
    """A figure in the meaning (an amount, a count, a part number) — not a chassis code like E60."""
    said = _CODE.sub(" ", str(label.get("command") or ""))
    return bool(re.search(r"\d", said)) or any(
        re.search(r"\d", _CODE.sub(" ", str(v))) for k, v in (label.get("fields") or {}).items() if k != "car_model")


class MeaningModel:
    """Examples: (step, heard, label) — label {"intent", "command", "fields"}."""

    def __init__(self, examples=()):
        self.rows = {}                       # step → [(vec, norm, sounded, label)]
        for step, heard, label in examples:
            vec = features(heard)
            if vec:
                self.rows.setdefault(step or "", []).append((vec, _norm(vec), sounded(heard), label))

    def __len__(self):
        return sum(len(v) for v in self.rows.values())

    def nearest(self, step: str, heard: str, k: int = NEAREST):
        vec = features(heard)
        if not vec:
            return []
        norm = _norm(vec)
        scored = []
        for other, other_norm, said, label in self.rows.get(step or "", ()):
            dot = sum(v * other.get(f, 0) for f, v in vec.items())
            if dot:
                scored.append((dot / (norm * other_norm), said, label))
        scored.sort(key=lambda row: -row[0])
        return scored[:k]

    def predict(self, step: str, heard: str):
        """(label, score) when sure, else None."""
        near = self.nearest(step, heard)
        if not near:
            return None
        score, said, label = near[0]
        if has_number(label):                # a figure: only the very sentence, said so twice
            exact = [lab for s, x, lab in near if x == sounded(heard)]
            return (label, score) if len(exact) >= 2 and all(lab == label for lab in exact) else None
        same = lambda a, b: (a.get("intent"), a.get("command"), a.get("fields") or {}) == (  # noqa: E731
            b.get("intent"), b.get("command"), b.get("fields") or {})
        # Never on one example: two sentences that sound like it, meaning the same, and none close meaning else.
        agreeing = [s for s, _x, lab in near if s >= AGREE and same(lab, label)]
        if score >= AGREE and len(agreeing) >= 2 and not any(s >= AGREE and not same(lab, label) for s, _x, lab in near):
            return label, score
        return None
