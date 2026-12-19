const assert = require("node:assert/strict");
const { test } = require("node:test");
const check = require("../.github/scripts/check-merged-pr.cjs");

function fixture(pages, details) {
  let calls = 0;
  const outputs = [];
  const waits = [];
  const github = {
    rest: {
      repos: { listPullRequestsAssociatedWithCommit: () => {} },
      pulls: {
        get: async ({ pull_number }) => ({ data: details[pull_number] }),
      },
    },
    paginate: async (_method, params) => {
      assert.equal(params.commit_sha, "merge-sha");
      assert.equal(params.per_page, 100);
      return pages[Math.min(calls++, pages.length - 1)];
    },
  };
  const context = { repo: { owner: "owner", repo: "repo" }, sha: "merge-sha" };
  const core = {
    info: () => {},
    notice: () => {},
    setOutput: (name, value) => outputs.push([name, value]),
  };
  return {
    github, context, core, outputs, waits,
    wait: async (ms) => waits.push(ms),
    calls: () => calls,
  };
}

test("accepts only a pull request merged into main at the pushed commit", async () => {
  const candidate = { number: 12, merged_at: "now", base: { ref: "main" } };
  const f = fixture([[candidate]], {
    12: { ...candidate, merge_commit_sha: "merge-sha" },
  });
  await check(f);
  assert.deepEqual(f.outputs, [["merged", "true"]]);
  assert.equal(f.calls(), 1);
  assert.deepEqual(f.waits, []);
});

test("skips direct pushes and pull requests merged at another commit or branch", async () => {
  const candidate = { number: 13, merged_at: "now", base: { ref: "main" } };
  const otherBranch = { number: 14, merged_at: "now", base: { ref: "dev" } };
  for (const [pages, details] of [
    [[[]], {}],
    [[[candidate, otherBranch]], {
      13: { ...candidate, merge_commit_sha: "other-sha" },
      14: { ...otherBranch, merge_commit_sha: "merge-sha" },
    }],
  ]) {
    const f = fixture(pages, details);
    await check(f);
    assert.deepEqual(f.outputs, [["merged", "false"]]);
    assert.equal(f.calls(), 5);
    assert.deepEqual(f.waits, [5000, 5000, 5000, 5000]);
  }
});

test("retries until GitHub exposes the merged pull request", async () => {
  const candidate = { number: 15, merged_at: "now", base: { ref: "main" } };
  const f = fixture([[], [candidate]], {
    15: { ...candidate, merge_commit_sha: "merge-sha" },
  });
  await check(f);
  assert.deepEqual(f.outputs, [["merged", "true"]]);
  assert.equal(f.calls(), 2);
  assert.deepEqual(f.waits, [5000]);
});

test("propagates GitHub API errors instead of treating them as direct pushes", async () => {
  const f = fixture([[]], {});
  f.github.paginate = async () => { throw new Error("API unavailable"); };
  await assert.rejects(check(f), /API unavailable/);
  assert.deepEqual(f.outputs, []);
});
