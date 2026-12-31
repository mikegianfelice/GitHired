#!/usr/bin/env python3
"""Generate site/skill-vocabulary.js from jobseek/data/skill_vocabulary.json.

Keeps the static website free of new runtime deps. Re-run after vocabulary edits:

    python3 tools/generate_skill_vocab_site.py
"""

from __future__ import annotations

import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VOCAB = ROOT / "jobseek" / "data" / "skill_vocabulary.json"
OUT = ROOT / "site" / "skill-vocabulary.js"


def main() -> None:
    doc = json.loads(VOCAB.read_text(encoding="utf-8"))
    skills = []
    aliases: dict[str, str] = {}
    categories: dict[str, str] = {}
    for skill in doc["skills"]:
        label = skill["canonical"]
        categories[label] = skill.get("category") or "technology"
        skills.append(
            {
                "canonical": label,
                "category": categories[label],
                "patterns": [
                    {"regex": p["regex"], "flags": p.get("flags") or ""}
                    for p in skill.get("patterns") or []
                ],
            }
        )
        forms = {label, *(skill.get("aliases") or [])}
        for form in forms:
            folded = form.casefold().replace("_", " ")
            spaced = " ".join(folded.replace("-", " ").replace("/", " ").split())
            compact = "".join(ch for ch in folded if ch not in " -/.")
            for candidate in (folded, spaced, compact):
                if candidate:
                    aliases[candidate] = label

    payload = {
        "version": doc.get("version", 1),
        "skills": skills,
        "aliases": dict(sorted(aliases.items())),
        "categories": dict(sorted(categories.items())),
        "related": doc.get("related") or {},
        "jobExpand": doc.get("job_expand") or {},
    }
    body = json.dumps(payload, indent=2)
    # JSON is a subset of JS object literals for our keys/strings.
    js = f"""/**
 * AUTO-GENERATED from jobseek/data/skill_vocabulary.json
 * Do not edit by hand — run: python3 tools/generate_skill_vocab_site.py
 */
(function (root, factory) {{
  const api = factory();
  if (typeof module === "object" && module.exports) {{
    module.exports = api;
  }}
  root.GitHiredSkillVocab = api;
}})(typeof globalThis !== "undefined" ? globalThis : this, function () {{
  "use strict";
  return {body};
}});
"""
    OUT.write_text(js, encoding="utf-8")
    print(f"wrote {OUT.relative_to(ROOT)} ({len(skills)} skills)")


if __name__ == "__main__":
    main()
