#!/usr/bin/env python3
"""
Posts new GitHub issues and failed workflow runs of every plugin in repo.json to a Discord channel.

Set DISCORD_FEED_WEBHOOK to the channel's webhook. FEED_SINCE (ISO time) overrides the start of the window;
without it the window starts at the previous successful run of this workflow.
"""
import json
import os
import sys
from datetime import datetime, timedelta, timezone
from typing import List, Optional

import requests

from update_plugins import REPO_FILE, REQUEST_TIMEOUT, get_owner_repo, github_get

API = "https://api.github.com"
WORKFLOW_FILE = "github-feed.yml"
FALLBACK_WINDOW = timedelta(hours=1)
# A run that started before the window can still fail inside it.
RUN_LOOKBACK = timedelta(hours=6)
DISCORD_MESSAGE_LIMIT = 2000
TIME_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def parse_time(value: str) -> datetime:
    return datetime.strptime(value, TIME_FORMAT).replace(tzinfo=timezone.utc)


def window_start(own_repo: Optional[str], now: datetime) -> datetime:
    override = os.environ.get("FEED_SINCE", "").strip()
    if override:
        return parse_time(override)
    if own_repo:
        response = github_get(f"{API}/repos/{own_repo}/actions/workflows/{WORKFLOW_FILE}/runs?status=success&per_page=1")
        runs = response.json().get("workflow_runs", []) if response else []
        if runs:
            return parse_time(runs[0]["run_started_at"])
    return now - FALLBACK_WINDOW


def failed_run_lines(repo: str, runs: list, since: datetime) -> List[str]:
    return [f"\U0001F534 **Workflow failed** · {repo} · `{run['head_branch']}` · "
            f"[{run['name']}: {run['display_title'][:80]}](<{run['html_url']}>)"
            for run in runs if parse_time(run["updated_at"]) >= since]


def new_issue_lines(repo: str, issues: list, since: datetime) -> List[str]:
    # The issues endpoint also returns pull requests, and its "since" means updated, not created.
    return [f"\U0001F4DD **New issue** · {repo} · [#{issue['number']} {issue['title'][:120]}](<{issue['html_url']}>)"
            for issue in issues if "pull_request" not in issue and parse_time(issue["created_at"]) >= since]


def collect(repos: List[str], since: datetime) -> List[str]:
    lines: List[str] = []
    run_start = (since - RUN_LOOKBACK).strftime(TIME_FORMAT)
    for full_name in repos:
        name = full_name.split("/")[1]
        runs = github_get(f"{API}/repos/{full_name}/actions/runs?status=failure&created=%3E%3D{run_start}&per_page=30")
        if runs:
            lines += failed_run_lines(name, runs.json().get("workflow_runs", []), since)
        issues = github_get(f"{API}/repos/{full_name}/issues?state=open&since={since.strftime(TIME_FORMAT)}&per_page=50")
        if issues:
            lines += new_issue_lines(name, issues.json(), since)
    return lines


def chunks(lines: List[str]) -> List[str]:
    messages, current = [], ""
    for line in lines:
        if current and len(current) + 1 + len(line) > DISCORD_MESSAGE_LIMIT:
            messages.append(current)
            current = ""
        current = f"{current}\n{line}" if current else line
    return messages + [current] if current else messages


def post(webhook: str, lines: List[str]) -> bool:
    for message in chunks(lines):
        # The webhook URL is a secret and requests puts it in its error text, so only the error type is printed.
        try:
            response = requests.post(webhook, json={"content": message, "allowed_mentions": {"parse": []}},
                                     timeout=REQUEST_TIMEOUT)
            if not response.ok:
                print(f"Discord returned HTTP {response.status_code}")
                return False
        except Exception as e:
            print(f"Could not post to Discord: {type(e).__name__}")
            return False
    return True


def main() -> int:
    webhook = os.environ.get("DISCORD_FEED_WEBHOOK")
    if not webhook:
        print("DISCORD_FEED_WEBHOOK is not set, nothing to do.")
        return 0
    own_repo = os.environ.get("GITHUB_REPOSITORY")
    with open(REPO_FILE, "r", encoding="utf-8") as f:
        plugin_repos = ["/".join(get_owner_repo(plugin["RepoUrl"])) for plugin in json.load(f) if plugin.get("RepoUrl")]
    repos = sorted(set(plugin_repos + ([own_repo] if own_repo else [])))
    since = window_start(own_repo, datetime.now(timezone.utc))
    lines = collect(repos, since)
    print(f"{len(lines)} item(s) since {since.strftime(TIME_FORMAT)} in {len(repos)} repositories")
    # A failed post fails the run, so the next run starts from the same point and tries again.
    return 0 if post(webhook, lines) else 1


if __name__ == "__main__":
    sys.exit(main())
