## ADDED Requirements

### Requirement: Installer replaces the environment as a whole
`scripts/install.sh` SHALL collect every package first, build a new environment under `~/.local/share/testpilot/.venv` in one resolver transaction for core and plugins, and keep the previous environment until `testpilot --verify-install` passed in the new one. On any failure the previous environment SHALL be put back. The installer SHALL stop when a plugin of the previous environment would be missing in the new one. It SHALL write the `~/.local/bin/testpilot` wrapper and copy the packaged skill `testpilot-plugin-authoring`. It SHALL NOT install serialwrap or any other board tool. A token SHALL be read only from the environment and SHALL never be printed or placed in a URL.

#### Scenario: New environment does not pass
- **WHEN** a package cannot be installed or `--verify-install` fails
- **THEN** the installer exits non-zero and the previous environment works as before

#### Scenario: A plugin would be lost
- **WHEN** the previous environment has a plugin that the manifest does not list
- **THEN** the installer names the plugin, exits non-zero and leaves the previous environment in use

#### Scenario: Interrupted installation
- **WHEN** an installation was killed after the old environment was moved aside
- **THEN** the next run of the installer puts it back first

### Requirement: Manifest names what is installed
`install-manifest.yaml` SHALL name core and the plugins. The shipped manifest SHALL list no plugin. An operator SHALL be able to use a manifest of their own with `TESTPILOT_MANIFEST` and to select from it with `--plugins <name>[@<version>]`. A plugin without a `version` SHALL get its newest release whose SDK version fits core. A manifest the installer does not understand SHALL be an error. The shipped manifest SHALL never replace an installed core with an older one. CI SHALL check that each declared `api_version` fits core.

#### Scenario: Shipped manifest
- **WHEN** the installer runs without `TESTPILOT_MANIFEST` on a new machine
- **THEN** only core is installed

#### Scenario: Shipped manifest is behind
- **WHEN** the shipped manifest names an older core than the installed one
- **THEN** the installer stops and nothing changes

#### Scenario: Plugin that is not listed
- **WHEN** `--plugins` names a plugin that the manifest does not list
- **THEN** the installer stops and nothing changes

### Requirement: Update runs the installer again
`testpilot --update [REF]` SHALL run the packaged installer again, with the manifest at the git ref `REF` when it is given and with `TESTPILOT_MANIFEST` when it is set. A failed update SHALL leave the previous environment in use and exit non-zero.

#### Scenario: Update at a ref
- **WHEN** the user runs `testpilot --update v1.1.0`
- **THEN** the packages named by `install-manifest.yaml` at `v1.1.0` are installed

#### Scenario: Update fails
- **WHEN** the installer fails during an update
- **THEN** the previous environment is in use and the exit code is not 0

## MODIFIED Requirements

### Requirement: Verify install reports deployment health
`testpilot --verify-install` SHALL run before normal Click dispatch and report from the live environment: core and its version, whether each installed plugin loads and fits the SDK, the results of each plugin's `verify_install()`, the wrapper, the packaged skill, and a `testpilot` that is importable from outside the managed environment. It SHALL fail when core or a plugin cannot be used, and SHALL warn about the wrapper, the skill and a stray installation. It SHALL NOT check board tools; a plugin that needs one reports it in its own `verify_install()`.

#### Scenario: Healthy wheel install passes verification
- **WHEN** core and compatible plugins are installed in the managed environment
- **THEN** `testpilot --verify-install` exits 0 and lists core and each plugin with its version

#### Scenario: API-incompatible plugin fails verification
- **WHEN** an installed plugin's declared `api_version` is incompatible with the installed core `API_VERSION`
- **THEN** `testpilot --verify-install` exits non-zero and names the plugin

#### Scenario: Stray non-managed install warns
- **WHEN** a `testpilot`/`testpilot-core` distribution is importable from outside the managed virtualenv (e.g. a leftover `pip --user` install)
- **THEN** `testpilot --verify-install` warns about the out-of-managed-venv import so the operator can reconcile it

### Requirement: Core distribution is testpilot-core and is never resolved from public PyPI
The core distribution SHALL be named `testpilot-core` (its import package remains `testpilot`), and plugins SHALL declare their dependency on `testpilot-core`. The online path SHALL pass the core wheel and the plugin wheels to one resolver call, so that the plugins' requirement on core is met by the given wheel; the offline path SHALL use `--no-index`.

#### Scenario: Online plugin install does not touch PyPI for core
- **WHEN** the online installer installs core and a plugin
- **THEN** the plugin's requirement on `testpilot-core` is met by the given core wheel, and a plugin that does not accept this core stops the installation

## REMOVED Requirements

### Requirement: Managed installer installs pinned wheels into a managed venv
**Reason**: 原文規定 serialwrap、逐一以 `--no-deps` 安裝，以及在原環境上直接修改；失敗時可能留下壞掉的環境。
**Migration**: 由「Installer replaces the environment as a whole」取代。需要 serialwrap 的 plugin 自己要求使用者安裝，並以 `SERIALWRAP_BIN` 或 `PATH` 找到它。

### Requirement: Top-level update reinstalls pinned wheels and reconciles the plugin set
**Reason**: 原文規定 serialwrap、快照回復，以及自動移除不在 manifest 的 plugin。
**Migration**: 由「Update runs the installer again」取代。從 0.3.x 更新要執行新版的 `install.sh`。

### Requirement: Install manifest pins the compatible component set
**Reason**: 原文規定預設列出 plugin 並固定 serialwrap 版本。
**Migration**: 由「Manifest names what is installed」取代；plugin 列在操作者自己的 manifest。
