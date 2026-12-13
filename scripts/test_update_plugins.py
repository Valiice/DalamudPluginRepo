import json
import os
import tempfile
import unittest
from unittest import mock

import update_plugins as up

REPO_JSON = os.path.join(os.path.dirname(__file__), "..", "repo.json")


class DownloadCountTests(unittest.TestCase):
    def test_kamori_outage_keeps_installer_downloads(self):
        plugin = {"InternalName": "JobAutoSwitcher", "DownloadCount": 12773}
        self.assertFalse(up.apply_download_count(plugin, 74, None))
        self.assertEqual(plugin["DownloadCount"], 12773)

    def test_missing_kamori_key_keeps_count(self):
        plugin = {"InternalName": "JobAutoSwitcher", "DownloadCount": 12773}
        up.apply_download_count(plugin, 74, {"Other": 5})
        self.assertEqual(plugin["DownloadCount"], 12773)

    def test_count_adds_github_and_kamori(self):
        plugin = {"InternalName": "JobAutoSwitcher", "DownloadCount": 100}
        self.assertTrue(up.apply_download_count(plugin, 80, {"JobAutoSwitcher": 30}))
        self.assertEqual(plugin["DownloadCount"], 110)


class RepoJsonTests(unittest.TestCase):
    def setUp(self):
        with open(REPO_JSON, encoding="utf-8") as f:
            self.text = f.read().replace("\r\n", "\n")
        self.plugins = json.loads(self.text)

    def test_committed_repo_json_is_valid(self):
        self.assertEqual(up.validate(self.plugins, len(self.plugins)), [])

    def test_round_trip_does_not_change_the_file(self):
        self.assertEqual(up.serialize(self.plugins), self.text.rstrip("\n") + "\n")

    def test_validate_rejects_dropped_entry_and_bad_version(self):
        self.assertTrue(up.validate(self.plugins[1:], len(self.plugins)))
        broken = json.loads(self.text)
        broken[0]["AssemblyVersion"] = "1.2.3"
        self.assertTrue(up.validate(broken, len(broken)))


class AppendChangedRowsTests(unittest.TestCase):
    def test_only_changed_rows_are_appended(self):
        with tempfile.TemporaryDirectory() as folder:
            path = os.path.join(folder, "totals.csv")
            up.append_changed_rows(path, "h", 1, [("t1", "A", 5, "1.0.0.0", 15), ("t1", "B", 1, "1.0.0.0", 15)])
            changed = up.append_changed_rows(path, "h", 1, [("t2", "A", 5, "1.0.0.0", 15), ("t2", "B", 2, "1.0.0.0", 15)])
            with open(path, encoding="utf-8") as f:
                lines = f.read().splitlines()
        self.assertTrue(changed)
        self.assertEqual(lines, ["h", "t1,A,5,1.0.0.0,15", "t1,B,1,1.0.0.0,15", "t2,B,2,1.0.0.0,15"])


class AddPluginTests(unittest.TestCase):
    def test_rejects_invalid_and_foreign_repos_without_network(self):
        plugins = []
        with mock.patch.dict(os.environ, {"GITHUB_REPOSITORY_OWNER": "Valiice"}), \
                mock.patch.object(up, "build_new_entry") as build:
            self.assertIsNone(up.add_plugin(plugins, "Valiice/x; rm -rf /"))
            self.assertIsNone(up.add_plugin(plugins, "someone/Plugin"))
            build.assert_not_called()

    def test_listed_repo_is_not_added_twice(self):
        plugins = [{"InternalName": "RollCall", "RepoUrl": "https://github.com/Valiice/RollCall"}]
        with mock.patch.object(up, "build_new_entry") as build:
            self.assertIsNone(up.add_plugin(plugins, "Valiice/RollCall"))
            build.assert_not_called()


if __name__ == "__main__":
    unittest.main()
