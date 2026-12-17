import json
import os
import pwd
import sys
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "power"))

from tm2119_power.config import PolicyConfig, PolicyConfigError
from tm2119_power.dbus_api import (
    AuthorizationError,
    Authorizer,
    PolicyDBusObject,
    PolicyService,
    PolicyValidationError,
)


class FakeCore:
    def __init__(self):
        self.config = PolicyConfig()
        self.selected = []
        self.snapshot = {
            "base_profile": "balanced",
            "effective_profile": "performance",
            "game": False,
        }

    def get_policy_dict(self):
        return self.config.to_dict()

    def update_policy(self, changes):
        self.config = self.config.updated(changes)
        return self.config

    def get_status_snapshot(self):
        return self.snapshot

    def select_profile(self, profile, source="cli"):
        self.selected.append((profile, source))
        return self.snapshot


class RecordingAuthorizer:
    def __init__(self, allow=True):
        self.allow = allow
        self.calls = []

    def authorize(self, caller):
        self.calls.append(caller)
        if not self.allow:
            raise AuthorizationError("denied")


class PolicyServiceTests(unittest.TestCase):
    def setUp(self):
        self.core = FakeCore()
        self.authorizer = RecordingAuthorizer()
        self.service = PolicyService(self.core, self.authorizer)

    def test_get_policy_and_status_json(self):
        self.assertEqual(json.loads(self.service.get_policy_json()), self.core.config.to_dict())
        self.assertEqual(
            json.loads(self.service.get_status_json()),
            self.core.snapshot,
        )

    def test_set_policy_validates_persists_core_changes_and_authorizes(self):
        caller = {"uid": 1000, "pid": 123, "start_time": 99}
        result = json.loads(self.service.set_policy_json(
            json.dumps({"ac_profile": "performance", "low_battery_threshold": 15}),
            caller=caller,
        ))
        self.assertEqual(self.authorizer.calls, [caller])
        self.assertEqual(result["ac_profile"], "performance")
        self.assertEqual(result["low_battery_threshold"], 15)
        self.assertEqual(self.core.config.ac_profile, "performance")

    def test_invalid_policy_requests_are_rejected_before_change(self):
        caller = {"uid": 0}
        before = self.core.config
        invalids = [
            "{not json",
            "[]",
            json.dumps({"unknown_key": True}),
            json.dumps({"automatic_policy": "yes"}),
            json.dumps({"low_battery_threshold": 101}),
            json.dumps({"brightness_cap_percent": 0}),
            json.dumps({"ac_profile": "turbo"}),
            json.dumps({"weak_adapter_protection": True}),
            json.dumps({"performance_apps": "com.example.App"}),
        ]
        for payload in invalids:
            with self.subTest(payload=payload):
                with self.assertRaises(PolicyValidationError):
                    self.service.set_policy(payload, caller=caller)
                self.assertEqual(self.core.config, before)

    def test_unauthorized_request_changes_nothing(self):
        self.authorizer.allow = False
        with self.assertRaises(AuthorizationError):
            self.service.set_policy({"ac_profile": "performance"}, caller={"uid": 1000})
        self.assertEqual(self.core.config, PolicyConfig())
        with self.assertRaises(AuthorizationError):
            self.service.select_profile("balanced", caller={"uid": 1000})
        self.assertEqual(self.core.selected, [])

    def test_select_profile_validates_and_delegates(self):
        caller = {"uid": 0}
        self.assertTrue(self.service.select_profile("balanced", caller=caller))
        self.assertEqual(self.core.selected, [("balanced", "cli")])
        with self.assertRaises(PolicyValidationError):
            self.service.select_profile("turbo", caller=caller)
        self.assertEqual(self.core.selected, [("balanced", "cli")])


class AuthorizerTests(unittest.TestCase):
    def setUp(self):
        current = pwd.getpwuid(os.getuid())
        self.desktop_user = current.pw_name
        self.desktop_uid = current.pw_uid

    def test_root_is_always_authorized(self):
        authorizer = Authorizer(desktop_user="nonexistent-user")
        authorizer.authorize({"uid": 0})

    def test_other_users_are_denied(self):
        authorizer = Authorizer(desktop_user=self.desktop_user)
        with self.assertRaises(AuthorizationError):
            authorizer.authorize({"uid": self.desktop_uid + 1, "pid": 1})
        with self.assertRaises(AuthorizationError):
            authorizer.authorize(None)

    def test_polkit_call_includes_action_id_and_caller_identity(self):
        from unittest.mock import patch
        calls = []

        class FakeAuthority:
            def CheckAuthorization(self, *args):
                calls.append(args)
                return (True, False, {})

        class FakeBus:
            def get_object(self, _dest, _path):
                return object()

        authorizer = Authorizer(desktop_user=self.desktop_user)
        with patch("dbus.SystemBus", return_value=FakeBus()), \
             patch("dbus.Interface", return_value=FakeAuthority()):
            self.assertTrue(authorizer._check_polkit(1234, 5678))
        self.assertEqual(len(calls), 1)
        subject, action_id, details, flags, cancellation_id = calls[0]
        self.assertEqual(action_id, "org.tm2119.power-policy.modify")
        self.assertEqual(details, {})
        self.assertEqual(flags, 0)
        self.assertEqual(cancellation_id, "")
        self.assertIn("unix-process", str(subject))

    def test_desktop_user_requires_polkit_approval(self):
        calls = []
        def checker(pid, start_time):
            calls.append((pid, start_time))
            return True
        authorizer = Authorizer(
            desktop_user=self.desktop_user, polkit_checker=checker
        )
        authorizer.authorize(
            {"uid": self.desktop_uid, "pid": 4321, "start_time": 77}
        )
        self.assertEqual(calls, [(4321, 77)])

        authorizer = Authorizer(
            desktop_user=self.desktop_user,
            polkit_checker=lambda pid, start_time: False,
        )
        with self.assertRaises(AuthorizationError):
            authorizer.authorize(
                {"uid": self.desktop_uid, "pid": 4321, "start_time": 77}
            )


class DbusObjectTests(unittest.TestCase):
    def test_policy_dbus_object_exposes_methods(self):
        if PolicyDBusObject is None:
            self.skipTest("dbus-python unavailable")
        for name in ("GetPolicy", "SetPolicy", "GetStatus", "SelectProfile"):
            self.assertTrue(hasattr(PolicyDBusObject, name))
        self.assertTrue(callable(PolicyDBusObject.SetPolicy))
        self.assertTrue(callable(PolicyDBusObject.SelectProfile))


if __name__ == "__main__":
    unittest.main()
