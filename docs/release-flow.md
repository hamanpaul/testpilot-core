# TestPilot Versioning and Release Flow

How TestPilot Core is versioned, released and installed.

## 1. Versioning policy

TestPilot uses Semantic Versioning with git tags in the form `vX.Y.Z`.

- **Major (`X`)**: breaking operator-facing or plugin SDK changes. The first one is 1.0.0, which carries SDK 2.0.
- **Minor (`Y`)**: backward-compatible features such as new commands, SDK additions, reporting capabilities, runtime features, or supported workflows.
- **Patch (`Z`)**: backward-compatible fixes, documentation corrections, test improvements, and release automation maintenance.

The plugin SDK has its own `testpilot.api.API_VERSION` (`major.minor`) and is intentionally separate from the package release version. A package patch/minor release does not necessarily imply an SDK API change.

## 2. Canonical version sources

- **Canonical project version**: `VERSION`
- **Packaging version**: `pyproject.toml` uses Hatch dynamic versioning sourced from `VERSION`
- **Runtime mirror**: `src/testpilot/__init__.py` → `__version__`
- **Published identifier**: git tag `vX.Y.Z`

`VERSION`, the runtime mirror, package metadata produced from `pyproject.toml`, and the release tag must agree. Repository tests and the release workflow validate this contract.

## 3. Day-to-day pull request expectations

Normal feature/fix branches merge through GitHub pull requests.

Each PR should explicitly cover:

- whether a `changelog.d/*.md` fragment is required
- whether README / docs / AGENTS updates are required
- whether README CLI help marker blocks governed by `.project-policy.yml` need synchronization
- what validation was run
- whether the change has release-note impact

Rule of thumb:

- **User-facing or operator-facing changes**: add a changelog fragment.
- **Purely internal churn with no release-note value**: explain in the PR why a fragment is not needed.

Do not edit a future dated release section directly during ordinary development. Pending release notes live in `changelog.d/` until release preparation collates them.

## 4. Release preparation flow

Prepare releases in a dedicated branch and PR:

1. Branch from `main` as `feature/<slug>` (for example `feature/release-v0-3-8`; R-12 branch slugs allow only `[a-z0-9-]`).
2. Update `VERSION` and `src/testpilot/__init__.py` to `X.Y.Z`. `pyproject.toml` remains dynamically sourced from `VERSION`; there is no static `[project].version` field to edit.
3. Finalize `CHANGELOG.md` by collating pending fragments:

   ```bash
   python3 -m policy_check.changelog collate --version X.Y.Z --date YYYY-MM-DD
   ```

   The collator folds `changelog.d/*.md` into a dated `## [X.Y.Z]` section and clears the fragment directory. Fragment types are `feat`, `fix`, `refactor`, `perf`, `change`, `docs`, `remove`, `deprecate`, and `security`; `chore` is not a valid fragment type, so use `change` for maintenance entries that belong in release notes.
4. Keep a fresh empty `## [Unreleased]` section at the top of `CHANGELOG.md` for readability.
5. Update README / docs / AGENTS if supported workflows, operator guidance, SDK behavior, or release rules changed.
6. Run the repository test suite and policy/preflight checks.
7. Open the release PR with the `release:vX.Y.Z` label. Use `skip-changelog` on the release-prep PR because the pending fragments have already been moved into the dated release section.
8. Merge the release PR into `main`.

Merging does not publish. Only the tag starts the job that builds and publishes the wheel.

### One-time v0.4.0 sequencing exception

The release owner approved this exception for v0.4.0 only. It replaces the
usual seven-day MINOR-release wait and the normal immediate post-merge tag with
two complete reference-plugin runs. It changes only the order of those release
steps; all other release gates remain in force, and later releases follow the
standard policy.

After the fixes are merged, deploy the exact Core/plugin artifact pair and the
same approved effective configuration for both runs. Each run must complete the
full official case inventory across all applicable bands and produce its final
JSON. Before tagging, verify that both JSON files contain the same complete
case/band matrix and that both runs use the same pinned software and
configuration identities. The final overall verdict, diagnostic verdicts, and
every per-band verdict must agree exactly between the two runs. Keep `FailEnv`
and `Skip` as distinct final verdicts; retain retry and remediation histories
separately, even when those histories differ between runs. This is not an
all-PASS requirement. Missing rows, incomplete runs, or any difference in the
final verdict fields block the release.

