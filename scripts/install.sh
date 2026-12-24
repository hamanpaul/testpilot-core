#!/usr/bin/env bash
# ──────────────────────────────────────────────────────────────────────────────
# TestPilot managed installer
#
#   ~/.local/share/testpilot/.venv                 the environment testpilot runs in
#   ~/.local/bin/testpilot                         wrapper, no activation needed
#   ~/.agents/skills/testpilot-plugin-authoring    skill from the installed package
#
# Usage:
#   bash scripts/install.sh [--plugins <csv>] [--offline <bundle.tar.gz>]
#
# Environment:
#   TESTPILOT_INSTALL_TOKEN  GitHub token (preferred); GH_TOKEN is the fallback
#   TESTPILOT_REF            git ref to fetch install-manifest.yaml from (default: HEAD)
#   TESTPILOT_MANIFEST       local manifest to use instead of fetching one
#   TESTPILOT_HOME           default ~/.local/share/testpilot
#   TESTPILOT_BIN_DIR        default ~/.local/bin
#   TESTPILOT_SKILLS_DIR     default ~/.agents/skills
#
# Every run builds a new environment. The old one is moved to .venv.prev and is
# deleted only after the new one passed `testpilot --verify-install`; on any
# failure it is moved back.
#
# SECURITY: tokens are never put into a URL, a file or the output.
# ──────────────────────────────────────────────────────────────────────────────
set -euo pipefail

BOLD="\033[1m"
GREEN="\033[32m"
YELLOW="\033[33m"
RED="\033[31m"
CYAN="\033[36m"
RESET="\033[0m"

info()  { echo -e "${CYAN}[INFO]${RESET}  $*"; }
ok()    { echo -e "${GREEN}[OK]${RESET}    $*"; }
warn()  { echo -e "${YELLOW}[WARN]${RESET}  $*"; }
fail()  { echo -e "${RED}[FAIL]${RESET}  $*" >&2; exit 1; }

TESTPILOT_HOME="${TESTPILOT_HOME:-${HOME}/.local/share/testpilot}"
TESTPILOT_BIN_DIR="${TESTPILOT_BIN_DIR:-${HOME}/.local/bin}"
TESTPILOT_SKILLS_DIR="${TESTPILOT_SKILLS_DIR:-${HOME}/.agents/skills}"
TESTPILOT_REF="${TESTPILOT_REF:-}"
TESTPILOT_MANIFEST="${TESTPILOT_MANIFEST:-}"
CORE_REPO="hamanpaul/testpilot-core"
SKILL_NAME="testpilot-plugin-authoring"

VENV="${TESTPILOT_HOME}/.venv"
PREVIOUS="${VENV}.prev"
OFFLINE_BUNDLE=""
SELECTED_PLUGINS=""

while [[ $# -gt 0 ]]; do
    case "$1" in
        --plugins) SELECTED_PLUGINS="${2:-}"; shift 2 ;;
        --offline) OFFLINE_BUNDLE="${2:-}"; shift 2 ;;
        *)         fail "Unknown argument: $1" ;;
    esac
done
SELECTED_PLUGINS="${SELECTED_PLUGINS//[[:space:]]/,}"

WORK="$(mktemp -d)"
ASKPASS_HELPER="${WORK}/askpass"
trap 'rm -rf "$WORK" "$ASKPASS_HELPER"' EXIT

# ── Which plugin release fits this core ──────────────────────────────────────
# Same rule as the plugin loader: same major, and core's minor is not older.
_api_compatible() {
    local plugin_api="$1" core_api="$2"
    [[ -n "$plugin_api" && -n "$core_api" ]] || return 1
    [[ "${plugin_api%%.*}" == "${core_api%%.*}" ]] || return 1
    [[ "${core_api#*.}" -ge "${plugin_api#*.}" ]] 2>/dev/null || return 1
}

