"""
robot/entries.py — invoices and expenses the robot records, always on a branch
someone names.

Before ANY invoice or expense is written, the robot asks which branch it
belongs to. By voice:

    «يا موس، سجل مصروف 200 جنيه بنزين»
        → «تمام: مصروف 200 جنيه (بنزين). أسجله على أنهي فرع؟ …»
    «المعادي»   → recorded on the المعادي branch, paid from its cash treasury
    «هنا»       → recorded on the robot's own branch
    «الغي»      → nothing is recorded

Purchases work the same way («اشترينا 3 فلتر زيت من الأمل بسعر 150 كاش»), and
sales («بعت 2 فلتر زيت كاش», «بعت لأحمد محمود فلتر زيت آجل»): at the part's
retail price only, on credit only to a customer registered by name — never
«عميل نقدي» — and refused when the named branch hasn't got the pieces.
Several parts said with «و» go on one invoice («بعت 2 فلتر زيت وطرمبة مية و3
بوجيه كاش», «اشترينا 3 فلتر زيت بسعر 150 و2 بوجيه بسعر 80 من الأمل»): each
piece must be one part — bought at its own price — or nothing is recorded;
«فلترين» is two. The
`/sale/` endpoint asks too: without a `branch_id` it answers with the question
and the branch list instead of creating the invoice.

Amounts and counts are heard in words too, the way speech-to-text writes them
(«سجل مصروف ميتين وخمسين جنيه بنزين», «بعت اتنين فلتر زيت بأربعمية وخمسين»):
robot/brain/arabic_numbers.py turns them into digits, and leaves «طرمبة مية»
a water pump. The summary repeats the amount before anything is written.

Every request becomes a `RobotEntry`: pending until answered, then done (with
links to the invoice/transaction it created), cancelled, failed (with the
reason) or expired. The dashboard lists these, so it shows only what the robot
did and on which branch.

Money rules match the ERP screens: an expense or a cash purchase is paid from
the chosen branch's active cash treasury and is refused when that treasury
can't cover it; a cash sale is refused when the branch has no cash treasury
(otherwise the money would be recorded nowhere).
"""

from __future__ import annotations

import re
from datetime import timedelta
from decimal import Decimal, InvalidOperation

from django.db import transaction
from django.db.models import Q
from django.utils import timezone

from . import region, wakename
from .brain.arabic_numbers import codes_to_digits, to_digits
from .brain import talk
from .brain.slang import two_of

PENDING_MINUTES = 3

# Answers that mean "the branch the robot is in".
_HERE = {"هنا", "هنا يا موس", "الفرع ده", "الفرع دا", "الفرع هنا", "نفس الفرع",
         "فرعنا", "عندنا", "here", "this branch"}
_CANCEL = {"الغي", "الغيها", "الغيه", "لا", "لأ", "بلاش", "خلاص لا", "cancel", "no"}

_DIGITS = str.maketrans("٠١٢٣٤٥٦٧٨٩٫", "0123456789.")
_NUMBER = r"(\d+(?:[.,]\d+)?)"
# 🐛 [FIX]: «(?!\w)» — «مصروف 50 جوانات» كانت بتاكل «ج» من أول الكلمة اللي بعد الرقم.
from .region import SAID_MONEY as _SAID_MONEY  # noqa: E402

_MONEY = r"\s*(?:" + _SAID_MONEY + r"|ج)(?!\w)"
_CURRENCY = rf"(?:{_MONEY})?"


class EntryError(Exception):
    """A request the robot can't record — the message is spoken as-is."""


# ---------------------------------------------------------------------------
# Branches
# ---------------------------------------------------------------------------

def all_branches() -> list:
    from inventory.models import Branch
    return list(Branch.objects.order_by("name"))


def branch_by_id(value):
    """The Branch with this id, or None for a missing/bad id."""
    from inventory.models import Branch
    try:
        return Branch.objects.filter(pk=int(value)).first()
    except (TypeError, ValueError):
        return None


def _branch_key(name: str) -> str:
    t = wakename.normalize(name)
    return re.sub(r"^(فرع|الفرع)\s+", "", t).strip()


# 🐛 [FIX]: من المحل — الفروع متسجلة بالإنجليزي («fixit new»، «fixit october») والكلام عربي («فيكست
#    أكتوبر»)، فالفرع ماكانش بيتعرف أبداً ويتسأل تاني. كلمة إنجليزي بتتقري بالعربي (كلمات معروفة،
#    وإلا حرف بحرف) وبتتقارن تقريبي.
_SPOKEN_WORDS = {"new": "نيو", "october": "اكتوبر", "oct": "اكتوبر", "fixit": "فيكست", "main": "الرئيسي",
                 "uae": "الامارات", "emirates": "الامارات", "dubai": "دبي", "city": "سيتي", "mall": "مول",
                 "nasr": "نصر", "maadi": "المعادي", "zayed": "زايد", "cairo": "القاهره", "giza": "الجيزه",
                 "alex": "اسكندريه", "alexandria": "اسكندريه", "store": "ستور", "shop": "شوب",
                 "center": "سنتر", "centre": "سنتر", "branch": "فرع", "hq": "الرئيسي", "west": "ويست",
                 "east": "ايست", "north": "نورث", "south": "ساوث", "one": "وان", "two": "تو"}
_LETTERS = [("sh", "ش"), ("th", "ث"), ("ch", "تش"), ("ph", "ف"), ("kh", "خ"), ("gh", "غ"), ("oo", "و"),
            ("ee", "ي"), ("ou", "و"), ("x", "كس"), ("a", "ا"), ("b", "ب"), ("c", "ك"), ("d", "د"), ("e", "ي"),
            ("f", "ف"), ("g", "ج"), ("h", "ه"), ("i", "ي"), ("j", "ج"), ("k", "ك"), ("l", "ل"), ("m", "م"),
            ("n", "ن"), ("o", "و"), ("p", "ب"), ("q", "ق"), ("r", "ر"), ("s", "س"), ("t", "ت"), ("u", "و"),
            ("v", "ف"), ("w", "و"), ("y", "ي"), ("z", "ز")]


def _spoken(word: str) -> str:
    """A Latin word as it's heard in Arabic: «october» → «اكتوبر»."""
    if word in _SPOKEN_WORDS:
        return _SPOKEN_WORDS[word]
    if not re.fullmatch(r"[a-z]+", word):
        return word
    out, i = "", 0
    while i < len(word):
        for latin, arabic in _LETTERS:
            if word.startswith(latin, i):
                out += arabic
                i += len(latin)
                break
        else:
            i += 1
    return out


def _sounds_like(a: str, b: str) -> bool:
    from difflib import SequenceMatcher
    a, b = re.sub(r"^ال", "", a), re.sub(r"^ال", "", b)
    return a == b or (min(len(a), len(b)) >= 3 and SequenceMatcher(None, a, b).ratio() >= 0.75)


