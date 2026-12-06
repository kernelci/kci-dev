+++
title = 'gate'
date = 2026-12-06T00:00:00Z
description = 'Apply a CI policy to KernelCI build, boot, and test comparisons.'
+++

`kci-dev results gate` compares the build, boot, and test results of two
checkouts and returns an exit status for use in release scripts or CI jobs.
By default, it fails when the comparison contains a regression. Use
`--fail-on` to choose which report categories fail the gate.

The command reads existing Dashboard results. It does not submit tests or
wait for running jobs. The public Dashboard requires no configuration file
or KernelCI authorization token.

## Quick start

Check the latest two checkouts available in the Dashboard for a tree and
branch:

```sh
kci-dev results gate \
  --giturl https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git \
  --branch master
```

The newest checkout is the candidate (`HEAD`); the preceding entry in the
Dashboard's checkout history is the baseline (`BASE`). These are available
tested revisions, which need not be adjacent Git commits. Fewer than two
history entries causes exit status 2.

For a specific release comparison, supply both commit hashes:

```sh
kci-dev results gate \
  --giturl https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git \
  --branch linux-6.12.y \
  --base "$BASE_COMMIT" --head "$HEAD_COMMIT"
```

Set `BASE_COMMIT` and `HEAD_COMMIT` to full commit hashes with results for
that repository, branch, and origin. They are shell variables in this
example, not settings read by kci-dev. Use
[`results summary --history`](../results/#history) to find available
checkouts. Supply both `--base` and `--head`, or omit both; providing only
one is a usage error. Explicit commits select the result sets, while tree
history can also influence their classification as described below.

## Options

| Option | Meaning | Default |
| --- | --- | --- |
| `--giturl URL` | Full Git repository URL as recorded in the Dashboard. | Required |
| `--branch BRANCH` | Branch to query. | Required |
| `--origin ORIGIN` | KCIDB origin to query. | `maestro` |
| `--base COMMIT` | Baseline commit hash; requires `--head`. | Previous checkout in history |
| `--head COMMIT` | Candidate commit hash; requires `--base`. | Latest checkout in history |
| `--fail-on CATEGORIES` | Comma-separated categories that fail the gate. | `regression` |
| `--format human\|json` | Output format. | `human` |
| `--help` | Show command help. | |

Global options go before `results`. To select the `dashboard_api` configured
for an instance, for example:

```sh
kci-dev --settings ./kci-dev.toml --instance staging results gate \
  --giturl https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git \
  --branch master
```

See [configuration](../config_file/) for the `dashboard_api` setting. The
instance name alone does not supply a different Dashboard URL.

`gate` uses `--format json`, and does not accept `--json`, `--latest`,
`--commit`, `--git-folder`, `--arch`, `--filter`, or `--include-issues`.

## Choosing a policy

Category names are case-sensitive. Separate them with commas; surrounding
whitespace, empty entries, and duplicate names are ignored. Unknown names
are usage errors. Supplying `--fail-on` replaces the default policy, so keep
`regression` in the list if regressions should still fail the gate.

| Category | Classification |
| --- | --- |
| `regression` | Candidate is `FAIL` or `ERROR`, and the baseline is `PASS` or tree history marks the identity as a possible regression. |
| `fixed` | Candidate is `PASS`, and the baseline is `FAIL` or `ERROR` or tree history marks the identity as a fixed regression. |
| `unstable` | Tree history marks the identity as unstable, or the status changes without matching a regression, fix, or persistent failure. |
| `persistent_fail` | Both revisions have `FAIL` or `ERROR`, without an overriding history classification. |
| `new` | An execution is present only in the candidate, regardless of its status. |
| `missing` | An execution is present only in the baseline, regardless of its status. |

Results are matched separately for builds, boots, and tests by origin,
platform, architecture, compiler, configuration, and test path. Duplicate
executions are preserved and paired in status/ID order; unmatched
occurrences become `new` or `missing`.

Classification checks `new` and `missing` first. For paired results, a
history-based `unstable` classification takes precedence, followed by
`regression`, `fixed`, `persistent_fail`, and other status changes.
Unchanged results without a category, such as ordinary `PASS` to `PASS`
pairs, are omitted from the report counts and items.

Tree history comes from the tree-report endpoint for the repository and
branch; it is not pinned to `--head`. When comparing older revisions, review
the statuses in each item alongside its category. If tree history cannot be
retrieved, the command still reports the direct comparison, marks it
incomplete, and exits with status 2.

For example, also fail on persistent failures and lost executions:

```sh
kci-dev results gate \
  --giturl https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git \
  --branch linux-6.12.y \
  --base "$BASE_COMMIT" --head "$HEAD_COMMIT" \
  --fail-on regression,persistent_fail,missing
```

A `new` execution can be a failure. Adding `new` to the policy rejects all
new executions, including passing ones. Similarly, adding `fixed` rejects
reported fixes. An empty policy (`--fail-on ''`) disables category-based
failures, but incomplete comparisons still exit with status 2.

## Exit status

| Status | Meaning |
| --- | --- |
| `0` | The report is not marked incomplete and none of the selected categories has a nonzero count. |
| `1` | At least one selected category has a nonzero count. |
| `2` | The comparison is incomplete, required data cannot be retrieved, or the command has invalid arguments. |

An incomplete report takes precedence over policy violations: a report with
both regressions and `incomplete: true` returns 2, not 1.

A successful gate means the selected policy passed for the available data.
It does not mean every test passed or all expected jobs ran. `missing` is a
comparison category and does not itself set `incomplete`. Successful API
responses with empty result lists can produce zero counts and exit status
0. Check expected coverage and job completion before relying on the gate
for a release decision.

## Output

Human output contains one count per category. For example:

```text
regression: 1
fixed: 0
unstable: 0
persistent_fail: 0
new: 0
missing: 0
```

Use `--format json` for a report with individual executions. The following
is an illustrative report for a single regression; `BASE`, `HEAD`, and the
result IDs are placeholders:

```json
{
  "base": "BASE",
  "head": "HEAD",
  "counts": {
    "regression": 1,
    "fixed": 0,
    "unstable": 0,
    "persistent_fail": 0,
    "new": 0,
    "missing": 0
  },
  "incomplete": false,
  "items": [
    {
      "category": "regression",
      "identity": {
        "kind": "test",
        "origin": "maestro",
        "platform": "qemu",
        "architecture": "arm64",
        "compiler": "gcc-14",
        "config": "defconfig",
        "path": "suite.case"
      },
      "occurrence": 0,
      "base_status": "PASS",
      "head_status": "FAIL",
      "base_id": "maestro:base-test",
      "head_id": "maestro:head-test",
      "known_issues": []
    }
  ]
}
```

`occurrence` is the zero-based index of a paired or unmatched execution
within an identity. An absent side has a `null` ID and status. Counts cover
categorized executions, not every execution in either checkout.

The gate does not fetch known issues, so `known_issues` is empty and known
failures are not exempted. To investigate issue associations, run
[`results compare`](../results/#compare) with `--include-issues` and the
same two commits.

When a handled data-fetch failure prevents a report, JSON output contains
`error` and `incomplete` instead of the normal report fields, for example:

```json
{"error": "fewer than two checkouts are available", "incomplete": true}
```

Argument errors are printed to standard error as usage messages, even with
`--format json`. Handle the exit status as well as the JSON content.

## Using the gate in CI

Set `BASE_COMMIT` and `HEAD_COMMIT` to the revisions to compare. This shell
example saves the report and preserves the gate's exit status, including
when the surrounding script uses `set -e`:

```sh
gate_status=0
kci-dev results gate \
  --giturl https://git.kernel.org/pub/scm/linux/kernel/git/stable/linux.git \
  --branch linux-6.12.y \
  --base "$BASE_COMMIT" --head "$HEAD_COMMIT" \
  --fail-on regression,persistent_fail,missing \
  --format json > gate-report.json || gate_status=$?

case "$gate_status" in
  0) printf '%s\n' 'Gate passed' ;;
  1) printf '%s\n' 'Gate policy failed; inspect gate-report.json' >&2 ;;
  2) printf '%s\n' 'Gate incomplete or invalid arguments; inspect the report and stderr' >&2 ;;
  *) printf 'Gate command failed with status %s\n' "$gate_status" >&2 ;;
esac
exit "$gate_status"
```

Configure CI to retain the report even when the step fails. Re-run the gate
after resolving request errors or after expected results have reached the
Dashboard; the gate itself does not poll for completion.