# Core's SDK version, read from the wheel; prints nothing when it cannot be read.
_read_wheel_api_version() {
    python3 - "$1" <<'PY' 2>/dev/null || true
import re, sys, zipfile
with zipfile.ZipFile(sys.argv[1]) as wheel:
    for name in wheel.namelist():
        if name.endswith("testpilot/api/__init__.py"):
            found = re.search(r'API_VERSION\s*=\s*["\']([0-9]+\.[0-9]+)', wheel.read(name).decode("utf-8", "replace"))
            if found:
                print(found.group(1))
                break
PY
}

_resolve_latest_version() {
    local repo="$1" tag
    tag="$(gh release view --repo "$repo" --json tagName --jq .tagName 2>/dev/null)" || tag=""
    if [[ -z "$tag" ]]; then
        echo "[FAIL]  Could not resolve latest release for ${repo} (no release / no access)." >&2
        return 1
    fi
    printf '%s\n' "${tag#v}"
}

# The SDK version a plugin release asks for (its api-version.txt asset); empty when there is none.
_read_release_api_version() {
    gh release download "$2" --repo "$1" --pattern 'api-version.txt' --output - 2>/dev/null \
        | tr -d '[:space:]' || true
}

# Newest plugin release that fits core. When no release says which SDK it needs,
# the latest one is taken and the check after the installation decides.
_resolve_compatible_plugin() {
    local repo="$1" core_api="$2" saw_metadata="false" tag api
    local -a tags
    mapfile -t tags < <(gh release list --repo "$repo" --json tagName --jq '.[].tagName' 2>/dev/null)
    if [[ "${#tags[@]}" -eq 0 ]]; then
        echo "[FAIL]  Could not list releases for ${repo} (no release / no access)." >&2
        return 1
    fi
    for tag in "${tags[@]}"; do
        api="$(_read_release_api_version "$repo" "$tag")"
        [[ -n "$api" ]] || continue
        saw_metadata="true"
        if _api_compatible "$api" "$core_api"; then
            printf '%s\n' "${tag#v}"
            return 0
        fi
    done
    if [[ "$saw_metadata" == "true" ]]; then
        echo "[FAIL]  No API-compatible release for ${repo} (core provides SDK API ${core_api:-unknown}); pin one with --plugins ${repo##*/}@<version>." >&2
        return 1
    fi
    _resolve_latest_version "$repo"
}

# ── 1. Collect everything to install; the managed environment is not touched ─
declare -a SPEC=()

_collect_offline() {
    info "Offline bundle: ${OFFLINE_BUNDLE}"
    [[ -f "$OFFLINE_BUNDLE" ]] || fail "Bundle file not found: ${OFFLINE_BUNDLE}"
    local sums="${OFFLINE_BUNDLE}.SHA256SUMS" expected actual
    [[ -f "$sums" ]] || fail "SHA256SUMS sidecar not found: ${sums}"
    expected="$(awk 'NR==1{print $1}' "$sums")"
    actual="$(sha256sum "$OFFLINE_BUNDLE" | awk '{print $1}')"
    [[ "$expected" == "$actual" ]] \
        || fail "Bundle checksum verification FAILED (expected=${expected}, got=${actual}). Bundle may be corrupt or tampered."
    ok "Bundle checksum verified"

    local name running
    name="$(basename "$OFFLINE_BUNDLE")"
    if [[ "$name" =~ cp([0-9]+) ]]; then
        running="$(python3 -c 'import sys; print("%d%d" % sys.version_info[:2])')"
        [[ "${BASH_REMATCH[1]}" == "$running" ]] \
            || fail "Python version mismatch: bundle requires cp${BASH_REMATCH[1]} but running python is cp${running}. Install the correct python version or obtain a matching bundle."
    else
        warn "Bundle name has no cp<XY> token; skipping python version check."
    fi
    if [[ "$name" =~ linux-([A-Za-z0-9_]+)-cp ]]; then
        [[ "${BASH_REMATCH[1]}" == "$(uname -m)" ]] \
            || fail "Architecture mismatch: bundle is for linux-${BASH_REMATCH[1]} but this machine is $(uname -m). Obtain a bundle built for $(uname -m)."
    else
        warn "Bundle name has no linux-<arch> token; skipping architecture check."
    fi

    tar -xzf "$OFFLINE_BUNDLE" -C "$WORK"
    local wheels
    wheels="$(find "$WORK" -maxdepth 2 -type d -name wheelhouse | head -n 1)"
    [[ -n "$wheels" ]] || fail "Could not find 'wheelhouse/' inside extracted bundle."
    [[ -f "${wheels%/*}/requirements.txt" ]] || fail "Could not find 'requirements.txt' inside extracted bundle."
    SPEC=(--no-index --find-links "$wheels" -r "${wheels%/*}/requirements.txt")
}

