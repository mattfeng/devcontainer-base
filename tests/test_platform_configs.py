from __future__ import annotations

import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))

from devcontainer_configurator import cli


def answers(host_os: str, port: int = 5432) -> dict[str, Any]:
    return {
        "version": cli.CONFIG_VERSION,
        "host_os": host_os,
        "host_ports": [port],
        "masked_paths": [".git", "secret.txt"],
        "read_only_paths": [".devcontainer"],
        "gpu": {"mode": "device", "device": "0"},
        cli.REFERENCE_PATHS_KEY: [],
    }


def snapshot(directory: Path) -> dict[str, bytes]:
    return {
        str(path.relative_to(directory)): path.read_bytes()
        for path in directory.rglob("*")
        if path.is_file()
    }


class PlatformConfigurationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.workspace = Path(self.temporary.name) / "workspace with spaces"
        self.workspace.mkdir()
        (self.workspace / "secret.txt").write_text("secret", encoding="utf-8")
        self.directory = self.workspace / cli.DEVCONTAINER_DIRNAME

    def configure(
        self, host_os: str, inherit: bool = False, upgrade: bool = True
    ) -> list[str]:
        def respond(question: str) -> bool:
            if "default responses" in question:
                return inherit
            return upgrade if "Upgrade" in question else False

        with patch.object(
            cli.platform, "system", return_value={"linux": "Linux", "macos": "Darwin"}[host_os]
        ), patch.object(cli, "prompt_change", side_effect=respond) as prompts, patch(
            "builtins.print"
        ):
            self.assertEqual(cli.configure(self.workspace), 0)
        return [call.args[0] for call in prompts.call_args_list]

    def seed(self, configs: dict[str, dict[str, Any]]) -> None:
        cli.write_json(
            self.workspace / cli.ROOT_STATE_FILENAME,
            {"version": cli.CONFIG_VERSION, "configs": configs},
        )

    def saved(self) -> dict[str, dict[str, Any]]:
        return cli.read_json(self.workspace / cli.ROOT_STATE_FILENAME)["configs"]

    def test_missing_platform_can_inherit_or_reject_defaults_in_both_directions(self) -> None:
        for first, second in (("linux", "macos"), ("macos", "linux")):
            for inherit in (True, False):
                with self.subTest(first=first, inherit=inherit):
                    if self.directory.exists():
                        shutil.rmtree(self.directory)
                    (self.workspace / cli.LAUNCHER_FILENAME).unlink(missing_ok=True)
                    self.seed({first: answers(first)})
                    self.configure(first)
                    original = snapshot(self.directory / first)
                    saved_original = self.saved()[first]
                    questions = self.configure(second, inherit=inherit)
                    saved = self.saved()
                    self.assertEqual(set(saved), {"linux", "macos"})
                    self.assertEqual(saved[first], saved_original)
                    self.assertEqual(snapshot(self.directory / first), original)
                    self.assertEqual(saved[second]["host_os"], second)
                    self.assertEqual(saved[second]["host_ports"], [5432] if inherit else [])
                    self.assertEqual(saved[second]["gpu"], answers(first)["gpu"] if inherit else cli.DEFAULT_GPU)
                    self.assertEqual(sum("default responses" in q for q in questions), 1)
                    self.assertFalse((self.directory / "devcontainer.json").exists())
                    cli.validate_generated_devcontainer(
                        self.directory, cli.read_json(self.directory / cli.MARKER_FILENAME)
                    )

    def test_other_platform_can_be_selected_on_the_same_host(self) -> None:
        self.seed({"linux": answers("linux")})
        self.configure("linux")
        with patch.object(cli.platform, "system", return_value="Linux"), patch(
            "builtins.input", side_effect=["y", "y", "n", "n", "n", "n", "n"]
        ) as prompts, patch.object(
            cli, "edit_prompt_value", return_value="macos\n"
        ), patch("builtins.print"):
            self.assertEqual(cli.configure(self.workspace), 0)
        self.assertIn("default responses", prompts.call_args_list[1].args[0])
        self.assertEqual(self.saved()["macos"]["host_ports"], [5432])
        self.assertEqual(set(self.saved()), {"linux", "macos"})

    def test_existing_platform_uses_its_own_answers_without_copy_prompt(self) -> None:
        self.seed({"linux": answers("linux", 3000), "macos": answers("macos", 5000)})
        self.configure("linux")
        questions = self.configure("macos")
        self.assertFalse(any("default responses" in q for q in questions))
        self.assertEqual(self.saved()["linux"]["host_ports"], [3000])
        self.assertEqual(self.saved()["macos"]["host_ports"], [5000])

    def test_nested_build_context_and_file_masks_exist_for_each_platform(self) -> None:
        self.seed({host_os: answers(host_os) for host_os in ("linux", "macos")})
        self.configure("linux")
        for host_os in ("linux", "macos"):
            with self.subTest(host_os=host_os):
                directory = self.directory / host_os
                config = cli.read_json(directory / "devcontainer.json")
                self.assertIn(
                    "source=${localWorkspaceFolder}/devcontainer_start.sh,"
                    "target=/workspace/${localWorkspaceFolderBasename}/devcontainer_start.sh,"
                    "type=bind,readonly",
                    config["mounts"],
                )
                context = directory / config["build"]["context"]
                self.assertTrue((context / config["build"]["dockerfile"]).is_file())
                self.assertTrue((context / "init-firewall.sh").is_file())
                self.assertTrue((directory / "init-firewall.sh").stat().st_mode & 0o111)
                self.assertIn(
                    "source=${localWorkspaceFolder}/.devcontainer/" + host_os
                    + "/.empty-mask,target=/workspace/${localWorkspaceFolderBasename}/secret.txt,type=bind,readonly",
                    config["mounts"],
                )
                self.assertEqual((directory / cli.MASKED_FILE_PLACEHOLDER).read_bytes(), b"")
                self.assertNotIn(".X11-unix", (directory / "devcontainer.json").read_text())
                shared_source = "${localEnv:TMPDIR:/tmp}/.devcontainer-mounts-${devcontainerId}/shared"
                self.assertEqual(config["initializeCommand"][-1], shared_source)
                self.assertIn(
                    f"source={shared_source},target=/tmp/host-shared,type=bind",
                    config["mounts"],
                )
        self.assertTrue((self.workspace / cli.LAUNCHER_FILENAME).stat().st_mode & 0o111)
        self.assertFalse((self.directory / "start.sh").exists())

    def test_launcher_mount_is_always_read_only_without_duplicates(self) -> None:
        mount = (
            "source=${localWorkspaceFolder}/devcontainer_start.sh,"
            "target=/workspace/${localWorkspaceFolderBasename}/devcontainer_start.sh,"
            "type=bind,readonly"
        )
        for host_os in ("linux", "macos"):
            for read_only_paths in ([], [cli.LAUNCHER_FILENAME]):
                with self.subTest(host_os=host_os, read_only_paths=read_only_paths):
                    config = cli.build_devcontainer_json(
                        [], [], read_only_paths, cli.DEFAULT_GPU, host_os=host_os
                    )
                    self.assertEqual(config["mounts"].count(mount), 1)

    def test_launcher_cannot_be_masked_instead_of_mounted_read_only(self) -> None:
        with self.assertRaisesRegex(ValueError, "both masked and read-only"):
            cli.build_devcontainer_json(
                [], [cli.LAUNCHER_FILENAME], [], cli.DEFAULT_GPU, host_os="linux"
            )

    def create_legacy(self) -> None:
        config = answers("linux")
        files = cli.render_files([5432], [], [".devcontainer"], config["gpu"], host_os="linux")
        self.directory.mkdir()
        for name, content in files.items():
            (self.directory / name).write_text(content, encoding="utf-8")
        marker = cli.build_marker(config, files)
        marker[cli.TEMPLATE_FINGERPRINT_KEY] = "older-template"
        cli.write_json(self.directory / cli.MARKER_FILENAME, marker)
        cli.write_json(self.workspace / cli.ROOT_STATE_FILENAME, config)

    def test_legacy_layout_migrates_and_retains_other_platform_answers(self) -> None:
        self.create_legacy()
        questions = self.configure("macos", inherit=True)
        self.assertTrue(any("Upgrade" in q for q in questions))
        self.assertEqual(set(self.saved()), {"linux", "macos"})
        for host_os in ("linux", "macos"):
            self.assertTrue((self.directory / host_os / "devcontainer.json").is_file())
            self.assertEqual(self.saved()[host_os]["host_ports"], [5432])
        for name in cli.MANAGED_FILES + [cli.MASKED_FILE_PLACEHOLDER]:
            self.assertFalse((self.directory / name).exists())
        cli.validate_generated_devcontainer(
            self.directory, cli.read_json(self.directory / cli.MARKER_FILENAME)
        )

    def test_declining_legacy_upgrade_leaves_everything_untouched(self) -> None:
        self.create_legacy()
        before = snapshot(self.workspace)
        questions = self.configure("macos", upgrade=False)
        self.assertEqual(snapshot(self.workspace), before)
        self.assertEqual(len(questions), 1)

    def test_remembered_platforms_can_restore_deleted_devcontainer_directory(self) -> None:
        self.seed({host_os: answers(host_os) for host_os in ("linux", "macos")})
        self.configure("linux")
        before = snapshot(self.directory)
        launcher_before = (self.workspace / cli.LAUNCHER_FILENAME).read_bytes()
        shutil.rmtree(self.directory)
        self.configure("linux")
        self.assertEqual(snapshot(self.directory), before)
        self.assertEqual(
            (self.workspace / cli.LAUNCHER_FILENAME).read_bytes(), launcher_before
        )

    def test_edited_managed_files_are_not_overwritten(self) -> None:
        for relative in (cli.LAUNCHER_MANAGED_PATH, "linux/devcontainer.json", "macos/Dockerfile"):
            with self.subTest(relative=relative):
                if self.directory.exists():
                    shutil.rmtree(self.directory)
                (self.workspace / cli.LAUNCHER_FILENAME).unlink(missing_ok=True)
                self.seed({host_os: answers(host_os) for host_os in ("linux", "macos")})
                self.configure("linux")
                path = self.directory / relative
                path.write_text(path.read_text(encoding="utf-8") + "\nchanged", encoding="utf-8")
                before = snapshot(self.workspace)
                with self.assertRaisesRegex(ValueError, "modified since generation"):
                    self.configure("macos")
                self.assertEqual(snapshot(self.workspace), before)

    def test_unmanaged_target_file_is_not_overwritten(self) -> None:
        self.seed({"linux": answers("linux")})
        self.configure("linux")
        (self.directory / "macos").mkdir()
        (self.directory / "macos" / "devcontainer.json").write_text("{}", encoding="utf-8")
        before = snapshot(self.workspace)
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.configure("macos")
        self.assertEqual(snapshot(self.workspace), before)

    def test_old_launcher_is_migrated_to_workspace_root(self) -> None:
        self.seed({"linux": answers("linux")})
        self.configure("linux")
        marker_path = self.directory / cli.MARKER_FILENAME
        marker = cli.read_json(marker_path)
        launcher = self.workspace / cli.LAUNCHER_FILENAME
        launcher.rename(self.directory / "start.sh")
        marker["managed_files"]["start.sh"] = marker["managed_files"].pop(
            cli.LAUNCHER_MANAGED_PATH
        )
        marker[cli.TEMPLATE_FINGERPRINT_KEY] = "older-template"
        cli.write_json(marker_path, marker)
        questions = self.configure("linux")
        self.assertTrue(any("Upgrade" in q for q in questions))
        self.assertTrue(launcher.is_file())
        self.assertFalse((self.directory / "start.sh").exists())
        self.assertIn(
            cli.LAUNCHER_MANAGED_PATH, cli.read_json(marker_path)["managed_files"]
        )
        cli.validate_generated_devcontainer(self.directory, cli.read_json(marker_path))

    def test_restore_does_not_overwrite_edited_root_launcher(self) -> None:
        self.seed({"linux": answers("linux")})
        self.configure("linux")
        shutil.rmtree(self.directory)
        launcher = self.workspace / cli.LAUNCHER_FILENAME
        launcher.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
        before = snapshot(self.workspace)
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.configure("linux")
        self.assertEqual(snapshot(self.workspace), before)

    def test_unmanaged_root_launcher_is_not_overwritten(self) -> None:
        launcher = self.workspace / cli.LAUNCHER_FILENAME
        launcher.write_text("#!/bin/sh\necho custom\n", encoding="utf-8")
        before = snapshot(self.workspace)
        with self.assertRaisesRegex(ValueError, "already exists"):
            self.configure("linux")
        self.assertEqual(snapshot(self.workspace), before)

    def test_unmanaged_devcontainer_directory_is_not_modified(self) -> None:
        self.directory.mkdir()
        (self.directory / "devcontainer.json").write_text("{}", encoding="utf-8")
        before = snapshot(self.workspace)
        with self.assertRaisesRegex(ValueError, "was not generated"):
            self.configure("linux")
        self.assertEqual(snapshot(self.workspace), before)