def _heard_branch(t: str, branches: list):
    """The one branch whose own words (the ones the others don't share) were heard — or None."""
    heard = [w for w in t.split() if w not in ("فرع", "الفرع")]
    if not heard or len(heard) > 3:
        return None                       # a branch is a word or two — not a sentence that has one
    words = {b.pk: [_spoken(w) for w in _branch_key(b.name).split()] for b in branches}
    common = set.intersection(*(set(w) for w in words.values())) if len(words) > 1 else set()
    scores = []
    for b in branches:
        own = [w for w in words[b.pk] if w not in common] or words[b.pk]
        hits = sum(1 for w in own if any(_sounds_like(w, h) for h in heard))
        if hits:
            scores.append((hits / len(own), hits, b))
    if not scores:
        return None
    scores.sort(key=lambda x: (x[0], x[1]), reverse=True)
    if len(scores) > 1 and scores[0][:2] == scores[1][:2]:
        return None                       # two fit as well: asked again
    return scores[0][2] if scores[0][0] >= 0.5 else None


def match_branch(text: str, branches: list, here):
    """The branch named in `text`, `here` for «هنا», or None.

    Matches whole words of the branch name, with or without «فرع». When a
    longer name contains a shorter one ("مدينة نصر 2" vs "مدينة نصر"), the
    longest match wins.
    """
    t = wakename.normalize(text)
    if not t:
        return None
    if t in {wakename.normalize(h) for h in _HERE}:
        return here
    padded = " " + re.sub(r"^(فرع|الفرع)\s+", "", t) + " "
    best, best_len = None, 0
    for b in branches:
        key = _branch_key(b.name)
        if key and f" {key} " in padded and len(key) > best_len:
            best, best_len = b, len(key)
    return best or _heard_branch(padded.strip(), branches)


def is_cancel(text: str) -> bool:
    return wakename.normalize(text) in {wakename.normalize(c) for c in _CANCEL}


def branch_question(device, branches=None) -> str:
    """«أسجلها على أنهي فرع؟» with the branch names to choose from."""
    branches = all_branches() if branches is None else branches
    here = talk.branch_said(getattr(device.branch, "name", ""))
    if len(branches) <= 1:
        return f"أسجلها على فرع {here}؟ قول «هنا» أو «الغي»."
    names = "، ".join(b.name for b in branches)
    return (f"أسجلها على أنهي فرع؟ الفروع: {names}. "
            f"قول اسم الفرع، أو «هنا» لفرع {here}، أو «الغي».")


def branch_choices(device) -> dict:
    """The /sale/ reply when no branch was chosen yet."""
    branches = all_branches()
    return {
        "needs_branch": True,
        "question": branch_question(device, branches),
        "branches": [{"id": b.pk, "name": b.name} for b in branches],
        "suggested_branch_id": device.branch_id,
    }


# ---------------------------------------------------------------------------
# Parsing what was said
# ---------------------------------------------------------------------------

_EXPENSE_RE = re.compile(
    r"^(?:(?:سجل|سجّل|سجلي|اكتب|ضيف|اضف|أضف)\s+)?(?:مصروف|مصاريف|صرف)\s+(.+)$")
_SPENT_RE = re.compile(r"^(?:صرفنا|صرفت|دفعنا|دفعت)\s+(.+)$")
_PURCHASE_RE = re.compile(
    r"^(?:(?:سجل|سجّل|سجلي|اعمل|اكتب)\s+)?"
    r"(?:فاتورة شراء|فاتوره شراء|شراء|مشتريات|اشترينا|اشتريت)\s+(.+)$")


_SALE_RE = re.compile(
    r"^(?:(?:سجل|سجّل|سجلي|اعمل|اكتب)\s+)?"
    r"(?:فاتورة بيع|فاتوره بيع|بيع|بعت|بعنا|بعتله|بعتلها)\s+(.+)$")
_CREDIT = r"آجل|اجل|أجل|على الحساب|علي الحساب|على حسابه|علي حسابه"
_CASH = r"كاش|نقدي|نقدا|نقداً|cash"
# «بعت اتنين فلتر زيت»: a count said in words.
_COUNT_WORDS = {"واحد": 1, "واحده": 1, "واحدة": 1, "اتنين": 2, "تلاته": 3, "تلاتة": 3, "ثلاثة": 3,
                "اربعه": 4, "اربعة": 4, "أربعة": 4, "خمسه": 5, "خمسة": 5, "سته": 6, "ستة": 6,
                "سبعه": 7, "سبعة": 7, "تمانيه": 8, "تمانية": 8, "تسعه": 9, "تسعة": 9,
                "عشره": 10, "عشرة": 10, "حتتين": 2, "قطعتين": 2}
_CUSTOMER_MARKERS = {"للعميل", "للزبون", "للاستاذ", "للأستاذ", "لـ"}


def _said(text: str) -> str:
    """The sentence with Arabic-Indic digits and amounts said in words as
    digits: Vosk writes «مية وخمسين جنيه», «تلات تلاف» (robot/brain/arabic_numbers.py)
    — and a part number read aloud as one («بعت اتنين واحد واحد اربعة …»: 2 of it)."""
    return to_digits(codes_to_digits((text or "").translate(_DIGITS), known=_a_part_number)).strip()


def _a_part_number(code: str) -> bool:
    from inventory.models import Product

    return Product.objects.filter(Q(part_number__iexact=code) | Q(barcode__iexact=code)).exists()


def _to_decimal(s: str):
    try:
        d = Decimal(s.replace(",", "."))
    except (InvalidOperation, AttributeError):
        return None
    return d if d > 0 else None


def parse_expense(text: str):
    """{"amount", "description"} from «مصروف 200 جنيه بنزين», else None.

    Returns {"amount": None, ...} when it's clearly an expense but no amount
    was heard, so the robot can ask for it.
    """
    t = _said(text)
    m = _EXPENSE_RE.match(t) or _SPENT_RE.match(t)
    if not m:
        return None
    rest = m.group(1)
    # 🐛 [FIX]: the amount is the number said with «جنيه» when there is one:
    # «مصروف شاي 3 عمال 50 جنيه» is 50, not 3.
    num = re.search(_NUMBER + _MONEY, rest) or re.search(_NUMBER + _CURRENCY, rest)
    amount = _to_decimal(num.group(1)) if num else None
    desc = (rest[:num.start()] + " " + rest[num.end():]) if num else rest
    desc = re.sub(r"^\s*(?:على|علي|عشان|في|ل|لل)\s+", "", desc.strip())
    desc = " ".join(desc.split()).strip(" ،,.-") or "مصروف"
    return {"amount": amount, "description": desc[:200]}


def parse_purchase(text: str):
    """Parts of «اشترينا 3 فلتر زيت من الأمل بسعر 150 كاش», else None.

    {"quantity", "query", "vendor", "unit_cost", "cash"}. «بسعر X» is the
    price of one piece; «بإجمالي X» / «بـ X الكل» is the whole bill.
    """
    t = _said(text)
    m = _PURCHASE_RE.match(t)
    if not m:
        return None
    rest = f" {m.group(1)} "

    cash = bool(re.search(r"\s(كاش|نقدي|نقدا|نقداً|cash)\s", rest))
    rest = re.sub(r"\s(كاش|نقدي|نقدا|نقداً|cash|آجل|اجل|أجل|على الحساب)\s", " ", rest)
    said = " ".join(rest.split())

    unit_cost, total = None, None
    pm = re.search(r"\s(?:باجمالي|بإجمالي|اجمالي|إجمالي|الاجمالي|الإجمالي)\s*" + _NUMBER
                   + _CURRENCY, rest)
    if pm:
        total = _to_decimal(pm.group(1))
    else:
        pm = re.search(r"\s(?:بسعر|السعر|سعر|بـ|ب)\s*" + _NUMBER + _CURRENCY
                       + r"(\s+(?:الكل|للكل|كلهم))?", rest)
        if pm:
            value = _to_decimal(pm.group(1))
            if pm.group(2):
                total = value
            else:
                unit_cost = value
    if pm:
        rest = rest[:pm.start()] + " " + rest[pm.end():]

    vendor = None
    vm = re.search(r"\s(?:من عند|من)\s+(?:المورد\s+)?(.+?)\s*$", rest)
    if vm:
        vendor = vm.group(1).strip(" ،,.-")
        rest = rest[:vm.start()]

    qty, query = _counted(rest.strip())

    if total is not None and qty > 0:
        unit_cost = (total / qty).quantize(Decimal("0.01"))
    return {"quantity": qty, "query": query, "vendor": vendor,
            "unit_cost": unit_cost, "cash": cash, "said": said}


