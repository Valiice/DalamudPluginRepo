#!/usr/bin/env python3
"""
Updates plugin information from GitHub releases and manifests.

Set ADD_PLUGIN_REPO=owner/repo to add a plugin that is not in repo.json yet.
Set DISCORD_RELEASES_WEBHOOK to announce new plugin versions in a Discord channel,
and DISCORD_RELEASES_ROLE to ping that role id with each announcement.
"""
import io
import json
import os
import re
import sys
import time
import zipfile
from datetime import datetime, timezone
from typing import Optional, Tuple, List

import requests

GITHUB_TOKEN = os.environ.get('GITHUB_TOKEN')
HEADERS = {'Authorization': f'token {GITHUB_TOKEN}'} if GITHUB_TOKEN else {}
REPO_FILE = "repo.json"
README_FILE = "README.md"
BADGE_FILE = "badge.json"
HISTORY_FILE = "stats/history.csv"
HISTORY_HEADER = "timestamp,plugin,tag,published,downloads"
TOTALS_FILE = "stats/totals.csv"
TOTALS_HEADER = "timestamp,plugin,total_downloads,version,api_level"
COMMIT_MESSAGE_FILE = ".commit_message.txt"
PENDING_RELEASES_FILE = ".pending_releases.json"
START_MARKER = "<!--START_MARKER-->"
END_MARKER = "<!--END_MARKER-->"
REQUEST_TIMEOUT = 10  # seconds
DOWNLOAD_TIMEOUT = 60  # seconds
RATE_LIMIT_DELAY = 1  # seconds between plugins
RELEASES_PER_PAGE = 100
KAMORI_COUNTS_URL = "https://kamori.goats.dev/Plugin/DownloadCounts"
DISCORD_MESSAGE_LIMIT = 1950  # Discord allows 2000; the rest is room for the role ping
TRUNCATION_MARK = "..."
CHANGE_LABEL = re.compile(r"^- (New|Improved|Fixed):", re.MULTILINE)
# These reach players through the official Dalamud repository, so a release here is no news for them.
OFFICIAL_REPO_PLUGINS = {"JobAutoSwitcher"}
REQUIRED_KEYS = ["Author", "Name", "InternalName", "AssemblyVersion", "RepoUrl", "DalamudApiLevel",
                 "DownloadLinkInstall", "DownloadLinkTesting", "DownloadLinkUpdate"]
VERSION_PATTERN = re.compile(r"^\d+\.\d+\.\d+\.\d+$")
REPO_PATTERN = re.compile(r"^[A-Za-z0-9_.-]+/[A-Za-z0-9_.-]+$")


def fetch_kamori_counts() -> Optional[dict]:
    """Fetch official Dalamud installer download counts, or None when unavailable."""
    try:
        response = requests.get(KAMORI_COUNTS_URL, timeout=REQUEST_TIMEOUT)
        if response.status_code == 200:
            print("  Fetched kamori download counts.")
            return response.json()
        print(f"  Warning: kamori returned HTTP {response.status_code}")
    except Exception as e:
        print(f"  Warning: could not fetch kamori counts: {e}")
    return None


def get_owner_repo(url: str) -> Tuple[Optional[str], Optional[str]]:
    """Extract owner and repo name from GitHub URL."""
    if not url:
        return None, None
    match = re.search(r"github\.com/([^/]+)/([^/]+)", url.strip("/"))
    return match.groups() if match else (None, None)


def to_unix_timestamp(iso_str: str) -> Optional[int]:
    """Convert a GitHub UTC datetime string to a Unix timestamp."""
    if not iso_str:
        return None
    try:
        dt = datetime.strptime(iso_str, "%Y-%m-%dT%H:%M:%SZ").replace(tzinfo=timezone.utc)
        return int(dt.timestamp())
    except Exception:
        return None


def to_assembly_version(tag: str) -> str:
    version = tag.lstrip("v")
    return f"{version}.0" if re.match(r"^\d+\.\d+\.\d+$", version) else version


def verify_and_fix_url(url: str, preferred_branch: str) -> str:
    """Verify URL is accessible and fix branch if needed."""
    if not url:
        return url

    try:
        if requests.head(url, timeout=REQUEST_TIMEOUT).status_code == 200:
            return url
    except Exception:
        pass

    new_url = url
    if preferred_branch == "master" and "/main/" in url:
        new_url = url.replace("/main/", "/master/")
    elif preferred_branch == "main" and "/master/" in url:
        new_url = url.replace("/master/", "/main/")

    if new_url != url:
        try:
            if requests.head(new_url, timeout=REQUEST_TIMEOUT).status_code == 200:
                return new_url
        except Exception:
            pass

    return url


