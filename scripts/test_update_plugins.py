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


class ReleaseAnnouncementTests(unittest.TestCase):
    WEBHOOK = "https://discord.test/api/webhooks/1/secret"
    LINK = "-# [Release on GitHub](<https://github.com/Valiice/Foo/releases/latest>)"

    def plugin(self, **overrides):
        return {"Author": "Valiice", "Name": "Foo Bar", "InternalName": "Foo", "AssemblyVersion": "1.2.0.0",
                "RepoUrl": "https://github.com/Valiice/Foo", "DalamudApiLevel": 15, "Punchline": "Does foo.",
                "Changelog": "- old", "IsHide": False, "DownloadCount": 5,
                "DownloadLinkInstall": "https://x/Foo.zip", "DownloadLinkTesting": "https://x/Foo.zip",
                "DownloadLinkUpdate": "https://x/Foo.zip", **overrides}

    def apply_release(self, plugin, owner, repo):
        plugin["AssemblyVersion"] = "1.3.0.0"
        plugin["Changelog"] = "- New: thing"
        return "Foo to v1.3.0.0", True

    def run_main(self, plugin, releases, env=None, post=None):
        """Run main() and the announce step on a one-plugin repo.json in a temp folder; returns the mocked requests.post."""
        post = post or mock.Mock(return_value=mock.Mock(ok=True))
        env = {"DISCORD_RELEASES_WEBHOOK": self.WEBHOOK} if env is None else env
        start = os.getcwd()
        with tempfile.TemporaryDirectory() as folder:
            os.chdir(folder)
            try:
                up.write_text(up.REPO_FILE, up.serialize([plugin]))
                with mock.patch.dict(os.environ, env, clear=True), \
                        mock.patch.object(up, "fetch_kamori_counts", return_value=None), \
                        mock.patch.object(up, "fetch_manifest", return_value=(None, "master")), \
                        mock.patch.object(up, "update_plugin_releases", side_effect=releases), \
                        mock.patch.object(up, "update_plugin_stats", return_value=(True, True)), \
                        mock.patch.object(up.time, "sleep"), \
                        mock.patch.object(up.requests, "post", post), \
                        mock.patch("builtins.print") as printed:
                    self.assertEqual(up.main(), 0)
                    self.assertEqual(up.announce_pending(), 0)
            finally:
                os.chdir(start)
        self.output = "\n".join(str(call.args[0]) for call in printed.call_args_list)
        return post

    def test_new_version_posts_once(self):
        post = self.run_main(self.plugin(), self.apply_release)
        post.assert_called_once_with(
            self.WEBHOOK,
            json={"content": f"## Foo Bar 1.3.0.0\n- **New:** thing\n{self.LINK}", "allowed_mentions": {"parse": []}},
            timeout=up.REQUEST_TIMEOUT)

    def test_role_is_pinged_on_the_last_line(self):
        env = {"DISCORD_RELEASES_WEBHOOK": self.WEBHOOK, "DISCORD_RELEASES_ROLE": "42"}
        payload = self.run_main(self.plugin(), self.apply_release, env=env).call_args.kwargs["json"]
        self.assertTrue(payload["content"].endswith(f"{self.LINK} \u00b7 <@&42>"))
        self.assertEqual(payload["allowed_mentions"], {"parse": [], "roles": ["42"]})

    def test_stats_only_run_posts_nothing(self):
        self.run_main(self.plugin(), lambda *args: (None, True)).assert_not_called()

    def test_release_without_player_facing_notes_posts_nothing(self):
        def housekeeping(plugin, owner, repo):
            plugin["AssemblyVersion"] = "1.3.0.0"
            plugin["Changelog"] = "- Bump some dependency\n- Add badge to README"
            return "Foo to v1.3.0.0", True
        self.run_main(self.plugin(), housekeeping).assert_not_called()

    def test_official_repo_plugin_posts_nothing(self):
        with mock.patch.object(up, "OFFICIAL_REPO_PLUGINS", {self.plugin()["InternalName"]}):
            self.run_main(self.plugin(), self.apply_release).assert_not_called()

    def test_hidden_plugin_posts_nothing(self):
        self.run_main(self.plugin(IsHide=True), self.apply_release).assert_not_called()

    def test_unset_or_empty_webhook_posts_nothing(self):
        self.run_main(self.plugin(), self.apply_release, env={}).assert_not_called()
        self.run_main(self.plugin(), self.apply_release, env={"DISCORD_RELEASES_WEBHOOK": ""}).assert_not_called()

    def test_failed_post_warns_without_the_webhook_url(self):
        failures = [mock.Mock(side_effect=up.requests.ConnectionError(f"no route to {self.WEBHOOK}")),
                    mock.Mock(return_value=mock.Mock(ok=False, status_code=500))]
        for post in failures:
            self.run_main(self.plugin(), self.apply_release, post=post)
            post.assert_called_once()
            self.assertIn("Warning", self.output)
            self.assertNotIn(self.WEBHOOK, self.output)

    def test_message_falls_back_to_the_punchline(self):
        self.assertEqual(up.release_message(self.plugin(Changelog="")), f"## Foo Bar 1.2.0.0\nDoes foo.\n{self.LINK}")

    def test_change_labels_are_bold(self):
        message = up.release_message(self.plugin(Changelog="- New: a\n- Fixed: b\n- plain"))
        self.assertIn("- **New:** a\n- **Fixed:** b\n- plain", message)

    def test_long_changelog_is_cut_and_keeps_the_link(self):
        message = up.release_message(self.plugin(Changelog="x" * 5000))
        self.assertEqual(len(message), up.DISCORD_MESSAGE_LIMIT - 1)
        self.assertTrue(message.endswith(f"...\n{self.LINK}"))


class AnnouncePendingTests(unittest.TestCase):
    def test_posts_only_pending_plugins_and_clears_the_file(self):
        with tempfile.TemporaryDirectory() as folder:
            repo, pending = os.path.join(folder, "repo.json"), os.path.join(folder, "pending.json")
            with open(repo, "w", encoding="utf-8") as f:
                json.dump([{"InternalName": "Foo"}, {"InternalName": "Bar"}], f)
            with open(pending, "w", encoding="utf-8") as f:
                json.dump(["Bar"], f)
            with mock.patch.object(up, "REPO_FILE", repo), mock.patch.object(up, "PENDING_RELEASES_FILE", pending), \
                    mock.patch.object(up, "announce_releases") as announce:
                self.assertEqual(up.announce_pending(), 0)
                announce.assert_called_once_with([{"InternalName": "Bar"}])
                self.assertFalse(os.path.exists(pending))
                self.assertEqual(up.announce_pending(), 0)
                announce.assert_called_once()


if __name__ == "__main__":
    unittest.main()
