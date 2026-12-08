"""🌍 الروبوت في محل في الإمارات (robot/region.py): بيقول السعر بالدرهم، بيفهم «200 درهم»، المخ عارف إنه في
الإمارات وبيرد بلغة اللي بيكلّمه، وأرقام الموبايل الإماراتية بتتحفظ بكود الإمارات مش مصر."""

from decimal import Decimal
from unittest import mock

from django.db import connection
from django.test import override_settings

from inventory.models import Customer
from inventory.tests.factories import make_customer
from robot import agent, entries, gemini_live, region, services
from robot.tests.test_voice_wizard_db import _WizardFixture


class _InDubai(_WizardFixture):

    def setUp(self):
        super().setUp()
        tenant = connection.tenant
        for field, value in (("country", "AE"), ("currency", "")):
            patcher = mock.patch.object(tenant, field, value, create=True)
            patcher.start()
            self.addCleanup(patcher.stop)


class EgyptStaysEgyptTests(_WizardFixture):

    def test_nothing_changes_at_home(self):
        self.assertEqual(region.money(), ("جنيه", "قرش"))
        self.assertEqual(services.spoken_price(Decimal("450.50")), "450 جنيه و50 قرش")
        self.assertEqual(Customer.normalize_phone("01012345678"), "+201012345678")
        self.assertIn("في مصر", agent.system_for(self.device, None, None))
        self.assertIn("بالعامية المصرية", agent.system_for(self.device, None, None))


class RegionTests(_InDubai):

    def test_prices_said_in_dirhams_and_heard_in_any_money(self):
        self.assertEqual(region.money(), ("درهم", "فلس"))
        self.assertEqual(services.spoken_price(Decimal("450.50")), "450 درهم و50 فلس")
        self.assertEqual(entries.parse_expense("سجل مصروف 200 درهم بنزين")["amount"], Decimal("200"))
        self.assertEqual(entries.parse_expense("مصروف 75 جنيه شاي")["amount"], Decimal("75"))
        self.assertEqual(services.offline_catalog(self.branch)["money"], ["درهم", "فلس"])   # مخ موس من غير نت

    def test_the_brain_knows_its_country_and_answers_in_the_speakers_language(self):
        system = agent.system_for(self.device, None, None)
        self.assertIn("في الإمارات", system)
        self.assertNotIn("في مصر", system)
        self.assertIn("خليجي", system)
        self.assertIn("بالإنجليزي البسيط", system)                           # what the robot's voice can say
        live = gemini_live.setup(self.device, None)["systemInstruction"]["parts"][0]["text"]
        self.assertIn("رد بنفس لغة اللي بيكلمك", live)                       # Gemini Live: any language
        self.assertNotIn("بالعامية المصرية", live)

    def test_emirates_mobiles_get_the_emirates_code(self):
        self.assertEqual(Customer.normalize_phone("0501234567"), "+971501234567")
        self.assertEqual(Customer.normalize_phone("+971 50 123 4567"), "+971501234567")
        self.assertEqual(Customer.normalize_phone("0000000000"), "+00000000")             # «عميل نقدي»: as ever
        rashid = make_customer(name="راشد", phone="0551234567")
        self.assertEqual(rashid.phone, "+971551234567")
        self.assertEqual(Customer.find_by_phone("055 123 4567"), rashid)
        # saved before the fix as an Egyptian number: still found, never a second customer
        Customer.objects.filter(pk=rashid.pk).update(phone="+20551234567")
        self.assertEqual(Customer.find_by_phone("0551234567").pk, rashid.pk)
        self.assertEqual(Customer.get_or_create_by_phone("0551234567")[0].pk, rashid.pk)


@override_settings(ROBOT_AGENT=True, GEMINI_API_KEY="gm-key")
class EnglishToTheBrainTests(_WizardFixture):

    def test_an_english_speaker_gets_the_brain_not_only_the_old_rules(self):
        from robot.views import conversation

        with mock.patch.object(agent, "answer", return_value="Yes, we have it for 450 pounds.") as asked:
            got = conversation.agent_follow("do you have an oil filter for the F30", self.device, "en", "robot",
                                            intent="part")
        self.assertEqual(got[1], "Yes, we have it for 450 pounds.")
        self.assertEqual(asked.call_args.args[3], "en")
