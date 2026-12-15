import unittest
from datetime import datetime, timezone

import github_feed as feed

SINCE = datetime(2026, 12, 14, 12, 0, tzinfo=timezone.utc)


class GithubFeedTests(unittest.TestCase):
    def run_entry(self, updated):
        return {"updated_at": updated, "head_branch": "master", "name": "Build", "display_title": "Add thing",
                "html_url": "https://github.com/Valiice/Foo/actions/runs/1"}

    def test_run_that_failed_inside_the_window_is_reported(self):
        lines = feed.failed_run_lines("Foo", [self.run_entry("2026-12-14T12:05:00Z"), self.run_entry("2026-12-14T11:59:00Z")], SINCE)
        self.assertEqual(len(lines), 1)
        self.assertIn("**Workflow failed** · Foo · `master`", lines[0])
        self.assertIn("(<https://github.com/Valiice/Foo/actions/runs/1>)", lines[0])

    def test_only_issues_created_inside_the_window_and_no_pull_requests(self):
        issues = [{"number": 1, "title": "Old, edited now", "html_url": "u1", "created_at": "2026-12-01T00:00:00Z"},
                  {"number": 2, "title": "A pull request", "html_url": "u2", "created_at": "2026-12-14T13:00:00Z", "pull_request": {}},
                  {"number": 3, "title": "Crash on login", "html_url": "u3", "created_at": "2026-12-14T13:00:00Z"}]
        lines = feed.new_issue_lines("Foo", issues, SINCE)
        self.assertEqual(len(lines), 1)
        self.assertIn("[#3 Crash on login](<u3>)", lines[0])

    def test_long_feed_is_split_under_the_discord_limit(self):
        messages = feed.chunks(["x" * 900] * 5)
        self.assertEqual(sum(message.count("x") for message in messages), 4500)
        self.assertTrue(all(len(message) <= feed.DISCORD_MESSAGE_LIMIT for message in messages))


if __name__ == "__main__":
    unittest.main()
