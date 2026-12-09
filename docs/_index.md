+++
title = 'kci-dev'
date = 2024-01-14T07:07:07+01:00
description = 'Query build and test results, test patches, and check release candidates with kci-dev.'
+++

## Installation

Create and activate a [Python virtual environment](https://docs.python.org/3/library/venv.html):

```sh
python3 -m venv .venv
source .venv/bin/activate
```

### Using package from PyPI

Install the latest release:

```sh
python -m pip install kci-dev
```

### Development snapshot through poetry

In a checkout of the [kci-dev repository](https://github.com/kernelci/kci-dev), run:

```sh
python3 -m venv .venv
source .venv/bin/activate
pip install poetry
poetry install
```

Then, to execute kci-dev:

```sh
poetry run kci-dev <options>
```

## Configuration

Public Dashboard queries work without a configuration file or authorization
token. Configure an instance to submit tests through Maestro or to query a
different Dashboard endpoint.

The following command will create a config file template under `~/.config/kci-dev/kci-dev.toml`   

```sh
kci-dev config
```

See [creating a configuration](config/) and the
[configuration reference](config_file/) for instance settings.

### Config file parameters

The [configuration reference](config_file/) describes `kci-dev.toml` and
includes an example.

### Configuration options

#### --instance
You can provide the instance name to use for the command.

Example:
```sh
kci-dev --instance staging
```

#### --settings

You can provide the configuration file path to use for the command.

Example:
```sh
kci-dev --settings /path/to/.kci-dev.toml
```

### General Commands

#### results

Pull results from the Web Dashboard. See detailed [documentation](results).

Use [`results gate`](gate/) to apply a CI policy to build, boot, and test
comparisons and return an exit status for release scripts.

Browse the [use-case reports](use-cases/) for worked examples, or [report your own use case](use-cases/report/).

#### mcp

Run an MCP server exposing KernelCI data and actions to AI agents. See detailed [documentation](mcp).

- [mcp](mcp)

### Maestro Commands

#### config

Setup the base config for talking to the maestro API. See Configuration section above.

- [config](config)

#### checkout

Trigger ad-hoc test of specific tree/branch/commit.

- [checkout](checkout)

#### patchset

Test patches on top of an existing checkout.

- [patchset](patchset)

#### testretry

Trigger a test retry for a given Maestro node id.

- [testretry](testretry)


#### watch

Watch for the results of a given node id.

- [watch](watch)


#### maestro-results

Pull Maestro results in the json format.

- [maestro-results](maestro-results)

