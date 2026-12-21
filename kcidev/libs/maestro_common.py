#!/usr/bin/env python3
# -*- coding: utf-8 -*-

import errno
import json
import logging
import time

import click
import requests

from kcidev.libs.common import *

PIPELINE_ENDPOINTS = {
    "checkout": "api/checkout",
    "jobretry": "api/jobretry",
    "patchset": "api/patchset",
}


def _api_url(base_url, path):
    """Join an API base URL and path without requiring a trailing slash."""
    return f"{base_url.rstrip('/')}/{path.lstrip('/')}"


def _pipeline_url(baseurl, endpoint):
    """Return the URL for a named Pipeline endpoint."""
    return _api_url(baseurl, PIPELINE_ENDPOINTS[endpoint])


def maestro_print_api_call(host, data=None):
    kci_info("maestro api endpoint: " + host)
    if data:
        kci_info(json.dumps(data, indent=4))


class MaestroApiError(click.ClickException):
    """A Maestro API call failed, carrying the detail the API reported."""

    exit_code = errno.ENOENT


def maestro_api_error_message(response):
    logging.error(
        f"Maestro API error - Status: {response.status_code}, URL: {response.url}"
    )
    detail = f"API response error code: {response.status_code}"
    try:
        error_data = response.json()
        logging.error(f"API error response: {json.dumps(error_data, indent=2)}")
        return f"{detail}: {error_data}"
    except (json.decoder.JSONDecodeError, requests.exceptions.JSONDecodeError):
        logging.warning(f"No JSON in error response: {response.text}")
        return f"{detail}. Plain text: {response.text}"
    except Exception as e:
        logging.error(f"Error parsing API response: {e}")
        return f"{detail}: {e}: {response.text}"


def maestro_api_error(response):
    message = maestro_api_error_message(response)
    kci_err(message)
    return


def maestro_print_nodes(nodes, field):
    res = []
    if not isinstance(nodes, list):
        nodes = [nodes]
    for node in nodes:
        if field:
            data = {}
            for f in field:
                data[f] = node.get(f)
            res.append(data)
        else:
            res.append(node)
    kci_msg(json.dumps(res, sort_keys=True, indent=4))


def maestro_get_node(url, nodeid):
    headers = {
        "Content-Type": "application/json; charset=utf-8",
    }
    url = _api_url(url, f"latest/node/{nodeid}")
    logging.info(f"Fetching Maestro node: {nodeid}")
    logging.debug(f"Node URL: {url}")
    maestro_print_api_call(url)

    try:
        response = kcidev_session.get(url, headers=headers, timeout=30)
        logging.debug(f"Node request status: {response.status_code}")
        response.raise_for_status()
    except requests.exceptions.HTTPError as ex:
        logging.error(f"HTTP error fetching node {nodeid}: {ex}")
        raise MaestroApiError(maestro_api_error_message(ex.response)) from ex
    except Exception as ex:
        logging.error(f"Unexpected error fetching node {nodeid}: {ex}")
        raise MaestroApiError(str(ex)) from ex

    node_data = response.json()
    if node_data is None:
        raise click.ClickException(f"Node {nodeid} not found")
    logging.debug(
        f"Node {nodeid} data received, state: {node_data.get('state', 'unknown')}"
    )
    return node_data


def maestro_get_nodes(url, limit, offset, filter, paginate, timeout=30):
    headers = {
        "Content-Type": "application/json; charset=utf-8",
    }

    url = _api_url(url, "latest/nodes/fast")
    params = []
    if paginate:
        params.extend((("limit", limit), ("offset", offset)))
        logging.info(f"Fetching Maestro nodes - limit: {limit}, offset: {offset}")
    if filter:
        logging.debug(f"Applying filters: {filter}")
        # TBD: We need to translate filters if the API supports operators
        # more complex than equality.
        params.extend(tuple(f.split("=", 1)) for f in filter)
    logging.debug(f"Full nodes URL: {url}")
    maestro_print_api_call(url)

    try:
        response = kcidev_session.get(
            url, headers=headers, params=params, timeout=timeout
        )
        logging.debug(f"Nodes request status: {response.status_code}")
        response.raise_for_status()
    except requests.exceptions.HTTPError as ex:
        logging.error(f"HTTP error fetching nodes: {ex}")
        raise MaestroApiError(maestro_api_error_message(ex.response)) from ex
    except Exception as ex:
        logging.error(f"Unexpected error fetching nodes: {ex}")
        raise MaestroApiError(str(ex)) from ex

    nodes_data = response.json()
    logging.info(f"Retrieved {len(nodes_data)} nodes")
    return nodes_data


