import io
import json
import os
import tempfile
import unittest
import zipfile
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


class ReleaseNotesTests(unittest.TestCase):
    def release(self, body):
        return mock.Mock(json=lambda: {"tag_name": "v1.2.0", "body": body,
                                       "assets": [{"name": "Foo.zip", "browser_download_url": "https://x/Foo.zip"}]})

    def test_edited_release_notes_reach_repo_json(self):
        plugin = {"InternalName": "Foo", "AssemblyVersion": "1.2.0.0", "Changelog": "- old"}
        with mock.patch.object(up, "github_get", return_value=self.release("- tidy\n")):
            self.assertEqual(up.update_plugin_releases(plugin, "o", "Foo"), (None, True))
        self.assertEqual(plugin["Changelog"], "- tidy")

    def test_empty_release_notes_keep_the_changelog(self):
        plugin = {"InternalName": "Foo", "AssemblyVersion": "1.2.0.0", "Changelog": "- old"}
        with mock.patch.object(up, "github_get", return_value=self.release("")):
            up.update_plugin_releases(plugin, "o", "Foo")
        self.assertEqual(plugin["Changelog"], "- old")


class PackagedManifestTests(unittest.TestCase):
    def zip_response(self, files):
        buffer = io.BytesIO()
        with zipfile.ZipFile(buffer, "w") as archive:
            for name, content in files.items():
                archive.writestr(name, content)
        return mock.Mock(status_code=200, content=buffer.getvalue())

    def test_reads_the_plugin_manifest_not_deps_json(self):
        response = self.zip_response({"Foo.deps.json": "{}", "Foo.json": '{"DalamudApiLevel": 15}'})
        with mock.patch.object(up.requests, "get", return_value=response):
            manifest = up.read_packaged_manifest("https://github.com/o/Foo/releases/download/v1.0.0/Foo.zip")
        self.assertEqual(manifest, {"DalamudApiLevel": 15})

    def test_missing_manifest_returns_none(self):
        with mock.patch.object(up.requests, "get", return_value=self.zip_response({"Foo.deps.json": "{}"})):
            self.assertIsNone(up.read_packaged_manifest("https://x/Foo.zip"))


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