def write_text(path: str, content: str) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(content)


def update_readme(plugins_list: list) -> bool:
    """Update the README.md file with plugin table."""
    if not os.path.exists(README_FILE):
        print("README.md not found, skipping table update.")
        return False

    lines = [
        "| Plugin Name | Description | Source |",
        "| :--- | :--- | :---: |"
    ]

    for plugin in plugins_list:
        name = plugin.get("Name", "Unknown")
        desc = plugin.get("Description", "")
        punch = plugin.get("Punchline", "")
        url = plugin.get("RepoUrl", "")

        full_desc = f"**{punch}**<br>{desc}" if punch else desc
        full_desc = full_desc.replace("\n", " ").replace("|", "-")

        lines.append(f"| **{name}** | {full_desc} | [Repo]({url}) |")

    table_content = "\n".join(lines)

    with open(README_FILE, "r", encoding="utf-8") as f:
        content = f.read()

    start_idx = content.find(START_MARKER)
    end_idx = content.find(END_MARKER)

    if start_idx == -1 or end_idx == -1:
        print("Markers not found in README.md.")
        return False

    new_content = (
        f"{content[:start_idx + len(START_MARKER)]}\n"
        f"{table_content}\n"
        f"{content[end_idx:]}"
    )

    if new_content != content:
        write_text(README_FILE, new_content)
        print("README.md updated.")
        return True

    return False


def format_count(count: int) -> str:
    """Format a download count for badge display (e.g. 19729 -> 19.7k)."""
    if count >= 1_000_000:
        return f"{count / 1_000_000:.1f}M"
    if count >= 1000:
        return f"{count / 1000:.1f}k"
    return str(count)


def update_badge(plugins_list: list) -> bool:
    """Write a shields.io endpoint JSON with the total download count."""
    total = sum(p.get("DownloadCount", 0) for p in plugins_list)
    badge = {
        "schemaVersion": 1,
        "label": "total downloads",
        "message": format_count(total),
        "color": "7aa2f7",
        "labelColor": "1a1b26"
    }
    content = json.dumps(badge, indent=2) + "\n"

    if os.path.exists(BADGE_FILE):
        with open(BADGE_FILE, "r", encoding="utf-8") as f:
            if f.read() == content:
                return False

    write_text(BADGE_FILE, content)
    print("badge.json updated.")
    return True


def load_last_values(path: str, key_columns: int) -> dict:
    """Latest value columns per key from an append-only CSV, keyed by the first key_columns after timestamp."""
    values = {}
    if not os.path.exists(path):
        return values

    with open(path, "r", encoding="utf-8") as f:
        next(f, None)  # header
        for line in f:
            parts = line.rstrip("\r\n").split(",")
            values[tuple(parts[1:1 + key_columns])] = tuple(parts[1 + key_columns:])
    return values


def append_changed_rows(path: str, header: str, key_columns: int, rows: List[tuple]) -> bool:
    """Append rows whose values changed since the last recorded row for the same key."""
    last = load_last_values(path, key_columns)
    changed = [r for r in rows
               if last.get(tuple(str(v) for v in r[1:1 + key_columns])) != tuple(str(v) for v in r[1 + key_columns:])]
    if not changed:
        return False

    os.makedirs(os.path.dirname(path), exist_ok=True)
    is_new = not os.path.exists(path)
    with open(path, "a", encoding="utf-8", newline="\n") as f:
        if is_new:
            f.write(header + "\n")
        for row in changed:
            f.write(",".join(str(v) for v in row) + "\n")
    print(f"{path}: appended {len(changed)} rows.")
    return True


def fetch_manifest(owner: str, repo: str, internal_name: str) -> Tuple[Optional[dict], str]:
    """Fetch plugin manifest from GitHub."""
    manifest_candidates = [
        (f"https://raw.githubusercontent.com/{owner}/{repo}/master/{internal_name}.json", "master"),
        (f"https://raw.githubusercontent.com/{owner}/{repo}/main/{internal_name}.json", "main"),
        (f"https://raw.githubusercontent.com/{owner}/{repo}/master/{internal_name}/{internal_name}.json", "master"),
        (f"https://raw.githubusercontent.com/{owner}/{repo}/main/{internal_name}/{internal_name}.json", "main")
    ]

    for url, branch in manifest_candidates:
        try:
            response = requests.get(url, timeout=REQUEST_TIMEOUT)
            if response.status_code == 200 and response.text.strip():
                print(f"  Found manifest for {internal_name}")
                return response.json(), branch
        except Exception:
            continue

    print(f"  No manifest found for {internal_name}")
    return None, "master"


