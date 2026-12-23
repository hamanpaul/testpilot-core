# offline-install-bundle Specification

## Purpose
Define how TestPilot is packed on a networked machine and installed on a machine without network access.

## Requirements

### Requirement: Build a portable offline install bundle on a networked Linux box
`scripts/build-bundle.sh` SHALL, on a networked Linux box matching the target's architecture and Python minor version, assemble a single portable bundle: it SHALL download the core wheel and the plugin wheels named by the manifest from their releases (never rebuild them), `pip download` the third-party dependency closure for the same platform, and emit a `wheelhouse/`, a pinned `requirements.txt` and a `resolved-manifest.yaml` with the exact core and plugin versions. It SHALL NOT include serialwrap or another board tool, nor any file of the operator's checkout. Before producing the tarball it SHALL install the bundle into a throwaway virtualenv without an index and check that every plugin fits core, and fail the build otherwise. The output SHALL be a `.tar.gz` whose name encodes platform + Python minor, accompanied by a detached `SHA256SUMS`.

#### Scenario: Bundle build produces a resolvable, self-contained wheelhouse
- **WHEN** `build-bundle.sh` runs on a Linux box matching the target arch + Python minor with valid release access
- **THEN** it emits a `.tar.gz` containing `wheelhouse/`, a pinned `requirements.txt` and a `resolved-manifest.yaml`, plus a sidecar `SHA256SUMS`

#### Scenario: Resolved snapshot is recorded for provenance
- **WHEN** the bundle is built with latest-compatible resolution for plugins
- **THEN** the bundle contains a `resolved-manifest.yaml` listing the exact core and plugin versions it was built from

#### Scenario: Unresolvable closure fails the build
- **WHEN** the dry-run installation cannot satisfy the closure
- **THEN** `build-bundle.sh` exits non-zero and does not produce a tarball

#### Scenario: Live operator secrets are excluded
- **WHEN** the build directory contains an effective `configs/testbed.yaml` and root `*.xlsx` artifacts
- **THEN** the produced bundle contains none of them

### Requirement: Install from an offline bundle with no network or git credentials
`scripts/install.sh --offline <bundle.tar.gz>` SHALL install TestPilot on a trusted Linux target that has Python 3.11+ but no network access and no GitHub credentials. It SHALL first verify the bundle against its detached `SHA256SUMS` and abort on mismatch, assert the target's Python minor and platform match the bundle, and then follow the same steps as an online installation, with the packages of the bundle only: a new environment, the check for plugins that would be lost, the post-install gate, the wrapper and the skill. It SHALL require no token and make no network calls.

#### Scenario: Offline install on a trusted Linux target succeeds
- **WHEN** an operator copies the bundle to a network-isolated Linux box with Python 3.11+ and runs `install.sh --offline <bundle>`
- **THEN** it verifies the checksum, installs core and plugins from the wheelhouse with no network or credentials, and `testpilot --verify-install` passes

#### Scenario: Checksum mismatch aborts before install
- **WHEN** the bundle's bytes do not match its `SHA256SUMS`
- **THEN** `install.sh --offline` aborts before extracting/installing and reports the integrity failure

#### Scenario: Platform mismatch fails fast
- **WHEN** the target Python minor (or platform) does not match the bundle's encoded target
- **THEN** `install.sh --offline` fails fast with a clear message instead of a cryptic pip "no matching distribution" error
