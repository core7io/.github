import json
import unittest
from pathlib import Path
import sys

sys.path.insert(0, str(Path(__file__).parent))
import policy

SHA, HEAD, TREE = "a" * 40, "b" * 40, "t" * 40


class Fake:
    """Answers the paths a case sets up, and fails on any other."""

    def __init__(self, **answers):
        self.answers = {k.replace("__", "/"): v for k, v in answers.items()}

    def get(self, path):
        for start, answer in self.answers.items():
            if path.startswith(start):
                return answer
        raise AssertionError(f"unexpected request: {path}")

    pages = get


def files(*names):
    return [{"filename": n} for n in names]


def pull(draft=False, base="main", count=1):
    return {
        "repository": {"default_branch": "main"},
        "pull_request": {"number": 7, "draft": draft, "base": {"ref": base}, "changed_files": count},
    }


def push(before="c" * 40, **extra):
    return {"repository": {"default_branch": "main"}, "ref": "refs/heads/main", "before": before, **extra}


def check(conclusion, at="2026-01-01T00:00:00Z", name="Gate", app="github-actions", status="completed"):
    return {"name": name, "app": {"slug": app}, "status": status, "conclusion": conclusion, "completed_at": at}


def merged(changed=("src/a.ts",), head_tree=TREE, checks=(check("success"),), merged_at="2026-01-01"):
    api = Fake()
    api.answers = {
        "compare/": {"files": files(*changed)},
        f"git/commits/{SHA}": {"tree": {"sha": TREE}},
        f"git/commits/{HEAD}": {"tree": {"sha": head_tree}},
        f"commits/{SHA}/pulls": [{"number": 7, "merged_at": merged_at, "head": {"sha": HEAD}}],
        f"commits/{HEAD}/check-runs": {"check_runs": list(checks)},
    }
    return api


class Docs(unittest.TestCase):
    def test_defaults(self):
        for path in ("README.md", "a/b/README.md", "VISION.md", "docs/a/b.png", ".agents/skills/x/run.py"):
            self.assertTrue(policy.is_doc(path), path)
        for path in ("packages/archive/FORMAT.md", "guidance/agents.md", "src/docs/a.ts", "README.md.ts", "src/xAGENTS.md", ".github/workflows/ci.yml"):
            self.assertFalse(policy.is_doc(path), path)

    def test_a_repository_adds_and_removes_patterns(self):
        extra = "\n# notes\ndevelopment/**\n!docs/api/**\ndocs/api/intro.md"
        self.assertTrue(policy.is_doc("development/a/b.txt", extra))
        self.assertFalse(policy.is_doc("docs/api/schema.md", extra))
        self.assertTrue(policy.is_doc("docs/api/intro.md", extra))

    def test_a_rename_counts_at_both_paths(self):
        moved = [{"filename": "docs/a.md", "previous_filename": "src/a.ts"}]
        self.assertFalse(policy.docs_only(moved, 300))

    def test_an_empty_or_cut_off_list_is_not_docs_only(self):
        self.assertFalse(policy.docs_only([], 300))
        self.assertFalse(policy.docs_only(files(*["docs/a.md"] * 300), 300))


class PullRequests(unittest.TestCase):
    def case(self, event, *names, docs=""):
        run, _, name = policy.select("pull_request", event, SHA, Fake(pulls__7__files=files(*names)), docs)
        return run, name

    def test_docs_pass_without_tests(self):
        self.assertEqual(self.case(pull(), "docs/a.md", "README.md"), (False, "Gate"))

    def test_code_runs(self):
        self.assertEqual(self.case(pull(), "docs/a.md", "src/a.ts"), (True, "Gate"))
        self.assertEqual(self.case(pull(count=3000)), (True, "Gate"))

    def test_untested_changes_never_report_a_gate(self):
        self.assertEqual(self.case(pull(draft=True), "src/a.ts"), (False, "Draft, not tested"))
        self.assertEqual(self.case(pull(base="feat/shared"), "src/a.ts"), (False, "Not tested on its own"))


class Pushes(unittest.TestCase):
    def runs(self, api, event=None):
        return policy.select("push", event or push(), SHA, api)[0]

    def test_code_that_passed_is_not_tested_again(self):
        self.assertFalse(self.runs(merged()))

    def test_anything_less_certain_is_tested(self):
        cases = {
            "main moved on": merged(head_tree="other"),
            "not merged": merged(merged_at=None),
            "failed": merged(checks=[check("failure")]),
            "skipped": merged(checks=[check("skipped")]),
            "never tested": merged(checks=[check("success", name="Draft, not tested")]),
            "still running": merged(checks=[check(None, status="in_progress")]),
            "another app": merged(checks=[check("success", app="other")]),
            "failed on a rerun": merged(checks=[check("success"), check("failure", "2026-01-02T00:00:00Z")]),
        }
        for name, api in cases.items():
            with self.subTest(name):
                self.assertTrue(self.runs(api))

    def test_docs(self):
        self.assertFalse(self.runs(merged(changed=["docs/a.md"], checks=[])))
        for event in (push(before="0" * 40), push(forced=True)):
            self.assertTrue(self.runs(merged(changed=["docs/a.md"], checks=[]), event))

    def test_a_manual_run_always_tests(self):
        self.assertTrue(policy.select("workflow_dispatch", push(), SHA, Fake())[0])


class Gate(unittest.TestCase):
    def problems(self, run, result="success", **jobs):
        needs = {"select": {"result": result, "outputs": {"run": run} if run else {}}}
        needs |= {name: {"result": r, "outputs": {}} for name, r in jobs.items()}
        return policy.gate(json.loads(json.dumps(needs)), "select")

    def test_results(self):
        self.assertEqual(self.problems("true", verify="success", e2e="success"), [])
        self.assertEqual(self.problems("false", verify="skipped", e2e="skipped"), [])
        self.assertEqual(self.problems(None, "failure", verify="success"), [])
        self.assertEqual(self.problems("true", verify="failure", e2e="success"), ["verify: failure"])
        self.assertEqual(self.problems("true", verify="skipped"), ["verify: skipped"])
        self.assertEqual(self.problems("true", verify="cancelled"), ["verify: cancelled"])
        self.assertEqual(self.problems(None, "failure", verify="skipped"), ["verify: skipped"])


if __name__ == "__main__":
    unittest.main()