_TOTAL_WORDS = "باجمالي|بإجمالي|اجمالي|إجمالي|الاجمالي|الإجمالي"
_PRICE_WORDS = "بسعر|السعر|سعر|بـ|ب"


def _bought(piece: str):
    """(how many, the part, the price of one) of «3 فلتر زيت بسعر 150»,
    «2 بوجيه بـ 160 الكل» (the price of both), «طرمبة مية» (no price said)."""
    rest, unit = f" {piece} ", None
    pm = re.search(rf"\s(?:{_TOTAL_WORDS})\s*" + _NUMBER + _CURRENCY, rest)
    whole = pm is not None
    if pm is None:
        pm = re.search(rf"\s(?:{_PRICE_WORDS})\s*" + _NUMBER + _CURRENCY + r"(\s+(?:الكل|للكل|كلهم))?", rest)
        whole = pm is not None and bool(pm.group(2))
    if pm is not None:
        unit = _to_decimal(pm.group(1))
        rest = rest[:pm.start()] + " " + rest[pm.end():]
    qty, query = _counted(rest.strip())
    if whole and unit is not None and qty > 0:
        unit = (unit / qty).quantize(Decimal("0.01"))
    return qty, query, unit


def _vendor_said(said: str):
    """(before, the vendor's words, after) of «… من الأمل …»: the name runs to
    a price or the end — «من الأمل 3 فلتر زيت بسعر 150» says it first, so
    which of its words are the vendor is for the vendors to tell
    (`_several_bought`)."""
    m = re.search(r"(?:^|\s)(?:من عند|من)\s+(?:المورد\s+)?", said)
    if m is None:
        return None
    after = said[m.end():]
    pm = re.search(rf"(?:^|\s)(?:{_TOTAL_WORDS}|{_PRICE_WORDS})\s*\d", after)
    name, tail = (after[:pm.start()], after[pm.start():]) if pm else (after, "")
    return said[:m.start()], name.split(), tail


def parse_sale(text: str):
    """Parts of «بعت 2 فلتر زيت لأحمد محمود آجل», else None.

    {"quantity", "query", "customer", "same_name", "credit", "price_said"}:
    `customer` is a registered customer named after «لـ» (checked against the
    customers, so «لمبة» stays a part), `same_name` the name when more than one
    customer has it, `price_said` the piece price when one was said.
    """
    t = _said(text)
    m = _SALE_RE.match(t)
    if not m:
        return None
    rest = f" {m.group(1)} "
    credit = bool(re.search(rf"\s(?:{_CREDIT})\s", rest))
    rest = re.sub(rf"\s(?:{_CREDIT}|{_CASH})(?=\s)", " ", rest)

    unit, total = None, None
    pm = re.search(r"\s(?:باجمالي|بإجمالي|اجمالي|إجمالي)\s*" + _NUMBER + _CURRENCY, rest)
    if pm:
        total = _to_decimal(pm.group(1))
    else:
        pm = re.search(r"\s(?:بسعر|السعر|سعر|بـ)\s*" + _NUMBER + _CURRENCY, rest)
        if pm:
            unit = _to_decimal(pm.group(1))
    if pm:
        rest = rest[:pm.start()] + " " + rest[pm.end():]

    words = rest.split()
    customer, same_name = None, ""
    for i, word in enumerate(words):
        if word in _CUSTOMER_MARKERS:
            start, first = i + 1, None
        elif word.startswith("ل") and len(word) > 2:
            start, first = i + 1, word[1:]
        else:
            continue
        for n in (3, 2, 1):
            said = ([first] if first else []) + words[start:start + n - (1 if first else 0)]
            if len(said) < n:
                continue
            found, how_many = find_customer(" ".join(said))
            if how_many > 1:
                same_name = " ".join(said)
                break
            if found is not None:
                customer = found
                del words[i:start + n - (1 if first else 0)]
                break
        if customer is not None or same_name:
            break

    rest = " ".join(words)
    qty, query = _counted(rest)
    said = total if total is not None else unit
    if total is not None and qty > 0:
        unit = (total / qty).quantize(Decimal("0.01"))
    return {"quantity": qty, "query": query, "customer": customer, "same_name": same_name,
            "credit": credit, "price_said": unit, "amount_said": said,
            "items": [_counted(piece) for piece in _pieces(rest)]}


def _counted(said: str):
    """(how many, the part) of «2 فلتر زيت», «اتنين فلتر زيت», «حتتين فلتر زيت»."""
    qty = 1
    # 🐛 [FIX]: «بعت 11427953125 فلتر زيت» كانت بتقرا رقم القطعة عدد (١١ مليار قطعة): العدد ٤ أرقام بالكتير.
    qm = re.match(r"^(\d{1,4})\s+(?:قطعة|قطعه|قطع|حتة|حته|حتت|عدد)?\s*(.*)$", said)
    if qm:
        qty, said = int(qm.group(1)), qm.group(2)
    else:
        first, _, after = said.partition(" ")
        if first in _COUNT_WORDS:
            qty = _COUNT_WORDS[first]
            said = re.sub(r"^(?:قطعة|قطعه|قطع|حتة|حته|حتت)\s+", "", after)
        elif two_of(first):
            qty, said = 2, f"{two_of(first)} {after}"           # «فلترين زيت»: 2 فلتر زيت
    return qty, said.strip(" ،,.-") or None


# «طرمبة بنزين وكالة», «مساعد ورا»: what a part is, not another part.
_NOT_ANOTHER = {"وكالة", "وكاله", "وارد", "ورا", "وراني", "وش", "وسط", "واطي", "واحد", "واحدة", "واحده"}


def _pieces(rest: str) -> list:
    """«2 فلتر زيت وطرمبة مية و 3 بوجيه» → ["2 فلتر زيت", "طرمبة مية", "3 بوجيه"]:
    a new part starts at each «و». Only a reading — the sale keeps it when
    every piece is a part (`_voice_sale`)."""
    pieces, current = [], []
    for word in rest.split():
        if current and word == "و":
            pieces.append(current)
            current = []
        elif current and word.startswith("و") and len(word) > 1 and word not in _NOT_ANOTHER:
            pieces.append(current)
            current = [word[1:]]
        else:
            current.append(word)
    if current:
        pieces.append(current)
    return [" ".join(p) for p in pieces]


# ---------------------------------------------------------------------------
# Lookups
# ---------------------------------------------------------------------------

