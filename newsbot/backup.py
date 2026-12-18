"""Two-week podcast storage, with zip backups that MJ downloads to his own computer.

Each run (in GitHub Actions, after the episode is published):
 1. Confirm downloads: for every backup zip still waiting, GitHub's download counter for that file is
    checked. Once it is above zero the zip was downloaded, so the zip and the MP3s inside it are
    deleted from GitHub, those episodes are marked "archived" on the site, and the notice is closed.
 2. Make a new backup: episodes older than two weeks (KEEP_DAYS) are zipped (MP3 + script with
    chapter times), the zip is uploaded to the GitHub release "audio-backups", and a GitHub issue
    with the download link is opened, which GitHub emails to the repository owner.
    Only one backup waits at a time, and a new one is made at most once a week, so the notices
    don't arrive daily; episodes therefore stay online for 14 to about 21 days.
Status is kept in docs/audio/backups.json. Errors are printed and never stop the run.
"""
from __future__ import annotations

import io
import json
import os
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from datetime import datetime, timedelta, timezone

from . import issues, podcast

API = "https://api.github.com"
RELEASE = "audio-backups"
FILE = podcast.AUDIO / "backups.json"
EVERY_DAYS = 7


def _req(method: str, url: str, data: bytes | None = None, ctype: str = "application/json", token: str = "") -> bytes:
    h = {"Accept": "application/vnd.github+json", "User-Agent": "daily-gradient-newsbot",
         "X-GitHub-Api-Version": "2022-11-28"}
    if token:
        h["Authorization"] = f"Bearer {token}"
    if data is not None:
        h["Content-Type"] = ctype
    with urllib.request.urlopen(urllib.request.Request(url, data=data, method=method, headers=h), timeout=120) as r:
        return r.read()


class GitHub:
    """The few REST calls the backup needs (GITHUB_TOKEN with contents and issues write)."""

    def __init__(self, repo: str, token: str):
        self.repo, self.token = repo, token

    def call(self, method: str, path: str, body: dict | None = None):
        raw = _req(method, f"{API}/repos/{self.repo}{path}",
                   json.dumps(body).encode() if body is not None else None, token=self.token)
        return json.loads(raw) if raw.strip() else None

    def release(self, tag: str, create: bool = False) -> dict | None:
        try:
            return self.call("GET", f"/releases/tags/{tag}")
        except urllib.error.HTTPError as e:
            if e.code != 404 or not create:
                raise
        return self.call("POST", "/releases", {"tag_name": tag, "name": "Podcast backups",
                                                "body": "Zips of podcast episodes older than two weeks, waiting to be downloaded.",
                                                "make_latest": "false"})

    def assets(self, tag: str) -> list[dict]:
        rel = self.release(tag)
        return self.call("GET", f"/releases/{rel['id']}/assets?per_page=100") if rel else []

    def delete_asset(self, asset_id: int) -> None:
        self.call("DELETE", f"/releases/assets/{asset_id}")

    def upload(self, tag: str, name: str, data: bytes) -> dict:
        rel = self.release(tag, create=True)
        url = f"https://uploads.github.com/repos/{self.repo}/releases/{rel['id']}/assets?name={urllib.parse.quote(name)}"
        return json.loads(_req("POST", url, data, "application/zip", self.token))

    def download(self, url: str) -> bytes:      # public release files need no sign-in
        return _req("GET", url)


def _load() -> list[dict]:
    return json.loads(FILE.read_text()) if FILE.exists() else []


def _save(rows: list[dict]) -> None:
    FILE.write_text(json.dumps(rows, ensure_ascii=False, indent=1))


def _label(nums: list[int]) -> str:
    return f"Issue #{nums[0]:03d}" if len(nums) == 1 else f"Issues #{min(nums):03d} to #{max(nums):03d}"


def _script_txt(ep: dict) -> str:
    hosts, titles = ep.get("hosts", {}), {s["id"]: s["title"] for s in ep.get("stories", [])}
    date = (issues.FIRST_ISSUE + timedelta(days=ep["issue"] - 1)).strftime("%A %d %B %Y")
    out = [f"The Daily Gradient podcast, Issue #{ep['issue']:03d}, {date}", ""]
    out += ["Chapters:"] + [f"  {int(c['t'] // 60)}:{int(c['t'] % 60):02d}  {c['title']}" for c in podcast.chapters(ep)] + ["", "Script:"]
    prev = None
    for s in ep["segments"]:
        if s.get("id") != prev:
            out += ["", f"[{titles.get(s.get('id'), 'Intro / sign-off')}]"]
            prev = s.get("id")
        out.append(f"{hosts.get(s['speaker'], s['speaker'])}: {s['text']}")
    return "\n".join(out) + "\n"


