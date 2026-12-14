"""Signature verification + prompt/crypto tests (no DB needed)."""
import hashlib
import hmac

from django.test import SimpleTestCase, override_settings

from omnichannel.services import meta_api


class SignatureTests(SimpleTestCase):
    def test_valid_signature_accepted(self):
        secret = "app_secret_xyz"
        body = b'{"object":"page"}'
        sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        self.assertTrue(meta_api.verify_signature(secret, body, sig))

    def test_tampered_body_rejected(self):
        secret = "app_secret_xyz"
        body = b'{"object":"page"}'
        sig = "sha256=" + hmac.new(secret.encode(), body, hashlib.sha256).hexdigest()
        self.assertFalse(meta_api.verify_signature(secret, b'{"object":"x"}', sig))

    def test_missing_pieces_rejected(self):
        self.assertFalse(meta_api.verify_signature("", b"x", "sha256=abc"))
        self.assertFalse(meta_api.verify_signature("s", b"x", ""))
        self.assertFalse(meta_api.verify_signature("s", b"x", "md5=abc"))


@override_settings(SECRET_KEY="unit-test-secret-key", OMNICHANNEL_SECRET_KEK="")
class CryptoRoundTripTests(SimpleTestCase):
    def test_encrypt_decrypt_roundtrip(self):
        from omnichannel import crypto
        token = "EAAG_super_secret_meta_token_123"
        enc = crypto.encrypt(token)
        self.assertNotEqual(enc, token)          # actually encrypted
        self.assertEqual(crypto.decrypt(enc), token)

    def test_decrypt_empty_and_garbage(self):
        from omnichannel import crypto
        self.assertEqual(crypto.decrypt(""), "")
        self.assertEqual(crypto.decrypt("not-a-valid-token"), "")


class UnsignedWebhookGateTests(SimpleTestCase):
    """🐛 [FIX]: شركة من غير App Secret كانت إشعاراتها بتتقبل من غير توقيع — أي حد يقدر يزيّف
    رسالة ويخلّي رقم الشركة يرد ويصرف رصيدها. في الإنتاج لازم تترفض."""

    def _target(self, app_secret=""):
        from types import SimpleNamespace
        cfg = SimpleNamespace(tenant=SimpleNamespace(schema_name="acme"))
        return SimpleNamespace(config=cfg, app_secret=app_secret)

    @override_settings(META_WEBHOOK_ALLOW_UNSIGNED=False)
    def test_no_app_secret_rejected_in_production(self):
        from omnichannel.views import _signature_accepted
        self.assertFalse(_signature_accepted(self._target(""), b"{}", "", "message"))

    @override_settings(META_WEBHOOK_ALLOW_UNSIGNED=True)
    def test_no_app_secret_allowed_only_with_dev_flag(self):
        from omnichannel.views import _signature_accepted
        self.assertTrue(_signature_accepted(self._target(""), b"{}", "", "message"))

    @override_settings(META_WEBHOOK_ALLOW_UNSIGNED=True)
    def test_bad_signature_rejected_even_with_dev_flag(self):
        from omnichannel.views import _signature_accepted
        self.assertFalse(_signature_accepted(self._target("s3cret"), b"{}", "sha256=00", "comment"))

    def test_valid_signature_accepted(self):
        from omnichannel.views import _signature_accepted
        body = b'{"object":"page"}'
        sig = "sha256=" + hmac.new(b"s3cret", body, hashlib.sha256).hexdigest()
        self.assertTrue(_signature_accepted(self._target("s3cret"), body, sig, "message"))
