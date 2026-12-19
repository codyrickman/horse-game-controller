module.exports = async function checkMergedPullRequest({ github, context, core, wait }) {
  const { owner, repo } = context.repo;
  const pause = wait || ((ms) => new Promise((resolve) => setTimeout(resolve, ms)));

  for (let attempt = 0; attempt < 5; attempt++) {
    const pulls = await github.paginate(github.rest.repos.listPullRequestsAssociatedWithCommit, {
      owner, repo, commit_sha: context.sha, per_page: 100,
    });
    for (const candidate of pulls) {
      if (!candidate.merged_at || candidate.base.ref !== "main") continue;
      const { data: pull } = await github.rest.pulls.get({
        owner, repo, pull_number: candidate.number,
      });
      if (pull.merged_at && pull.base.ref === "main" && pull.merge_commit_sha === context.sha) {
        core.info(`Commit ${context.sha} merged pull request #${pull.number}.`);
        core.setOutput("merged", "true");
        return;
      }
    }
    if (attempt < 4) await pause(5000);
  }

  core.notice(`No pull request merged into main at ${context.sha}; skipping release.`);
  core.setOutput("merged", "false");
};
