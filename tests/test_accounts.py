from pathlib import Path
import tempfile
import unittest
from unittest import mock

from saykey import accounts


def token_response(label, expires_in=600):
    return {
        "token_type": "Bearer",
        "access_token": f"access-{label}",
        "refresh_token": f"refresh-{label}",
        "id_token": f"identity-{label}",
        "expires_in": expires_in,
        "scope": accounts.SCOPES,
    }


class AccountTests(unittest.TestCase):
    def setUp(self):
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "chatgpt-accounts.dat"
        self.store = accounts.AccountStore(self.path)

    def enroll(self, label, expires_in=600):
        registration = f"oaiapp_{label}"
        claims = {"sub": label, "email": "same@example.test"}
        with mock.patch.object(accounts, "_authorize", return_value=(
            registration, "nonce", token_response(label, expires_in)
        )) as authorize, mock.patch.object(accounts, "_verified_identity", return_value=claims):
            profile = self.store.sign_in()
        self.assertEqual(profile.id, registration)
        self.assertTrue(profile.authorized)
        return profile, authorize.call_args.args[1]

    def test_encrypted_profiles_survive_restart_and_switch_independently(self):
        first, first_host = self.enroll("first-account")
        second, second_host = self.enroll("second-account")
        self.assertEqual(first_host, second_host)
        self.assertNotIn(b"access-first-account", self.path.read_bytes())
        self.assertNotIn(b"same@example.test", self.path.read_bytes())

        reopened = accounts.AccountStore(self.path)
        self.assertEqual(reopened.active_id, second.id)
        self.assertEqual(len({profile.label for profile in reopened.profiles()}), 2)
        self.assertEqual(reopened.access_token(second.id), "access-second-account")
        reopened.select(first.id)
        self.assertEqual(accounts.AccountStore(self.path).active_id, first.id)
        self.assertEqual(reopened.access_token(first.id), "access-first-account")

    def test_refresh_rotation_persists_and_sign_out_revokes_only_selected_session(self):
        first, _ = self.enroll("first-account", expires_in=5)
        second, _ = self.enroll("second-account")
        with mock.patch.object(accounts, "_auth_request", return_value=token_response("renewed")) as request:
            self.assertEqual(self.store.access_token(first.id, timeout=3), "access-renewed")
        self.assertEqual(request.call_args.args[1]["client_id"], first.id)
        self.assertEqual(request.call_args.args[1]["refresh_token"], "refresh-first-account")

        reopened = accounts.AccountStore(self.path)
        self.assertEqual(reopened.access_token(first.id), "access-renewed")
        with mock.patch.object(accounts, "_revoke", return_value=True) as revoke:
            self.assertTrue(reopened.sign_out(first.id))
        revoke.assert_called_once_with(first.id, "refresh-renewed")
        with self.assertRaises(accounts.AccountError):
            reopened.access_token(first.id)
        self.assertEqual(reopened.active_id, second.id)
        self.assertEqual(reopened.access_token(second.id), "access-second-account")

    def test_reconnect_completing_after_sign_out_cannot_restore_credentials(self):
        first, _ = self.enroll("first-account")
        second, _ = self.enroll("second-account")
        other_instance = accounts.AccountStore(self.path)

        def authorize_after_sign_out(*args):
            self.assertTrue(other_instance.sign_out(first.id))
            return first.id, "nonce", token_response("stale")

        claims = {"sub": "first-account", "email": "same@example.test"}
        with mock.patch.object(accounts, "_revoke", return_value=True), \
                mock.patch.object(accounts, "_verified_identity", return_value=claims), \
                mock.patch.object(accounts, "_authorize", side_effect=authorize_after_sign_out):
            with self.assertRaisesRegex(accounts.AccountError, "changed while you were signing in"):
                self.store.sign_in(first.id)
        self.assertEqual(other_instance.active_id, second.id)
        self.assertEqual(other_instance.access_token(second.id), "access-second-account")
        with self.assertRaises(accounts.AccountError):
            other_instance.access_token(first.id)

        with mock.patch.object(accounts, "_verified_identity", return_value=claims), \
                mock.patch.object(accounts, "_authorize", return_value=(first.id, "nonce", token_response("new"))):
            self.assertTrue(self.store.sign_in(first.id).authorized)
        self.assertEqual(other_instance.active_id, first.id)
        self.assertEqual(other_instance.access_token(first.id), "access-new")
