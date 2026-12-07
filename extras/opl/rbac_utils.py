"""RBAC test data helpers and unit tests."""

import json
import logging
import os.path
import random
import tempfile
import unittest


class RbacTestData:
    """In-memory RBAC data (accounts, users, applications), backed by JSON."""

    def __init__(self, filename=None):
        self.data = {"accounts": {}}
        self.filename = filename
        if self.filename is not None:
            if os.path.exists(filename):
                with open(self.filename, "r", encoding="utf-8") as fd:
                    self.data = json.load(fd)
                self._normalize_users()
            else:
                self.save()

    @staticmethod
    def _normalize_user(entry):
        """Return a user entry dict from a legacy string or a dict.

        Users used to be plain username strings; v2-capable entries are
        dicts {"username": ..., "user_id": ...}. Legacy files keep working:
        strings are normalized to dicts with user_id=None on load.
        """
        if isinstance(entry, str):
            return {"username": entry, "user_id": None}
        if isinstance(entry, dict) and "username" in entry:
            return {
                "username": entry["username"],
                "user_id": entry.get("user_id"),
            }
        raise ValueError(f"Invalid user entry: {entry!r}")

    def _normalize_users(self):
        """Normalize all stored user entries to dicts (in place)."""
        for account in self.data["accounts"].values():
            account["users"] = [
                self._normalize_user(entry) for entry in account.get("users", [])
            ]

    def save(self, filename=None):
        """Save the data to a JSON file."""
        if filename is not None:
            if os.path.exists(filename):
                logging.warning("File %s already exists. Overwriting it.", filename)
            self.filename = filename
        if self.filename is None:
            raise ValueError("Where should I save to?")
        with open(self.filename, "w", encoding="utf-8") as fd:
            json.dump(self.data, fd)

    def info(self):
        """Return counts of accounts, users and applications."""
        return {
            "accounts_count": len(self.get_accounts()),
            "users_count": sum(
                len(self.get_users_for_account(a)) for a in self.get_accounts()
            ),
            "applications_count": sum(
                len(self.get_applications_for_account(a)) for a in self.get_accounts()
            ),
        }

    def get_accounts(self):
        """Return list of accounts."""
        return list(self.data["accounts"].keys())

    def get_users_for_account(self, account):
        """Return usernames of the given account."""
        return [entry["username"] for entry in self.data["accounts"][account]["users"]]

    def get_user_entries_for_account(self, account):
        """Return user entry dicts ({"username", "user_id"}) of the given account."""
        return self.data["accounts"][account]["users"]

    def get_user_entry_for_account(self, account, username):
        """Return the user entry dict for the given username."""
        for entry in self.data["accounts"][account]["users"]:
            if entry["username"] == username:
                return entry
        raise ValueError(f"User {username} not found in account {account}")

    def get_applications_for_account(self, account):
        """Return applications of the given account."""
        return self.data["accounts"][account]["applications"]

    def add_account(
        self, account, users=[], applications=[]
    ):  # pylint: disable=dangerous-default-value
        """Add an account with optional users and applications (merging).

        users entries may be username strings or {"username", "user_id"}
        dicts; on duplicate username the newer entry wins.
        """
        if account not in self.data["accounts"]:
            self.data["accounts"][account] = {
                "users": [],
                "applications": [],
            }
        stored = self.data["accounts"][account]
        users_by_name = {entry["username"]: entry for entry in stored["users"]}
        for entry in users:
            normalized = self._normalize_user(entry)
            users_by_name[normalized["username"]] = normalized
        stored["users"] = list(users_by_name.values())
        stored["applications"] = list(set(stored["applications"] + applications))

    def pick_account(self):
        """Return a random account."""
        return random.choice(self.get_accounts())

    def pick_user_for_account(self, account):
        """Return a random user of the given account."""
        return random.choice(self.get_users_for_account(account))

    def pick_user_entry_for_account(self, account):
        """Return a random user entry dict of the given account."""
        return random.choice(self.data["accounts"][account]["users"])

    def pick_application_for_account(self, account):
        """Return a random application of the given account."""
        return random.choice(self.get_applications_for_account(account))