def maestro_count_nodes(url, filter, timeout=120):
    """Return the number of nodes matching 'field=value' filters."""
    url = _api_url(url, "latest/count")
    params = [tuple(f.split("=", 1)) for f in filter]
    logging.debug(f"Count filters: {filter}")
    maestro_print_api_call(url)

    try:
        response = kcidev_session.get(url, params=params, timeout=timeout)
        logging.debug(f"Count request status: {response.status_code}")
        response.raise_for_status()
    except requests.exceptions.HTTPError as ex:
        logging.error(f"HTTP error counting nodes: {ex}")
        raise MaestroApiError(maestro_api_error_message(ex.response)) from ex
    except Exception as ex:
        logging.error(f"Unexpected error counting nodes: {ex}")
        raise MaestroApiError(str(ex)) from ex

    return int(response.json())


def maestro_check_node(node, root_node="checkout"):
    """
    Node can be defined RUNNING/DONE/FAIL based on the state
    Simplify, as our current state model suboptimal
    """
    name = node["name"]
    state = node["state"]
    result = node["result"]

    logging.debug(
        f"Checking node status - name: {name}, state: {state}, result: {result}"
    )

    if name == root_node:
        if state == "running":
            status = "RUNNING"
        elif state == "available" or state == "closing":
            status = "DONE"
        elif state == "done" and result == "pass":
            status = "DONE"
        else:
            status = "FAIL"
    else:
        if state == "running":
            status = "RUNNING"
        elif state == "done" and (result == "pass" or result == "fail"):
            status = "DONE"
        else:
            status = "FAIL"

    logging.debug(f"Node {name} status determined: {status}")
    return status


def maestro_retrieve_treeid_nodes(baseurl, token, treeid):
    url = _api_url(baseurl, "latest/nodes/fast")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Authorization": f"{token}",
    }

    logging.info(f"Retrieving nodes for tree ID: {treeid}")
    logging.debug(f"Tree nodes URL: {url}")

    try:
        response = kcidev_session.get(
            url, headers=headers, params={"treeid": treeid}, timeout=30
        )
        logging.debug(f"Tree nodes request status: {response.status_code}")
    except requests.exceptions.RequestException as e:
        logging.warning(f"Request exception retrieving tree nodes: {e}")
        click.secho(f"API connection error: {e}, retrying...", fg="yellow")
        return None
    except Exception as e:
        logging.error(f"Unexpected error retrieving tree nodes: {e}")
        click.secho(f"API connection error: {e}, retrying...", fg="yellow")
        return None

    if response.status_code >= 400:
        logging.error(f"API error response for tree {treeid}: {response.status_code}")
        maestro_api_error(response)
        return None

    nodes = response.json()
    logging.info(f"Retrieved {len(nodes)} nodes for tree {treeid}")
    return nodes


def maestro_node_result(node):
    result = node["result"]
    if node["kind"] == "checkout":
        if (
            result == "available"
            or result == "closing"
            or result == "done"
            or result == "pass"
        ):
            kci_msg_green("PASS", nl=False)
        elif result == None:
            kci_msg_green("PASS", nl=False)
        else:
            kci_msg_red("FAIL", nl=False)
    else:
        if node["result"] == "pass":
            kci_msg_green("PASS", nl=False)
        elif node["result"] == "fail":
            kci_msg_red("FAIL", nl=False)
        else:
            kci_msg_yellow(node["result"])

    if node["kind"] == "checkout":
        kci_msg_nonl(" branch checkout")
    else:
        kci_msg_nonl(f" {node['kind']}: ")

    if node["kind"] != "checkout":
        kci_msg_nonl(f"{node['name']}")

    kci_msg(f" - node_id:{node['id']} ({node['updated']})")


