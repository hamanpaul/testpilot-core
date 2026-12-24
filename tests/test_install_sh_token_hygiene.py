"""Static-content assertions for scripts/install.sh.

These tests encode the contract for the rewritten installer:
- No token leaked into URLs
- Uses GH_TOKEN env var (not set -x)
- No editable plugin paths
- Has --offline branch with --no-index
- Installs core and plugins in one resolver transaction
"""
import pathlib

SH = (pathlib.Path(__file__).resolve().parents[1] / "scripts" / "install.sh").read_text()


def test_no_token_in_url_pattern():
    assert "x-access-token:" not in SH


def test_uses_gh_token_env_and_no_set_x():
    assert "GH_TOKEN" in SH
    assert "set -x" not in SH


def test_askpass_helper_reads_token_from_env_not_literal():
    # I5(a): the GIT_ASKPASS helper must read the token from the EXPORTED env at
    # call time, NOT have the literal secret substituted into the helper file.
    assert "GIT_ASKPASS" in SH
    # The old leaky pattern wrote the token via printf %s substitution:
    #   printf '#!/bin/sh\necho "%s"\n' "$GH_TOKEN"
    assert 'echo "%s"' not in SH, "askpass helper still substitutes the literal token"
    # The helper body must reference $GH_TOKEN (resolved when git calls it), and
    # `exec` would start the external printf with the token in the process list.
    assert "exec printf" not in SH
    assert '"$GH_TOKEN"' in SH


def test_askpass_helper_cleaned_by_exit_trap():
    # I5(b): the helper must be removed via an EXIT trap so it is cleaned even
    # when pip fails under set -euo pipefail (a RETURN trap would not fire).
    assert "ASKPASS_HELPER" in SH
    exit_trap_lines = [
        line for line in SH.splitlines() if "trap" in line and "EXIT" in line
    ]
    assert any("ASKPASS_HELPER" in line for line in exit_trap_lines), exit_trap_lines


def test_no_editable_plugins_path():
    assert "plugins/wifi_llapi" not in SH and "plugins/brcm_fw_upgrade" not in SH


def test_has_offline_branch():
    assert "--offline" in SH and "--no-index" in SH


def test_installs_core_and_plugins_in_one_resolver_transaction():
    # A plugin brings its own dependencies, and its pin on core must be checked.
    assert "--no-deps" not in SH
    assert SH.count('"${SPEC[@]}"') == 2  # the uv branch and the pip branch


def test_invokes_legacy_migration():
    # I1: install.sh must wire in the legacy-migration command (best-effort).
    assert "install-migrate" in SH
    # best-effort: the migration call must not abort the install (|| true)
    assert "install-migrate || true" in SH