# Add one package: its release wheel, or the tagged source when the release has no wheel.
_collect() {
    local repo="$1" version="$2" label="$3" dir="${WORK}/$3"
    info "Downloading ${label} ${version} from ${repo} ..."
    mkdir -p "$dir"
    if gh release download "v${version}" --repo "$repo" --pattern "*.whl" --dir "$dir" 2>/dev/null; then
        SPEC+=("$dir"/*.whl)
        ok "Wheel downloaded: ${label}"
        return
    fi
    warn "No wheel asset for ${label} ${version}; using git+https"
    if [[ -n "${GH_TOKEN:-}" ]]; then
        # git asks this helper for the password; it reads the token from the environment.
        printf '#!/bin/sh\nprintf '\''%%s\\n'\'' "$GH_TOKEN"\n' > "$ASKPASS_HELPER"
        chmod 700 "$ASKPASS_HELPER"
        export GIT_ASKPASS="$ASKPASS_HELPER"
    fi
    SPEC+=("git+https://github.com/${repo}@v${version}")
}

_collect_online() {
    command -v python3 >/dev/null 2>&1 || fail "python3 not found. Please install Python 3.11+."
    command -v gh      >/dev/null 2>&1 || fail "gh (GitHub CLI) not found. Install from https://cli.github.com/"
    python3 -c 'import sys; sys.exit(sys.version_info < (3, 11))' \
        || fail "Python 3.11+ required, found $(python3 -V 2>&1)"
    ok "$(python3 -V)"

    GH_TOKEN="${TESTPILOT_INSTALL_TOKEN:-${GH_TOKEN:-}}"
    if [[ -n "$GH_TOKEN" ]]; then
        export GH_TOKEN
    else
        warn "No GH_TOKEN / TESTPILOT_INSTALL_TOKEN found; gh CLI will use its own auth"
    fi

    local manifest="$TESTPILOT_MANIFEST"
    if [[ -z "$manifest" ]]; then
        manifest="${WORK}/install-manifest.yaml"
        info "Fetching install-manifest.yaml from ${CORE_REPO}${TESTPILOT_REF:+ @ ${TESTPILOT_REF}} ..."
        gh api "repos/${CORE_REPO}/contents/install-manifest.yaml${TESTPILOT_REF:+?ref=${TESTPILOT_REF}}" \
            -H "Accept: application/vnd.github.raw" > "$manifest" \
            || fail "Failed to fetch install-manifest.yaml from ${CORE_REPO}"
    fi

    # Any other top-level key ends a section, so the values of an unknown section
    # can never be taken for those of the last plugin. build-bundle.sh has the same text.
    local parsed line core_version="" core_api="" installed plugin name repo version wanted
    local -a plugins=()
    parsed="$(python3 - "$manifest" <<'PY'
import re, sys
section, core, plugins = "", {}, []
for line in open(sys.argv[1], encoding="utf-8-sig"):
    line = re.sub(r"(^|\s)#.*", "", line).rstrip()
    top = re.match(r"([\w-]+):\s*(.*)", line)
    item = re.match(r"""\s*(-\s+)?([\w-]+):\s*["']?([^\s"']*)""", line)
    understood = item or line in ("", "---")
    if top:
        section, understood = top.group(1), top.group(2) in ("", "[]")
    elif section == "core" and item:
        core[item.group(2)] = item.group(3)
    elif section == "plugins" and item:
        if item.group(1):
            plugins.append({})
        understood = plugins
        if plugins:
            plugins[-1][item.group(2)] = item.group(3)
    if not understood and section in ("", "core", "plugins"):
        sys.exit("not understood: " + line.strip())
print("CORE_REPO=" + core.get("repo", ""))
print("CORE_VERSION=" + core.get("version", ""))
for plugin in plugins:
    print("PLUGIN=" + "|".join(plugin.get(key, "") for key in ("name", "repo", "version")))
PY
)" || fail "Cannot read the install manifest: ${manifest}"
    while IFS= read -r line; do
        case "$line" in
            CORE_REPO=?*)   CORE_REPO="${line#CORE_REPO=}" ;;    # a manifest of your own may name a fork
            CORE_VERSION=*) core_version="${line#CORE_VERSION=}" ;;
            PLUGIN=*)       plugins+=("${line#PLUGIN=}") ;;
        esac
    done <<< "$parsed"

    [[ -n "$core_version" ]] || core_version="$(_resolve_latest_version "$CORE_REPO")" \
        || fail "Could not resolve latest core release for ${CORE_REPO}."
    # The default manifest can be behind a release; it never takes core back.
    if [[ -z "$TESTPILOT_MANIFEST" ]]; then
        installed="$(compgen -G "${VENV}/lib/python*/site-packages/testpilot_core-*.dist-info" | head -n 1 || true)"
        installed="${installed##*/testpilot_core-}"
        installed="${installed%.dist-info}"
        [[ "$(printf '%s\n' "$installed" "$core_version" | sort -V | tail -n 1)" == "$core_version" ]] \
            || fail "The install manifest names core ${core_version}, older than the installed ${installed}. Nothing was changed."
    fi
    _collect "$CORE_REPO" "$core_version" "core"
    compgen -G "${WORK}/core/*.whl" >/dev/null && core_api="$(_read_wheel_api_version "$WORK"/core/*.whl)"
    info "Core ${core_version}, SDK API ${core_api:-unknown}"

    for wanted in ${SELECTED_PLUGINS//,/ }; do
        printf '%s\n' "${plugins[@]:-}" | cut -d'|' -f1 | grep -qxF -- "${wanted%@*}" \
            || fail "Plugin ${wanted%@*} is not in the install manifest. Nothing was changed."
    done
    for plugin in "${plugins[@]:-}"; do
        IFS='|' read -r name repo version <<< "$plugin"
        [[ -n "$name" ]] || continue
        if [[ -n "$SELECTED_PLUGINS" ]]; then
            wanted="$(tr ',' '\n' <<< "$SELECTED_PLUGINS" | grep -E "^${name}(@|\$)" | head -n 1 || true)"
            [[ -n "$wanted" ]] || continue
            [[ "$wanted" == *@* ]] && version="${wanted#*@}"
        fi
        [[ -n "$version" ]] || version="$(_resolve_compatible_plugin "$repo" "$core_api")" \
            || fail "No installable release for plugin ${name} (${repo}). Nothing was changed."
        _collect "$repo" "$version" "plugin-${name}"
    done
}

# ── 2. Replace the environment ───────────────────────────────────────────────
_put_back() {
    rm -rf "$VENV"
    [[ -d "$PREVIOUS" ]] || return 0
    mv "$PREVIOUS" "$VENV"
    warn "The previous installation was put back."
}

_plugins() {
    "$PYTHON" -I -c 'import glob, sys
from importlib.metadata import distributions
found = distributions(path=glob.glob(sys.argv[1] + "/lib/python*/site-packages"))
print(*sorted({e.name for d in found for e in d.entry_points if e.group == "testpilot.plugins"}), sep="\n")' "$1"
}

mkdir -p "$TESTPILOT_HOME"
exec 9> "${TESTPILOT_HOME}/.lock"
flock -n 9 || fail "Another installer is running. Nothing was changed."
[[ -d "$PREVIOUS" ]] && _put_back    # an earlier run was stopped before it was done

if [[ -n "$OFFLINE_BUNDLE" ]]; then _collect_offline; else _collect_online; fi
PYTHON="$(python3 -c 'import sys; print(sys._base_executable)')"    # python3 can be the one in .venv
[[ -d "$VENV" ]] && mv "$VENV" "$PREVIOUS"
trap '_put_back; rm -rf "$WORK" "$ASKPASS_HELPER"' EXIT

info "Creating ${VENV} ..."
# One resolver transaction for core and plugins: a plugin's own requirements are
# installed too, and a plugin that does not accept this core stops the installation.
if command -v uv >/dev/null 2>&1; then
    uv venv "$VENV" --python "$PYTHON"
    [[ -x "${VENV}/bin/python" ]] || fail "Virtualenv creation failed: ${VENV}/bin/python is missing or not executable."
    uv pip install --python "${VENV}/bin/python" "${SPEC[@]}"
else
    "$PYTHON" -m venv "$VENV" || fail "Virtualenv creation failed (python3 -m venv)."
    "${VENV}/bin/python" -m pip uninstall --quiet --yes setuptools    # before: a plugin may ask for it
    "${VENV}/bin/python" -m pip install --disable-pip-version-check --no-compile "${SPEC[@]}"
    # Nothing uses pip afterwards, and it is larger than testpilot with all its dependencies.
    "${VENV}/bin/python" -m pip uninstall --quiet --yes pip
fi

if [[ -d "$PREVIOUS" ]]; then
    lost="$(LC_ALL=C comm -23 <(_plugins "$PREVIOUS") <(_plugins "$VENV"))"
    [[ -z "$lost" ]] || fail "Not part of this installation: ${lost//$'\n'/, }.
        Keep it: list it in a manifest of your own (TESTPILOT_MANIFEST) with a release for this core.
        Drop it: rename ${VENV}, run the installer again, then delete the renamed folder."
fi

info "Running post-install gate: testpilot --verify-install ..."
TESTPILOT_HOME="$WORK" TESTPILOT_BIN_DIR="$WORK" "${VENV}/bin/testpilot" --verify-install \
    || fail "Post-install gate FAILED. The installation may be incomplete."
mkdir -p "$TESTPILOT_BIN_DIR" "$TESTPILOT_SKILLS_DIR"
printf '#!/usr/bin/env sh\nexec "%s" "$@"\n' "${VENV}/bin/testpilot" > "${TESTPILOT_BIN_DIR}/testpilot"
chmod +x "${TESTPILOT_BIN_DIR}/testpilot"
trap 'rm -rf "$WORK" "$ASKPASS_HELPER"' EXIT
[[ ! -d "$PREVIOUS" ]] || mv "$PREVIOUS" "${VENV}.old.$$"    # from here on the new one counts
rm -rf "${VENV}".old.* "${TESTPILOT_HOME}/.wheel-cache" "${TESTPILOT_HOME}/.last-good.txt" \
    || warn "Some old files in ${TESTPILOT_HOME} could not be deleted."
ok "Installed: ${VENV}"

# ── 3. Skill, leftovers of older installation methods ────────────────────────
"${VENV}/bin/python" -c '
import importlib.resources, pathlib, shutil, sys
target = pathlib.Path(sys.argv[1])
source = importlib.resources.files("testpilot") / "_skills" / target.name
if not source.is_dir():
    sys.exit("This testpilot-core has no skill " + target.name + ".")
if target.is_symlink():
    target.unlink()
elif target.exists():
    shutil.rmtree(target)
shutil.copytree(str(source), str(target))
' "${TESTPILOT_SKILLS_DIR}/${SKILL_NAME}" && ok "Skill copied: ${TESTPILOT_SKILLS_DIR}/${SKILL_NAME}" \
    || warn "The skill was not copied."

"${VENV}/bin/testpilot" install-migrate || true

echo ""
echo -e "${BOLD}${GREEN}TestPilot is installed.${RESET}"
echo "  Environment : ${VENV}"
echo "  Command     : ${TESTPILOT_BIN_DIR}/testpilot"
echo "  Skills      : ${TESTPILOT_SKILLS_DIR}"
echo ""
echo "  Add ${TESTPILOT_BIN_DIR} to your PATH if it is not there yet, then run: testpilot --version"
