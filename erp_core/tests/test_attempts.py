"""🐛 [FIX]: عدّاد محاولات الأكواد لازم يكون ذرّي — كل طلب ياخد رقم مختلف حتى لو جم مع بعض."""
from django.core.cache import cache
from django.test import SimpleTestCase

from erp_core.attempts import count_attempt


class CountAttemptTests(SimpleTestCase):
    def setUp(self):
        cache.delete('t:attempts')

    def test_each_call_gets_the_next_number(self):
        self.assertEqual([count_attempt('t:attempts', 60) for _ in range(6)], [1, 2, 3, 4, 5, 6])

    def test_cache_down_counts_as_refused(self):
        from unittest import mock
        with mock.patch('erp_core.attempts.cache.incr', side_effect=ConnectionError('down')):
            self.assertIsNone(count_attempt('t:attempts', 60))