def update_plugin_from_manifest(plugin: dict, manifest_data: dict, branch: str) -> None:
    """Update plugin data from manifest."""
    for field in ["Punchline", "Description", "Tags", "Name"]:
        val = manifest_data.get(field)
        if val and val != plugin.get(field):
            plugin[field] = val

    if manifest_data.get("IconUrl"):
        fixed = verify_and_fix_url(manifest_data["IconUrl"], branch)
        if fixed != plugin.get("IconUrl"):
            plugin["IconUrl"] = fixed

    raw_imgs = manifest_data.get("ImageUrls", [])
    fixed_imgs = [verify_and_fix_url(img, branch) for img in raw_imgs]
    if fixed_imgs != plugin.get("ImageUrls"):
        plugin["ImageUrls"] = fixed_imgs


def github_get(url: str) -> Optional[requests.Response]:
    response = requests.get(url, headers=HEADERS, timeout=REQUEST_TIMEOUT)
    if response.status_code != 200:
        print(f"  GitHub returned HTTP {response.status_code} for {url}")
        return None
    return response


def zip_asset_url(release: dict) -> Optional[str]:
    return next(
        (asset["browser_download_url"] for asset in release.get("assets", []) if asset["name"].endswith(".zip")),
        None
    )


def read_packaged_manifest(zip_url: str) -> Optional[dict]:
    """The manifest DalamudPackager put inside the release zip; it carries the real DalamudApiLevel."""
    try:
        response = requests.get(zip_url, timeout=DOWNLOAD_TIMEOUT)
        if response.status_code != 200:
            print(f"  Release zip returned HTTP {response.status_code}")
            return None
        manifest_name = zip_url.rsplit("/", 1)[-1].removesuffix(".zip") + ".json"
        with zipfile.ZipFile(io.BytesIO(response.content)) as archive:
            if manifest_name not in archive.namelist():
                print(f"  {manifest_name} is not in the release zip")
                return None
            return json.loads(archive.read(manifest_name).decode("utf-8-sig"))
    except Exception as e:
        print(f"  Could not read release zip manifest: {e}")
        return None


def update_plugin_releases(plugin: dict, owner: str, repo: str) -> Tuple[Optional[str], bool]:
    """Apply the latest release. Returns (version note when it changed, fetch succeeded)."""
    internal_name = plugin.get("InternalName", "unknown")

    try:
        response = github_get(f"https://api.github.com/repos/{owner}/{repo}/releases/latest")
        if response is None:
            return None, False
        release = response.json()
        version = to_assembly_version(release.get("tag_name", ""))
        download_link = zip_asset_url(release)
        changelog = (release.get("body") or "").strip()

        if plugin.get("AssemblyVersion") == version:
            if changelog and plugin.get("Changelog") != changelog:
                print(f"  Release notes changed for {internal_name}")
                plugin["Changelog"] = changelog
            return None, True
        if not version or not download_link:
            return None, True
        if not VERSION_PATTERN.match(version) or not download_link.startswith("https://"):
            print(f"  Skipping release {version} of {internal_name}: not a 4-part version with an https zip")
            return None, True
        packaged = read_packaged_manifest(download_link)
        if not packaged or not packaged.get("DalamudApiLevel"):
            print(f"  Skipping release {version} of {internal_name} until its zip manifest can be read")
            return None, False

        print(f"  New version {version} for {internal_name}")
        plugin["AssemblyVersion"] = version
        plugin["DownloadLinkInstall"] = download_link
        plugin["DownloadLinkUpdate"] = download_link
        plugin["DownloadLinkTesting"] = download_link
        plugin["Changelog"] = changelog or plugin.get("Changelog", "")
        plugin["DalamudApiLevel"] = packaged["DalamudApiLevel"]
        return f"{internal_name} to v{version}", True
    except Exception as e:
        print(f"  Error fetching latest release for {internal_name}: {e}")
        return None, False


