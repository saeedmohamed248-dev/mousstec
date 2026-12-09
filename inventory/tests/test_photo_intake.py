"""📸🚗 منتجات من الصور — تحليل الصورة بالـAI (بنثبّت ردّ الموديل بـ mock)."""
import json
from unittest import mock

from django.test import SimpleTestCase

from inventory import ai_services
from inventory.views_lightning.photo_intake import new_placeholder_part_number


class IdentifyPartPhotoTests(SimpleTestCase):
    def _run(self, raw):
        with mock.patch.object(ai_services, 'call_llm_layer', return_value=raw):
            return ai_services.identify_part_photo_ai('xx')

    def test_label_photo_with_part_number(self):
        res = self._run(json.dumps({
            'kind': 'label', 'part_numbers': ['6913266', ' '], 'name_ar': 'كفر أنتنا سقف',
            'brand': 'BMW', 'car_model': 'BMW 325i E90', 'car_year': '2006',
            'chassis': 'E90', 'part_category': 'body', 'handwritten': '06 325', 'confidence': 1.7,
        }))
        self.assertEqual(res['kind'], 'label')
        self.assertEqual(res['part_numbers'], ['6913266'])
        self.assertEqual(res['chassis'], ['E90'])
        self.assertEqual(res['confidence'], 1.0)
        self.assertEqual(res['handwritten'], '06 325')

    def test_unknown_kind_defaults_to_product(self):
        self.assertEqual(self._run('{"kind": "weird"}')['kind'], 'product')

    def test_bad_or_empty_response_is_safe(self):
        for raw in (None, '', 'not json', '[]', '5'):
            res = self._run(raw)
            self.assertEqual(res['kind'], 'product')
            self.assertEqual(res['part_numbers'], [])

    def test_placeholder_part_number_unique(self):
        a, b = new_placeholder_part_number(), new_placeholder_part_number()
        self.assertTrue(a.startswith('IMP-'))
        self.assertNotEqual(a, b)


class SameAsPrevTests(SimpleTestCase):
    def test_same_as_prev_only_when_prev_given(self):
        raw = '{"kind": "product", "same_as_prev": true}'
        with mock.patch.object(ai_services, 'call_llm_layer', return_value=raw) as m:
            self.assertTrue(ai_services.identify_part_photo_ai('a', 'b')['same_as_prev'])
            self.assertEqual(len(m.call_args[0][0][1]['content']), 4)
            self.assertFalse(ai_services.identify_part_photo_ai('a')['same_as_prev'])


class AiErrorFlagTests(SimpleTestCase):
    def test_no_response_flags_ai_error(self):
        with mock.patch.object(ai_services, 'call_llm_layer', return_value=None):
            self.assertTrue(ai_services.identify_part_photo_ai('a').get('ai_error'))

    def test_good_response_has_no_error_flag(self):
        with mock.patch.object(ai_services, 'call_llm_layer', return_value='{"name_ar": "x"}'):
            self.assertFalse(ai_services.identify_part_photo_ai('a').get('ai_error'))