def maestro_watch_jobs(baseurl, token, treeid, job_filter, test, root_node="checkout"):
    # the tree's root node (checkout or patchset) must complete as well
    job_filter = list(job_filter)
    job_filter.append(root_node)
    kci_log(f"job_filter: {', '.join(job_filter)}")
    logging.info(f"Starting job watch for tree {treeid}")
    logging.debug(f"Watching jobs: {job_filter}, test: {test}")
    previous_nodes = None
    running = False
    jobs_done_ts = None

    job_info = {}
    for job in job_filter:
        job_info[job] = {"done": False, "running": False}

    while True:
        inprogress = 0
        joblist = job_filter.copy()
        nodes = maestro_retrieve_treeid_nodes(baseurl, token, treeid)
        if not nodes:
            logging.warning("No nodes found for tree, will retry")
            kci_warning("No nodes found. Retrying...")
            time.sleep(5)
            continue
        # Keep checking the test-result deadline after the jobs have completed,
        # even when the API response has not changed.
        if previous_nodes == nodes and jobs_done_ts is None:
            logging.debug("No changes in nodes, waiting...")
            kci_msg_nonl(".")
            time.sleep(30)
            continue

        time_local = time.localtime()
        kci_info(f"\nCurrent time: {time.strftime('%Y-%m-%d %H:%M:%S', time_local)}")

        # Tricky part in watch is that we might have one item in job_filter (job, test),
        # but it might spawn multiple nodes with same name
        test_result = None
        logging.debug(f"Processing {len(nodes)} nodes")
        for node in nodes:
            if node["name"] == test:
                test_result = node["result"]
                logging.debug(f"Test node {test} result: {test_result}")
            if node["name"] in job_filter:
                status = maestro_check_node(node, root_node=root_node)
                if status == "DONE":
                    if job_info[node["name"]]["running"]:
                        kci_msg("")
                        job_info[node["name"]]["running"] = False
                    if not job_info[node["name"]]["done"]:
                        logging.info(
                            f"Job {node['name']} completed with result: {node['result']}"
                        )
                        maestro_node_result(node)
                        job_info[node["name"]]["done"] = True
                    if isinstance(joblist, list) and node["name"] in joblist:
                        joblist.remove(node["name"])
                elif status == "RUNNING":
                    logging.debug(f"Job {node['name']} is running")
                    job_info[node["name"]]["running"] = True
                    inprogress += 1
                else:
                    logging.warning(f"Job {node['name']} failed with status: {status}")
                    if isinstance(joblist, list) and node["name"] in joblist:
                        joblist.remove(node["name"])
                    # if test is same as job, dont indicate infra-failure if test job fail
                    if test and test != node["name"]:
                        # if we have a test, and prior job failed, we should indicate that
                        logging.error(
                            f"Job {node['name']} failed, test cannot be executed"
                        )
                        kci_err(f"Job {node['name']} failed, test can't be executed")
                        sys.exit(2)
        if isinstance(joblist, list) and len(joblist) == 0 and inprogress == 0:
            logging.info(
                f"All jobs completed. Remaining in queue: {len(joblist)}, in progress: {inprogress}"
            )
            kci_info("All jobs completed")
            if not test:
                return
            else:
                if jobs_done_ts is None:
                    jobs_done_ts = time.monotonic()
                    logging.debug("All jobs done, waiting for test results")
                # if all jobs done, usually test results must be available
                # max within 60s. Safeguard in case of test node is not available
                test_result_wait = time.monotonic() - jobs_done_ts
                if not test_result and test_result_wait < 60:
                    logging.debug(
                        f"Waiting for test results ({int(test_result_wait)}s elapsed)"
                    )
                    time.sleep(30)
                    continue

                if test_result and test_result == "pass":
                    logging.info(f"Test {test} passed")
                    sys.exit(0)
                elif test_result:
                    logging.info(f"Test {test} failed with result: {test_result}")
                    sys.exit(1)
                else:
                    logging.error(f"Test {test} result was not available after 60s")
                    kci_err(f"Test {test} result was not available after 60s")
                    sys.exit(2)

        running = True
        kci_msg_nonl(f"\rRunning job...")
        previous_nodes = nodes
        time.sleep(30)