Do not create or push the v0.4.0 tag, or publish its GitHub Release, when the
fixes are merged. Create and publish the tag only after both complete run
results have been reviewed and found to agree on the required final verdict
fields.

Recommended PR title:

```text
chore(release): prepare vX.Y.Z
```

## 5. Tagging and publication

For releases other than v0.4.0, after the release PR is merged:

1. Create tag `vX.Y.Z` on the merged `main` commit.
2. Push the tag.
3. `.github/workflows/release.yml` runs the project policy gate and release validation.
4. The release job verifies tag/version consistency, runs the tests, builds the wheel, checks its installed size, creates the GitHub Release and uploads the wheel.

For v0.4.0, follow the one-time sequencing exception above before creating or
pushing the tag. The release workflow and its normal validation still apply
after that tag is created.

GitHub Releases are the canonical published release surface. `CHANGELOG.md` remains the curated in-repository history.

### What is published

The release job publishes one Python wheel on the GitHub Release. Core is not on a public package index.

The job creates the release with `--latest=false`: an installed 0.3.x follows GitHub's "Latest" when it updates, and its plugins cannot run on SDK 2.0. After the release is published:

1. Raise `core.version` in `install-manifest.yaml` on `main`. New installations read that file from the default branch, so never raise it before the wheel exists.
2. When the plugins in use have releases for SDK 2.0, mark the release as latest: `gh release edit vX.Y.Z --latest`.

### What an installation gets

`scripts/install.sh` and `testpilot --update` install what a manifest names:

- **core**: the release in `core.version`; without that field the latest release.
- **plugins**: only those the manifest lists. The default manifest lists none. A plugin without a `version` gets its newest release that fits the core.

`testpilot --update REF` takes `install-manifest.yaml` from that git ref instead of the default branch. An older core than the installed one is refused, with or without REF. An installation with plugins has a manifest of its own; name it for an update too: `TESTPILOT_MANIFEST=<file> testpilot --update`. REF is then not used, and the file decides alone, so it can also go back to an older core. A private plugin repository needs a read token in `TESTPILOT_INSTALL_TOKEN`.

## 6. Release gates

Do not tag a release until all of the following are true:

- the release PR is merged into `main`
- GitHub Actions CI is green for the release commit
- `VERSION`, runtime `__version__`, built package metadata, and intended tag agree
- `CHANGELOG.md` is finalized
- README / docs / AGENTS updates are merged when user-facing behavior changed
- README CLI help marker blocks are synchronized when CLI help changed
- the manifest API-compatibility gate passes
- the offline installer integration gate passes in CI
- for v0.4.0, both complete reference-plugin runs satisfy the one-time gate above

CI runs the test suite, the agent sandbox, `examples/sample_echo` and its `core_check` with a control case and an independent judge, the installed size and the dependency list, the manifest compatibility check and an offline installation.

## 7. Managed-install validation

```bash
testpilot --verify-install
```

The installer builds a new environment next to the old one and runs this check before it lets the old one go. A failed installation leaves the old environment in use.

For a machine without network, build a bundle on a networked Linux machine of the same architecture and Python version with `bash scripts/build-bundle.sh`, and install it with `bash scripts/install.sh --offline <bundle>.tar.gz`.

## 8. Hotfixes

Hotfix releases follow the same flow with a patch bump:

1. branch from `main`
2. fix the issue and add an appropriate changelog fragment
3. merge the fix PR
4. prepare the next patch release PR
5. merge the release PR
6. tag the merged release commit

## 9. Recovery when a tag is wrong

If a tag is pushed with the wrong version or wrong commit:

1. delete the incorrect GitHub Release if it was created
2. delete the incorrect git tag
3. fix version metadata / changelog on a new PR
4. tag the correct merged `main` commit

Do not reuse an incorrect tag name for a different commit until the bad release/tag has been removed and the intended target has been verified.