def find_customer(name: str):
    """(the registered customer called `name`, how many are) — spelling
    variants aside (أ/ا، ة/ه، ى/ي). Never «عميل نقدي»: nothing is ever owed
    by everyone."""
    from inventory.models import Customer
    from inventory.models.customers import WALK_IN_PHONE
    from .wakename import normalize

    key = normalize(name)
    if len(key) < 2:
        return None, 0
    letters = {"ا": "[اأإآ]", "ه": "[هة]", "ي": "[يى]", "و": "[وؤ]"}
    pattern = r"\s+".join("".join(letters.get(ch, re.escape(ch)) for ch in word) for word in key.split())
    found = list(Customer.objects.exclude(phone=Customer.normalize_phone(WALK_IN_PHONE))
                 .filter(name__iregex=rf"^\s*{pattern}\s*$")[:2])
    return (found[0] if len(found) == 1 else None), len(found)


def find_vendor(name: str):
    """A Vendor whose name matches what was said, or None."""
    from inventory.models import Vendor
    if not name:
        return None
    exact = Vendor.objects.filter(name__iexact=name.strip()).first()
    if exact:
        return exact
    contains = Vendor.objects.filter(name__icontains=name.strip()).order_by("id").first()
    if contains:
        return contains
    # STT spells names loosely (ة/ه, أ/ا): compare normalized forms.
    want = wakename.normalize(name)
    for v in Vendor.objects.order_by("id")[:500]:
        if want and want in wakename.normalize(v.name):
            return v
    return None


def expense_category(description: str):
    """(category, salaries?) — the expense category named in the description.

    Falls back to the «أخرى» category. Salaries are not recorded by voice:
    the ERP needs the employee who's being paid.
    """
    from inventory.models import ExpenseCategory
    words = f" {wakename.normalize(description)} "
    best = None
    for c in ExpenseCategory.objects.all():
        key = wakename.normalize(c.name)
        if key and f" {key} " in words and (best is None or len(key) > len(best[1])):
            best = (c, key)
    if best:
        return best[0], best[0].system_key == "salaries"
    other = ExpenseCategory.objects.filter(system_key="other").first()
    return other, False


def cash_treasury(branch, *, lock=False):
    """The branch's active cash treasury, or None."""
    from inventory.models import Treasury
    qs = Treasury.objects.filter(branch=branch, type="cash", is_active=True).order_by("id")
    if lock:
        qs = qs.select_for_update()
    return qs.first()


# ---------------------------------------------------------------------------
# The pending → answered flow
# ---------------------------------------------------------------------------

def pending_for(device):
    """This device's open request, expiring one that waited too long."""
    from .models import RobotEntry
    entry = (RobotEntry.objects.filter(device=device, status="pending")
             .order_by("-created_at").first())
    if entry is None:
        return None
    if entry.created_at < timezone.now() - timedelta(minutes=PENDING_MINUTES):
        RobotEntry.objects.filter(device=device, status="pending").update(
            status="expired", completed_at=timezone.now())
        return None
    return entry


def is_answer(device, text: str) -> bool:
    """True when `text` names a branch while the question is open, so it
    needs no «يا موس».

    Only real branch names count: «لا» or «هنا» said to someone else nearby
    must not cancel or place the entry. Those still work within the 20 s
    conversation window, or with the name.
    """
    if pending_for(device) is None:
        return False
    return match_branch(text, all_branches(), None) is not None


def ask(device, *, kind: str, data: dict, summary: str, amount, employee=None, confirm: bool = False) -> str:
    """Hold a request until a branch is named; returns the spoken question. `confirm`: its place
    is known already (a return's invoice, the robot's own treasuries) — «أيوه» records it."""
    from .models import RobotEntry
    waiting = pending_for(device)
    if kind == "stock" and waiting is not None and waiting.kind == "sale" and waiting.data.get("short_on"):
        # 🐛 [FIX]: «زوّد المخزون» وبيعة مستنية عشان القطعة ناقصة — البيعة كانت بتتلغي وتتقال من الأول.
        #    دلوقتي بتتشال مع طلب المخزون، وبعد ما المخزون يتسجل الروبوت يعرض يكمّلها.
        data = {**data, "resume_sale": waiting.pk}
    RobotEntry.objects.filter(device=device, status="pending").update(
        status="cancelled", completed_at=timezone.now(),
        message="اتلغت لما اتطلبت عملية جديدة")
    RobotEntry.objects.create(
        device=device, kind=kind, data={**data, "confirm": True} if confirm else data, summary=summary[:255],
        amount=amount or 0, employee=employee,
    )
    if confirm:
        return f"تمام: {summary}. أسجله؟ قول «أيوه» أو «الغي»."
    return f"تمام: {summary}. {branch_question(device)}"


class StockShort(EntryError):
    """Not enough pieces on the branch named: the request stays open — another branch can take it."""


def _elsewhere(pid, wanted: int, branch) -> str:
    """«في فرع fixit new فيه 3» — the branches that have the pieces, for the robot to offer."""
    from inventory.models import Inventory

    rows = (Inventory.objects.filter(product_id=pid, quantity__gte=wanted).exclude(branch=branch)
            .select_related("branch").order_by("-quantity")[:3])
    return "، و".join(f"في فرع {talk.branch_said(r.branch.name)} فيه {r.quantity}" for r in rows)


def answer(entry, text: str):
    """Handle a reply to the branch question.

    Returns (reply, payload) when `text` was an answer (branch or cancel), or
    None when it wasn't — the caller then treats it as a normal question.
    """
    if is_cancel(text):
        _finish(entry, "cancelled", message="اتلغت بالصوت")
        return "ماشي، لغيتها ومسجلتش حاجة.", {"action": "entry_cancelled", "entry_id": entry.pk}
    if entry.data.get("confirm") is True:
        if not talk.just_yes(text):
            return None
        branch = branch_by_id(entry.data.get("branch_id")) or entry.device.branch
    else:
        branch = match_branch(text, all_branches(), entry.device.branch)
    if branch is None:
        return None
    try:
        said = record(entry, branch)
    except StockShort as exc:
        # 🐛 [FIX]: من لوج المحل — «المتاح في الفرع الرئيسي 0، فمسجلتش البيع» والبيعة كلها كانت بتتلغي،
        #    والقطعة موجودة في فرع تاني. البيعة بتفضل مستنية: قول الفرع اللي فيه القطعة أو «الغي».
        entry.data = {**entry.data, "short_on": branch.pk}
        entry.save(update_fields=["data"])
        return str(exc), {"action": "entry_ask_branch_again", "entry_id": entry.pk, "short": True}
    except EntryError as exc:
        _finish(entry, "failed", branch=branch, message=str(exc))
        return str(exc), {"action": "entry_failed", "entry_id": entry.pk}
    return ((said if isinstance(said, str) else "") or f"تمام، سجلت {entry.summary} على فرع {talk.branch_said(branch.name)}.",
            {"action": "entry_done", "entry_id": entry.pk, "branch": branch.name})


def _finish(entry, status, *, branch=None, message="", **links):
    entry.status = status
    entry.completed_at = timezone.now()
    if branch is not None:
        entry.branch = branch
    entry.message = message[:255]
    fields = ["status", "completed_at", "branch", "message"]
    for k, v in links.items():
        setattr(entry, k, v)
        fields.append(k)
    entry.save(update_fields=fields)


