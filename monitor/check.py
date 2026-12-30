"""Check the dashboard, repair what can be repaired, and record what stays broken.

Plain Python with no dependencies and no AI. Rules and responses are explained in RUNBOOK.md.

    python monitor/check.py              check, repair, open and close incident issues
    python monitor/check.py --dry-run    check only, print the report, change nothing

Needs GITHUB_TOKEN (Actions: write, Issues: write); --dry-run works without one on a public repo.
"""
import json
import os
import sys
import time
import urllib.error
import urllib.request
from datetime import datetime, timedelta, timezone

REPO = os.environ.get("GITHUB_REPOSITORY", "arsinghani/Market-sentiment-dash")
SITE_DATA = "https://arsinghani.github.io/Market-sentiment-dash/data.json"
QUOTES = "https://market-sentiment-dash.arsinghani.workers.dev/"
WORKFLOW = "update.yml"
LABEL = "dashboard-incident"
BOT = "github-actions[bot]"

FAILED = {"failure", "timed_out", "startup_failure"}
MAX_FAILURES = 3        # failed refreshes in a row before it counts as an incident
BACKOFF_MIN = 15        # minutes between further tries once MAX_FAILURES is reached
MAX_GAP_MIN = 60        # longest acceptable time between refreshes
GAP_LOOKBACK_H = 3
FEED_GRACE_MIN = 10     # a data feed may be down this long (about 3 refreshes) before it counts
PUBLISH_LAG_MIN = 20    # GitHub Pages can serve a cached copy for about 10 minutes
MIN_QUOTES = 4          # of the 6 symbols the quote relay returns

TITLES = {
    "refresh_failing": "The refresh job keeps failing",
    "refresh_gaps": "The refresh is not running often enough",
    "site_down": "The dashboard page cannot be loaded",
    "page_behind": "Refreshes succeed but the page is not changing",
    "feeds_down": "One or more data feeds have stopped working",
    "quotes_down": "The 30-second quote relay is not working",
}
UNKNOWN = "unknown"     # could not be checked, so leave any open incident alone


# ---------- when refreshes are due (keep in sync with the schedule in update.yml) ----------
def week_window(now):
    """The refresh week: Sunday 22:00 UTC to Friday 22:00 UTC."""
    days_since_sunday = (now.weekday() + 1) % 7
    start = (now - timedelta(days=days_since_sunday)).replace(hour=22, minute=0, second=0, microsecond=0)
    if start > now:
        start -= timedelta(days=7)
    return start, start + timedelta(days=5)


def target_minutes(now):
    """Minutes between refreshes at this time, or None outside the refresh week."""
    if now >= week_window(now)[1]:
        return None
    return 5 if 8 <= now.hour < 22 else 15


# ---------- diagnosis: facts in, problems and next step out ----------
def ts(s):
    return datetime.fromisoformat(s.replace("Z", "+00:00"))


def minutes(delta):
    return delta.total_seconds() / 60


def diagnose(now, runs, live, quotes):
    """runs: refresh runs on main, newest first. live / quotes: parsed JSON, or None if unreachable.

    Returns (problems, refresh_reason). A problem is None when healthy, UNKNOWN, or a dict of evidence.
    """
    target = target_minutes(now)
    done = [r for r in runs if r["status"] == "completed" and r["conclusion"] in FAILED | {"success"}]
    good = [r for r in done if r["conclusion"] == "success"]
    active = any(r["status"] != "completed" and minutes(now - ts(r["created_at"])) < 15 for r in runs)
    failures = next((i for i, r in enumerate(done) if r["conclusion"] == "success"), len(done))
    problems = {}

    problems["refresh_failing"] = {
        "failures_in_a_row": failures,
        "last_success": good[0]["created_at"] if good else None,
        "failed_run": done[0]["html_url"],
        "failed_run_id": done[0]["id"],
    } if failures >= MAX_FAILURES else None

    if target is None:
        problems["refresh_gaps"] = UNKNOWN
    else:
        since = max(now - timedelta(hours=GAP_LOOKBACK_H), week_window(now)[0])
        times = sorted([t for t in (ts(r["created_at"]) for r in done) if t > since] + [since, now])
        gap = max(minutes(b - a) for a, b in zip(times, times[1:]))
        problems["refresh_gaps"] = {
            "longest_gap_minutes": round(gap),
            "expected_minutes": target,
            "refreshes_in_period": len(times) - 2,
            "period_start": since.isoformat(),
        } if gap > MAX_GAP_MIN else None

    if live is None:
        problems["site_down"] = {"url": SITE_DATA}
        problems["page_behind"] = problems["feeds_down"] = UNKNOWN
    else:
        problems["site_down"] = None
        settled = next((r for r in good if minutes(now - ts(r["created_at"])) > PUBLISH_LAG_MIN), None)
        updated = datetime.fromtimestamp(live["updated"], timezone.utc)
        problems["page_behind"] = {
            "page_updated": updated.isoformat(),
            "newer_successful_run": settled["html_url"],
        } if settled and updated < ts(settled["created_at"]) else None
        down = {name: datetime.fromtimestamp(t, timezone.utc).isoformat() for name, t in live.get("failing", {}).items()
                if now.timestamp() - t > FEED_GRACE_MIN * 60}
        problems["feeds_down"] = {"feeds_failing_since": down, "errors": live.get("errors", [])} if down else None

    got = len((quotes or {}).get("q", {}))
    problems["quotes_down"] = {"url": QUOTES, "symbols_returned": got} if got < MIN_QUOTES else None

    # Next step: start a refresh when one is needed and nothing is already running.
    reason = None
    since_try = minutes(now - ts(done[0]["created_at"])) if done else float("inf")
    if active:
        pass
    elif 0 < failures < MAX_FAILURES:
        reason = f"retry after {failures} failed refresh(es)"
    elif since_try >= (BACKOFF_MIN if failures else 4):
        if failures:
            reason = "still failing, trying again after a pause"
        elif problems["site_down"] or problems["page_behind"]:
            reason = "publish the page again"
        elif target and since_try >= target - 1:
            reason = "refresh is due"
    return problems, reason


