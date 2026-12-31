"""Decides whether a repository's tests need to run, and whether its gate passed.

`select` reads the GitHub event and writes run, reason and check to GITHUB_OUTPUT.
`gate` reads the results of the calling workflow's jobs. See README.md.
"""

import json
import os
import re
import sys
import urllib.error
import urllib.request

GATE = "Gate"
# Files that no test reads. A repository adds or removes patterns through `docs`.
DOCS = """
**/AGENTS.md
**/CLAUDE.md
**/README.md
*.md
LICENSE
NOTICE
docs/**
.agents/skills/**
.claude/skills/**
.agent-guidance/**
.github/ISSUE_TEMPLATE/**
.github/pull_request_template.md
"""
# GitHub lists at most this many files; past it, the list can't show a change is docs only.
MAX_PULL_FILES = 3000
MAX_COMPARE_FILES = 300


def pattern(glob):
    """GitHub's path filter syntax, for the parts these lists use: *, ** and ?."""
    out, i = "", 0
    while i < len(glob):
        if glob.startswith("**/", i):
            out, i = out + "(?:.*/)?", i + 3
        elif glob.startswith("**", i):
            out, i = out + ".*", i + 2
        elif glob[i] == "*":
            out, i = out + "[^/]*", i + 1
        elif glob[i] == "?":
            out, i = out + "[^/]", i + 1
        else:
            out, i = out + re.escape(glob[i]), i + 1
    return re.compile(out, re.S)


def is_doc(path, extra=""):
    """The last matching line decides, and a line starting with ! means "not docs"."""
    found = False
    for line in (DOCS + extra).splitlines():
        line = line.strip()
        if not line or line.startswith("#"):
            continue
        negated = line.startswith("!")
        if pattern(line.lstrip("!")).fullmatch(path):
            found = not negated
    return found


def docs_only(files, limit, extra=""):
    """Whether every changed file is documentation. A rename counts at both its paths."""
    if not files or len(files) >= limit:
        return False
    paths = [p for f in files for p in (f["filename"], f.get("previous_filename")) if p]
    return all(is_doc(p, extra) for p in paths)


def select(event_name, event, sha, api, docs=""):
    """Returns (run, reason, check): whether to test, why, and what to name the gate's check."""
    default = event["repository"]["default_branch"]
    if event_name == "pull_request":
        pull = event["pull_request"]
        # These two report under another name, so a required Gate stays missing and blocks the
        # merge. A skipped job would count as passed.
        if pull["draft"]:
            return False, "a draft; marking it ready runs the tests", "Draft, not tested"
        if pull["base"]["ref"] != default:
            return False, f"it merges into a shared branch, not {default}", "Not tested on its own"
        if pull["changed_files"] >= MAX_PULL_FILES:
            return True, "too many files to tell what changed", GATE
        files = api.pages(f"pulls/{pull['number']}/files")
        if docs_only(files, MAX_PULL_FILES, docs):
            return False, "only documentation changed", GATE
        return True, "it changes more than documentation", GATE
    if event_name == "push" and event["ref"] == f"refs/heads/{default}":
        before = event["before"]
        if before.strip("0") and not event.get("forced"):
            changed = api.get(f"compare/{before}...{sha}").get("files", [])
            if docs_only(changed, MAX_COMPARE_FILES, docs):
                return False, "only documentation changed", GATE
        tree = api.get(f"git/commits/{sha}")["tree"]["sha"]
        for pull in api.get(f"commits/{sha}/pulls"):
            head = pull["head"]["sha"]
            if not pull.get("merged_at") or api.get(f"git/commits/{head}")["tree"]["sha"] != tree:
                continue
            if passed(api, head):
                return False, f"this exact code passed in #{pull['number']}", GATE
        return True, "this code has not passed in a pull request", GATE
    return True, f"started by {event_name}", GATE


def passed(api, sha):
    """Whether the latest finished Gate check on a commit succeeded."""
    runs = api.get(f"commits/{sha}/check-runs?check_name={GATE}&per_page=100")["check_runs"]
    done = [
        r
        for r in runs
        if r["name"] == GATE and r["app"]["slug"] == "github-actions" and r["status"] == "completed"
    ]
    return bool(done) and max(done, key=lambda r: r["completed_at"])["conclusion"] == "success"


def gate(needs, selector):
    """Returns the problems that fail the gate. No problems means it passed."""
    chosen = needs[selector]
    results = {name: job["result"] for name, job in needs.items() if name != selector}
    # When the selection itself fails, every test runs and their results decide.
    expected = chosen["result"] != "success" or chosen["outputs"].get("run") != "false"
    allowed = {"success"} if expected else {"success", "skipped"}
    return [f"{name}: {result}" for name, result in results.items() if result not in allowed]


class Api:
    def __init__(self, repository, token):
        self.root = f"{os.environ.get('GITHUB_API_URL', 'https://api.github.com')}/repos/{repository}/"
        self.headers = {"Accept": "application/vnd.github+json", "Authorization": f"Bearer {token}"}

    def get(self, path):
        request = urllib.request.Request(self.root + path, headers=self.headers)
        for attempt in (1, 2, 3):
            try:
                with urllib.request.urlopen(request, timeout=20) as response:
                    return json.load(response)
            except urllib.error.HTTPError as error:
                if error.code < 500 or attempt == 3:
                    raise
            except (urllib.error.URLError, TimeoutError):
                if attempt == 3:
                    raise

    def pages(self, path):
        found, page = [], 1
        while True:
            batch = self.get(f"{path}?per_page=100&page={page}")
            found += batch
            if len(batch) < 100:
                return found
            page += 1


def main(command):
    if command == "gate":
        problems = gate(json.loads(os.environ["NEEDS"]), os.environ["SELECTOR"])
        for problem in problems:
            print(f"::error::{problem}")
        return 1 if problems else 0
    with open(os.environ["GITHUB_EVENT_PATH"], encoding="utf-8") as file:
        event = json.load(file)
    api = Api(os.environ["GITHUB_REPOSITORY"], os.environ["TOKEN"])
    run, reason, check = select(
        os.environ["GITHUB_EVENT_NAME"], event, os.environ["GITHUB_SHA"], api, os.environ["DOCS"]
    )
    line = f"{'Tests run' if run else 'No tests'}: {reason}."
    print(line)
    with open(os.environ["GITHUB_STEP_SUMMARY"], "a", encoding="utf-8") as file:
        file.write(line + "\n")
    with open(os.environ["GITHUB_OUTPUT"], "a", encoding="utf-8") as file:
        file.write(f"run={str(run).lower()}\nreason={reason}\ncheck={check}\n")
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1]))