def fetch_all_releases(owner: str, repo: str) -> Optional[list]:
    releases = []
    page = 1
    while True:
        response = github_get(
            f"https://api.github.com/repos/{owner}/{repo}/releases?per_page={RELEASES_PER_PAGE}&page={page}")
        if response is None:
            return None
        batch = response.json()
        releases.extend(batch)
        if len(batch) < RELEASES_PER_PAGE:
            return releases
        page += 1


def zip_downloads(release: dict) -> int:
    return sum(
        asset.get("download_count", 0)
        for asset in release.get("assets", [])
        if asset.get("name", "").endswith(".zip")
    )


def apply_download_count(plugin: dict, github_total: int, kamori_counts: Optional[dict]) -> bool:
    """Set DownloadCount, never lowering it: a missing kamori response or key must not erase installer counts."""
    name = plugin.get("InternalName", "unknown")
    total = github_total + (kamori_counts or {}).get(name, 0)
    old = plugin.get("DownloadCount", 0)
    if total < old:
        print(f"  Keeping DownloadCount {old} for {name}; new total {total} is lower")
        return False
    if total == old:
        return False
    plugin["DownloadCount"] = total
    return True


def update_plugin_stats(plugin: dict, owner: str, repo: str, kamori_counts: Optional[dict],
                        history_rows: List[tuple], snapshot_ts: str) -> Tuple[bool, bool]:
    """Update download count and collect per-release history rows. Returns (changed, fetch succeeded)."""
    internal_name = plugin.get("InternalName", "unknown")

    try:
        all_releases = fetch_all_releases(owner, repo)
        if all_releases is None:
            return False, False
        if not all_releases:
            print(f"  No releases returned for {internal_name}, keeping old stats")
            return False, True

        for release in all_releases:
            tag = release.get("tag_name")
            if tag:
                published = release.get("published_at") or release.get("created_at") or ""
                history_rows.append((snapshot_ts, internal_name, tag, published, zip_downloads(release)))

        updated = apply_download_count(plugin, sum(zip_downloads(r) for r in all_releases), kamori_counts)

        all_dates = [r.get("published_at") or r.get("created_at") for r in all_releases
                     if r.get("published_at") or r.get("created_at")]
        last_updated_unix = to_unix_timestamp(max(all_dates)) if all_dates else None
        if last_updated_unix and plugin.get("LastUpdate") != last_updated_unix:
            plugin["LastUpdate"] = last_updated_unix
            updated = True
        return updated, True
    except Exception as e:
        print(f"  Error fetching stats for {internal_name}: {e}")
        return False, False


def build_new_entry(owner_repo: str) -> Optional[dict]:
    """A repo.json entry for a plugin that is not listed yet, built from its latest release."""
    response = github_get(f"https://api.github.com/repos/{owner_repo}/releases/latest")
    if response is None:
        return None
    release = response.json()
    download_link = zip_asset_url(release)
    packaged = read_packaged_manifest(download_link) if download_link else None
    if not packaged or not packaged.get("InternalName"):
        print(f"  No packaged manifest in the latest release of {owner_repo}")
        return None

    entry = dict(packaged)
    entry["AssemblyVersion"] = to_assembly_version(release.get("tag_name", ""))
    entry["RepoUrl"] = entry.get("RepoUrl") or f"https://github.com/{owner_repo}"
    entry.setdefault("ImageUrls", [])
    entry["Changelog"] = (release.get("body") or "").strip()
    entry["DownloadLinkInstall"] = download_link
    entry["IsHide"] = False
    entry["IsTestingExclusive"] = False
    entry["DownloadLinkTesting"] = download_link
    entry["DownloadLinkUpdate"] = download_link
    entry["DownloadCount"] = 0
    entry["LastUpdate"] = to_unix_timestamp(release.get("published_at")) or int(time.time())
    return entry


def add_plugin(plugins: list, owner_repo: str) -> Optional[str]:
    """Add the plugin released from owner_repo unless repo.json already lists it. Returns its name when added."""
    if not REPO_PATTERN.match(owner_repo):
        print(f"Ignoring invalid repository name: {owner_repo!r}")
        return None
    expected_owner = os.environ.get("GITHUB_REPOSITORY_OWNER")
    if expected_owner and owner_repo.split("/")[0].lower() != expected_owner.lower():
        print(f"Ignoring {owner_repo}: only {expected_owner} repositories can be added")
        return None
    repo_url = f"https://github.com/{owner_repo}".lower()
    if any(p.get("RepoUrl", "").rstrip("/").lower() == repo_url for p in plugins):
        return None

    entry = build_new_entry(owner_repo)
    if entry is None or any(p.get("InternalName") == entry["InternalName"] for p in plugins):
        return None
    plugins.append(entry)
    print(f"Added {entry['InternalName']} from {owner_repo}")
    return entry["InternalName"]


