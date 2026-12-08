"""robot/exam.py — «🎯 امتحان المخ كل ليلة» (هـ).

مكناش نعرف المخ بقى أشطر ولا أغبى بعد أي تعديل أو موديل جديد من جوجل — كنا بنعرف من الزباين. دلوقتي
كل ليلة جمل حقيقية من كلام المحل (robot/exam_cases.json: قطع، أرقام، فواتير، مسودات، أغاني، أسئلة من برّا،
دردشة) بتتسأل للمخ نفسه بأدواته، وكل جملة ليها الإجابة الصح (الأداة اللي لازم يستعملها وبإيه). النتيجة
بتتكتب في MEDIA_ROOT/robot_exam/<schema>/results.json وبتظهر في صفحة «تعلّم السمع».

* مبيعملش حاجة بجد: المسودات والأوامر والصوت والحفظ بترجع «اتعمل (امتحان)» من غير ما تتنفذ — القراية بس
  حقيقية (الأرقام والمخزون).
* مش الـ ٢٠٠ كل ليلة (فلوس جوجل): ROBOT_EXAM_SIZE جملة كل ليلة بالدور، والكل كل كام ليلة.
"""

from __future__ import annotations

import json
import logging
import os
import re
import time
from pathlib import Path

logger = logging.getLogger("mouss_tec_core")

CASES = Path(__file__).with_name("exam_cases.json")
RUNS_KEPT = 30
FAILED_KEPT = 12
WRITES = frozenset({"do", "remember", "media", "draft_new_part", "draft_add_stock", "draft_sale",
                    "draft_purchase", "draft_expense", "save_lead"})


def size() -> int:
    from . import hq

    try:
        return max(1, int(os.getenv("ROBOT_EXAM_SIZE", "") or hq.setting("exam_size", 60)))   # 🧠 HQ's size
    except (TypeError, ValueError):
        return 60


def cases(kind: str = "car_parts") -> list:
    """The exam, for this kind of shop (a supermarket isn't asked about the F30's oil filter)."""
    try:
        rows = json.loads(CASES.read_text(encoding="utf-8"))
    except (OSError, ValueError):
        logger.warning("robot exam: no cases", exc_info=True)
        return []
    return [c for c in rows if isinstance(c, dict) and c.get("said") and (kind == "car_parts" or not c.get("cars"))]


def _same(a, b) -> bool:
    norm = lambda v: re.sub(r"\s+", " ", str(v or "")).strip().lower()  # noqa: E731
    return norm(a) == norm(b)


def grade(case: dict, trace: list, reply: str) -> bool:
    """Right or wrong: the tool it should have used (and with what), or — talk — an answer and nothing done."""
    called = [t for t in trace if isinstance(t, dict)]
    want = list(case.get("tools") or [])
    if not want:
        return bool((reply or "").strip()) and not any(t.get("name") in WRITES - {"remember"} for t in called)
    hits = [t for t in called if t.get("name") in want]
    if not hits:
        return False
    if all(t.get("name") != want[0] for t in hits):
        return True                                  # another right tool: its args aren't the first one's
    first = [t for t in hits if t.get("name") == want[0]]
    args_ok = lambda a: all(_same(a.get(k), v) for k, v in (case.get("args") or {}).items())  # noqa: E731
    has_ok = lambda a: all(str(v) in str(a.get(k) or "") for k, v in (case.get("has") or {}).items())  # noqa: E731
    return any(args_ok(t.get("args") or {}) and has_ok(t.get("args") or {}) for t in first)


def ask(device, employee, case: dict) -> tuple:
    """(trace, reply): the brain asked one sentence, nothing it does done for real."""
    from . import agent

    agent.take_done()
    agent.take_plan()
    agent._ACTING.exam = True
    try:
        reply = agent.answer(device, employee, str(case["said"]))
    finally:
        agent._ACTING.exam = False
    trace = agent.take_trace()
    agent.take_done()
    agent.take_plan()
    return trace, reply


def _examiner():
    """The owner or a manager: the exam asks what the staff ask (the numbers are theirs)."""
    from hr.models import Employee

    for role in ("owner", "manager"):
        found = Employee.objects.filter(is_active=True, user__employee_profile__role=role).first()
        if found is not None:
            return found
    return Employee.objects.filter(is_active=True, user__is_superuser=True).first()


def _results(folder: Path) -> dict:
    try:
        return json.loads((Path(folder) / "results.json").read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return {"runs": []}


def run(folder, *, today=None, limit: int | None = None) -> dict | None:
    """Tonight's exam for this tenant: its share of the cases, graded and kept — or None (no robot, no brain)."""
    from datetime import date

    from django.utils import timezone

    from . import agent, shopkind
    from .models import RobotDevice

    if not agent.enabled():
        return None
    device = RobotDevice.objects.filter(is_active=True, branch__isnull=False).select_related("branch").first()
    if device is None:
        return None
    every = cases(shopkind.current(device)[0])
    if not every:
        return None
    n = min(limit or size(), len(every))
    start = ((today or date.today()).toordinal() * n) % len(every)
    picked = (every[start:] + every[:start])[:n]
    employee = _examiner()
    started, passed, by_kind, failed = time.monotonic(), 0, {}, []
    for case in picked:
        try:
            trace, reply = ask(device, employee, case)
            ok = grade(case, trace, reply)
        except Exception:  # noqa: BLE001 — a sentence that broke is a wrong answer, not a stopped exam
            logger.warning("robot exam: %r broke", case.get("said"), exc_info=True)
            trace, reply, ok = [], "", False
        passed += ok
        row = by_kind.setdefault(case.get("kind") or "other", [0, 0])
        row[0], row[1] = row[0] + ok, row[1] + 1
        if not ok and len(failed) < FAILED_KEPT:
            failed.append({"said": case["said"], "wanted": case.get("tools") or [],
                           "called": [t.get("name") for t in trace], "reply": (reply or "")[:160]})
    got = {"at": timezone.now().isoformat(timespec="minutes"), "passed": passed, "total": len(picked),
           "pct": round(100 * passed / len(picked)), "seconds": int(time.monotonic() - started),
           "by_kind": {k: round(100 * v[0] / v[1]) for k, v in sorted(by_kind.items())}, "failed": failed}
    folder = Path(folder)
    folder.mkdir(parents=True, exist_ok=True)
    kept = _results(folder)
    kept["runs"] = (list(kept.get("runs") or []) + [got])[-RUNS_KEPT:]
    (folder / "results.json").write_text(json.dumps(kept, ensure_ascii=False, indent=1), encoding="utf-8")
    return got


def summary(folder=None) -> dict:
    """For «تعلّم السمع»: the last exam, and the score night by night."""
    if folder is None:
        from django.conf import settings
        from django.db import connection

        folder = Path(settings.MEDIA_ROOT) / "robot_exam" / getattr(connection, "schema_name", "public")
    runs = list(_results(folder).get("runs") or [])
    last = runs[-1] if runs else None
    return {"last": last, "nights": [{"at": r.get("at", "")[:10], "pct": r.get("pct", 0)} for r in runs[-14:]],
            "size": len(cases()), "kinds": _KIND_NAMES}


_KIND_NAMES = {"parts": "القطع", "reports": "الأرقام", "invoices": "الفواتير", "accounts": "الحسابات",
               "stock": "المخزون", "drafts": "التسجيل", "media": "الصوت", "web": "من النت", "shop": "المحل",
               "chat": "الدردشة"}