def record(entry, branch):
    """Write the held request to the books on `branch` (raises EntryError). Returns the words
    to say when they aren't the usual «تمام، سجلت …» (an advance waiting for approval), else ''."""
    from . import money

    if entry.kind in money.KINDS:
        said = money.record(entry, branch)
        _finish(entry, "done", branch=branch, message=said[:255])
        return said
    if entry.kind == "quote":
        invoice = record_quote(branch=branch, customer_id=entry.data.get("customer_id"),
                               lines=[(line["product_id"], int(line["quantity"]), Decimal(str(line["unit_price"])))
                                      for line in entry.data.get("lines") or []],
                               walk_in_name=entry.data.get("walk_in_name") or "")
        _finish(entry, "done", branch=branch, sale_invoice=invoice)
        return (f"تمام، عملت عرض سعر رقم {invoice.pk} بإجمالي {region.amount(invoice.total_amount)} على فرع "
                f"{talk.branch_said(branch.name)}. مفيش حاجة اتخصمت من المخزون ولا الخزنة.")
    if entry.kind == "expense":
        tx = record_expense(branch=branch, amount=Decimal(str(entry.data["amount"])),
                            description=entry.data.get("description", ""),
                            category_id=entry.data.get("category_id"))
        _finish(entry, "done", branch=branch, transaction=tx)
    elif entry.kind == "purchase":
        lines = entry.data.get("lines") or [entry.data]        # one part, before several were heard
        invoice = record_purchase(
            branch=branch, vendor_id=entry.data["vendor_id"], cash=bool(entry.data.get("cash")),
            lines=[(line["product_id"], int(line["quantity"]), Decimal(str(line["unit_cost"])))
                   for line in lines])
        _finish(entry, "done", branch=branch, purchase_invoice=invoice)
    elif entry.kind == "stock":
        record_stock(branch=branch, lines=entry.data.get("lines") or [], employee=entry.employee,
                     device=entry.device, reference_id=entry.pk)
        _finish(entry, "done", branch=branch)
        return _resume_sale(entry, branch)
    elif entry.kind == "sale":
        lines = entry.data.get("lines") or [entry.data]        # one part, before several were heard
        invoice = record_sale(
            branch=branch, customer_id=entry.data.get("customer_id"), credit=bool(entry.data.get("credit")),
            lines=[(line["product_id"], int(line["quantity"]), Decimal(str(line["unit_price"])))
                   for line in lines], walk_in_name=entry.data.get("walk_in_name") or "",
            price_note="، ".join(f"سعر {line.get('name', '')} اتغيّر بالصوت من {line['list_price']} لـ "
                                f"{line['unit_price']}" + (f" ({entry.employee})" if entry.employee_id else "")
                                for line in lines if line.get("list_price")))
        _finish(entry, "done", branch=branch, sale_invoice=invoice)
    else:
        raise EntryError("النوع ده مش بيتسجل بالصوت.")
    return ""


def _resume_sale(stock_entry, branch) -> str:
    """After a stock add that was asked for mid-sale: open the waiting sale again, on the branch
    just stocked, so «أيوه» records it. '' when there was none."""
    from .models import RobotEntry

    sale = RobotEntry.objects.filter(pk=stock_entry.data.get("resume_sale"), kind="sale",
                                     device=stock_entry.device).first()
    if sale is None:
        return ""
    data = {k: v for k, v in sale.data.items() if k != "short_on"}
    RobotEntry.objects.create(device=sale.device, kind="sale", employee=sale.employee,
                              data={**data, "confirm": True, "branch_id": branch.pk},
                              summary=sale.summary, amount=sale.amount)
    return (f"تمام، زوّدت المخزون على فرع {talk.branch_said(branch.name)}. "
            f"أكمّل البيعة اللي كانت مستنية ({sale.summary}) من الفرع ده؟ قول «أيوه» أو «الغي».")


# ---------------------------------------------------------------------------
# Writing to the ERP
# ---------------------------------------------------------------------------

def record_expense(*, branch, amount: Decimal, description: str, category_id=None):
    """An operating expense paid from the branch's cash treasury."""
    from inventory.models import ExpenseCategory, FinancialTransaction
    with transaction.atomic():
        treasury = cash_treasury(branch, lock=True)
        if treasury is None:
            raise EntryError(f"فرع {talk.branch_said(branch.name)} مالوش خزنة كاش، فمسجلتش المصروف.")
        if (treasury.balance or Decimal("0")) < amount:
            raise EntryError(f"رصيد خزنة فرع {talk.branch_said(branch.name)} مش مكفي "
                             f"(المتاح {region.amount(treasury.balance)})، فمسجلتش المصروف.")
        category = (ExpenseCategory.objects.filter(pk=category_id).first()
                    if category_id else None)
        return FinancialTransaction.objects.create(
            treasury=treasury, transaction_type="out", amount=amount,
            description=f"🤖 {description}"[:255], category=category,
        )


def record_purchase(*, branch, vendor_id, cash: bool, product_id=None, quantity: int = 0,
                    unit_cost: Decimal | None = None, lines=None):
    """A posted purchase invoice received at `branch`: one part, or `lines` =
    [(product_id, quantity, unit_cost)] for several on one invoice.

    Cash → paid in full from the branch's cash treasury (refused when it can't
    cover it). Otherwise it's on credit and the vendor's balance grows. Posting
    runs the ERP's own pipeline (stock in, average cost, ledger).
    """
    from inventory.models import Product, PurchaseInvoice, PurchaseInvoiceItem, Vendor
    lines = lines or [(product_id, quantity, unit_cost)]
    with transaction.atomic():
        bought = [(Product.objects.get(pk=pid), qty, cost) for pid, qty, cost in lines]
        vendor = Vendor.objects.get(pk=vendor_id)
        total = sum((cost * qty for _p, qty, cost in bought), Decimal("0")).quantize(Decimal("0.01"))
        treasury = None
        if cash:
            treasury = cash_treasury(branch, lock=True)
            if treasury is None:
                raise EntryError(f"فرع {talk.branch_said(branch.name)} مالوش خزنة كاش — "
                                 "قول «آجل» لو هتتسجل على حساب المورد.")
            if (treasury.balance or Decimal("0")) < total:
                raise EntryError(f"رصيد خزنة فرع {talk.branch_said(branch.name)} مش مكفي "
                                 f"(المتاح {region.amount(treasury.balance)}).")
        invoice = PurchaseInvoice.objects.create(vendor=vendor, branch=branch, status="draft")
        for product, qty, cost in bought:
            PurchaseInvoiceItem.objects.create(invoice=invoice, product=product,
                                               quantity=qty, cost_price=cost)
        invoice.update_total()
        if treasury is not None:
            invoice.treasury = treasury
            invoice.paid_amount = invoice.total_amount
            invoice.save(update_fields=["treasury", "paid_amount"])
        invoice.status = "posted"
        invoice.save(update_fields=["status"])
        invoice.refresh_from_db()
        return invoice