def validate(plugins: list, original_count: int) -> List[str]:
    """Problems that would break the plugin installer for users; empty when repo.json is safe to publish."""
    problems = []
    if not isinstance(plugins, list) or len(plugins) < original_count:
        return [f"plugin count dropped from {original_count} to {len(plugins) if isinstance(plugins, list) else 0}"]
    names = [p.get("InternalName") for p in plugins]
    if len(set(names)) != len(names):
        problems.append("duplicate InternalName")
    for plugin in plugins:
        name = plugin.get("InternalName", "?")
        problems += [f"{name}: missing {key}" for key in REQUIRED_KEYS if not plugin.get(key)]
        if not VERSION_PATTERN.match(str(plugin.get("AssemblyVersion", ""))):
            problems.append(f"{name}: AssemblyVersion {plugin.get('AssemblyVersion')!r} is not 4-part")
        for key in ("DownloadLinkInstall", "DownloadLinkTesting", "DownloadLinkUpdate"):
            if not str(plugin.get(key, "")).startswith("https://"):
                problems.append(f"{name}: {key} is not an https link")
    return problems


def serialize(plugins: list) -> str:
    return json.dumps(plugins, indent=2, ensure_ascii=False) + "\n"


def totals_rows(plugins: list, snapshot_ts: str) -> List[tuple]:
    return [(snapshot_ts, p["InternalName"], p.get("DownloadCount", 0), p.get("AssemblyVersion", ""),
             p.get("DalamudApiLevel", "")) for p in plugins if p.get("InternalName")]


def commit_message(added: List[str], version_updates: List[str], stats_changed: bool, readme_changed: bool) -> str:
    if added:
        msg = "Add " + ", ".join(added)
    elif len(version_updates) == 1:
        msg = f"Update {version_updates[0]}"
    elif version_updates:
        msg = f"Update {', '.join(v.split(' to ')[0] for v in version_updates)} to new versions"
    elif stats_changed:
        msg = "Update plugin download counts and stats"
    elif readme_changed:
        msg = "Update README plugin table"
    else:
        msg = "Update total downloads badge"
    if readme_changed and "README" not in msg:
        msg += " and README"
    return msg


def worth_announcing(plugin: dict, is_new: bool) -> bool:
    """A new plugin, or a version whose notes name a change for players. Dependency and housekeeping releases
    have only commit subjects as notes and stay quiet."""
    if plugin.get("InternalName") in OFFICIAL_REPO_PLUGINS:
        return False
    return is_new or bool(CHANGE_LABEL.search(plugin.get("Changelog") or ""))


def release_message(plugin: dict) -> str:
    """The Discord post for a new plugin version, with the notes cut so it fits in one message."""
    title = f"## {plugin.get('Name') or plugin['InternalName']} {plugin['AssemblyVersion']}"
    # "-#" is Discord's small text. Angle brackets stop Discord from adding a link preview.
    link = f"-# [Release on GitHub](<{plugin['RepoUrl'].rstrip('/')}/releases/latest>)"
    notes = CHANGE_LABEL.sub(r"- **\1:**", plugin.get("Changelog") or plugin.get("Punchline") or "")
    room = DISCORD_MESSAGE_LIMIT - 1 - len(title) - len(link) - len("\n\n")
    if len(notes) > room:
        notes = notes[:room - len(TRUNCATION_MARK)].rstrip() + TRUNCATION_MARK
    return "\n".join(part for part in (title, notes, link) if part)


