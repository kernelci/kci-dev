+++
title = 'A missing memfd binary in a passing CIP build'
description = 'Check whether the CIP 5.10 ARM64 build produced the memfd selftest binary.'
date = 2026-12-01
+++

The 27 November 2026 build of `v5.10.275-cip80` recorded a PASS for
`build.kselftest.memfd`. Could a release reviewer count this as evidence
that the selftest ran?

| Kernel revision | Build environment |
| --- | --- |
| `bd8b111cdf1d9897bf4d826b7305a9c16bfe5f71` | ARM64, GCC 14, CIP merged configuration |

## Commands

Retrieve the build and its suite result by ID to inspect the same records.

```sh
kci-dev results build --id maestro:6b097cc9286e1965eccb32af --json
kci-dev results test --id maestro:6b0982bc286e1965eccb391a --json
```

## Evidence

| Source | Observation |
| --- | --- |
| [Suite record](https://api.kernelci.org/viewer?node_id=6b0982bc286e1965eccb391a) | The path ends in `build.kselftest.memfd` and the recorded status is PASS. |
| [Build log](https://files.kernelci.org/kbuild-gcc-14-arm64-510-cip-6b097cc9286e1965eccb32af/build_kselftest.log.gz) | GCC reported undeclared functions in `memfd_test.c`. The `memfd_test` make target failed at line 215. Installation could not find the binary at line 45,964. |
| [Artifact manifest](https://files.kernelci.org/kbuild-gcc-14-arm64-510-cip-6b097cc9286e1965eccb32af/kselftest_metadata.json) | The suite installed its configuration and helper scripts. The manifest has no `memfd/memfd_test` entry. |

## Outcome

Record a selftest compilation failure for this build. Leave runtime coverage
unconfirmed until a build produces the binary and a test job runs it.