def record_stock(*, branch, lines, employee=None, device=None, reference_id=None):
    """Pieces added to `branch`'s stock (robot/wizard.py): of a part the ERP has, or of a new one
    made here ({"name", "part_number", "retail", "cost"}).

    Through the ERP's own stock setting (inventory_service.set_branch_stock), as the product
    screen's edit does: the movement, the average cost weighed with what the pieces cost, and the
    ledger — a part's first pieces as opening stock, more of one as «فروقات جرد». No money moves:
    pieces bought from a vendor are a purchase invoice («فاتورة مشتريات»), not this."""
    from django.utils.crypto import get_random_string

    from inventory.models import Inventory, Product
    from inventory.services.inventory_service import set_branch_stock

    from .models import RobotScanEvent

    if not lines:
        raise EntryError("مفيش أصناف أضيفها.")
    user = getattr(employee, "user", None)
    with transaction.atomic():
        for line in lines:
            qty = int(line.get("quantity") or 0)
            if not 1 <= qty <= 9999:
                raise EntryError("عدد الحتت لازم يكون من 1 لـ 9999، فمسجلتش حاجة.")
            cost = Decimal(str(line.get("cost") or 0))
            created = False
            if line.get("product_id"):
                product = Product.objects.filter(pk=line["product_id"]).first()
                if product is None:
                    raise EntryError("صنف من الأصناف اتشال من البرنامج، فمسجلتش حاجة.")
            else:
                number = (line.get("part_number") or "").strip()[:100]
                # (made meanwhile under the same number — from the screen, or another robot: that one)
                product = Product.objects.filter(part_number__iexact=number).first() if number else None
                if product is None:
                    retail = Decimal(str(line.get("retail") or 0))
                    if retail <= 0:
                        raise EntryError(f"سعر بيع {line.get('name', '')} مش متقال، فمسجلتش حاجة.")
                    product = Product.objects.create(
                        name=(line.get("name") or "")[:200] or "صنف من الروبوت",
                        part_number=number or f"ROBOT-{get_random_string(8).upper()}",
                        retail_price=retail, purchase_price=cost, average_cost=cost,
                        # 🚗 العربية والحالة اللي اتقالوا بالصوت (robot/wizard_form.py)
                        car_model=(line.get("car_model") or "—")[:100], car_year="—",
                        condition=line.get("condition") if line.get("condition") in ("new", "used", "core") else "new")
                    created = True
            here = (Inventory.objects.select_for_update().filter(product=product, branch=branch)
                    .values_list("quantity", flat=True).first() or 0)
            set_branch_stock(product, branch, here + qty, unit_cost=cost if cost > 0 else None, user=user,
                             reference_type="RobotVoiceStock", reference_id=reference_id,
                             note="🤖 إضافة مخزون بالصوت")
            if device is not None:
                RobotScanEvent.objects.create(
                    device=device, purpose="intake", recognized_label=product.name[:200],
                    recognized_part_number=product.part_number[:100], confidence=1.0, product=product,
                    created_by=employee, quantity_added=qty, created_new_product=created)


def record_sale(*, branch, customer_id, credit: bool, product_id=None, quantity: int = 0,
                unit_price: Decimal | None = None, lines=None, walk_in_name: str = "", price_note: str = ""):
    """A posted sale invoice from `branch`, through the ERP's own posting
    (stock out, customer balance, treasury): one part, or `lines` =
    [(product_id, quantity, unit_price)] for several on one invoice.

    Cash → paid in full into the branch's cash treasury, on the registered
    customer or «عميل نقدي». Credit → only on a registered customer, never
    «عميل نقدي». Refused — all of it — when the branch hasn't got the pieces
    of any one part.
    """
    from django.core.exceptions import ValidationError
    from django.db import IntegrityError

    from inventory.models import Customer, Inventory, Product
    from inventory.models.customers import WALK_IN_PHONE

    from . import services

    lines = lines or [(product_id, quantity, unit_price)]
    try:
        with transaction.atomic():
            if customer_id:
                customer = Customer.objects.get(pk=customer_id)
            else:
                customer, _new = Customer.get_or_create_by_phone(WALK_IN_PHONE, defaults={"name": "عميل نقدي"})
            if credit and (customer_id is None or customer.is_walk_in):
                raise EntryError("الآجل ممنوع على «عميل نقدي»: قول اسم العميل المتسجل.")
            if not credit and cash_treasury(branch) is None:
                raise EntryError(f"فرع {talk.branch_said(branch.name)} مالوش خزنة كاش، فمسجلتش البيع.")
            # The pieces are held while they're checked: two sales at once
            # can't both take the last one (held in one order: no deadlock).
            wanted = {}
            for pid, qty, _price in lines:
                wanted[pid] = wanted.get(pid, 0) + qty          # one part on two lines: both count
            held = {pid: (Inventory.objects.select_for_update().filter(product_id=pid, branch=branch)
                          .values_list("quantity", flat=True).first() or 0)
                    for pid in sorted(wanted)}
            products = Product.objects.in_bulk(list(wanted))
            if len(products) < len(wanted):
                raise EntryError("صنف من الأصناف اتشال من البرنامج، فمسجلتش البيع.")
            for pid in wanted:
                if wanted[pid] > held[pid]:
                    there = _elsewhere(pid, wanted[pid], branch)
                    raise StockShort(f"المتاح في فرع {talk.branch_said(branch.name)} {held[pid]} بس من "
                                     f"{products[pid].name}. "
                                     + (f"{there} — قول اسم الفرع أسجلها منه، أو «الغي»." if there else
                                        "ومش موجودة بالعدد ده في أي فرع تاني. قول «الغي» أو فرع تاني."))
            sold = [(products[pid], qty, price) for pid, qty, price in lines]
            invoice = services.create_robot_sale_lines(
                lines=sold, branch=branch, customer=customer,
                payment="credit" if credit else "cash", post=True,
                notes="🤖 بيع بالصوت من الروبوت" + (f" — {price_note}" if price_note else ""))
            if walk_in_name and customer.is_walk_in:
                # «عميل نقدي» is everyone's: the name said goes on this invoice's notes.
                invoice.set_walk_in_name(walk_in_name)
                invoice.save(update_fields=["notes"])
            return invoice
    except (ValueError, ValidationError, IntegrityError) as exc:
        detail = getattr(exc, "messages", None) or [str(exc)]
        raise EntryError(f"مقدرتش أسجل البيع: {detail[0]}"[:250]) from exc


def record_quote(*, branch, customer_id, lines, walk_in_name: str = ""):
    """A quotation (عرض سعر): the invoice as a draft — retail prices, no stock taken, no money."""
    from django.core.exceptions import ValidationError

    from inventory.models import Customer, Product
    from inventory.models.customers import WALK_IN_PHONE

    from . import services

    if not lines:
        raise EntryError("مفيش أصناف في عرض السعر، فمعملتوش.")
    try:
        with transaction.atomic():
            if customer_id:
                customer = Customer.objects.get(pk=customer_id)
            else:
                customer, _new = Customer.get_or_create_by_phone(WALK_IN_PHONE, defaults={"name": "عميل نقدي"})
            products = Product.objects.in_bulk([pid for pid, _q, _p in lines])
            if len(products) < len({pid for pid, _q, _p in lines}):
                raise EntryError("صنف من الأصناف اتشال من البرنامج، فمعملتش عرض السعر.")
            invoice = services.create_robot_sale_lines(
                lines=[(products[pid], qty, price) for pid, qty, price in lines], branch=branch,
                customer=customer, payment="credit", post=False)
            invoice.notes = "🤖 عرض سعر بالصوت من الروبوت"
            if walk_in_name and customer.is_walk_in:
                invoice.set_walk_in_name(walk_in_name)
            invoice.save(update_fields=["notes"])
            return invoice
    except (ValueError, ValidationError, Customer.DoesNotExist) as exc:
        detail = getattr(exc, "messages", None) or [str(exc)]
        raise EntryError(f"مقدرتش أعمل عرض السعر: {detail[0]}"[:250]) from exc