def announce_releases(released: List[dict]) -> None:
    """Post each new visible plugin version to Discord. A failed post only warns."""
    webhook = os.environ.get("DISCORD_RELEASES_WEBHOOK")
    if not webhook:
        return
    role = os.environ.get("DISCORD_RELEASES_ROLE")
    ping = f" \u00b7 <@&{role}>" if role else ""
    # Only this role may be pinged, so nothing written in a changelog can mention anyone.
    mentions = {"parse": [], "roles": [role]} if role else {"parse": []}
    for plugin in released:
        if plugin.get("IsHide"):
            continue
        name = plugin.get("InternalName", "unknown")
        # The webhook URL is a secret and requests puts it in its error text, so only the error type is printed.
        try:
            payload = {"content": release_message(plugin) + ping, "allowed_mentions": mentions}
            response = requests.post(webhook, json=payload, timeout=REQUEST_TIMEOUT)
            if not response.ok:
                print(f"  Warning: Discord returned HTTP {response.status_code} for {name}")
        except Exception as e:
            print(f"  Warning: could not post {name} to Discord: {type(e).__name__}")


def announce_pending() -> int:
    """Post the releases the last update found. The workflow calls this only after the push went through,
    so a run that could not save repo.json announces nothing and the next run cannot announce it twice."""
    if not os.path.exists(PENDING_RELEASES_FILE):
        return 0
    with open(PENDING_RELEASES_FILE, "r", encoding="utf-8") as f:
        names = set(json.load(f))
    with open(REPO_FILE, "r", encoding="utf-8") as f:
        announce_releases([plugin for plugin in json.load(f) if plugin.get("InternalName") in names])
    os.remove(PENDING_RELEASES_FILE)
    return 0


def main():
    if sys.argv[1:] == ["--announce"]:
        return announce_pending()
    with open(REPO_FILE, "r", encoding="utf-8") as f:
        original_text = f.read()
    plugins = json.loads(original_text)
    original_count = len(plugins)

    added = []
    new_repo = os.environ.get("ADD_PLUGIN_REPO", "").strip()
    if new_repo:
        name = add_plugin(plugins, new_repo)
        if name:
            added.append(name)

    version_updates: List[str] = []
    released: List[dict] = []
    stats_changed = False
    fetch_failures = 0
    kamori_counts = fetch_kamori_counts()
    history_rows: List[tuple] = []
    snapshot_ts = datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")

    for i, plugin in enumerate(plugins):
        repo_url = plugin.get("RepoUrl")
        internal_name = plugin.get("InternalName")
        if not repo_url or not internal_name:
            continue

        print(f"\nProcessing {internal_name} ({i+1}/{len(plugins)})...")
        owner, repo = get_owner_repo(repo_url)
        if not owner or not repo:
            print(f"  Could not parse repo URL: {repo_url}")
            continue

        manifest_data, detected_branch = fetch_manifest(owner, repo, internal_name)
        if manifest_data:
            update_plugin_from_manifest(plugin, manifest_data, detected_branch)

        version_str, release_ok = update_plugin_releases(plugin, owner, repo)
        if version_str:
            version_updates.append(version_str)
        if (version_str or internal_name in added) and worth_announcing(plugin, internal_name in added):
            released.append(plugin)

        stats_updated, stats_ok = update_plugin_stats(plugin, owner, repo, kamori_counts, history_rows, snapshot_ts)
        stats_changed |= stats_updated
        if not (release_ok and stats_ok):
            fetch_failures += 1

        time.sleep(RATE_LIMIT_DELAY)

    problems = validate(plugins, original_count)
    if problems:
        print("\nrepo.json would break the installer, not writing it:\n  " + "\n  ".join(problems))
        return 1

    new_text = serialize(plugins)
    repo_changed = new_text != original_text.replace("\r\n", "\n")
    if repo_changed:
        print("\nUpdating repo.json...")
        write_text(REPO_FILE, new_text)

    readme_changed = update_readme(plugins)
    badge_changed = update_badge(plugins)
    history_changed = append_changed_rows(HISTORY_FILE, HISTORY_HEADER, 2, history_rows)
    totals_changed = append_changed_rows(TOTALS_FILE, TOTALS_HEADER, 1, totals_rows(plugins, snapshot_ts))
    stats_changed |= history_changed or totals_changed

    if repo_changed or readme_changed or badge_changed or stats_changed:
        msg = commit_message(added, version_updates, stats_changed, readme_changed)
        write_text(COMMIT_MESSAGE_FILE, msg)
        print(f"\nCommit message: {msg}")
    else:
        print("\nNo changes needed.")

    if released:
        write_text(PENDING_RELEASES_FILE, json.dumps([plugin["InternalName"] for plugin in released]))

    if fetch_failures == len(plugins):
        print("\nEvery plugin failed to fetch; failing the run so it shows up red.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