def send_jobretry(baseurl, jobid, token):
    url = _pipeline_url(baseurl, "jobretry")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Authorization": f"{token}",
    }
    data = {"nodeid": jobid}
    jdata = json.dumps(data)

    logging.info(f"Sending job retry request for node: {jobid}")
    logging.debug(f"Retry URL: {url}")
    maestro_print_api_call(url, data)

    try:
        logging.debug("Sending POST request for job retry")
        response = kcidev_session.post(
            url, headers=headers, data=jdata, timeout=HTTP_TIMEOUT
        )
        logging.debug(f"Response status: {response.status_code}")
    except requests.exceptions.RequestException as e:
        logging.error(f"Failed to send job retry request: {e}")
        kci_err(f"API connection error: {e}")
        return

    if response.status_code != 200:
        logging.error(f"Job retry failed with status {response.status_code}")
        maestro_api_error(response)
        return None

    result = response.json()
    logging.info(f"Job retry request successful: {result.get('message', 'No message')}")
    return result


def send_checkout_full(baseurl, token, **kwargs):
    url = _pipeline_url(baseurl, "checkout")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Authorization": f"{token}",
    }
    data = {
        "url": kwargs["giturl"],
        "branch": kwargs["branch"],
        "commit": kwargs["commit"],
        "jobfilter": kwargs["job_filter"],
    }
    if "platform_filter" in kwargs:
        data["platformfilter"] = kwargs["platform_filter"]

    logging.info(
        f"Sending checkout request for {kwargs['giturl']} branch {kwargs['branch']} commit {kwargs['commit']}"
    )
    logging.debug(f"Checkout data: {json.dumps(data, indent=2)}")

    jdata = json.dumps(data)
    maestro_print_api_call(url, data)
    try:
        logging.debug(f"POST request to: {url}")
        response = kcidev_session.post(url, headers=headers, data=jdata, timeout=30)
        logging.debug(f"Checkout response status: {response.status_code}")
    except requests.exceptions.RequestException as e:
        logging.error(f"Checkout API request failed: {e}")
        kci_err(f"API connection error: {e}")
        return None

    if response.status_code != 200:
        logging.error(f"Checkout failed with status {response.status_code}")
        maestro_api_error(response)
        return None

    result = response.json()
    logging.info(f"Checkout successful - tree ID: {result.get('treeid', 'unknown')}")
    return result


def send_patchset(
    baseurl,
    token,
    nodeid,
    patches=None,
    patchurls=None,
    job_filter=None,
    platform_filter=None,
):
    url = _pipeline_url(baseurl, "patchset")
    headers = {
        "Content-Type": "application/json; charset=utf-8",
        "Authorization": f"{token}",
    }
    data = {"nodeid": nodeid}
    if patches:
        data["patch"] = patches
    if patchurls:
        data["patchurl"] = patchurls
    if job_filter:
        data["jobfilter"] = job_filter
    if platform_filter:
        data["platformfilter"] = platform_filter

    logging.info(
        "Sending patchset request for checkout node %s with %d inline patches "
        "and %d patch URLs",
        nodeid,
        len(patches or []),
        len(patchurls or []),
    )
    safe_data = {key: value for key, value in data.items() if key != "patch"}
    if patches:
        safe_data["patch"] = [{"bytes": len(p.encode("utf-8"))} for p in patches]
    logging.debug("Patchset data: %s", safe_data)

    jdata = json.dumps(data)
    maestro_print_api_call(url, safe_data)
    try:
        logging.debug(f"POST request to: {url}")
        response = kcidev_session.post(url, headers=headers, data=jdata, timeout=60)
        logging.debug(f"Patchset response status: {response.status_code}")
    except requests.exceptions.RequestException as e:
        logging.error(f"Patchset API request failed: {e}")
        kci_err(f"API connection error: {e}")
        return None

    if response.status_code != 200:
        logging.error(f"Patchset failed with status {response.status_code}")
        maestro_api_error(response)
        return None

    result = response.json()
    logging.info(f"Patchset submitted: {result.get('message', 'No message')}")
    return result
