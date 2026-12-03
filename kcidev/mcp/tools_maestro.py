#!/usr/bin/env python3
# -*- coding: utf-8 -*-

from kcidev.mcp.errors import tool_errors
from kcidev.mcp.offload import tool_offload
from kcidev.mcp.validation import check_page_bounds, checked_filters


def register_tools(server, client, api_url, pipeline_url, token):
    from mcp.types import ToolAnnotations

    read_only = ToolAnnotations(
        readOnlyHint=True, destructiveHint=False, openWorldHint=True
    )
    action = ToolAnnotations(
        readOnlyHint=False, destructiveHint=False, openWorldHint=True
    )

    if api_url:

        @server.tool(annotations=read_only)
        @tool_offload
        @tool_errors
        def get_node(node_id: str):
            """Get a Maestro node (job, build or test run) by node id.

            Returns the full node including state (running, done, timeout),
            result (pass, fail, incomplete), artifacts and timestamps. Use
            this to poll a job started with trigger_checkout or retry_job.
            Node ids are 24-character hex strings.
            """
            return client.get_node(node_id)

        @server.tool(annotations=read_only)
        @tool_offload
        @tool_errors
        def list_nodes(
            filters: list[str] | None = None,
            limit: int = 50,
            offset: int = 0,
            fields: list[str] | None = None,
        ):
            """List Maestro nodes, oldest first, optionally filtered.

            Filters are 'field=value' strings, for example 'name=checkout',
            'state=done', 'result=fail' or 'treeid=<tree id>'. Nested node
            fields are addressed with a dot, most usefully
            'data.runtime=<lab>' to restrict results to one lab or runtime
            (for example 'data.runtime=lava-collabora') and
            'data.platform=<platform>' for one board; both are applied by
            the server, so prefer them over listing everything and
            filtering afterwards. Matching is exact; append '__re' to a
            field for a regex match, for example 'name__re=baseline'
            matches all baseline job variants and
            'data.platform__re=sc7180' all sc7180 boards. Filters combine,
            so 'data.runtime=lava-collabora' with
            'data.platform__re=^qcom' answers "what is this lab doing with
            qcom boards" in one query. Results are returned oldest first,
            so to reach recent nodes window the query with a filter such as
            'created__gt=2026-07-01' rather than paginating from the start.
            Use limit and offset to paginate within the window; full nodes
            are large, so use fields to project each node to only those
            keys.
            """
            check_page_bounds(limit, offset)
            nodes = client.get_nodes(
                limit=limit, offset=offset, filters=checked_filters(filters)
            )
            if fields:
                return [{k: n[k] for k in fields if k in n} for n in nodes]
            return nodes

    if pipeline_url and token:

        @server.tool(annotations=action)
        @tool_offload
        @tool_errors
        def retry_job(node_id: str):
            """Retry a failed or incomplete KernelCI test job.

            Creates a new job for the given Maestro node id. Use list_nodes
            or the dashboard tools to find the node id of the failed job.
            """
            return client.retry_job(node_id)

        @server.tool(annotations=action)
        @tool_offload
        @tool_errors
        def trigger_checkout(
            giturl: str,
            branch: str,
            commit: str,
            job_filter: list[str],
            platform_filter: list[str] | None = None,
        ):
            """Trigger a custom KernelCI pipeline run for a tree/branch/commit.

            Starts a checkout of the given kernel git URL, branch and commit,
            running only the jobs named in job_filter (for example
            ['baseline-arm64']), optionally restricted to the platforms in
            platform_filter. Returns a tree id; poll progress with list_nodes
            using 'treeid=<tree id>'.
            """
            return client.trigger_checkout(
                giturl, branch, commit, job_filter, platform_filter
            )

        @server.tool(annotations=action)
        @tool_offload
        @tool_errors
        def trigger_patchset(
            nodeid: str,
            patches: list[str] | None = None,
            patchurls: list[str] | None = None,
            job_filter: list[str] | None = None,
            platform_filter: list[str] | None = None,
        ):
            """Test patches on top of an existing KernelCI checkout.

            Applies patches to the checkout node given by nodeid (for
            example one started with trigger_checkout) and runs the
            pipeline on the patched tree. Pass unified diff contents
            inline in patches, or URLs from an allowed domain such as
            patchwork.kernel.org in patchurls; exactly one of the two
            must be provided. Returns the new patchset
            node; poll progress with list_nodes using 'treeid=<tree id>'.
            """
            return client.trigger_patchset(
                nodeid, patches, patchurls, job_filter, platform_filter
            )