class TestRequestedInfo(unittest.TestCase):
    """
    Unit tests for RbacTestData.

    Run the tests with:

    python3 -m unittest rbac_utils.py
    """

    def test_empty(self):
        """Test info() on empty data."""
        data = RbacTestData()
        self.assertEqual(data.get_accounts(), [])

    def test_add_get(self):
        """Test adding an account and getting it back."""
        data = RbacTestData()
        data.add_account("10001", ["aaa", "bbb"], ["xxx", "yyy", "zzz"])
        self.assertEqual(set(data.get_accounts()), set(["10001"]))
        self.assertEqual(set(data.get_users_for_account("10001")), set(["aaa", "bbb"]))
        self.assertEqual(
            set(data.get_applications_for_account("10001")), set(["xxx", "yyy", "zzz"])
        )

    def test_add_more(self):
        """Test adding more accounts."""
        data = RbacTestData()
        data.add_account("10001", ["aaa", "bbb"], ["xxx"])
        data.add_account("10002", ["ccc", "ddd"], ["yyy"])
        self.assertEqual(set(data.get_accounts()), set(["10001", "10002"]))
        self.assertEqual(set(data.get_users_for_account("10001")), set(["aaa", "bbb"]))
        self.assertEqual(set(data.get_users_for_account("10002")), set(["ccc", "ddd"]))

    def test_add_merge(self):
        """Test that adding an existing account merges data."""
        data = RbacTestData()
        data.add_account("10001", ["aaa", "bbb"], ["xxx"])
        data.add_account("10001", ["bbb", "ccc"], ["xxx", "yyy", "zzz"])
        self.assertEqual(set(data.get_accounts()), set(["10001"]))
        self.assertEqual(
            set(data.get_users_for_account("10001")), set(["aaa", "bbb", "ccc"])
        )
        self.assertEqual(
            set(data.get_applications_for_account("10001")), set(["xxx", "yyy", "zzz"])
        )

    def test_info(self):
        """Test info() counts."""
        data = RbacTestData()
        data.add_account("10001", ["aaa", "bbb"], ["xxx"])
        data.add_account("10002", ["ccc", "ddd"], ["yyy", "zzz"])
        data.add_account("10003", ["eee"], ["zzz"])
        info = data.info()
        self.assertEqual(info["accounts_count"], 3)
        self.assertEqual(info["users_count"], 5)
        self.assertEqual(info["applications_count"], 4)

    def test_user_entries(self):
        """Test dict user entries with user_id."""
        data = RbacTestData()
        data.add_account(
            "10001", [{"username": "aaa", "user_id": "uid-1"}, "bbb"], ["xxx"]
        )
        self.assertEqual(data.get_users_for_account("10001"), ["aaa", "bbb"])
        self.assertEqual(
            data.get_user_entries_for_account("10001"),
            [
                {"username": "aaa", "user_id": "uid-1"},
                {"username": "bbb", "user_id": None},
            ],
        )
        self.assertEqual(
            data.get_user_entry_for_account("10001", "aaa"),
            {"username": "aaa", "user_id": "uid-1"},
        )

    def test_user_entry_merge(self):
        """Test that re-adding a username updates its entry (newer wins)."""
        data = RbacTestData()
        data.add_account("10001", [{"username": "aaa", "user_id": "old"}], [])
        data.add_account("10001", [{"username": "aaa", "user_id": "new"}], [])
        self.assertEqual(
            data.get_user_entry_for_account("10001", "aaa"),
            {"username": "aaa", "user_id": "new"},
        )
        self.assertEqual(len(data.get_user_entries_for_account("10001")), 1)

    def test_legacy_json_normalized(self):
        """Test that legacy JSON with plain string users loads and saves."""
        with tempfile.NamedTemporaryFile("w", suffix=".json", delete=False) as fd:
            json.dump(
                {"accounts": {"10001": {"users": ["aaa", "bbb"], "applications": []}}},
                fd,
            )
            path = fd.name
        try:
            data = RbacTestData(path)
            self.assertEqual(
                data.get_user_entries_for_account("10001"),
                [
                    {"username": "aaa", "user_id": None},
                    {"username": "bbb", "user_id": None},
                ],
            )
            data.save()
            with open(path, "r", encoding="utf-8") as fd:
                saved = json.load(fd)
            self.assertEqual(
                saved["accounts"]["10001"]["users"],
                [
                    {"username": "aaa", "user_id": None},
                    {"username": "bbb", "user_id": None},
                ],
            )
        finally:
            os.remove(path)

    def test_pick_user_entry(self):
        """Test picking a random user entry."""
        data = RbacTestData()
        data.add_account("10001", [{"username": "aaa", "user_id": "uid-1"}], [])
        self.assertEqual(
            data.pick_user_entry_for_account("10001"),
            {"username": "aaa", "user_id": "uid-1"},
        )
