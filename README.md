# Devcontainer for Claude Code, Codex, Pi, and Oh My Pi

Run the configurator in the workspace you want to configure:

```bash
uvx --from . configure-devcontainer
```

Or run it from GitHub:

```bash
uvx --from git+https://github.com/mattfeng/devcontainer-base.git configure-devcontainer
```

After publishing/installing the package:

```bash
uvx codex-claude-devcontainer-configurator
```

It configures the current directory by default. To target another workspace:

```bash
uvx --from . configure-devcontainer --workspace /path/to/workspace
```

The configurator prompts for:

- Configuration to create or update (`linux` or `macos`), defaulting to the
  detected host OS.
  When creating the other platform configuration, you can choose whether to
  use the existing configuration's answers as defaults.
- GPU access: no GPUs, all GPUs, or one specific GPU device
- Host TCP ports the container can reach through `host.docker.internal`
- Workspace paths to mask from the container, defaulting to `.jj` and `.git`.
  The configurator also detects `.venv` directories and asks before adding newly
  discovered ones to this list.
- Workspace paths to mount read-only in the container, defaulting to
  `.devcontainer` plus detected npm, Yarn, and uv lockfiles under the workspace.
  Project manifests such as `package.json` and `pyproject.toml` remain writable.
  The scan skips hidden directories and dependency/generated directories such
  as `.next` and `node_modules`.
- Other host project folders to mount read-only as subdirectories of
  `/workspace/reference`. Enter one folder per line using an absolute path or a
  path relative to the configured workspace. For example, `../shared-api` is
  available inside the container at `/workspace/reference/shared-api`.
  Reference folders must exist outside the main workspace, and their final
  folder names must be unique because those names become their
  `/workspace/reference` subdirectories.

The main project is mounted at `/workspace/<project-folder-name>` and used as
the container's workspace folder. This project mount is writable, while its
`/workspace` parent is read-only. Reference projects sit alongside it under
`/workspace/reference/` and are also mounted read-only.

To exchange files without putting them in the project, use `/tmp/host-shared`
inside the container. It is a read/write bind mount of a host directory named
`devcontainer-shared-<project-folder-name>-<id-prefix>` under the host's `$TMPDIR`
(or `/tmp` when unset). The suffix is the first four characters of the stable
devcontainer ID. Startup creates this directory with owner-only permissions and
prints its host path in the Dev Container log. The bind-mount source is a symlink
at `.devcontainer-mounts-<devcontainerId>/shared` under the same temporary root.
Its parent is a private directory with mode `0700`, rather than a symlink
directly in sticky `/tmp`, so Linux's protected-symlink rule permits Docker
to follow it.
The directory is reused across starts and rebuilds. Containers with the same
project folder name and four-character ID prefix share it.
These are temporary files: host temporary-directory cleanup may remove them,
and startup recreates the directory and symlink if needed.

For each setting, the configurator shows the current value and asks whether to
change it. If you choose to change it, it opens `$VISUAL` or `$EDITOR` with the
current value already filled in, falling back to `nano` or `vi`. Save an empty
file to clear list-style settings such as ports or workspace paths.
On reruns, the configurator scans again for newly added lockfiles and
asks whether to edit and append them to the read-only mounts.
It also detects when the installed configurator has a newer devcontainer
template and asks before upgrading the generated files. Accepting the upgrade
refreshes the devcontainer even when none of the saved options changed;
declining leaves the existing configuration untouched.

The generated files are defined by editable Jinja2 templates in
`src/devcontainer_configurator/templates/`. Each invocation creates or updates
one platform's `Dockerfile`, `devcontainer.json`, and `init-firewall.sh` under
`.devcontainer/linux/` or `.devcontainer/macos/`. Rerun the configurator and
select the other platform to create both configurations. Existing managed
single-configuration layouts are migrated into the platform directories when
you accept the template upgrade.

Start a container with the generated helper:

```bash
./devcontainer_start.sh
```

It prompts for an available configuration, defaulting to the detected host OS
(or the only available configuration). It runs `devcontainer up` with the
selected configuration and the workspace containing the script, regardless of
your current directory. Docker must be running, and the Dev Container CLI must
be installed (`npm install -g @devcontainers/cli`).

The image includes the Claude Code, Codex, [Pi](https://pi.dev/), and
[Oh My Pi](https://omp.sh/) agent harnesses. Run `pi` for Pi or `omp` for Oh My
Pi. Their configuration is kept in separate named volumes so it survives
container rebuilds.
It writes managed file hashes to
`.devcontainer/.managed-file-hashes.json`.
If `.devcontainer/` already exists and was not generated by this tool, the
configurator quits without modifying it.

The configurator also stores answers separately for each platform in
`.devcontainer-configurator.json`, so it can be rerun after deleting and
recreating the dev container.
