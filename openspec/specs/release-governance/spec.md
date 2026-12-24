# release-governance Specification

## Purpose
Define version canonicality, release validation, project policy gates, and documentation synchronization requirements for TestPilot releases.

## Requirements

### Requirement: VERSION is canonical and mirrors must align
The repository SHALL contain a `VERSION` file that is the canonical semantic version source. `pyproject.toml` SHALL take the version from it, and `src/testpilot/__init__.py` SHALL mirror the exact value.

#### Scenario: Version mirrors align
- **WHEN** release validation reads `VERSION`, `pyproject.toml`, and `src/testpilot/__init__.py`
- **THEN** all of them describe the same version

#### Scenario: Mirror mismatch fails validation
- **WHEN** `src/testpilot/__init__.py` differs from `VERSION`
- **THEN** release validation exits non-zero and identifies the mismatched file

### Requirement: Version output includes source ref
`testpilot --version` SHALL print the semantic version and source ref in the format `TestPilot X.Y.Z (<ref>@<short-sha>)`, followed by one line per installed plugin with its version and SDK version. The ref SHALL prefer the current branch or tag name when available and SHALL fall back to a detached-head commit label when no symbolic ref exists.

#### Scenario: Branch version output
- **WHEN** TestPilot 1.0.0 runs from a checkout on `main` at commit `abcdef123`
- **THEN** the first line of `testpilot --version` is `TestPilot 1.0.0 (main@abcdef1)`

#### Scenario: Tag version output
- **WHEN** TestPilot 1.0.0 runs from a checkout at tag `v1.0.0` with commit `2f7caf8`
- **THEN** the first line of `testpilot --version` is `TestPilot 1.0.0 (v1.0.0@2f7caf8)`

### Requirement: Release workflow validates tag, version, and policy gates
The release workflow SHALL run on release tags `vX.Y.Z`, verify that the tag name equals `v$(cat VERSION)`, verify mirror alignment, run the full test suite, check the size and dependencies of a fresh installation, and run the blocking project policy check pinned to a full commit SHA of `paulsha-conventions`. It SHALL publish the wheel. It SHALL NOT mark a release as latest while installed 0.3.x cores follow "latest" and the plugins have no release for the new SDK.

#### Scenario: Matching release tag passes version gate
- **WHEN** a workflow runs for tag `v1.0.0` and `VERSION` is `1.0.0`
- **THEN** the tag/version validation passes and the workflow proceeds to tests and policy checks

#### Scenario: Mismatched release tag fails version gate
- **WHEN** a workflow runs for tag `v1.0.1` and `VERSION` is `1.0.0`
- **THEN** the workflow exits non-zero before publishing release output

### Requirement: Project policy config declares docs and help sync gates
The repository SHALL use `.project-policy.yml` as the project-neutral policy config. It SHALL declare README help sync checks for `testpilot --help` and `testpilot --update --help`, and it SHALL avoid `.paul-project.yml` naming.

#### Scenario: Help sync commands are declared
- **WHEN** policy validation reads `.project-policy.yml`
- **THEN** it finds help sync entries for markers `testpilot-help` and `testpilot-update-help`

#### Scenario: Personal policy config is absent
- **WHEN** policy validation checks repository root
- **THEN** `.project-policy.yml` exists and `.paul-project.yml` is absent

### Requirement: User-facing release changes update governance documentation
User-facing release/install changes SHALL add a file in `changelog.d/` and update `README.md`, `docs/release-flow.md`, the four agent instruction files, `.github/PULL_REQUEST_TEMPLATE.md`, and workflow files where they are affected, so installation, update, verification, policy, and release guidance stay aligned.

#### Scenario: PR checklist includes release governance
- **WHEN** a maintainer opens a PR
- **THEN** the PR template prompts for version mirror, changelog, README/help sync, policy, and release workflow consideration
