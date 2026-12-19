"""Installer/uninstaller conflict migration and prior-state restoration."""

from __future__ import annotations

import argparse
import json
import logging
import os
from pathlib import Path
import pwd
import re
import subprocess
import sys
import tempfile

from .config import (
    PROFILES,
    PolicyConfig,
    PolicyConfigError,
    config_path as default_config_path,
    load_policy_config,
    save_policy_config,
    validate_policy_values,
)
from .desktop import DEFAULT_DESKTOP_USER_FILE, preferred_desktop_username
from .display_scaling import FullscreenScalingController
from .side_effects import (
    BrightnessController,
    GdctlRunner,
    RefreshController,
    SystemdRunner,
    UsbAutosuspendController,
    XrayTimerController,
    discover_gpu_dpm_paths,
    restore_forced_low_gpu_dpm,
)
from .state import (
    JsonStateStore,
    conflict_state_path,
    runtime_state_path,
)

LOG = logging.getLogger("tm2119-power")
CONFLICT_UUID = "auto-power-profile@dmy3k.github.io"
CONFLICT_SCHEMA = "org.gnome.shell.extensions.auto-power-profile"
GSD_POWER_SCHEMA = "org.gnome.settings-daemon.plugins.power"
GSD_LOW_BATTERY_KEY = "power-saver-profile-on-low-battery"
FALCOND_UNIT = "falcond.service"
DEFAULT_PPD_STATE_FILE = Path("/var/lib/power-profiles-daemon/state.ini")