class LauncherTests(unittest.TestCase):
    def setUp(self) -> None:
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.workspace = self.root / "workspace with spaces"
        self.directory = self.workspace / cli.DEVCONTAINER_DIRNAME
        self.directory.mkdir(parents=True)
        self.launcher = self.workspace / cli.LAUNCHER_FILENAME
        self.launcher.write_text(cli.render_template(cli.LAUNCHER_TEMPLATE_NAME), encoding="utf-8")
        self.launcher.chmod(0o755)
        self.bin = self.root / "bin"
        self.bin.mkdir()
        self.command("uname", 'printf "%s\\n" "$TEST_HOST_OS"\n')
        dirname = shutil.which("dirname")
        assert dirname is not None
        (self.bin / "dirname").symlink_to(dirname)
        self.command("devcontainer", 'printf "%s\\n" "$@" > "$CALL_LOG"\nexit "${CLI_STATUS:-0}"\n')
        self.call_log = self.root / "call-log"

    def command(self, name: str, body: str) -> None:
        path = self.bin / name
        path.write_text("#!/bin/sh\n" + body, encoding="utf-8")
        path.chmod(0o755)

    def add_config(self, host_os: str) -> None:
        directory = self.directory / host_os
        directory.mkdir(exist_ok=True)
        (directory / "devcontainer.json").write_text("{}", encoding="utf-8")

    def run_launcher(
        self, system: str, selection: str, status: int = 0
    ) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            [str(self.launcher)], cwd=self.root, input=selection, text=True,
            capture_output=True, timeout=10,
            env={**os.environ, "PATH": str(self.bin), "TEST_HOST_OS": system,
                 "CALL_LOG": str(self.call_log), "CLI_STATUS": str(status)},
        )

    def assert_selected(self, host_os: str) -> None:
        self.assertEqual(self.call_log.read_text(encoding="utf-8").splitlines(), [
            "up", "--workspace-folder", str(self.workspace), "--config",
            str(self.directory / host_os / "devcontainer.json"),
        ])

    def test_shell_syntax(self) -> None:
        result = subprocess.run(["sh", "-n", str(self.launcher)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_detected_os_defaults_and_user_override(self) -> None:
        for host_os in ("linux", "macos"):
            self.add_config(host_os)
        for system, selection, expected in (
            ("Linux", "\n", "linux"), ("Darwin", "\n", "macos"),
            ("Linux", "macos\n", "macos"), ("Darwin", "linux\n", "linux"),
        ):
            with self.subTest(system=system, selection=selection):
                result = self.run_launcher(system, selection)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertIn("[" + {"Linux": "linux", "Darwin": "macos"}[system] + "]", result.stdout)
                self.assert_selected(expected)

    def test_only_available_configuration_is_default(self) -> None:
        self.add_config("macos")
        result = self.run_launcher("Linux", "\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("[macos]", result.stdout)
        self.assert_selected("macos")

    def test_unknown_os_requires_explicit_choice_when_both_exist(self) -> None:
        for host_os in ("linux", "macos"):
            self.add_config(host_os)
        result = self.run_launcher("FreeBSD", "\nmacos\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Choose linux or macos", result.stderr)
        self.assert_selected("macos")

    def test_invalid_or_missing_choice_reprompts(self) -> None:
        self.add_config("linux")
        result = self.run_launcher("Linux", "invalid\nmacos\nlinux\n")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn("Choose linux or macos", result.stderr)
        self.assertIn("No macos configuration exists", result.stderr)
        self.assert_selected("linux")

    def test_no_configs_and_eof_do_not_start_a_container(self) -> None:
        result = self.run_launcher("Linux", "\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("No platform configurations", result.stderr)
        self.add_config("linux")
        result = self.run_launcher("Linux", "")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("cancelled", result.stderr)
        self.assertFalse(self.call_log.exists())

    def test_missing_cli_reports_installation_instruction(self) -> None:
        self.add_config("linux")
        (self.bin / "devcontainer").unlink()
        result = self.run_launcher("Linux", "\n")
        self.assertNotEqual(result.returncode, 0)
        self.assertIn("npm install -g @devcontainers/cli", result.stderr)

    def test_cli_failure_is_propagated(self) -> None:
        self.add_config("linux")
        result = self.run_launcher("Linux", "\n", status=23)
        self.assertEqual(result.returncode, 23)
        self.assert_selected("linux")


if __name__ == "__main__":
    unittest.main()