def log_sale(*, device, branch, invoice, employee=None, summary=""):
    """Record a /sale/ invoice as a robot entry (for the dashboard)."""
    from .models import RobotEntry
    return RobotEntry.objects.create(
        device=device, kind="sale", status="done", branch=branch, employee=employee,
        sale_invoice=invoice, amount=invoice.total_amount or 0,
        summary=summary[:255], completed_at=timezone.now(),
    )


# ---------------------------------------------------------------------------
# Voice requests
# ---------------------------------------------------------------------------

def voice_request(text: str, device, employee):
    """Start an expense/purchase from speech. (reply, payload) or None.

    Checks permission and validates everything that doesn't depend on the
    branch, so the branch answer only has to pick where it goes.
    """
    from . import money, permissions, services

    # A collection, a vendor payment, an advance (robot/money.py) — before the expense, whose
    # «دفعنا …» would take «دفعنا 1000 للمورد الأمل» for one.
    paid = money.voice_request(text, device, employee)
    if paid is not None:
        return paid
    exp = parse_expense(text)
    if exp is not None:
        if not permissions.employee_can(employee, "expense"):
            return permissions.denial_message("expense"), {"action": "denied"}
        if exp["amount"] is None:
            return (f"قول المصروف بالمبلغ، مثلاً: «سجل مصروف 200 {region.money()[0]} بنزين».",
                    {"action": "entry_needs_amount"})
        category, salaries = expense_category(exp["description"])
        if salaries:
            return ("المرتبات بتتسجل من شاشة المصروفات عشان محتاجة اسم الموظف.",
                    {"action": "entry_salaries"})
        summary = f"مصروف {region.amount(exp['amount'])} ({exp['description']})"
        reply = ask(device, kind="expense", summary=summary, amount=exp["amount"],
                    employee=employee,
                    data={"amount": str(exp["amount"]), "description": exp["description"],
                          "category_id": getattr(category, "pk", None)})
        return reply, {"action": "entry_ask_branch", "kind": "expense"}

    pur = parse_purchase(text)
    if pur is not None:
        if not permissions.employee_can(employee, "purchase"):
            return permissions.denial_message("purchase"), {"action": "denied"}
        product = services.find_product(pur["query"]) if pur["query"] else None
        vendor = find_vendor(pur["vendor"]) if pur["vendor"] else None
        if product is None or vendor is None:
            several = _several_bought(pur, device, employee)
            if several is not None:
                return several
        if not pur["query"]:
            return ("قول الصنف، مثلاً: «اشترينا 3 فلتر زيت من الأمل بسعر 150».",
                    {"action": "entry_incomplete"})
        if product is None:
            return (f"مش لاقي «{pur['query']}» في الأصناف — قول رقم القطعة.",
                    {"action": "entry_incomplete"})
        if not pur["vendor"]:
            return "من أنهي مورد؟ قولها كاملة: «… من <اسم المورد> بسعر …».", {
                "action": "entry_incomplete"}
        if vendor is None:
            return (f"مش لاقي المورد «{pur['vendor']}» — ضيفه من شاشة الموردين الأول.",
                    {"action": "entry_incomplete"})
        if not pur["unit_cost"]:
            return "بكام؟ قولها كاملة: «… بسعر 150».", {"action": "entry_incomplete"}
        # 🐛 [FIX]: «اشترينا 0 فلتر زيت …» كانت بتتسأل على الفرع وتترحّل فاتورة شراء
        # بكمية صفر — البيع والشراء بكذا صنف كانوا بيرفضوها، الصنف الواحد لأ.
        if pur["quantity"] < 1:
            return "الكمية لازم تكون حتة أو أكتر.", {"action": "entry_incomplete"}
        total = pur["unit_cost"] * pur["quantity"]
        pay = "كاش" if pur["cash"] else "آجل على المورد"
        summary = (f"شراء {pur['quantity']} {product.name} من {vendor.name} "
                   f"بإجمالي {region.amount(total)} ({pay})")
        reply = ask(device, kind="purchase", summary=summary, amount=total,
                    employee=employee,
                    data={"product_id": product.pk, "vendor_id": vendor.pk,
                          "quantity": pur["quantity"], "unit_cost": str(pur["unit_cost"]),
                          "cash": pur["cash"]})
        return reply, {"action": "entry_ask_branch", "kind": "purchase"}

    sale = parse_sale(text)
    if sale is not None:
        return _voice_sale(sale, device, employee)
    return None


def _voice_sale(sale: dict, device, employee):
    """«بعت 2 فلتر زيت كاش» → the summary and «أسجله على أنهي فرع؟»."""
    from . import permissions, services

    if not permissions.employee_can(employee, "sale"):
        return permissions.denial_message("sale"), {"action": "denied"}
    if not sale["query"]:
        return "قول الصنف، مثلاً: «بعت 2 فلتر زيت كاش».", {"action": "entry_incomplete"}
    if sale["same_name"]:
        return (f"فيه أكتر من عميل اسمه {sale['same_name']}. قول اسمه كامل زي ما هو متسجل.",
                {"action": "entry_incomplete"})
    customer = sale["customer"]
    if sale["credit"] and customer is None:
        return ("البيع الآجل لازم يكون على عميل متسجل باسمه، مثلاً: «بعت 2 فلتر زيت لأحمد محمود آجل». "
                "الآجل ممنوع على عميل نقدي.", {"action": "entry_incomplete"})
    product = services.find_product(sale["query"])
    if product is None and len(sale.get("items") or []) > 1:
        several = _several(sale, customer, device, employee)
        if several is not None:
            return several
    if product is None:
        product, choices = services.match_part_in_sentence(sale["query"])
        if product is None:
            if choices:
                return ("عندي أكتر من صنف بالاسم ده: " + "، ".join(p.name for p in choices[:3])
                        + ". قول رقم القطعة.", {"action": "entry_incomplete"})
            return (f"مش لاقي «{sale['query']}» في الأصناف — قول رقم القطعة.",
                    {"action": "entry_incomplete"})
    price = Decimal(str(product.retail_price or 0)).quantize(Decimal("0.01"))
    if price <= 0:
        return (f"سعر {product.name} مش متسجل، فمقدرش أبيعه بالصوت. بيعه من الكاشير.",
                {"action": "entry_incomplete"})
    if sale["price_said"] is not None and sale["price_said"] != price:
        return (f"البيع بالصوت بسعر البيع بس: {product.name} بـ {services.spoken_price(price)}. "
                "لو فيه خصم اعمله من الكاشير.", {"action": "entry_incomplete"})
    qty = sale["quantity"]
    if qty < 1:
        return "الكمية لازم تكون حتة أو أكتر.", {"action": "entry_incomplete"}
    total = price * qty
    who = f" لـ{customer.name}" if customer is not None else ""
    summary = (f"بيع {qty} {product.name}{who} بإجمالي {services.spoken_price(total)} "
               + ("آجل" if sale["credit"] else "كاش"))
    reply = ask(device, kind="sale", summary=summary, amount=total, employee=employee,
                data={"product_id": product.pk, "quantity": qty, "unit_price": str(price),
                      "customer_id": getattr(customer, "pk", None), "credit": sale["credit"]})
    return reply, {"action": "entry_ask_branch", "kind": "sale"}


