+++
title = 'mcp'
date = 2026-07-01T00:00:00+00:00
description = 'Run an MCP server exposing KernelCI data and actions to AI agents.'
+++

This command runs an MCP (Model Context Protocol) server so AI agents and
automation tools can query KernelCI results and drive Maestro jobs.

> **Experimental**: tool names, parameters and response formats may
> change between releases. Please report any issues on the
> [issue tracker](https://github.com/kernelci/kci-dev/issues).

MCP support is an optional extra:

```sh
pip install kci-dev[mcp]
```

This installs version 2 of the [MCP Python SDK](https://pypi.org/project/mcp/)
(`mcp>=2.2,<3.0`). The server does not run with version 1.

Read-only dashboard query tools (trees, builds, boots, tests, logs,
hardware, known issues) are always available and need no configuration.
Maestro
node lookup tools are enabled when the configured instance has an `api`
URL, and job retry/checkout trigger tools when it also has a `pipeline`
URL and a `token`. See the [configuration reference](../config_file/).
Use the top-level `--instance` option (`kci-dev --instance staging mcp`) to
select which configured instance the server uses.

Run with the default stdio transport for local agents:

```sh
kci-dev mcp
```

Example Claude Code registration:

```sh
claude mcp add kernelci -- kci-dev mcp
```

Run as an HTTP server (streamable HTTP transport):

```sh
kci-dev mcp --transport http --host 127.0.0.1 --port 8000
```

The HTTP transport has no authentication layer: anyone who can reach the
port can call the exposed tools, including the job-triggering ones, using
the token from your configuration. Keep it bound to 127.0.0.1, prefer the
stdio transport for local use, and do not expose the port beyond hosts you
trust.

Tools that change state (`retry_job`, `trigger_checkout`) are annotated
as non-read-only so MCP clients can ask for confirmation before calling
them.

Responses are sized for context-limited clients: `get_summary` returns
compact aggregates unless `detail=true` is passed, and the list tools
paginate (default `limit` of 20) and accept a `fields` list to return
only the named keys per entry. Prefer `status`/`arch` filters, small
limits and field projection when exploring large trees.

## Tree history reports

`get_tree_report` accepts `giturl`, `branch` and optional `origin`, using
`KernelCIClient.get_tree_report()` to return the dashboard report unchanged.
It includes checkout metadata, build/boot/test status summaries, build issues,
and nested histories under `possible_regressions`, `fixed_regressions` and
`unstable_tests`. Use `list_trees` to discover the tree coordinates.

Optional `test_path` patterns such as `["boot", "ltp.%"]` narrow the report.
`history_size` controls the history group size (default 10, range 2-100).
`max_age_in_hours` defaults to 24 and accepts 1-720; `min_age_in_hours`
defaults to 0 and must be nonnegative and smaller than `max_age_in_hours`.
These query bounds do not cap the total response size. Narrow the paths
when inspecting a large tree. Request failures remain tool errors.

## Hardware results

`get_hardware_builds`, `get_hardware_boots` and `get_hardware_tests` expose
the corresponding `KernelCIClient` methods. Each accepts a hardware `name`
from `list_hardware` and optional `origin` (default `maestro`), covering the
last seven days. Use `get_hardware_summary` for aggregated status counts.

All three support `status`, `lab`, `limit` (default 20, range 0-100),
nonnegative `offset` and `fields`. Each response contains a `builds`, `boots`
or `tests` page, `total` before filtering, `matched` after filtering, and the
requested `limit` and `offset`. An unmatched lab returns `labs_present`.
These filters and pagination reduce the returned data after fetching the
hardware results; they do not limit the dashboard query. Use `get_build`
for returned build IDs and `get_test` for boot or test IDs.

## Querying issue versions

`get_issue`, `get_issue_builds`, and `get_issue_tests` accept an optional
`version`, including version `0`. To inspect the same version throughout,
pass the version returned by `get_issue` to the related build/test tools.
Without a version, details use the latest issue version, while build/test
queries use the latest version with incidents. `list_issues` returns an empty
issue list when no issues match; other API failures remain tool errors.

## Checkout issue reports

`list_missing_issues` finds non-passing builds and boots with no known issue,
matching `results issues --missing`. Its `results` page includes each result's
type, tree, Git URL, branch, commit, ID, original status and dashboard link.
Use `kind="builds"`, `kind="boots"`, or the default `kind="all"`.

`list_new_issues` returns an `issues` page of known issue versions first
observed on that checkout, matching `results issues --new`. Missing
first-incident metadata does not count as evidence that an issue is new.

Both tools require `giturl`, `branch` and a commit hash. Use `list_trees` to
discover them. Optional `origin`, `arch` and `tree` select the report scope;
provide `tree` explicitly for historical or ambiguous checkouts. Each tool
accepts `limit` (default 20), `offset` and `fields`, and returns `total` and
`matched` counts with its page. Pagination limits returned data; the complete
checkout is still scanned, including an issue lookup per non-passing result
for missing issues. Lookup failures are tool errors, not empty reports.

The two reports can be requested independently or together as separate tool
calls. Both use the same Python API methods as the CLI.

## Querying a single lab

To look at one lab (test runtime) rather than a whole tree, start from
`list_labs`, which returns the labs reporting to KernelCI with their
build, boot and test counts for the last N days. Those names are then
usable as:

- the `lab` filter of `list_builds`, `list_boots` and `list_tests`,
  which narrows a commit's results to that lab;
- the `data.runtime` filter of `list_nodes`, for example
  `list_nodes(filters=["kind=job", "data.runtime=lava-collabora",
  "data.platform__re=^qcom"])`. Maestro applies this filter server-side,
  so it is the cheapest way to ask what one lab is doing with a family
  of boards.

For the status of a lab rather than its individual results, `get_summary`
and `get_hardware_summary` both carry a per-lab breakdown of pass/fail
counts under `summary.<section>.labs`, which answers "how is this tree or
platform doing in lab X" in a single call.

The dashboard has no server-side lab filter, so the `lab` option of the
list tools is applied to the fetched page after the request. It shrinks
the response, not the query: `total` counts entries before filtering and
`matched` after.

## Analytics logging

The server writes newline-delimited JSON analytics to stderr by default,
without requiring `--debug`. To collect analytics in a separate file:

```sh
kci-dev mcp --transport http --log-file /var/log/kci-dev-mcp.jsonl
```

The file is opened in append mode; its parent directory must exist and be
writable. On Unix, external rotation may rename the file and create a replacement
at the same path; the next event reopens that path. On Windows, stop the server
before rotating the file, then restart it. Retention is managed externally.
Other diagnostic messages continue to use stderr, and stdio protocol output
stays on stdout.

An invalid `--log-file` path fails at startup. Runtime analytics I/O failures
are reported to stderr without including event contents or exception messages;
they do not change tool responses or cancellation.

Each `tool_call` event includes a UTC `timestamp`, a generated unique `call_id`,
`tool`, configured `instance` (or null), `outcome` (`success`, `error`, or
`cancelled`), and `duration_ms`. Duration covers validation and tool execution.
Invalid arguments and unknown tools count as errors. These records support
tool usage counts, error rates, and latency percentiles. Calls are logged when
they finish; a process killed abruptly cannot log its unfinished calls.
Cancellation of a blocking tool is recorded after its worker finishes, with
`outcome` set to `cancelled` and duration including the wait for the worker.

`server_start` and `server_stop` events include the transport and instance.
Analytics records omit arguments, results, credentials, and exception messages.
This does not change the contents of existing diagnostic logs. When embedding
`create_server()` in Python, configure the `kcidev.mcp.analytics` logger at INFO
to collect the tool events through your application's logging setup.
