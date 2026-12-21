+++
title = 'results'
date = 2024-12-10T07:07:07+01:00
description = 'Fetch results from the KernelCI ecosystem.'
+++

## Regression comparison and CI gates

```shell
kci-dev results compare --giturl URL --branch BRANCH --format json
kci-dev results compare --giturl URL --branch BRANCH --format json BASE HEAD
kci-dev results gate --giturl URL --branch BRANCH --base BASE --head HEAD \
  --fail-on regression --format json
kci-dev results compare --giturl URL --branch BRANCH --include-issues BASE HEAD
```

Reports classify executions as `regression`, `fixed`, `unstable`,
`persistent_fail`, `new`, or `missing`, while preserving duplicates. Identity
includes origin, platform, architecture, compiler, configuration, and path.
Exit status is 0 without a policy violation, 1 for a policy violation, and 2
when the comparison is incomplete or command arguments are invalid.

See the [gate command guide](../gate/) for policies, exit statuses, JSON
output, and CI examples.

Known-issue lookup in `compare` is opt-in with `--include-issues`, since it
makes one additional Dashboard request for each regression and persistent failure.

`kci-dev` pulls from our Dashboard API. As of now, it is an EXPERIMENTAL tooling under development with close collaboration from Linux kernel maintainers.

> KNOWN ISSUE: The Dashboard endpoint we are using returns a file of a few megabytes in size, so download may take
a few seconds, slowing down your usage of `kci-dev results`. We are working on [it](https://github.com/kernelci/dashboard/issues/661).


## Commands

### trees

```sh
kci-dev results trees
```

### summary

Shows a numeric summary of the build, boot and test results.

Example:

```sh
kci-dev results summary --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/next/linux-next.git' --branch master --commit  d1486dca38afd08ca279ae94eb3a397f10737824
```

#### --history

Show commit history with test results for multiple recent commits in a table format. This displays historical data showing pass/fail/inconclusive counts for builds, boots, and tests across recent commits.

Example:

```sh
kci-dev results summary --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git' --branch master --history
```

Output:
```
+------------------------------------------+-----------+----------+-----------+-----------------+
| Commit                                   | Tags      | Builds   | Boots     | Tests           |
+==========================================+===========+==========+===========+=================+
| c4dce0c094a8f1d2b3e4f5a6b7c8d9e0f1a2b3c4 | v6.16-rc3 | 47/1/0   | 100/0/47  | 8853/1677/3016  |
+------------------------------------------+-----------+----------+-----------+-----------------+
| 92ca6c498a5e6f1d2b3e4f5a6b7c8d9e0f1a2b3c4 |           | 48/0/0   | 130/1/53  | 8856/1456/3111  |
+------------------------------------------+-----------+----------+-----------+-----------------+
```

The format shows:
- Full commit hashes for precise identification
- Git tags for tagged commits (empty for untagged commits)
- Pass/fail/inconclusive counts with color coding (green for pass, red for fail, yellow for inconclusive)

### <a id="result-builds"></a>builds

List builds results.

Example:

```sh
kci-dev results builds --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/next/linux-next.git' --branch master --commit  d1486dca38afd08ca279ae94eb3a397f10737824
```

### <a id="result-boots"></a>boots

List boot results.

Example:

```sh
kci-dev results boots --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/next/linux-next.git' --branch master --latest
```

### <a id="result-tests"></a>tests

List test results.

Example:

```sh
kci-dev results tests --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/next/linux-next.git' --branch master --commit  d1486dca38afd08ca279ae94eb3a397f10737824
```

### test

Obtains a single test result.

Example:

```sh
kci-dev results test --id 'maestro:67d3e293f378f0c5986d3309' --download-logs --json
```

### boot

Obtains a single boot result.

Example:

```sh
kci-dev results boot --id 'maestro:67ffde3a69241b2ece0ccaa6' --download-logs --json
```

### build

Displays all the information from a single build.

Example:

```sh
kci-dev results build --id 'maestro:67d409f9f378f0c5986dc7df' --download-logs --json
```

### compare

Compare test results between commits with summary statistics and regressions.

This command compares test results between commits showing summary statistics for both commits and identifying tests that transitioned from PASS to FAIL status. This helps identify genuine regressions while distinguishing them from boot-related infrastructure issues.

With no positional commits, it fetches checkout history and compares index 1
as `BASE` with index 0 as `HEAD`. History responses in either list form or
`{"commits": [...]}` form are supported. You can instead specify exactly two
commit hashes as `BASE HEAD`; one commit or more than two is a usage error.
The existing `--latest` option remains accepted as a compatible spelling for
the default no-commit behavior.

Example:

```sh
# Compare latest two commits with summary stats
kci-dev results compare --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git' --branch master

# Equivalent legacy --latest invocation
kci-dev results compare --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git' --branch master --latest

# Compare specific commits
kci-dev results compare --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git' --branch master <older> <newer>

# JSON output format
kci-dev results compare --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git' --branch master --json
```

If history cannot be retrieved or contains fewer than two checkouts, the
command exits with status 2. JSON output contains one error document on
standard output in that case.

Output shows:
- Summary statistics table comparing both commits (pass/fail/inconclusive counts)
- Regressions categorized by type (builds, boots, tests) with details including:
  - Configuration and architecture information
  - Hardware platform details
  - Dashboard links for further investigation
  - Log file locations

Example output:
```
Summary comparison:
+--------+----------------------+------------------------+
| Type   | Latest (66701750d556) | Previous (d0b3b7b22dfa) |
+========+======================+========================+
| builds | 59/0/0               | 59/0/0                 |
+--------+----------------------+------------------------+
| boots  | 148/11/78            | 156/1/80               |
+--------+----------------------+------------------------+
| tests  | 17446/6283/4252      | 17857/6016/4936        |
+--------+----------------------+------------------------+
```

### gate

Apply a policy to a comparison of two checkouts' build, boot, and test
results. By default, compare the latest two available checkouts and fail
on regressions:

```sh
kci-dev results gate --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git' --branch master
```

Use `--base` and `--head` together to select explicit commits, `--fail-on`
to choose categories, and `--format json` for a detailed report. See the
[gate command guide](../gate/) for the full option reference and CI examples.
The shared options below do not all apply to `gate`.

### tree-report

Show build, boot, and test summaries, including status histories for possible
regressions, fixed regressions, and unstable tests:

```sh
kci-dev results tree-report --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git' --branch master
```

Use `--no-emoji` to display ASCII status labels when emoji or other Unicode
symbols are unavailable in your terminal:

```sh
kci-dev results tree-report --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git' --branch master --no-emoji
```

| Status | Default | With `--no-emoji` |
| --- | --- | --- |
| PASS | ✅ | PASS |
| FAIL | ❌ | FAIL |
| ERROR, SKIP, MISS, DONE, NULL, or `null` | ⚠️ | OTHER |

For example, a history can be displayed as `PASS > OTHER > FAIL`. History order and
status data are unchanged. The option applies only to `tree-report`'s text
output; `--json` still returns the raw response, even with `--no-emoji`.

### hardware

Displays hardware related information

#### list

List all available hardware for the given origin (Maestro by default), for the last 7 days

Example:

```sh
kci-dev results hardware list --origin maestro --json
```

#### summary

Gives a summary on the builds, boots and tests run of the hardware with `name` for the last seven days

Example:

```sh
kci-dev results hardware summary --name mediatek,mt8195 --origin maestro --json
```

#### boots

List boot results for a hardware with `name` list for the last seven days.
It supports the same options as [results boots](#result-boots).

Example:

```sh
kci-dev results hardware boots --name mediatek,mt8195 --origin maestro --json
```

#### builds

List build results for a hardware with `name` list for the last seven days.
It supports the same options as [results builds](#result-builds).

Example:

```sh
kci-dev results hardware builds --name mediatek,mt8195 --origin maestro --json
```

#### tests

List test results for a hardware with `name` list for the last seven days.
It supports the same options as [results tests](#result-tests).

Example:

```sh
kci-dev results hardware tests --name mediatek,mt8195 --origin maestro --json
```

### lab

Report what a lab tested over a time range, and how it went: the branches
tested, results per platform, pass/fail/inconclusive counts for boots and
tests, the reasons jobs did not complete, the most failing tests and a list of
failures with log links.

A lab is a Maestro runtime name (the `data.runtime` field of Maestro nodes),
for example `lava-collabora`, `lava-cip`, `lava-broonie` or
`lava-kci-qualcomm`. An unknown name returns no results rather than an error,
so the command warns when nothing matches.

```sh
kci-dev results lab --name lava-kci-qualcomm --last-week
kci-dev results lab --name lava-collabora --days 3
kci-dev results lab --name lava-cip --date 2026-11-22
kci-dev results lab --name lava-cip --start-date 2026-11-01 --end-date 2026-11-15
kci-dev results lab --name lava-kci-qualcomm --days 14 --tree mainline --platform qcs6490-rb3gen2
kci-dev results lab --name lava-broonie --days 1 --full --json
```

The report is printed on standard output and progress messages on standard
error, so redirecting the output saves only the report, for example
`kci-dev results lab --name lava-cip --date 2026-11-22 > lava-cip.txt`.

Options:

| Option | Meaning |
|---|---|
| `--name` | Lab (Maestro runtime) name, required |
| `--days N` | The last N days up to now (default: 7) |
| `--last-week` | The previous calendar week, Monday 00:00 to Monday 00:00 UTC |
| `--date YYYY-MM-DD` | A single UTC day, midnight to midnight. Same as giving that date to both `--start-date` and `--end-date` |
| `--start-date`, `--end-date` | An explicit range. `YYYY-MM-DD` dates are UTC; the end date is included. Timezone-aware ISO 8601 timestamps are also accepted |
| `--tree`, `--branch`, `--platform`, `--arch` | Only results matching these values |
| `--full` / `--no-full` | Download every test result for exact test pass/fail/inconclusive counts per branch and platform (see below) |
| `--max-failures N` | Number of failures to list (default: 20, 0 lists all) |
| `--api-url` | Maestro API URL. Default: the `api` of `--instance` if given, else `https://api.kernelci.org/` |
| `--json` | Print the report as JSON |

How results are counted:

- **Lab job**: the topmost Maestro `job` node of the lab. Its `setup` and test
  suite children belong to it.
- **Time**: jobs and boots count when the job finished, tests when their result
  was posted. Jobs can wait in a lab queue for days, so the submission time is
  not used. Jobs without a result yet are `running`, or `stuck` once past their
  timeout.
- **Boot**: the `setup/login` step of a job; else the result of a `baseline*`
  job; else the job has no boot step (n/a, e.g. for Kubernetes runtimes).
  An incomplete job that never reached login is an inconclusive boot.
- **Builds**: builds do not run in labs. "Builds" are the distinct kernel
  builds the lab booted or tested.
- **Status**: `pass` and `fail` as reported; everything else (`skip`,
  `incomplete`, ...) is inconclusive.
- **Log**: the first of `lava_log`, `lava_logs`, `test_log`, `log`,
  `build_kselftest_log` or `job_txt` on the failed node or its parents;
  otherwise the dashboard link.

Busy labs produce hundreds of thousands of test results per week. By default
the command downloads all lab jobs, boot results and failed tests, and counts
the other test results on the server. Per-branch and per-platform tables then
show test failures only (`-/fail/-`), and the summary shows the lab totals.
Labs with fewer than 20,000 tests in the range are downloaded in full
automatically; `--full` forces it, `--no-full` disables it.

Example (`lava-kci-qualcomm`, previous week, trimmed):

```
Lab: lava-kci-qualcomm   2026-11-16 00:00 -> 2026-11-23 00:00 (UTC)
Jobs and boots by job finish time, tests by result time.

Lab jobs              21070 (incomplete 15878, fail 2303, pass 1778, stuck 1111)
Builds used           167
Branches / platforms  14 / 15
Boots p/f/i           4519/674/14765  running 1111, no boot step 1, pass rate 22.6%
Tests p/f/i           234551/19583/93420  pass rate 67.5%
Failures              20211 (20211 with a log)

Branches tested (14)
tree       branch           builds    jobs  boots p/f/i      running  boot pass    tests p/f/i
---------  -------------  --------  ------  -------------  ---------  -----------  -------------
mainline   master               70    7255  2201/322/4062        670  33.4%        -/9746/-
next       pending-fixes        15    1725  600/56/933           136  37.8%        -/2579/-
stable-rc  linux-5.15.y          8    1260  0/0/1260               0  0.0%         -/0/-
...

Platforms (15)
platform           builds    jobs  boots p/f/i      running  boot pass    tests p/f/i
---------------  --------  ------  -------------  ---------  -----------  -------------
hamoa-crd             158    1398  952/6/400             40  70.1%        -/4193/-
qcs8300-ride          159    1400  4/174/1221             1  0.3%         -/0/-
...

Jobs that did not complete (top 10 reasons)
outcome     error_code            error_msg                                                                jobs
----------  --------------------  ----------------------------------------------------------------------  ------
incomplete  job_generation_error  while parsing a block mapping in "<unicode string>", line 16, colu...    7229
incomplete  invalid_job_params    -                                                                         6724
...
```

The JSON output has the same content: `lab`, `range`, `summary`, `branches[]`,
`platforms[]`, `incomplete_reasons[]`, `top_failing_tests[]` and `failures[]`.
From Python, use `KernelCIClient().get_lab_report("lava-collabora",
last_week=True)`.

#### All labs

`--all-labs` (instead of `--name`) reports every lab that finished jobs in the
range. It prints a table comparing the labs, then the report of each lab.
`--summary-only` prints only the table, and `--exclude LAB` (repeatable)
skips labs. `k8s-all` is always skipped: it is KernelCI's Kubernetes build and
test service, not a board lab, and produces about 50,000 jobs a day; report
it on its own with `--name k8s-all`.

```sh
kci-dev results lab --all-labs --last-week
kci-dev results lab --all-labs --days 1 --summary-only
kci-dev results lab --all-labs --last-week --exclude lava-collabora --json
```

Labs are reported one after another, so a week for all labs takes some
minutes. If one lab cannot be fetched, the others are still reported, the
error is printed, and the exit status is 1. The JSON output is
`{"range", "generated", "labs": [<lab report>, ...], "skipped", "errors"}`.
From Python, use `KernelCIClient().get_all_lab_reports(last_week=True)`.

### labs

List the labs (Maestro runtime names) that finished jobs in a time range.
These are the names `results lab --name` accepts. `--count` adds the number
of jobs per lab, at the cost of one query per lab and day. The `--tree`,
`--branch`, `--platform` and `--arch` filters list only labs with matching
jobs.

```sh
kci-dev results labs --last-week
kci-dev results labs --days 1 --count
kci-dev results labs --days 7 --tree mainline --json
```

From Python, use `KernelCIClient().get_lab_names(last_week=True)`.

## Common parameters

### --origin

Set the KCIDB origin desired. 'maestro' is the default.

### --giturl

The url of the tree to fetch results

### --branch

The branch to get results for

### --git-folder

Path of the local git repository

### --commit

The tip of tree commit being tested. It needs to be the full commit hash.

Unfortunately the Dashboard API doesn't support git tags as parameters yet.

### --latest

Return results for the latest commit for the tree.

Example:
```sh
kci-dev results builds --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/next/linux-next.git' --branch master  --latest
```

### --status

Filter results by the status: "all", "pass", "fail" or "inconclusive".
(available for subcommands `build`, `boots` and `tests`)

Example:
```sh
kci-dev results builds --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/next/linux-next.git' --branch master  --latest --status=fail
```

## --download-logs

Automatically download logs for results listed.
(available for subcommands `build`, `boots` and `tests`)

Example:
```sh
kci-dev results builds --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/next/linux-next.git' --branch master --commit  d1486dca38afd08ca279ae94eb3a397f10737824 --download-logs
```

## --filter

Pass a YAML filter file to customize results. Only supports hardware and test name filtering at the moment.
You can use wildcards (`*`) in both `hardware` and `test`.
See filter yaml example below:
(available for subcommands `boots` and `tests`)

```yaml
hardware:
  - radxa,rock2-square
  - fsl,imx6q
  - dell-latitude-3445-7520c-skyrim
test:
  - kselftest.dt
  - kselftest.iommu
  - kunit.*
```

Example:
```sh
kci-dev results boots --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/next/linux-next.git' --branch master --latest --filter=filter.yaml
```

## --arch

Filters results by arch.

Example:
```sh
kci-dev results summary --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/next/linux-next.git' --branch master  --latest --arch arm64
```

## --count

Displays the number of results.

Example:

```sh
kci-dev results summary --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/next/linux-next.git' --branch master  --latest --count
```

## --json

Displays results in a json format. It also affects flags like  `--count`.

Example:

```sh
kci-dev results summary --giturl 'https://git.kernel.org/pub/scm/linux/kernel/git/next/linux-next.git' --branch master  --latest --json
```

### without arguments

If used without arguments, `kci-dev results` subcommands will get KernelCI status
of local checked out git repository for commands that require a giturl and branch.
In the following example, kci-dev is used on a local linux repository folder.
This command work with every linux repository supported by KernelCI

```sh
linux git:(master)$ kci-dev results summary
git folder: None
tree: https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git
branch: master
commit: fbfd64d25c7af3b8695201ebc85efe90be28c5a3
pass/fail/inconclusive
builds: 46/0/0
boots:  580/48/8
tests:  7858/6903/654
```

### --git-folder=\<local repository path\>

Get results automatically from a folder with a local linux repository.

```sh
kci-dev git:(master)$ kci-dev results summary --git-folder ../linux
git folder: ../linux
tree: https://git.kernel.org/pub/scm/linux/kernel/git/torvalds/linux.git
branch: master
commit: fbfd64d25c7af3b8695201ebc85efe90be28c5a3
pass/fail/inconclusive
builds: 46/0/0
boots:  580/48/8
tests:  7858/6903/654
```

## --branch

In the case of the script not been able to get the current branch information,  
like in the case of a detached HEAD, it is possible to specify a branch.  
Like in the following case:  

```sh
linux-cip git:(6077b17f20b1) kci-dev results summary --branch linux-5.10.y-cip
git folder: None
tree: https://git.kernel.org/pub/scm/linux/kernel/git/cip/linux-cip.git
branch: linux-5.10.y-cip
commit: 6077b17f20b1bcfeccaa23bc05573b938c47679d
pass/fail/inconclusive
builds: 21/0/0
boots:  440/36/18
tests:  1190/184/100
```