MOST_LINES = 10


def _several(sale: dict, customer, device, employee):
    """«بعت 2 فلتر زيت وطرمبة مية و3 بوجيه كاش» → one invoice, its summary and
    the branch question. None when it isn't several parts (no piece is one):
    the sentence is then one part's name («خرطوم وصلة»).

    Each piece must be one part — a piece that fits none, or several, is
    asked about rather than left out of the bill. Retail prices only: a
    price said must be the bill's total at retail.
    """
    from . import services

    found, problem = [], None
    for qty, query in sale["items"]:
        product, choices = services.match_part_in_sentence(query or "")
        if product is not None:
            found.append((product, qty))
        elif problem is None:
            if not query:
                problem = "قول اسم كل صنف، مثلاً: «بعت 2 فلتر زيت و3 بوجيه كاش»."
            elif choices:
                problem = (f"عندي أكتر من صنف بالاسم «{query}»: " + "، ".join(p.name for p in choices[:3])
                           + ". قول رقم القطعة.")
            else:
                problem = f"مش لاقي «{query}» في الأصناف — قول رقم القطعة."
    if not found:
        return None
    if problem is not None:
        return problem, {"action": "entry_incomplete"}
    if len(found) > MOST_LINES:
        return (f"أكتر حاجة {MOST_LINES} أصناف في الفاتورة بالصوت — الباقي في فاتورة تانية.",
                {"action": "entry_incomplete"})

    lines = {}                                          # «فلتر زيت وفلتر زيت»: one line of 2
    for product, qty in found:
        if qty < 1:
            return "الكمية لازم تكون حتة أو أكتر.", {"action": "entry_incomplete"}
        price = Decimal(str(product.retail_price or 0)).quantize(Decimal("0.01"))
        if price <= 0:
            return (f"سعر {product.name} مش متسجل، فمقدرش أبيعه بالصوت. بيعه من الكاشير.",
                    {"action": "entry_incomplete"})
        line = lines.setdefault(product.pk, {"product": product, "quantity": 0, "unit_price": price})
        line["quantity"] += qty
    total = sum((line["unit_price"] * line["quantity"] for line in lines.values()), Decimal("0"))
    if sale.get("amount_said") is not None and sale["amount_said"] != total:
        return (f"البيع بالصوت بسعر البيع بس: إجمالي الفاتورة دي {services.spoken_price(total)}. "
                "لو فيه خصم اعمله من الكاشير.", {"action": "entry_incomplete"})

    said = [line["product"].name if line["quantity"] == 1 else f"{line['quantity']} {line['product'].name}"
            for line in lines.values()]
    who = f" لـ{customer.name}" if customer is not None else ""
    summary = (f"بيع {' و'.join(said)}{who} بإجمالي {services.spoken_price(total)} "
               + ("آجل" if sale["credit"] else "كاش"))
    reply = ask(device, kind="sale", summary=summary, amount=total, employee=employee,
                data={"lines": [{"product_id": pk, "quantity": line["quantity"],
                                 "unit_price": str(line["unit_price"])} for pk, line in lines.items()],
                      "customer_id": getattr(customer, "pk", None), "credit": sale["credit"]})
    return reply, {"action": "entry_ask_branch", "kind": "sale", "lines": len(lines)}


def _parts_next(words: list, *, first: bool) -> bool:
    """True when `words`, said right after a vendor's name, are the parts
    bought: «… من الأمل و2 بوجيه» (another part), or — the vendor said first —
    «من الأمل 3 فلتر زيت», «من الأمل فلتر زيت». «من النور الجديد» is a
    vendor's whole name, not «النور» and a part called «الجديد»."""
    from . import services

    if words[0].startswith("و") and len(words[0]) > 1:
        return True
    if not first:
        return False
    if words[0].isdigit() or words[0] in _COUNT_WORDS or two_of(words[0]):
        return True
    product, choices = services.match_part_in_sentence(words[0])
    return product is not None or bool(choices)


def _several_bought(pur: dict, device, employee):
    """«اشترينا 3 فلتر زيت بسعر 150 و2 بوجيه بسعر 80 من الأمل كاش» — or the
    vendor said first, «اشترينا من الأمل …» — → one purchase invoice, its
    summary and the branch question. None when it isn't that (no vendor
    found, no piece a part): the one-part reading answers then.

    Each piece must be one part at its own price — a piece without one is
    asked about, never priced from another.
    """
    from . import services

    said = _vendor_said(pur.get("said") or "")
    if said is None:
        return None
    before, words, tail = said
    vendor, rest = None, []
    for n in range(min(len(words), 6), 0, -1):          # «الأمل و2 بوجيه»: the vendor is «الأمل»
        if n < len(words) and not _parts_next(words[n:], first=not before.strip()):
            continue                                     # «النور الجديد» isn't «النور»
        vendor = find_vendor(" ".join(words[:n]))
        if vendor is not None:
            rest = words[n:]
            break
    if vendor is None:
        return None
    pieces = [_bought(piece) for piece in _pieces(" ".join([before, *rest, tail]))]

    found, problem = [], None
    for qty, query, unit in pieces:
        product, choices = services.match_part_in_sentence(query or "")
        if product is not None:
            found.append((product, qty, unit))
        elif problem is None:
            if not query:
                problem = "قول اسم كل صنف، مثلاً: «اشترينا 3 فلتر زيت بسعر 150 و2 بوجيه بسعر 80 من الأمل»."
            elif choices:
                problem = (f"عندي أكتر من صنف بالاسم «{query}»: " + "، ".join(p.name for p in choices[:3])
                           + ". قول رقم القطعة.")
            else:
                problem = f"مش لاقي «{query}» في الأصناف — قول رقم القطعة."
    if not found:
        return None
    if problem is not None:
        return problem, {"action": "entry_incomplete"}
    if len(found) > MOST_LINES:
        return (f"أكتر حاجة {MOST_LINES} أصناف في الفاتورة بالصوت — الباقي في فاتورة تانية.",
                {"action": "entry_incomplete"})
    for product, qty, unit in found:
        if qty < 1:
            return "الكمية لازم تكون حتة أو أكتر.", {"action": "entry_incomplete"}
        if not unit:
            return (f"بكام {product.name}؟ قول سعر كل صنف، مثلاً: "
                    "«اشترينا 3 فلتر زيت بسعر 150 و2 بوجيه بسعر 80 من الأمل».",
                    {"action": "entry_incomplete"})

    total = sum((unit * qty for _p, qty, unit in found), Decimal("0"))
    pay = "كاش" if pur["cash"] else "آجل على المورد"
    said_lines = "، و".join(f"{qty} {product.name} بسعر {services.spoken_price(unit)}"
                           for product, qty, unit in found)
    summary = f"شراء {said_lines}، من {vendor.name} بإجمالي {services.spoken_price(total)} ({pay})"
    reply = ask(device, kind="purchase", summary=summary, amount=total, employee=employee,
                data={"lines": [{"product_id": product.pk, "quantity": qty, "unit_cost": str(unit)}
                                for product, qty, unit in found],
                      "vendor_id": vendor.pk, "cash": pur["cash"]})
    return reply, {"action": "entry_ask_branch", "kind": "purchase", "lines": len(found)}
