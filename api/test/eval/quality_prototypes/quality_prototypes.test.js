/**
 * Smoke tests for eval-only quality prototypes. No git history required.
 */
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { dirname, join } from "node:path";
import { test } from "node:test";
import { fileURLToPath } from "node:url";
import {
  inferSeniorityFromYears,
  protoDesaturate,
  protoDomainCareer,
  protoSeniorityCalibrated,
} from "./prototypes.mjs";

const __dirname = dirname(fileURLToPath(import.meta.url));

test("inferSeniorityFromYears mirrors legacy bands", () => {
  assert.equal(inferSeniorityFromYears(0), "junior");
  assert.equal(inferSeniorityFromYears(1), "junior");
  assert.equal(inferSeniorityFromYears(4), "mid");
  assert.equal(inferSeniorityFromYears(5), "senior");
});

test("suite fixtures are present and labels justified", () => {
  const snap = JSON.parse(readFileSync(join(__dirname, "suite_snapshot.json"), "utf8"));
  const labels = JSON.parse(readFileSync(join(__dirname, "suite_labels.json"), "utf8"));
  const personas = JSON.parse(readFileSync(join(__dirname, "mock_personas.json"), "utf8"));
  assert.ok(snap.jobs.length >= 20);
  assert.ok(personas.personas.length >= 4);
  assert.ok(labels.labels.every((l) => l.justification || l.notes));
});

test("seniority calibrated demotes senior titles for junior profile", () => {
  const profile = { seniority: "junior", years_experience: 0 };
  const jobById = {
    a: { id: "a", title: "Senior Software Engineer", seniority: "senior" },
    b: { id: "b", title: "Junior Software Engineer", seniority: "junior" },
  };
  const matches = [
    {
      id: "a",
      title: jobById.a.title,
      company: "X",
      match_score: 80,
      score_breakdown: {
        responsibility: 0.7,
        demonstrated_experience: 0.7,
        technical: 0.7,
        seniority: 0.9,
        career_direction: 0.55,
        compensation: 0.6,
        work_arrangement: 1,
      },
    },
    {
      id: "b",
      title: jobById.b.title,
      company: "Y",
      match_score: 70,
      score_breakdown: {
        responsibility: 0.7,
        demonstrated_experience: 0.7,
        technical: 0.7,
        seniority: 0.5,
        career_direction: 0.55,
        compensation: 0.6,
        work_arrangement: 1,
      },
    },
  ];
  const out = protoSeniorityCalibrated(matches, jobById, profile, 25);
  assert.ok(out[0].id === "b", `expected junior first, got ${out.map((m) => m.id)}`);
});

test("domain career demotes not-LLM hits; desaturate caps unspecified tech", () => {
  const profile = {
    career_direction: "Backend work; not LLM",
    capability_domains: ["security"],
  };
  const jobById = {
    wrap: {
      id: "wrap",
      title: "Applied AI Engineer",
      technologies: ["LLM", "Python"],
      description_excerpt: "Build LLM agents",
    },
    sec: {
      id: "sec",
      title: "Security Software Engineer",
      technologies: ["Python"],
      description_excerpt: "Application security",
    },
  };
  const matches = [
    {
      id: "wrap",
      title: jobById.wrap.title,
      company: "W",
      match_score: 90,
      score_breakdown: {
        responsibility: 0.9,
        demonstrated_experience: 0.72,
        technical: 1,
        seniority: 1,
        career_direction: 0.8,
        compensation: 0.6,
        work_arrangement: 1,
      },
      evidence: { unknown: ["required_tech_unspecified", "experience_requirement_unknown"] },
    },
    {
      id: "sec",
      title: jobById.sec.title,
      company: "S",
      match_score: 75,
      score_breakdown: {
        responsibility: 0.6,
        demonstrated_experience: 0.72,
        technical: 0.5,
        seniority: 1,
        career_direction: 0.5,
        compensation: 0.6,
        work_arrangement: 1,
      },
      evidence: { unknown: [] },
    },
  ];
  const dom = protoDomainCareer(matches, jobById, profile, 25);
  const wrapOut = dom.find((m) => m.id === "wrap");
  const secOut = dom.find((m) => m.id === "sec");
  assert.ok(wrapOut.score_breakdown.neg_career_hit, "expected not-LLM demotion flag on Wrapbook-like row");
  assert.ok(
    wrapOut.score_breakdown.career_direction < matches[0].score_breakdown.career_direction,
    "career_direction should drop on negative hit",
  );
  assert.ok(secOut.score_breakdown.domain_hit_n >= 1, "security domain should hit Security title");
  // Demotion is intentionally modest — may not always reorder saturated tops (see study).
  const des = protoDesaturate(matches, profile, 25);
  assert.ok(des.find((m) => m.id === "wrap").score_breakdown.technical <= 0.78);
});
