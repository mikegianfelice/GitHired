# Contains code copied or adapted from ai-job-search
# (https://github.com/ai-job-search-dev/ai-job-search),
# Copyright (c) 2026 Mads Lorentzen and ai-job-search contributors.
# Licensed under the MIT License. See THIRD_PARTY_NOTICES.md.
"""Pin the workflow settings zizmor checks, without needing zizmor or PyYAML.

- On workflows that run for pull requests, every `actions/checkout` sets
  `persist-credentials: false`. Otherwise the job token stays in `.git/config`
  for every later step, including the CLI code a pull request brings
  (`artipacked`).
- Deploy-only workflows (no `pull_request:` trigger) are exempt: forcing
  `persist-credentials: false` there is a workflow-config change and can
  interfere with deploy steps that need the checkout token.
- A matrix value that comes from repository content - `cli-checks` discovers
  `matrix.tool` from directory names, which a pull request controls - never
  appears expanded inside a `run:` script (`template-injection`).
"""
import unittest
from pathlib import Path

WORKFLOWS = sorted((Path(__file__).resolve().parent.parent / ".github" / "workflows").glob("*.yml"))


def indent(line: str) -> int:
    return len(line) - len(line.lstrip())


def key_indent(line: str) -> int:
    """Column of a step's keys: two past the dash on a `- key:` line."""
    return indent(line) + (2 if line.lstrip().startswith("- ") else 0)


def _runs_on_pull_request(text: str) -> bool:
    """True when the workflow YAML has a top-level pull_request trigger."""
    # Match `pull_request:` as a key (not a comment). Indent may vary under `on:`.
    for line in text.splitlines():
        stripped = line.strip()
        if stripped.startswith("#"):
            continue
        if stripped == "pull_request:" or stripped.startswith("pull_request:"):
            return True
        if stripped.startswith("- pull_request"):
            return True
    return False


class WorkflowHardeningTests(unittest.TestCase):
    def test_workflows_found(self):
        self.assertTrue(WORKFLOWS)

    def test_every_checkout_drops_its_credentials(self):
        for path in WORKFLOWS:
            text = path.read_text(encoding="utf-8")
            if not _runs_on_pull_request(text):
                continue
            lines = text.splitlines()
            for i, line in enumerate(lines):
                if "uses: actions/checkout@" not in line:
                    continue
                keys = key_indent(line)
                block = []
                for following in lines[i + 1 :]:
                    if following.strip() and indent(following) < keys:
                        break
                    block.append(following.strip())
                with self.subTest(workflow=path.name, line=i + 1):
                    self.assertIn("persist-credentials: false", block)

    def test_discovered_matrix_values_stay_out_of_run_scripts(self):
        for path in WORKFLOWS:
            lines = path.read_text(encoding="utf-8").splitlines()
            run_keys = None  # indent of the active `run:` key, None outside one
            for i, line in enumerate(lines, 1):
                if run_keys is not None and line.strip() and indent(line) <= run_keys:
                    run_keys = None
                stripped = line.strip()
                if run_keys is None and stripped.startswith(("run:", "- run:")):
                    run_keys = key_indent(line)
                    script = stripped.split("run:", 1)[1]
                else:
                    script = line if run_keys is not None else ""
                with self.subTest(workflow=path.name, line=i):
                    self.assertNotIn("${{ matrix.tool }}", script)

if __name__ == "__main__":
    unittest.main()
