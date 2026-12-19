#!/usr/bin/env python3
"""⏱️ أوقات موديولات الاختبار الحقيقية من لوجات CI — علشان التقسيم على الأجهزة يبقى بالوقت الفعلي.

  gh api repos/<owner>/<repo>/actions/jobs/<id>/logs > shard1.log   # لكل جهاز
  python scripts/collect_test_timings.py shard*.log > scripts/test_timings.json

بيقرا سطور `test_x (app.tests.test_mod.Class.test_x) ... ok` اللي بتطلع مع `-v 2`، وكل سطر
عليه وقت GitHub؛ الفرق بين السطر واللي قبله (تجهيز الكلاس + الاختبار) بيتحسب لموديول السطر.
"""
import json
import re
import sys
from datetime import datetime

_LINE = re.compile(r'^(\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d\.\d+)Z .*?\((\w+(?:\.\w+)*?\.tests(?:\.\w+)?)\.\w+\.\w+\)'
                   r'(?: \.\.\.|$)')


def parse(path, totals):
    prev = None
    for raw in open(path, encoding='utf-8', errors='replace'):
        stamp = raw[:27]
        if not re.match(r'\d{4}-\d\d-\d\dT', stamp):
            continue
        ts = datetime.fromisoformat(raw[:26])
        m = _LINE.match(raw.rstrip('\n'))
        if 'Running tests' in raw or 'System check identified' in raw:
            prev = ts            # بعد تجهيز قاعدة الاختبار
            continue
        if m and prev is not None:
            totals[m.group(2)] = totals.get(m.group(2), 0.0) + (ts - prev).total_seconds()
            prev = ts


def main(paths):
    totals = {}
    for p in paths:
        parse(p, totals)
    print(json.dumps({k: round(v, 1) for k, v in sorted(totals.items())}, ensure_ascii=False, indent=1))


if __name__ == '__main__':
    main(sys.argv[1:])
