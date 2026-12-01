# Contributing

Thanks for helping keep this directory useful.

## Suggest a tool

Open a [tool suggestion issue](https://github.com/laofa668/ai-tools-directory/issues/new?template=suggest-a-tool.yml) or edit `README.md` in a pull request. Please provide:

1. The official product URL and name.
2. A one-sentence, factual description of what a user can do with it.
3. The best category in the directory.
4. Your relationship to the tool (owner, employee, affiliate, user, or none).
5. A source for any specific feature claim, preferably the product's own page.

You do not need to provide traffic numbers, personal testing, or a comparison with other tools.

## Review criteria

- The URL should resolve to an actual AI product, not an affiliate landing page or redirect chain.
- The description should be specific, neutral, and supported by the official site.
- No duplicate listings, paid placement, rankings, or unsupported superlatives.
- Disclose self-submissions and other commercial relationships.
- Maintainers may edit wording, move categories, or decline unsuitable submissions.

## Corrections

For a broken link, outdated claim, or removal request, open an issue and include the relevant listing. Product owners may request factual corrections.

## Automated intake and advertising controls

Automation uses the existing English Issue form. A submission can qualify only
when all of these checks pass:

- Account is at least 90 days old; at most one automatic inclusion per account
  in a rolling seven-day period, and three total per UTC calendar day.
- The registered domain is not already listed or blocked. Subdomains, language
  pages and URL paths do not create additional listings (private hosting domains
  such as github.io are treated per tenant).
- Direct HTTPS official URLs, no referral/tracking parameters, no credentials,
  no unusual ports, no local or reserved network destinations. Redirects must
  stay on the same registered domain. Each connection pins a verified public IP.
- A recognized category, disclosed relationship, and a 35–200 character plain
  English description. Promotional wording, multiple sentences, HTML, Markdown,
  and unsupported numerical advertising claims require manual editing.
- The official page contains the tool name and supports at least 70% of the
  significant description words. This is a conservative text-overlap heuristic,
  not proof of quality, factual accuracy, or independent endorsement.

Owner submissions are allowed. Paid promotions, new accounts, nonstandard or
non-English forms, inaccessible websites and uncertain descriptions remain open
for manual review. They are not automatically rejected or commented on.
Passing these checks cannot eliminate disguised advertising. Maintainers can
remove any listing and add its domain or account to the policy's block lists.

### Preview and enable

The `enabled` flag in `.github/directory/policy.json` controls automatic writing.
With `false`, new and edited Issues produce reports without writing listings.
With `true`, eligible new and edited Issues are processed automatically.
Open **Actions → Tool intake → Run workflow**, leave **apply** unchecked, and
download the `intake-report` artifact to preview all open recommendations.
Reports identify each Issue and the reason it needs review. No Issue text is
ever executed as code or shell commands; verification does not use an LLM.

Before enabling automatic writing, review a preview and set `enabled` to `true`
via a reviewed commit.
New/edited Issues can then qualify automatically. To process existing Issues,
run the workflow with **apply** checked. The workflow creates one PR per eligible
Issue and merges only that exact commit after its own checks. Repository branch
protection is respected: required external checks or reviews may leave the PR
waiting. An edited Issue during processing also leaves its PR for manual review.

Enable **Settings → Actions → General → Workflow permissions → Allow GitHub
Actions to create and approve pull requests**. The workflow requests contents and
pull-request and Issue write permissions, but never approves its own PR. It does not need
a personal access token or the repository's Allow auto-merge feature. All checks
are run in the originating workflow instead of relying on bot-triggered PR CI.

After a successful merge, the workflow explicitly closes its source Issue. It
also reconciles previously merged receipts whose Issue was left open. No automated comments
are posted. `.github/directory/receipts.json` records the source, submitter,
disclosed relationship and inclusion time for deduplication, quotas and removal.
If a branch or PR already exists, resolve it manually before retrying that Issue.
If the policy is disabled again, subsequent intake runs return to preview mode.

Local validation:

```sh
python3 -m venv .venv
.venv/bin/pip install -r scripts/intake-requirements.txt
.venv/bin/python -m unittest discover -s scripts -p 'test_*.py' -v
gh auth status
.venv/bin/python scripts/tool_intake.py --repo laofa668/ai-tools-directory
```

The local command above is read-only. Add `--issue NUMBER` to preview one Issue.
Only `--apply`, combined with the enabled policy, permits repository writes.
Keep all runtime artifacts outside tracked files or in ignored intake-report.json.

### Approve a recommendation that needs review

1. Review the linked official product page and the intended neutral description.
2. Open the Issue, use the gear next to **Labels**, and select **approved**.
3. Open **Actions → Tool intake** to see the result in the run summary. A successful
   merge adds the listing and closes the Issue. A failed check leaves it open.

Only a person with repository write/maintain/admin access can grant approval.
The label event is verified against GitHub's collaborator permissions and the
current Issue body. Merely retaining an old label while editing the submission
does not grant approval to new contents. Remove and reapply the label after review.

For the ten recommendations reviewed during initial setup, neutral descriptions
are stored in `.github/directory/reviewed-entries.json`, bound to each original
Issue body's SHA-256. This includes corrected System One API and Artgen copy.
These records are prepared descriptions, not approvals: the maintainer must still
apply the label. If a submission changes, update its reviewed record before
approving it. For new recommendations without a prepared record, the Issue must
use the standard form with a short neutral English description.

Maintainer approval replaces the automated account-age, relationship-type and
website text-overlap decisions. It retains URL syntax and public-DNS checks,
block lists, domain deduplication, plain-text/advertising checks, the rolling
account-frequency limit, and the three-listings-per-UTC-day limit. Approval is
recorded with the approver and body digest in the listing receipt. If a quota is
reached, keep **approved** selected: remaining approvals are retried daily at
00:20 UTC (08:20 Asia/Shanghai), subject to GitHub scheduling delays. The workflow
also reconciles all approvals after an Issue-triggered run, so bulk labeling does
not lose approvals when GitHub replaces a pending concurrency run. Manual
**Run workflow → approved_queue=true → apply=true** drains the same queue.
Authorization is recovered from the durable Issue label-event history and the
actor's current write permission. Queued standard forms must not have been
edited since the approval; curated entries must match their reviewed body hash.
A label alone does not guarantee inclusion: hard checks and quotas still apply.

The automated agent never applies **approved** on behalf of the maintainer.
