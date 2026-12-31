/**
 * Regression tests for homepage interactions and pagination contracts.
 * Run: node --test tests/jobseek/test_public_site_interactions.js
 */
"use strict";

const { describe, it } = require("node:test");
const assert = require("node:assert/strict");
const fs = require("node:fs");
const path = require("node:path");
const { pathToFileURL } = require("node:url");

const root = path.join(__dirname, "..", "..");
const indexHtml = fs.readFileSync(path.join(root, "site", "index.html"), "utf8");
const appJs = fs.readFileSync(path.join(root, "site", "app.js"), "utf8");
const stylesCss = fs.readFileSync(path.join(root, "site", "styles.css"), "utf8");

describe("interaction markup contracts", () => {
  it("wires All Filters, For Developers, and Load More controls", () => {
    assert.match(indexHtml, /id="btn-all-filters"/);
    assert.match(indexHtml, /id="advanced-filters"/);
    assert.match(indexHtml, /id="nav-dev-toggle"/);
    assert.match(indexHtml, /id="nav-dev-menu"/);
    assert.match(indexHtml, /id="btn-load-more"/);
    assert.match(indexHtml, /Load 20 More Jobs/);
    assert.match(indexHtml, /Developer API/);
    assert.match(indexHtml, /Connect an AI Agent/);
  });

  it("uses desktop-only primary nav and mobile hamburger menu", () => {
    assert.match(indexHtml, /class="header-nav desktop-nav"/);
    assert.match(indexHtml, /id="menu-toggle"/);
    assert.match(indexHtml, /id="mobile-menu"/);
    assert.doesNotMatch(indexHtml, /mobile-quick/);
    assert.match(stylesCss, /@media \(min-width: 768px\)/);
    assert.match(stylesCss, /\.desktop-nav\s*\{[^}]*display:\s*flex\s*!important/s);
    assert.match(stylesCss, /\.menu-toggle\s*\{[^}]*display:\s*none\s*!important/s);
  });

  it("keeps Browse Jobs and Find My Matches inside the mobile menu", () => {
    const mobileSlice = indexHtml.slice(
      indexHtml.indexOf('id="mobile-menu"'),
      indexHtml.indexOf("</header>")
    );
    assert.match(mobileSlice, /data-nav="browse"/);
    assert.match(mobileSlice, /data-nav="match"/);
    assert.match(mobileSlice, /Developer API/);
  });
});

