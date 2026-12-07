#!/usr/bin/env python3
"""Tests for the opl.generators.generic module."""

import base64
import json
import os
import tempfile
import unittest

from .context import opl


class TestGenericGenerator(unittest.TestCase):
    """Tests for GenericGenerator."""

    def test_count(self):
        """Generator must produce the requested number of messages."""
        _, template = tempfile.mkstemp(
            dir=os.path.dirname(opl.generators.generic.__file__), text=True
        )

        try:
            with open(template, "w", encoding="utf-8") as fd:
                fd.write('{"foo": "bar"}')

            gg = opl.generators.generic.GenericGenerator(3, os.path.basename(template))

            counter = 0
            for message in gg:
                self.assertIsInstance(message, tuple)
                counter += 1

            self.assertEqual(counter, 3)
        finally:
            os.remove(template)

    def test_uuids(self):
        """Generator must support the opl_gen.gen_uuid() template helper."""
        _, template = tempfile.mkstemp(
            dir=os.path.dirname(opl.generators.generic.__file__), text=True
        )

        try:
            with open(template, "w", encoding="utf-8") as fd:
                fd.write('{"x": "{{ opl_gen.gen_uuid() }}"}')

            gg = opl.generators.generic.GenericGenerator(3, os.path.basename(template))

            uuids = []
            for message in gg:
                self.assertEqual(len(message[1]["x"]), 36)
                uuids.append(message[1]["x"])

            self.assertEqual(len(uuids), 3)
        finally:
            os.remove(template)


class TestGetAuthHeader(unittest.TestCase):
    """Tests for opl.gen.get_auth_header identity contract."""

    @staticmethod
    def _decode(header):
        return json.loads(base64.b64decode(header))

    def test_v1_shape_unchanged(self):
        """Without user_id the header must keep the exact v1 JSON shape."""
        identity = self._decode(opl.gen.get_auth_header("123", "u1", "123"))["identity"]
        self.assertEqual(identity["account_number"], "123")
        self.assertEqual(identity["auth_type"], "cert-auth")
        self.assertEqual(identity["org_id"], "123")
        self.assertEqual(identity["type"], "User")
        self.assertEqual(
            identity["user"],
            {
                "username": "u1",
                "email": "u1@example.com",
                "is_org_admin": True,
            },
        )
        self.assertEqual(identity["internal"], {"org_id": "123"})
        self.assertEqual(identity["system"], {"cn": None})
        self.assertNotIn("user_id", identity["user"])

    def test_user_id_kwarg(self):
        """user_id kwarg must be emitted as identity.user.user_id."""
        identity = self._decode(
            opl.gen.get_auth_header("123", "u1", "123", user_id="uid-42")
        )["identity"]
        self.assertEqual(identity["user"]["user_id"], "uid-42")
        self.assertEqual(identity["user"]["username"], "u1")

    def test_is_org_admin_override(self):
        """is_org_admin kwarg must override the default True."""
        identity = self._decode(
            opl.gen.get_auth_header("123", "u1", "123", is_org_admin=False)
        )["identity"]
        self.assertFalse(identity["user"]["is_org_admin"])

    def test_auth_type_override(self):
        """auth_type kwarg must override the default cert-auth."""
        identity = self._decode(
            opl.gen.get_auth_header("123", "u1", "123", auth_type="basic-auth")
        )["identity"]
        self.assertEqual(identity["auth_type"], "basic-auth")