def persist_ppd_action_state(action: str, enabled: bool, path=None) -> bool:
    """Persist an action flag in PPD's state.ini.

    PPD 0.30 updates the in-memory config for configure-action/SetActionEnabled
    but only writes state.ini on a profile activation, so an action-only change
    would otherwise be lost when PPD restarts after uninstall.
    """
    target = Path(
        path or os.environ.get("TM2119_PPD_STATE_FILE", DEFAULT_PPD_STATE_FILE)
    )
    try:
        text = target.read_text(encoding="utf-8")
    except OSError:
        return False
    value = "true" if enabled else "false"
    lines = text.splitlines()
    section = None
    actions_start = None
    actions_last = None
    replaced = False
    for index, line in enumerate(lines):
        stripped = line.strip()
        if stripped.startswith("[") and stripped.endswith("]"):
            section = stripped[1:-1].strip().lower()
            if section == "actions":
                actions_start = index
                actions_last = index
            continue
        if section == "actions":
            actions_last = index
            if "=" in line:
                key = line.split("=", 1)[0].strip()
                if key == action:
                    lines[index] = f"{action}={value}"
                    replaced = True
    if not replaced:
        entry = f"{action}={value}"
        if actions_start is not None:
            insert_at = (actions_last if actions_last is not None else actions_start) + 1
            lines.insert(insert_at, entry)
        else:
            lines.extend(["[Actions]", entry])
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temporary = tempfile.mkstemp(prefix=f".{target.name}.", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write("\n".join(lines) + "\n")
            stream.flush()
            os.fsync(stream.fileno())
        try:
            os.chmod(temporary, target.stat().st_mode & 0o777)
        except OSError:
            os.chmod(temporary, 0o644)
        os.replace(temporary, target)
    except BaseException:
        try:
            os.unlink(temporary)
        except OSError:
            pass
        raise
    return True


class CommandRunner:
    def __init__(self, desktop_user: str | None = None, desktop_home=None, desktop_uid=None):
        self.desktop_user = desktop_user
        self.desktop_home = desktop_home
        self.desktop_uid = desktop_uid

    def _desktop_prefix(self):
        if os.geteuid() != 0 or not self.desktop_user:
            return []
        if self.desktop_uid is None or self.desktop_home is None:
            return []
        runtime_dir = f"/run/user/{self.desktop_uid}"
        return [
            "runuser", "-u", self.desktop_user, "--",
            "env",
            f"HOME={self.desktop_home}",
            f"XDG_RUNTIME_DIR={runtime_dir}",
            f"DBUS_SESSION_BUS_ADDRESS=unix:path={runtime_dir}/bus",
        ]

    def run(self, command, *, user_command: bool = False, timeout: float = 30):
        prefix = self._desktop_prefix() if user_command else []
        try:
            return subprocess.run(
                [*prefix, *command],
                capture_output=True,
                text=True,
                timeout=timeout,
            )
        except (OSError, subprocess.SubprocessError) as error:
            return subprocess.CompletedProcess(
                [*prefix, *command], 127, "", str(error)
            )


def _parse_gvariant_bool(text: str | None) -> bool | None:
    if text is None:
        return None
    lowered = text.strip().lower()
    if lowered == "true":
        return True
    if lowered == "false":
        return False
    return None


def _parse_gvariant_string(text: str | None) -> str | None:
    if text is None:
        return None
    value = text.strip()
    if len(value) >= 2 and value[0] == "'" and value[-1] == "'":
        value = value[1:-1]
        value = value.replace("\\'", "'").replace("\\\\", "\\")
    elif len(value) >= 2 and value[0] == '"' and value[-1] == '"':
        value = value[1:-1]
    return value


def _parse_gvariant_strv(text: str | None) -> list[str] | None:
    if text is None:
        return None
    value = text.strip()
    if value.startswith("@as "):
        value = value[4:].strip()
    if not (value.startswith("[") and value.endswith("]")):
        return None
    items = []
    for match in re.finditer(r"'((?:\\.|[^'])*)'|\"((?:\\.|[^\"])*)\"", value):
        raw = match.group(1) if match.group(1) is not None else match.group(2)
        raw = raw.replace("\\'", "'").replace('\\"', '"').replace("\\\\", "\\")
        items.append(raw)
    return items


def parse_powerprofiles_actions(text: str) -> dict:
    actions = {}
    current = None
    for raw_line in (text or "").splitlines():
        line = raw_line.strip()
        if line.startswith("Name:"):
            current = line.split(":", 1)[1].strip()
            actions.setdefault(current, {"enabled": False})
        elif line.startswith("Enabled:") and current is not None:
            value = line.split(":", 1)[1].strip().lower()
            actions[current]["enabled"] = value == "true"
    return actions


class ConflictMigration:
    def __init__(
        self,
        *,
        runner=None,
        desktop_user=None,
        desktop_home=None,
        desktop_uid=None,
        auto_power_ext_dir=None,
        config_path=None,
        conflict_store=None,
        runtime_store=None,
        state_dir=None,
        gpu_dpm_paths=None,
    ):
        self.desktop_user = desktop_user or preferred_desktop_username()
        self.desktop_home = desktop_home
        self.desktop_uid = desktop_uid
        if self.desktop_user:
            try:
                entry = pwd.getpwnam(self.desktop_user)
            except KeyError:
                entry = None
            if entry is not None:
                self.desktop_home = self.desktop_home or entry.pw_dir
                if self.desktop_uid is None:
                    self.desktop_uid = entry.pw_uid
        self.runner = runner or CommandRunner(
            self.desktop_user, self.desktop_home, self.desktop_uid
        )
        self.config_path = default_config_path(config_path)
        self.conflict_store = conflict_store or JsonStateStore(conflict_state_path())
        self.runtime_store = runtime_store or JsonStateStore(runtime_state_path())
        self.gpu_dpm_paths = (
            tuple(gpu_dpm_paths)
            if gpu_dpm_paths is not None
            else discover_gpu_dpm_paths()
        )
        self.auto_ext_dir = Path(
            auto_power_ext_dir
            or os.environ.get("TM2119_AUTO_POWER_EXT_DIR")
            or str(
                Path(self.desktop_home or os.environ.get("HOME", "/root"))
                / ".local/share/gnome-shell/extensions"
                / CONFLICT_UUID
            )
        )
        self.reports: list[str] = []

    def report(self, message: str) -> None:
        self.reports.append(message)
        print(message)

    # ------------------------------------------------------------------
    # Command wrappers
    # ------------------------------------------------------------------
    def _user_cmd(self, command, **kwargs):
        return self.runner.run(command, user_command=True, **kwargs)

    def gnome_extensions_enabled(self) -> set[str]:
        result = self._user_cmd(["gnome-extensions", "list", "--enabled"])
        if result.returncode != 0:
            return set()
        return {line.strip() for line in result.stdout.splitlines() if line.strip()}

    def extension_present(self, uuid: str = CONFLICT_UUID) -> bool:
        if uuid == CONFLICT_UUID and self.auto_ext_dir.is_dir():
            return True
        result = self._user_cmd(["gnome-extensions", "list"])
        if result.returncode != 0:
            return False
        return uuid in {line.strip() for line in result.stdout.splitlines()}

    def gsettings_get(self, schema: str, key: str, schemadir=None) -> str | None:
        command = ["gsettings"]
        if schemadir is not None and Path(schemadir).is_dir():
            command.extend(["--schemadir", str(schemadir)])
        command.extend(["get", schema, key])
        result = self._user_cmd(command)
        if result.returncode != 0:
            return None
        return result.stdout.strip()

    def gsettings_set(self, schema: str, key: str, value: str) -> bool:
        result = self._user_cmd(["gsettings", "set", schema, key, value])
        if result.returncode != 0:
            self.report(
                f"Warning: could not set {schema} {key}: "
                f"{(result.stderr or result.stdout).strip()}"
            )
            return False
        return True

    def powerprofiles_actions(self) -> dict:
        result = self.runner.run(["powerprofilesctl", "list-actions"])
        if result.returncode != 0:
            return {}
        return parse_powerprofiles_actions(result.stdout)

    def configure_ppd_action(self, action: str, enabled: bool) -> bool:
        option = "--enable" if enabled else "--disable"
        result = self.runner.run(
            ["powerprofilesctl", "configure-action", action, option]
        )
        if result.returncode != 0:
            self.report(
                f"Warning: could not configure PPD action {action}={enabled}: "
                f"{(result.stderr or result.stdout).strip()}"
            )
            return False
        try:
            persisted = persist_ppd_action_state(action, enabled)
        except OSError as error:
            self.report(f"Warning: could not persist PPD action state: {error}")
            persisted = True
        if not persisted:
            self.report(
                f"Warning: could not persist PPD action {action}={enabled} in state.ini"
            )
        if action == "amdgpu_dpm" and not enabled:
            restore_forced_low_gpu_dpm(self.gpu_dpm_paths)
        return True

    # ------------------------------------------------------------------
    # Original state recording (first run only)
    # ------------------------------------------------------------------
    def record_original_state(self) -> dict:
        conflict = self.conflict_store.load()
        changed = False

        if "falcond" not in conflict:
            cat = self.runner.run(["systemctl", "cat", FALCOND_UNIT])
            if cat.returncode == 0:
                enabled_result = self.runner.run(["systemctl", "is-enabled", FALCOND_UNIT])
                active_result = self.runner.run(["systemctl", "is-active", FALCOND_UNIT])
                enabled_state = (enabled_result.stdout or "").strip()
                active_state = (active_result.stdout or "").strip()
                conflict["falcond"] = {
                    "present": True,
                    "enabled": enabled_state == "enabled",
                    "enabled_state": enabled_state,
                    "active": active_state == "active",
                    "active_state": active_state,
                }
                changed = True
                self.report(
                    f"Recorded falcond original state: enabled={conflict['falcond']['enabled']} "
                    f"active={conflict['falcond']['active']}"
                )

        if "auto_power_profile" not in conflict:
            present = self.extension_present(CONFLICT_UUID)
            if present:
                enabled = CONFLICT_UUID in self.gnome_extensions_enabled()
                conflict["auto_power_profile"] = {
                    "present": True,
                    "enabled": enabled,
                    "uuid": CONFLICT_UUID,
                }
                changed = True
                self.report(
                    f"Recorded auto-power-profile original state: enabled={enabled}"
                )

        if "gsd_low_battery" not in conflict:
            raw = self.gsettings_get(GSD_POWER_SCHEMA, GSD_LOW_BATTERY_KEY)
            parsed = _parse_gvariant_bool(raw)
            if parsed is not None:
                conflict["gsd_low_battery"] = {
                    "recorded": True,
                    "value": parsed,
                }
                changed = True
                self.report(
                    f"Recorded GSD power-saver-profile-on-low-battery={parsed}"
                )

        if "amdgpu_dpm" not in conflict:
            actions = self.powerprofiles_actions()
            if "amdgpu_dpm" in actions:
                conflict["amdgpu_dpm"] = {
                    "supported": True,
                    "enabled": bool(actions["amdgpu_dpm"]["enabled"]),
                }
                changed = True
                self.report(
                    "Recorded PPD amdgpu_dpm original state: "
                    f"enabled={conflict['amdgpu_dpm']['enabled']}"
                )

        if changed:
            self.conflict_store.save(conflict)
        return conflict

    # ------------------------------------------------------------------
    # Install
    # ------------------------------------------------------------------
    def migrate_auto_power_settings(self) -> dict:
        config_exists = self.config_path.exists()
        schema_dir = self.auto_ext_dir / "schemas"
        if not self.auto_ext_dir.is_dir() and not schema_dir.is_dir():
            # Still lay down defaults on a fresh install, but preserve and
            # report an existing custom policy configuration.
            if not config_exists:
                save_policy_config(PolicyConfig(), self.config_path)
            return load_policy_config(self.config_path).to_dict()

        values = {}
        raw_ac = self.gsettings_get(CONFLICT_SCHEMA, "ac", schema_dir)
        raw_bat = self.gsettings_get(CONFLICT_SCHEMA, "bat", schema_dir)
        raw_remember = self.gsettings_get(
            CONFLICT_SCHEMA, "remember-user-profile", schema_dir
        )
        raw_perf_apps = self.gsettings_get(
            CONFLICT_SCHEMA, "performance-apps", schema_dir
        )
        raw_perf_ac = self.gsettings_get(
            CONFLICT_SCHEMA, "performance-apps-ac", schema_dir
        )
        raw_perf_bat = self.gsettings_get(
            CONFLICT_SCHEMA, "performance-apps-bat", schema_dir
        )
        raw_weak = self.gsettings_get(
            CONFLICT_SCHEMA, "weak-adapter-protection", schema_dir
        )

        ac = _parse_gvariant_string(raw_ac)
        bat = _parse_gvariant_string(raw_bat)
        remember = _parse_gvariant_bool(raw_remember)
        perf_apps = _parse_gvariant_strv(raw_perf_apps)
        perf_ac = _parse_gvariant_string(raw_perf_ac)
        perf_bat = _parse_gvariant_string(raw_perf_bat)
        weak = _parse_gvariant_bool(raw_weak)

        if perf_ac is not None and perf_ac != "performance":
            self.report(
                f"Reported ignored non-default performance-apps-ac={perf_ac!r}; "
                "fixed AC performance hold is used instead"
            )
        if perf_bat is not None and perf_bat != "performance":
            self.report(
                f"Reported ignored non-default performance-apps-bat={perf_bat!r}; "
                "battery/base profile is left unchanged instead"
            )
        if weak is True:
            self.report(
                "Reported removed feature weak-adapter-protection= true; "
                "it was not migrated and no weak-adapter behavior is installed"
            )

        if ac in PROFILES:
            values["ac_profile"] = ac
        elif ac is not None:
            self.report(f"Warning: ignoring invalid migrated AC profile {ac!r}")
        if bat in PROFILES:
            values["battery_profile"] = bat
        elif bat is not None:
            self.report(f"Warning: ignoring invalid migrated battery profile {bat!r}")
        if remember is not None:
            values["remember_user_profile"] = remember
        if perf_apps is not None:
            valid_apps = []
            for app_id in perf_apps:
                try:
                    validate_policy_values(
                        {"performance_apps": [app_id]}, partial=True
                    )
                except PolicyConfigError as error:
                    self.report(
                        f"Warning: ignoring invalid migrated performance app "
                        f"{app_id!r}: {error}"
                    )
                    continue
                valid_apps.append(app_id)
            values["performance_apps"] = valid_apps

        if not config_exists:
            config = PolicyConfig()
            for key, value in values.items():
                try:
                    config = config.updated({key: value})
                except PolicyConfigError as error:
                    self.report(
                        f"Warning: ignoring invalid migrated setting {key}: {error}"
                    )
            save_policy_config(config, self.config_path)
            self.report(f"Wrote migrated policy configuration to {self.config_path}")
        return load_policy_config(self.config_path).to_dict()

    def install(self) -> dict:
        conflict = self.record_original_state()

        # falcond: record once, stop/disable/mask without removing package files.
        falcond = conflict.get("falcond")
        if isinstance(falcond, dict) and falcond.get("present"):
            for command in (
                ["systemctl", "stop", FALCOND_UNIT],
                ["systemctl", "disable", FALCOND_UNIT],
                ["systemctl", "mask", FALCOND_UNIT],
            ):
                self.runner.run(command)
            self.report("Stopped, disabled, and masked falcond.service")
        else:
            self.report("falcond.service absent; nothing to mask")

        # Migrate/disable conflicting extension while keeping it installed.
        if self.extension_present(CONFLICT_UUID):
            self.migrate_auto_power_settings()
            result = self._user_cmd(
                ["gnome-extensions", "disable", CONFLICT_UUID]
            )
            if result.returncode != 0:
                self.report(
                    "Warning: could not disable auto-power-profile: "
                    f"{(result.stderr or result.stdout).strip()}"
                )
            else:
                self.report("Disabled auto-power-profile extension (kept installed)")
        else:
            self.migrate_auto_power_settings()
            self.report("auto-power-profile extension absent; using defaults")

        # GSD low-battery automation: disable while installed.
        self.gsettings_set(GSD_POWER_SCHEMA, GSD_LOW_BATTERY_KEY, "false")
        self.report("Disabled GSD low-battery profile automation")

        # PPD action: enable according to policy, never forcing panel power.
        config = load_policy_config(self.config_path)
        actions = self.powerprofiles_actions()
        if "amdgpu_dpm" in actions:
            prior_state = conflict.get("amdgpu_dpm", {})
            prior_enabled = bool(prior_state.get("enabled", actions["amdgpu_dpm"]["enabled"]))
            desired = (
                config.automatic_policy and config.amdgpu_dpm_enabled
            )
            if not (config.automatic_policy and config.amdgpu_dpm_enabled):
                desired = prior_enabled
            current = bool(actions["amdgpu_dpm"]["enabled"])
            if current != desired:
                self.configure_ppd_action("amdgpu_dpm", desired)
                self.report(
                    f"Configured PPD amdgpu_dpm={'enabled' if desired else 'disabled'}"
                )
            else:
                self.report("PPD amdgpu_dpm already at desired state")
        else:
            self.report("PPD amdgpu_dpm action is not supported; skipping")

        if "amdgpu_panel_power" in actions:
            self.report("PPD amdgpu_panel_power left untouched (never enabled automatically)")
        return {
            "conflict_state": conflict,
            "policy": config.to_dict(),
            "reports": list(self.reports),
        }

    # ------------------------------------------------------------------
    # Uninstall
    # ------------------------------------------------------------------
    def _restore_side_effects(self) -> tuple[bool, list[str]]:
        messages: list[str] = []
        success = True
        store = self.runtime_store

        def restore_one(controller, restored_message, failure_message) -> None:
            nonlocal success
            had_state = bool(store.load().get(controller.KEY))
            try:
                restored = controller.restore_saved_state()
            except Exception as error:  # noqa: BLE001
                success = False
                messages.append(f"Warning: {failure_message}: {error}")
                return
            if restored:
                messages.append(restored_message)
            elif had_state:
                success = False
                messages.append(
                    f"Warning: {failure_message}; saved state kept for retry"
                )

        # xray drop-in must be removed even if runtime state is missing.
        try:
            xray = XrayTimerController(SystemdRunner(), store)
            restored = xray.restore_saved_state()
        except Exception as error:  # noqa: BLE001
            success = False
            messages.append(f"Warning: could not restore xray timer: {error}")
        else:
            if restored:
                messages.append("Restored/removed xray-failover.timer drop-in")
            else:
                success = False
                messages.append(
                    "Warning: could not restore xray timer; saved state kept for retry"
                )

        restore_one(
            UsbAutosuspendController(store),
            "Restored saved USB power-control state",
            "could not restore USB state",
        )
        restore_one(
            BrightnessController(store),
            "Restored saved display brightness",
            "could not restore brightness",
        )
        restore_one(
            RefreshController(GdctlRunner(uid=self.desktop_uid), store),
            "Restored saved display refresh mode",
            "could not restore display refresh",
        )
        restore_one(
            FullscreenScalingController(GdctlRunner(uid=self.desktop_uid), store),
            "Restored saved fullscreen fractional scaling",
            "could not restore fullscreen fractional scaling",
        )
        return success, messages

    def uninstall(self) -> dict:
        conflict = self.conflict_store.load()
        side_effects_ok, messages = self._restore_side_effects()
        success = side_effects_ok

        falcond = conflict.get("falcond")
        if isinstance(falcond, dict):
            result = self.runner.run(["systemctl", "unmask", FALCOND_UNIT])
            if result.returncode != 0:
                success = False
                messages.append(
                    "Warning: could not unmask falcond.service: "
                    f"{(result.stderr or result.stdout or '').strip() or result.returncode}"
                )
            if falcond.get("enabled"):
                result = self.runner.run(["systemctl", "enable", FALCOND_UNIT])
                if result.returncode == 0:
                    messages.append("Re-enabled falcond.service")
                else:
                    success = False
                    messages.append(
                        "Warning: could not re-enable falcond.service (missing or failed)"
                    )
            if falcond.get("active"):
                result = self.runner.run(["systemctl", "start", FALCOND_UNIT])
                if result.returncode == 0:
                    messages.append("Started falcond.service")
                else:
                    success = False
                    messages.append(
                        "Warning: could not start falcond.service (missing or failed)"
                    )
            if not falcond.get("enabled") and not falcond.get("active"):
                messages.append("falcond.service was previously disabled/inactive; left that way")
        else:
            messages.append("No recorded falcond state; nothing to restore")

        auto = conflict.get("auto_power_profile")
        if isinstance(auto, dict):
            present = self.extension_present(CONFLICT_UUID)
            if auto.get("enabled"):
                if present:
                    result = self._user_cmd(
                        ["gnome-extensions", "enable", CONFLICT_UUID]
                    )
                    if result.returncode == 0:
                        messages.append("Re-enabled auto-power-profile extension")
                    else:
                        success = False
                        messages.append(
                            "Warning: could not re-enable auto-power-profile extension"
                        )
                else:
                    success = False
                    messages.append(
                        "Warning: could not re-enable auto-power-profile extension "
                        "(no longer installed)"
                    )
            elif present:
                messages.append(
                    "auto-power-profile was previously disabled; left disabled"
                )
            else:
                messages.append(
                    "auto-power-profile extension is no longer installed; skipped"
                )
        else:
            messages.append("No recorded auto-power-profile state; nothing to restore")

        gsd = conflict.get("gsd_low_battery")
        if isinstance(gsd, dict) and "value" in gsd:
            value = "true" if gsd["value"] else "false"
            if self.gsettings_set(GSD_POWER_SCHEMA, GSD_LOW_BATTERY_KEY, value):
                messages.append(
                    f"Restored GSD power-saver-profile-on-low-battery={value}"
                )
            else:
                success = False
                messages.append(
                    "Warning: could not restore GSD low-battery setting"
                )
        else:
            messages.append("No recorded GSD low-battery state; nothing to restore")

        ppd_state = conflict.get("amdgpu_dpm")
        if isinstance(ppd_state, dict) and ppd_state.get("supported"):
            actions = self.powerprofiles_actions()
            if "amdgpu_dpm" in actions:
                desired = bool(ppd_state.get("enabled", False))
                if self.configure_ppd_action("amdgpu_dpm", desired):
                    messages.append(
                        f"Restored PPD amdgpu_dpm={'enabled' if desired else 'disabled'}"
                    )
                else:
                    success = False
                    messages.append(
                        "Warning: could not restore PPD amdgpu_dpm state"
                    )
            else:
                success = False
                messages.append(
                    "Warning: recorded PPD amdgpu_dpm action is no longer supported"
                )
        else:
            messages.append("No recorded PPD amdgpu_dpm state; nothing to restore")

        # Remove policy/config/state files only after all restorations succeed.
        if success:
            try:
                if self.config_path.exists():
                    self.config_path.unlink()
                    messages.append(f"Removed {self.config_path}")
            except OSError as error:
                success = False
                messages.append(f"Warning: could not remove policy config: {error}")
        if success:
            for store in (self.runtime_store, self.conflict_store):
                try:
                    store.delete()
                except OSError:
                    success = False
                    messages.append(
                        f"Warning: could not remove saved state {store.path}"
                    )
        if not success:
            messages.append(
                "Warning: uninstall incomplete; keeping saved state and policy "
                "configuration for retry"
            )

        for message in messages:
            self.report(message)
        return {
            "success": success,
            "messages": messages,
            "reports": list(self.reports),
        }


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(prog="tm2119-power-migration")
    parser.add_argument("action", choices=("install", "uninstall"))
    parser.add_argument("--desktop-user", default=None)
    parser.add_argument("--config-path", default=None)
    parser.add_argument("--auto-power-ext-dir", default=None)
    args = parser.parse_args(argv)
    logging.basicConfig(level=logging.INFO, format="%(levelname)s: %(message)s")
    migration = ConflictMigration(
        desktop_user=args.desktop_user,
        auto_power_ext_dir=args.auto_power_ext_dir,
        config_path=args.config_path,
    )
    if args.action == "install":
        migration.install()
        return 0
    result = migration.uninstall()
    return 0 if result.get("success", True) else 1


if __name__ == "__main__":
    raise SystemExit(main())