# ---------- GitHub and web access ----------
def api(method, path, body=None):
    headers = {"Accept": "application/vnd.github+json", "User-Agent": "dashboard-monitor"}
    if os.environ.get("GITHUB_TOKEN"):
        headers["Authorization"] = "Bearer " + os.environ["GITHUB_TOKEN"]
    req = urllib.request.Request(f"https://api.github.com/repos/{REPO}/{path}", method=method, headers=headers,
                                 data=json.dumps(body).encode() if body is not None else None)
    with urllib.request.urlopen(req, timeout=30) as r:
        text = r.read()
    return json.loads(text) if text else None


def get_json(url, tries=3, wait=10):
    for i in range(tries):
        try:
            req = urllib.request.Request(f"{url}?{int(time.time())}", headers={"User-Agent": "dashboard-monitor"})
            with urllib.request.urlopen(req, timeout=20) as r:
                return json.load(r)
        except (OSError, ValueError) as e:
            print(f"  {url}: {e}")
            if i < tries - 1:
                time.sleep(wait)
    return None


def failure_details(run_id):
    """Failed step names and error messages, so nobody has to open the log to triage."""
    jobs = api("GET", f"actions/runs/{run_id}/jobs")["jobs"]
    steps, errors = [], []
    for job in jobs:
        steps += [s["name"] for s in job["steps"] if s["conclusion"] == "failure"]
        errors += [a["message"].splitlines()[0][:300] for a in api("GET", f"check-runs/{job['id']}/annotations")
                   if a["annotation_level"] == "failure"]
    return {"failed_steps": steps, "error_messages": list(dict.fromkeys(errors))}


# ---------- incidents: one GitHub issue per problem ----------
def issue_body(problem, evidence, opened, action):
    record = {"schema": 1, "problem": problem, "status": "open", "opened_at": opened,
              "evidence": evidence, "last_automatic_action": action}
    return (f"{TITLES[problem]}. Automatic repair has not fixed it.\n\n"
            f"**What to do:** follow the `{problem}` section of "
            f"[monitor/RUNBOOK.md](https://github.com/{REPO}/blob/main/monitor/RUNBOOK.md#{problem}).\n\n"
            f"```json\n{json.dumps(record, indent=2)}\n```\n\n"
            "The monitor keeps this record current and closes the issue when the problem clears.")


def open_incidents():
    """Only issues the monitor wrote itself: anyone can open an issue on a public repo."""
    found = {}
    for issue in api("GET", f"issues?state=open&labels={LABEL}&per_page=100"):
        if issue["user"]["login"] == BOT:
            for p in TITLES:
                if issue["title"] == f"[dashboard] {TITLES[p]}":
                    found[p] = issue
    return found


def sync_incidents(now, problems, action):
    existing = open_incidents()
    for problem, evidence in problems.items():
        issue = existing.get(problem)
        if evidence == UNKNOWN:
            continue
        if evidence is None:
            if issue:
                api("POST", f"issues/{issue['number']}/comments", {"body": f"Recovered at {now:%Y-%m-%d %H:%M} UTC. Closing."})
                api("PATCH", f"issues/{issue['number']}", {"state": "closed", "state_reason": "completed"})
                print(f"closed #{issue['number']} {problem}")
            continue
        if problem == "refresh_failing":
            evidence = {**evidence, **failure_details(evidence["failed_run_id"])}
        if issue:
            api("PATCH", f"issues/{issue['number']}", {"body": issue_body(problem, evidence, issue["created_at"], action)})
            print(f"updated #{issue['number']} {problem}")
        else:
            new = api("POST", "issues", {"title": f"[dashboard] {TITLES[problem]}", "labels": [LABEL],
                                         "body": issue_body(problem, evidence, f"{now:%Y-%m-%dT%H:%M:%SZ}", action)})
            print(f"opened #{new['number']} {problem}")


def main():
    dry = "--dry-run" in sys.argv
    now = datetime.now(timezone.utc)
    runs = api("GET", f"actions/workflows/{WORKFLOW}/runs?branch=main&per_page=100")["workflow_runs"]
    problems, reason = diagnose(now, runs, get_json(SITE_DATA), get_json(QUOTES))
    print(json.dumps({"checked_at": now.isoformat(), "problems": problems, "start_refresh": reason}, indent=2))
    if dry:
        return
    if reason:
        api("POST", f"actions/workflows/{WORKFLOW}/dispatches", {"ref": "main"})
    sync_incidents(now, problems, f"started a refresh: {reason}" if reason else "none")


if __name__ == "__main__":
    main()