describe("app.js interaction contracts", () => {
  it("null-guards UI binding and exposes toggle helpers", () => {
    assert.match(appJs, /function on\(el, type, handler/);
    assert.match(appJs, /function bindUi\(/);
    assert.match(appJs, /toggleAdvancedFilters/);
    assert.match(appJs, /toggleDevMenu/);
    assert.match(appJs, /toggleMobileMenu/);
    assert.match(appJs, /getRenderedCardCount/);
  });

  it("batches with INITIAL/LOAD sizes of 20 and Apply label", () => {
    assert.match(appJs, /const BATCH_SIZE = 20/);
    assert.match(appJs, /const LOAD_MORE_BATCH_SIZE = 20/);
    assert.match(appJs, />Apply</);
    assert.doesNotMatch(appJs, /Apply Directly/);
  });

  it("formats friendly snapshot metadata from generated_at", () => {
    assert.match(appJs, /formatSnapshotMeta/);
    assert.match(appJs, /last updated/);
    assert.doesNotMatch(appJs, /client-side filters/);
  });
});

describe("formatSnapshotMeta behaviour", () => {
  it("renders count and local date without hardcoding today", async () => {
    const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const start = appJs.indexOf("function formatSnapshotMeta");
    const end = appJs.indexOf("function on(el, type, handler", start);
    assert.ok(start > 0 && end > start);
    // eslint-disable-next-line no-new-func
    const formatSnapshotMeta = new Function(
      "MONTHS",
      `${appJs.slice(start, end)}; return formatSnapshotMeta;`
    )(MONTHS);
    const iso = "2026-11-09T14:02:44Z";
    const d = new Date(iso);
    const expected = `358 verified jobs, last updated ${MONTHS[d.getMonth()]} ${String(d.getDate()).padStart(2, "0")}, ${d.getFullYear()}`;
    assert.equal(formatSnapshotMeta(358, iso), expected);
    assert.doesNotMatch(expected, /·/);
    assert.doesNotMatch(formatSnapshotMeta(358, iso), /Snapshot 2026-11-09T14:02:44Z/);
    assert.doesNotMatch(formatSnapshotMeta(358, iso), /client-side/);
    assert.equal(formatSnapshotMeta(0, null), "0 verified jobs");
    assert.equal(formatSnapshotMeta(12, "not-a-date"), "12 verified jobs");
  });
});

describe("averageAdvertisedSalaryCad behaviour", () => {
  function loadAverageHelpers() {
    const start = appJs.indexOf("function averageAdvertisedSalaryCad");
    const end = appJs.indexOf("function on(el, type, handler", start);
    assert.ok(start > 0 && end > start);
    const M = { DEFAULT_FX: 1.35 };
    // eslint-disable-next-line no-new-func
    return new Function(
      "M",
      `${appJs.slice(start, end)}; return { averageAdvertisedSalaryCad, formatAverageSalaryLine };`
    )(M);
  }

  it("averages CAD midpoints and converts USD with fx (and DEFAULT_FX fallback)", () => {
    const { averageAdvertisedSalaryCad, formatAverageSalaryLine } = loadAverageHelpers();
    const jobs = [
      {
        salary_available: true,
        salary_min: 100000,
        salary_max: 120000,
        salary_currency: "CAD",
      },
      {
        salary_available: true,
        salary_min: 100000,
        salary_max: 100000,
        salary_currency: "USD",
      },
      // Missing / non-qualifying rows must be skipped.
      { salary_available: false, salary_min: 200000, salary_max: 200000, salary_currency: "CAD" },
      { salary_available: true, salary_min: null, salary_max: 150000, salary_currency: "CAD" },
      { salary_available: true, salary_min: 150000, salary_max: 160000, salary_currency: "EUR" },
      { salary_available: true, salary_min: 0, salary_max: 100000, salary_currency: "CAD" },
    ];
    // Midpoints: CAD 110000; USD 100000 * 1.4 = 140000 → avg 125000
    assert.equal(averageAdvertisedSalaryCad(jobs, 1.4), 125000);
    // Invalid fx falls back to DEFAULT_FX 1.35 → USD mid 135000; avg round((110000+135000)/2)=122500
    assert.equal(averageAdvertisedSalaryCad(jobs, 0), 122500);
    assert.equal(formatAverageSalaryLine(185915), "Average Salary: $185,915");
  });

  it("returns null when no jobs qualify so the header line stays hidden", () => {
    const { averageAdvertisedSalaryCad, formatAverageSalaryLine } = loadAverageHelpers();
    assert.equal(averageAdvertisedSalaryCad([], 1.35), null);
    assert.equal(
      averageAdvertisedSalaryCad(
        [{ salary_available: true, salary_min: 100000, salary_max: 120000, salary_currency: "GBP" }],
        1.35
      ),
      null
    );
    assert.equal(formatAverageSalaryLine(null), null);
    assert.equal(formatAverageSalaryLine(0), null);
    assert.equal(formatAverageSalaryLine(Number.NaN), null);
  });

  it("puts the salary in the hero h1 as a second line above the lede", () => {
    assert.match(indexHtml, /id="hero-salary"/);
    assert.doesNotMatch(indexHtml, /id="snapshot-salary"/);
    const heroStart = indexHtml.indexOf('id="view-hero-browse"');
    const heroEnd = indexHtml.indexOf("</section>", heroStart);
    const hero = indexHtml.slice(heroStart, heroEnd);
    const h1Start = hero.indexOf("<h1");
    const h1End = hero.indexOf("</h1>") + "</h1>".length;
    const h1 = hero.slice(h1Start, h1End);
    assert.match(h1, /Find High Paying Canadian Tech Jobs/);
    assert.doesNotMatch(h1, /\./);
    assert.match(h1, /id="hero-salary"/);
    assert.match(h1, /data-state="pending"/);
    assert.match(hero, /Verified listings, no account needed/);
    assert.doesNotMatch(hero, /Verified listings, no account needed\./);
    assert.ok(h1.indexOf("hero-salary") < hero.indexOf("lede-compact"));
    assert.ok(hero.indexOf("lede-compact") < hero.indexOf("snapshot-meta"));
    assert.match(appJs, /renderAverageSalary\(jobs, fx\)/);
    assert.match(appJs, /Average Salary:/);
    assert.match(stylesCss, /\.hero-salary-amount/);
    assert.match(stylesCss, /white-space:\s*nowrap/);
    assert.match(stylesCss, /--green-deep/);
  });
});

describe("formatSalaryChip USD→CAD display", () => {
  function loadSalaryChipHelpers() {
    const start = appJs.indexOf("function roundToNearest100");
    const end = appJs.indexOf("function formatSalaryCadLabel", start);
    assert.ok(start > 0 && end > start);
    const MONTHS = ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"];
    const M = { DEFAULT_FX: 1.35 };
    // eslint-disable-next-line no-new-func
    return new Function(
      "M",
      "MONTHS",
      `${appJs.slice(start, end)}; return { formatSalaryChip, formatSalary, roundToNearest100 };`
    )(M, MONTHS);
  }

  it("converts USD bands to CAD (nearest 100) with hover title only", () => {
    const { formatSalaryChip } = loadSalaryChipHelpers();
    const chip = formatSalaryChip(
      {
        salary_available: true,
        salary_min: 340000,
        salary_max: 415000,
        salary_currency: "USD",
      },
      1.4394,
      { date: "2026-12-29", source: "bank_of_canada" }
    );
    assert.equal(chip.text, "$489,400 - $597,400 CAD");
    assert.equal(chip.note, undefined);
    assert.equal(
      chip.title,
      "Converted from USD 340,000–415,000 at 1.4394 (Bank of Canada, Dec 29, 2026)"
    );
  });

  it("formats CAD chips as $lo - $hi CAD; leaves other currencies prefixed", () => {
    const { formatSalaryChip } = loadSalaryChipHelpers();
    assert.deepEqual(
      formatSalaryChip(
        {
          salary_available: true,
          salary_min: 300000,
          salary_max: 375000,
          salary_currency: "CAD",
        },
        1.4394,
        null
      ),
      { text: "$300,000 - $375,000 CAD", title: null }
    );
    assert.deepEqual(
      formatSalaryChip(
        {
          salary_available: true,
          salary_min: 150000,
          salary_max: 150000,
          salary_currency: "CAD",
        },
        1.4394,
        null
      ),
      { text: "$150,000 CAD", title: null }
    );
    assert.deepEqual(
      formatSalaryChip(
        {
          salary_available: true,
          salary_min: 100000,
          salary_max: 100000,
          salary_currency: "EUR",
        },
        1.4394,
        null
      ),
      { text: "EUR 100,000", title: null }
    );
    // Invalid fx → DEFAULT_FX 1.35; 100000*1.35=135000
    const fallback = formatSalaryChip(
      {
        salary_available: true,
        salary_min: 100000,
        salary_max: 100000,
        salary_currency: "USD",
      },
      0,
      null
    );
    assert.equal(fallback.text, "$135,000 CAD");
    assert.equal(fallback.note, undefined);
    assert.match(fallback.title, /at 1\.3500/);
  });

  it("uses precomputed CAD band when both ends are present and consistent", () => {
    const { formatSalaryChip } = loadSalaryChipHelpers();
    const chip = formatSalaryChip(
      {
        salary_available: true,
        salary_min: 100000,
        salary_max: 200000,
        salary_currency: "USD",
        salary_min_cad: 143940,
        salary_max_cad: 287880,
      },
      1.4394,
      { date: "2026-12-29", source: "bank_of_canada" }
    );
    assert.equal(chip.text, "$143,900 - $287,900 CAD");
    assert.equal(chip.note, undefined);
    assert.match(chip.title, /Converted from USD/);
  });

  it("omits visible from-USD note and keeps browse sort/filter on CAD helpers", () => {
    assert.doesNotMatch(stylesCss, /salary-fx-note/);
    assert.doesNotMatch(appJs, /salary-fx-note/);
    assert.doesNotMatch(appJs, /note:\s*"from USD"/);
    assert.match(appJs, /formatSalaryChip\(job, fx, fxMeta\)/);
    assert.match(appJs, /Converted from \$\{original\}/);
    const matchEngine = fs.readFileSync(path.join(root, "site", "match-engine.js"), "utf8");
    assert.match(matchEngine, /function salaryMaxCad/);
    assert.match(matchEngine, /salary_max_cad/);
    assert.match(matchEngine, /cur === "USD"\) return hi \* rate/);
  });
});

describe("homepage SEO metadata", () => {
  it("uses the high-paying headline without live salary or job counts", () => {
    assert.match(indexHtml, /<title>Find High Paying Canadian Tech Jobs \| GitHired<\/title>/);
    assert.match(
      indexHtml,
      /<meta name="description" content="Verified listings from employer career pages with advertised salaries\. Browse Canadian tech jobs in your browser — no account needed\." \/>/
    );
    assert.match(
      indexHtml,
      /property="og:title" content="Find High Paying Canadian Tech Jobs \| GitHired"/
    );
    assert.match(
      indexHtml,
      /property="og:description" content="Verified listings from employer career pages with advertised salaries\. Browse Canadian tech jobs in your browser — no account needed\."/
    );
    assert.match(indexHtml, /name="twitter:title" content="Find High Paying Canadian Tech Jobs \| GitHired"/);
    assert.match(indexHtml, /name="twitter:description" content="Verified listings from employer career pages with advertised salaries/);
    assert.match(indexHtml, /property="og:image:alt" content="GitHired"/);
    assert.match(indexHtml, /name="twitter:image:alt" content="GitHired"/);
    assert.doesNotMatch(indexHtml, /Jobs Without the Noise/);
    assert.doesNotMatch(indexHtml, /\$185/);
    assert.doesNotMatch(indexHtml, /content="[^"]*\b719\b/);
  });
});

describe("asset cache busting", () => {
  it("versions CSS and JS URLs so deploys are not sticky-cached", () => {
    assert.match(indexHtml, /styles\.css\?v=/);
    assert.match(indexHtml, /app\.js\?v=/);
    assert.match(indexHtml, /skill-vocabulary\.js\?v=/);
    assert.match(indexHtml, /match-engine\.js\?v=/);
  });
});