def confirm(gh: GitHub, rows: list[dict]) -> None:
    """Delete what a downloaded zip holds, once GitHub counts a download of it."""
    waiting = [b for b in rows if b["status"] == "waiting"]
    if not waiting:
        return
    zips = {a["name"]: a for a in gh.assets(RELEASE)}
    audio = {a["name"]: a for a in gh.assets("audio")}
    for b in waiting:
        a = zips.get(b["name"])
        if not a:              # zip gone without a counted download: keep the episodes, zip them again later
            b["status"] = "missing"
            continue
        if not a.get("download_count"):
            continue
        for n in b["issues"]:
            f = podcast.AUDIO / f"{issues.slug(n)}.json"
            if not f.exists():
                continue
            ep = json.loads(f.read_text())
            mp3 = (ep.get("audio") or "").rsplit("/", 1)[-1]
            if mp3 in audio:
                gh.delete_asset(audio[mp3]["id"])
            ep.update({"audio": "", "archived": b["name"]})
            f.write_text(json.dumps(ep, ensure_ascii=False, separators=(",", ":")))
        gh.delete_asset(a["id"])
        b.update({"status": "downloaded",
                  "confirmed": datetime.now(timezone.utc).isoformat(timespec="seconds")})
        if b.get("notice"):
            gh.call("POST", f"/issues/{b['notice']}/comments", {"body":
                    f"Downloaded, thanks. {_label(b['issues'])} were removed from GitHub; the zip on your computer is now the only copy."})
            gh.call("PATCH", f"/issues/{b['notice']}", {"state": "closed", "state_reason": "completed"})
        print(f"backup: {b['name']} downloaded, {len(b['issues'])} episodes removed from GitHub")
    podcast.build_index()


def due(rows: list[dict], today: int) -> list[dict]:
    """Episodes to put in a new zip: older than KEEP_DAYS, still online, not in a waiting zip;
    nothing while another zip waits or when the last zip is less than a week old."""
    if any(b["status"] == "waiting" for b in rows):
        return []
    last = max((b["created"] for b in rows if b["status"] != "missing"), default="")
    if last and datetime.now(timezone.utc) - datetime.fromisoformat(last) < timedelta(days=EVERY_DAYS - 0.5):
        return []
    out = []
    for f in sorted(podcast.AUDIO.glob("issue*.json")):
        ep = json.loads(f.read_text())
        if ep.get("audio") and not ep.get("archived") and ep["issue"] <= today - podcast.KEEP_DAYS:
            out.append(ep)
    return out


def make(gh: GitHub, rows: list[dict], eps: list[dict], owner: str, site: str) -> None:
    nums = sorted(e["issue"] for e in eps)
    name = f"daily-gradient-podcast-{issues.slug(min(nums))}-{issues.slug(max(nums))}.zip"
    buf = io.BytesIO()
    with zipfile.ZipFile(buf, "w", zipfile.ZIP_STORED) as z:          # MP3s don't compress further
        for e in sorted(eps, key=lambda e: e["issue"]):
            z.writestr(f"{issues.slug(e['issue'])}.mp3", gh.download(e["audio"]))
            z.writestr(f"{issues.slug(e['issue'])}-script.txt", _script_txt(e))
    data = buf.getvalue()
    for a in gh.assets(RELEASE) if gh.release(RELEASE, create=True) else []:
        if a["name"] == name:              # left over from a run that stopped half-way
            gh.delete_asset(a["id"])
    asset = gh.upload(RELEASE, name, data)
    url = asset["browser_download_url"]
    size = f"{len(data) / 1e6:.0f} MB"
    body = (f"@{owner} the podcast episodes of {_label(nums)} are now older than two weeks.\n\n"
            f"**[Download the zip ({size})]({url})**\n\n"
            f"It holds each episode as an MP3 plus its script with chapter times. Once GitHub counts the download "
            f"(the next newsbot run, at most a few hours later), these episodes and the zip are deleted from GitHub "
            f"and this notice closes itself. Until then the episodes stay playable on [the site]({site}#podcasts).\n\n"
            f"_Made by the newsbot._")
    notice = gh.call("POST", "/issues", {"title": f"Podcast backup ready to download: {_label(nums)}", "body": body})
    rows.append({"name": name, "url": url, "issues": nums, "bytes": len(data), "status": "waiting",
                 "created": datetime.now(timezone.utc).isoformat(timespec="seconds"), "notice": notice["number"]})
    print(f"backup: {name} ({size}) uploaded, notice #{notice['number']} opened")


def run() -> None:
    repo, token = os.environ.get("GITHUB_REPOSITORY", ""), os.environ.get("GITHUB_TOKEN", "")
    if not (repo and token):
        print("backup: not in GitHub Actions, skipped")
        return
    gh, rows = GitHub(repo, token), _load()
    owner = os.environ.get("GITHUB_REPOSITORY_OWNER", repo.split("/")[0])
    site = f"https://{owner.lower()}.github.io/{repo.split('/')[1]}/"
    today = issues.issue_no(datetime.now(timezone.utc).isoformat())
    try:
        confirm(gh, rows)
    except Exception as exc:
        print(f"backup: download check failed: {exc}")
    try:
        eps = due(rows, today)
        if eps:
            make(gh, rows, eps, owner, site)
    except Exception as exc:
        print(f"backup: zip skipped: {exc}")
    if rows:
        _save(rows)


if __name__ == "__main__":
    run()
