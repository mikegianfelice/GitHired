/**
 * Smoke tests for the ChatGPT-case suite + eval-only prototypes.
 * Does not touch holdout fixtures or production scoring semantics beyond
 * the live bundle already covered in match_contextual.test.js.
 */
import assert from "node:assert/strict";
import { spawnSync } from "node:child_process";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import { seniorityFromTitle } from "./prototypes.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));

test("suite fixtures exist and labels cover every suite job", () => {
  const snap = JSON.parse(readFileSync(join(__dirname, "suite_snapshot.json"), "utf8"));
  const labels = JSON.parse(readFileSync(join(__dirname, "suite_labels.json"), "utf8"));
  const personas = JSON.parse(readFileSync(join(__dirname, "suite_personas.json"), "utf8"));
  assert.ok(snap.jobs.length >= 15);
  assert.ok(personas.personas.some((p) => p.id === labels.persona_id));
  const labeled = new Set(labels.labels.map((l) => l.job_id));
  for (const j of snap.jobs) {
    assert.ok(labeled.has(j.id), `missing label for ${j.id} ${j.company}`);
    assert.ok(labels.labels.find((l) => l.job_id === j.id)?.justification);
  }
  assert.equal(labels.labels.find((l) => l.job_id === "40a2642d8ef93bb9")?.relevance, 0);
  assert.equal(labels.labels.find((l) => l.job_id === "99a4e275af239ea4")?.relevance, 3);
});

test("seniorityFromTitle recognizes numbered levels and manager vs principal", () => {
  assert.equal(seniorityFromTitle("Software Engineer I, Backend"), "junior");
  assert.equal(seniorityFromTitle("Senior Software Engineer II, Applied AI"), "senior");
  assert.equal(seniorityFromTitle("Principal Software Engineer, Product Engineering"), "principal");
  assert.equal(seniorityFromTitle("Engineering Manager, AI Engineering"), "lead");
  assert.equal(seniorityFromTitle("Staff Infrastructure Engineer"), "staff");
});

test("run_suite.mjs exits 0 and writes study artifacts", () => {
  const root = join(__dirname, "../../..");
  const run = spawnSync("node", ["test/eval/chatgpt_cases/run_suite.mjs"], {
    cwd: root,
    encoding: "utf8",
    timeout: 120_000,
  });
  if (run.status !== 0) {
    console.error(run.stdout);
    console.error(run.stderr);
  }
  assert.equal(run.status, 0);
  const report = JSON.parse(
    readFileSync(join(__dirname, "../studies/chatgpt_case_regression.json"), "utf8"),
  );
  assert.equal(report.reproduction.exact_chatgpt_args_reconstructed, false);
  assert.ok(report.suite_metrics.contextual);
  assert.ok(report.suite_metrics.eval_proto_combined);
  assert.ok(report.holdout_check.note.includes("Non-tuning"));
});
