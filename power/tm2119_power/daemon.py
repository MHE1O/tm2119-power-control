"""Event-driven automatic power-policy daemon core."""

from __future__ import annotations

import concurrent.futures
import logging
import re
import threading
import time

from . import PROFILE_TO_STNM, PROFILES, STNM_TO_PROFILE
import optimizulina
from .activity import (
    PerfAppDetector,
    SteamActivityTracker,
    UnifiedGameScanner,
)
from .adapters import (
    APPLICATION_ID,
    PowerState,
    PPDClient,
    UPowerClient,
)
from .config import (
    PolicyConfig,
    PolicyConfigError,
    config_path as default_config_path,
    load_policy_config,
    save_policy_config,
)
from .desktop import preferred_desktop_home
from .inhibit import InhibitionManager
from .policy import PolicyDecision, PolicyEngine
from .state import (
    JsonStateStore,
    conflict_state_path,
    read_status_snapshot,
    runtime_state_path,
    status_snapshot_path,
    write_status_snapshot,
)

LOG = logging.getLogger("tm2119-power")

HOTKEY_STNM_TIMEOUT_SECONDS = 2.0
HOTKEY_STNM_POLL_INTERVAL_SECONDS = 0.05


class ReconcileCoalescer:
    """Coalesce multiple event notifications into one idle reconciliation."""

    def __init__(self, reconcile, idle_add=None, logger=LOG):
        self.reconcile = reconcile
        self.idle_add = idle_add
        self.log = logger
        self.pending = False
        self.reasons: list[str] = []
        self.flush_count = 0

    def request(self, reason: str) -> bool:
        self.reasons.append(reason)
        if self.pending:
            return False
        self.pending = True
        if self.idle_add is not None:
            self.idle_add(self.flush)
        return True

    def flush(self) -> bool:
        if not self.pending:
            return False
        self.pending = False
        reasons = self.reasons
        self.reasons = []
        reason = reasons[-1] if reasons else None
        self.flush_count += 1
        try:
            self.reconcile(reason=reason)
        except Exception as error:  # noqa: BLE001
            self.log.error("Coalesced reconciliation failed: %s", error)
        return False


class _NoopInhibition:
    def __init__(self):
        self.active = False

    def set_enabled(self, enabled: bool) -> None:
        pass

    def reconcile(self, should_inhibit: bool, uid=None) -> None:
        self.active = bool(should_inhibit)

    def release(self) -> None:
        self.active = False


class _NoopSideEffects:
    def reconcile(self, on_battery: bool, config) -> dict:
        return self.status()

    def restore_all(self) -> dict:
        return self.status()

    def status(self) -> dict:
        return {
            "refresh": {"enabled": True, "active": False, "pending": False},
            "brightness": {"enabled": False, "active": False, "pending": False},
            "usb": {"enabled": True, "active_devices": {}, "pending": False},
            "xray": {"enabled": True, "active": False, "pending": False},
            "amdgpu_dpm": {
                "supported": None,
                "toggle_enabled": True,
                "automatic_policy": True,
                "desired": None,
                "current_enabled": None,
                "prior_enabled": None,
            },
            "scaling": {
                "enabled": False,
                "active": False,
                "state": "inactive",
                "pending": False,
                "error": None,
            },
        }


class PowerDaemonCore:
    """Coordinates policy, activity, PPD/UPower adapters, inhibition, and side effects."""

    def __init__(
        self,
        *,
        ppd: PPDClient,
        upower: UPowerClient,
        backend,
        config_path=None,
        state_path=None,
        runtime_store=None,
        conflict_store=None,
        steam_scanner=None,
        steam_tracker=None,
        perf_detector=None,
        inhibition=None,
        side_effects=None,
        clock=time.monotonic,
        schedule_reconcile=None,
        fullscreen_sensor=None,
        sensor_poll_interval=0.75,
        sensor_timeout=0.8,
        layout_recheck_interval=2.0,
        proc_root="/proc",
        scope_resolver=None,
    ):
        self.ppd = ppd
        self.upower = upower
        self.backend = backend
        self.config_path = default_config_path(config_path)
        self.state_path = status_snapshot_path(state_path)
        self.runtime_store = runtime_store or JsonStateStore(runtime_state_path())
        self.conflict_store = conflict_store or JsonStateStore(conflict_state_path())
        self.clock = clock
        self.schedule_reconcile = schedule_reconcile
        self.log = LOG
        try:
            self.config = load_policy_config(self.config_path)
        except PolicyConfigError as error:
            self.log.error("Invalid policy config (%s); using defaults", error)
            self.config = PolicyConfig()
        self.engine = PolicyEngine(self.config)
        self.steam_scanner = steam_scanner or UnifiedGameScanner()
        self.steam_tracker = steam_tracker or SteamActivityTracker(
            self.steam_scanner,
            grace_seconds=self.config.activity_grace_seconds,
            clock=self.clock,
        )
        self.perf_detector = perf_detector or PerfAppDetector(
            self.config.performance_apps,
            home=preferred_desktop_home(),
        )
        self.inhibition = inhibition or _NoopInhibition()
        self.side_effects = side_effects or _NoopSideEffects()
        self.ppd_available = False
        self.ppd_synced = False
        self.last_effective: str | None = None
        self.active_source: str = "disabled"
        self._last_stnm: int | None = None
        self._pending_hotkey: dict | None = None
        self._prev_active_profile: str | None = None
        self._prev_own_hold = False
        self._prev_external_holds: tuple = ()
        self._last_ppd_base_write: str | None = None
        self._started = False
        self._stopped = False
        self.last_status: dict | None = None
        self._last_error: str | None = None
        self._reconcile_had_error = False
        self._ppd_retry_scheduled = False
        self.fullscreen_sensor = fullscreen_sensor
        self.sensor_poll_interval = float(sensor_poll_interval)
        self.sensor_timeout = float(sensor_timeout)
        self.layout_recheck_interval = float(layout_recheck_interval)
        self.proc_root = proc_root
        self.scope_resolver = scope_resolver
        self._optimizulina_fullscreen = False
        self._sensor_last_state = None
        self._sensor_available = False
        self._sensor_future = None
        self._sensor_async = False
        self._last_sensor_poll = None
        self._last_sensor_error_log = None
        self._layout_recheck_due = None
        self._sync_config_components()

    # ------------------------------------------------------------------
    # Configuration
    # ------------------------------------------------------------------
    def _sync_config_components(self) -> None:
        self.engine.replace_config(self.config)
        if hasattr(self.perf_detector, "set_app_ids"):
            self.perf_detector.set_app_ids(self.engine.config.performance_apps)
        if hasattr(self.steam_tracker, "set_grace"):
            self.steam_tracker.set_grace(self.engine.config.activity_grace_seconds)
        if hasattr(self.inhibition, "set_enabled"):
            self.inhibition.set_enabled(self.engine.config.idle_inhibition_enabled)

    def update_policy(self, changes: dict) -> PolicyConfig:
        """Validate, persist atomically, and apply a policy update live."""
        new_config = self.config.updated(changes)
        save_policy_config(new_config, self.config_path)
        self.config = new_config
        self.engine.replace_config(new_config)
        self._sync_config_components()
        self.reconcile(reason="config-change")
        if (
            self.config.automatic_policy
            and self.engine.game_active
            and self.fullscreen_sensor is not None
        ):
            self.poll_fullscreen(force=True, synchronous=True)
        return self.config

    def get_policy_dict(self) -> dict:
        return self.config.to_dict()

    def get_status_snapshot(self) -> dict:
        if self.last_status is not None:
            return self.last_status
        state = getattr(self.upower, "state", None)
        if not isinstance(state, PowerState):
            state = PowerState(on_ac=True)
        return self._build_snapshot(state, ppd_error=None)

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    def initialize(self) -> dict:
        saved = read_status_snapshot(self.state_path)
        ppd_error = None
        try:
            self.ppd.refresh()
            self.ppd_available = True
            self.ppd_synced = True
        except Exception as error:  # noqa: BLE001
            self.ppd_available = False
            self.ppd_synced = False
            ppd_error = str(error)
            self.log.warning("Power-profiles-daemon unavailable: %s", error)
        try:
            power_state = self.upower.refresh()
        except Exception as error:  # noqa: BLE001
            self.log.warning("UPower unavailable: %s", error)
            power_state = PowerState(on_ac=True)
            try:
                self.upower.state = power_state
            except Exception:  # noqa: BLE001
                pass
        power_source = power_state.power_source
        self.engine = PolicyEngine(
            self.config,
            power_source=power_source,
            battery_percentage=power_state.percentage,
            effective_profile=self.ppd.active_profile if self.ppd_available else None,
        )
        if isinstance(saved, dict):
            policy_state = saved.get("policy_state")
            if isinstance(policy_state, dict):
                self.engine.restore_snapshot(policy_state)
        if self.ppd_available and self.ppd_synced:
            self.engine.set_own_hold_active(self.ppd.own_hold_present())
            self.engine.set_external_holds(list(self.ppd.external_holds()))
            self._resync_ppd_baselines()
            self.last_effective = self.ppd.active_profile
            if not self.ppd.own_hold_present() and not self.ppd.external_holds():
                self._last_ppd_base_write = self.ppd.active_profile
        else:
            self.last_effective = None
        try:
            self._last_stnm = self.backend.get_stnm()
        except Exception as error:  # noqa: BLE001
            self.log.warning("Could not read initial EC STNM: %s", error)
            self._last_stnm = None
        else:
            # Track the actual firmware profile so a startup mismatch is
            # reconciled instead of assuming the EC already matches PPD.
            self.last_effective = STNM_TO_PROFILE.get(self._last_stnm)
        self._sync_config_components()
        self._started = True
        self._stopped = False
        snapshot = self.reconcile(reason="startup", _ppd_error=ppd_error)
        if (
            self.config.automatic_policy
            and self.engine.game_active
            and self.fullscreen_sensor is not None
        ):
            self.poll_fullscreen(force=True, synchronous=True)
            snapshot = self.last_status or snapshot
        return snapshot

    def stop(self) -> None:
        if self._stopped:
            return
        self._stopped = True
        self._pending_hotkey = None
        try:
            self.inhibition.release()
        except Exception as error:  # noqa: BLE001
            self.log.warning("Could not release inhibition on stop: %s", error)
        if self.ppd_available:
            try:
                if self.ppd.own_hold_present():
                    self.ppd.release_profile()
            except Exception as error:  # noqa: BLE001
                self.log.warning("Could not release PPD hold on stop: %s", error)
        self.engine.set_own_hold_active(False)
        self._optimizulina_fullscreen = False
        self._sensor_last_state = None
        self._sensor_available = False
        self._sensor_future = None
        self._layout_recheck_due = None
        try:
            self.side_effects.restore_all()
        except Exception as error:  # noqa: BLE001
            self.log.warning("Could not restore side effects on stop: %s", error)
        snapshot = self._build_snapshot(
            getattr(self.upower, "state", None) or PowerState(),
            ppd_error=None,
        )
        snapshot["service_running"] = False
        self.last_status = snapshot
        try:
            write_status_snapshot(snapshot, self.state_path)
        except OSError as error:
            self.log.warning("Could not write final status snapshot: %s", error)

    # ------------------------------------------------------------------
    # Event notification / coalescing
    # ------------------------------------------------------------------
    def _request_reconcile(self, reason: str) -> None:
        if self.schedule_reconcile is not None:
            self.schedule_reconcile(reason)
        else:
            self.reconcile(reason=reason)

    def notify_ppd_changed(self, interface: str, changed: dict, invalidated=()) -> None:
        if not self.ppd_available:
            return
        try:
            self.ppd.apply_properties_changed(interface, changed, invalidated)
        except Exception as error:  # noqa: BLE001
            self.log.warning("Failed to parse PPD properties change: %s", error)
        self._request_reconcile("ppd-signal")

    def notify_upower_changed(self, path: str, interface: str, changed: dict, invalidated=()) -> None:
        try:
            self.upower.on_properties_changed(path, interface, changed, invalidated)
        except Exception as error:  # noqa: BLE001
            self.log.warning("Failed to parse UPower properties change: %s", error)
        self._request_reconcile("upower-signal")

    def _reset_ppd_baselines(self) -> None:
        self._prev_active_profile = None
        self._prev_own_hold = False
        self._prev_external_holds = ()
        self._last_ppd_base_write = None

    def _resync_ppd_baselines(self) -> None:
        self._prev_active_profile = self.ppd.active_profile
        self._prev_own_hold = self.ppd.own_hold_present()
        self._prev_external_holds = self.ppd.external_holds()

    def mark_ppd_unavailable(self) -> None:
        """Forget cached PPD/hold state after the PPD bus owner disappears."""
        self.ppd_available = False
        self.ppd_synced = False
        self._ppd_retry_scheduled = False
        self.engine.set_own_hold_active(False)
        self.engine.set_external_holds(())
        self._reset_ppd_baselines()
        try:
            clear_cached = getattr(self.ppd, "clear_cached_state", None)
            if callable(clear_cached):
                clear_cached()
            else:
                self.ppd.clear_own_hold_tracking()
        except Exception as error:  # noqa: BLE001
            self.log.warning("Could not clear cached PPD state: %s", error)

    def _record_reconcile_error(self, message: str) -> None:
        self._last_error = message
        self._reconcile_had_error = True

    def _schedule_ppd_retry(self) -> None:
        if self.schedule_reconcile is None or self._ppd_retry_scheduled:
            return
        self._ppd_retry_scheduled = True
        try:
            self.schedule_reconcile("ppd-retry")
        except Exception as error:  # noqa: BLE001
            self._ppd_retry_scheduled = False
            self.log.warning("Could not schedule PPD retry: %s", error)

    def handle_ppd_restart(self) -> dict:
        self.log.info("Power-profiles-daemon restarted; reinitializing state")
        try:
            self.ppd.refresh()
        except Exception as error:  # noqa: BLE001
            self.log.warning("PPD still unavailable after restart: %s", error)
            self.mark_ppd_unavailable()
        else:
            self.ppd_available = True
            self.ppd_synced = True
            self._ppd_retry_scheduled = False
            self.engine.set_own_hold_active(self.ppd.own_hold_present())
            self.engine.set_external_holds(list(self.ppd.external_holds()))
            self._resync_ppd_baselines()
            if not self.ppd.own_hold_present() and not self.ppd.external_holds():
                self._last_ppd_base_write = self.ppd.active_profile
            if self.last_effective is None:
                self.last_effective = self.ppd.active_profile
        return self.reconcile(reason="ppd-restart")

    # ------------------------------------------------------------------
    # Hotkey and EC polling
    # ------------------------------------------------------------------
    @staticmethod
    def _parse_acpi_integer(raw: str) -> int:
        match = re.search(r"0x[0-9a-fA-F]+|\b\d+\b", raw or "")
        if not match:
            raise ValueError(f"ACPI returned no integer: {raw!r}")
        return int(match.group(0), 0)

    def handle_wmi_notification(self) -> bool:
        try:
            raw = self.backend.acpi(r"\_SB.PCI0.WMID.EVFN")
            event = self._parse_acpi_integer(raw)
        except Exception as error:  # noqa: BLE001
            self.log.warning("Could not read WMI event value: %s", error)
            return False
        if event != 0x16:
            return False
        self.begin_hotkey_wait()
        return True

    def handle_hotkey_event_value(self, event: int) -> bool:
        if event != 0x16:
            return False
        self.begin_hotkey_wait()
        return True

    def begin_hotkey_wait(self) -> None:
        baseline = self._last_stnm
        if baseline is None:
            try:
                baseline = self.backend.get_stnm()
                self._last_stnm = baseline
            except Exception as error:  # noqa: BLE001
                self.log.warning("Could not read STNM for hotkey wait: %s", error)
                return
        self._pending_hotkey = {
            "baseline": baseline,
            "deadline": self.clock() + HOTKEY_STNM_TIMEOUT_SECONDS,
        }

    @property
    def hotkey_waiting(self) -> bool:
        return self._pending_hotkey is not None

    def _expire_hotkey_wait(self) -> None:
        self._pending_hotkey = None
        self.log.info(
            "Fn+K event without an STNM change within %.1fs; ignoring",
            HOTKEY_STNM_TIMEOUT_SECONDS,
        )

    def check_hotkey_wait(self) -> bool:
        pending = self._pending_hotkey
        if pending is None:
            return False
        if self.clock() >= pending["deadline"]:
            self._expire_hotkey_wait()
            return False
        try:
            stnm = self.backend.get_stnm()
        except Exception as error:  # noqa: BLE001
            self.log.warning("Could not poll STNM during hotkey wait: %s", error)
            if self.clock() >= pending["deadline"]:
                self._expire_hotkey_wait()
            return False
        if stnm != pending["baseline"]:
            self._pending_hotkey = None
            self._last_stnm = stnm
            profile = STNM_TO_PROFILE.get(stnm)
            if profile is None:
                self.log.warning("Unsupported EC STNM after Fn+K: %#04x", stnm)
                return False
            self.select_profile(profile, "fn+k")
            return True
        if self.clock() >= pending["deadline"]:
            self._expire_hotkey_wait()
        return False

    def poll_ec(self) -> bool:
        if self._pending_hotkey is not None:
            return False
        try:
            stnm = self.backend.get_stnm()
        except Exception as error:  # noqa: BLE001
            self.log.warning("EC STNM poll failed: %s", error)
            return False
        if self._last_stnm is None:
            self._last_stnm = stnm
            profile = STNM_TO_PROFILE.get(stnm)
            if profile is not None:
                self.last_effective = profile
                self.engine.note_effective_profile(profile)
            else:
                self.log.warning(
                    "Unsupported EC STNM during baseline recovery: %#04x", stnm
                )
            self.reconcile(reason="ec-initial")
            return True
        if stnm == self._last_stnm:
            return False
        self._last_stnm = stnm
        profile = STNM_TO_PROFILE.get(stnm)
        if profile is None:
            self.log.warning("Unsupported EC STNM from polling: %#04x", stnm)
            return False
        # EC-only STNM changes count as a manual selection for this power state.
        self.select_profile(profile, "ec")
        return True

    def poll_activity(self) -> bool:
        """Scan Steam/performance-app activity; reconcile only on change."""
        if not self.config.automatic_policy:
            return False
        scanner = getattr(self.steam_tracker, "scanner", self.steam_scanner)
        try:
            steam_result = scanner.scan()
            steam_active = self.steam_tracker.update(
                now=self.clock(), result=steam_result
            )
        except Exception as error:  # noqa: BLE001
            self.log.warning("Steam activity scan failed: %s", error)
            return False
        steam_app_ids = tuple(getattr(self.steam_tracker, "app_ids", ()))
        steam_uids = tuple(getattr(self.steam_tracker, "uids", ()))
        steam_scopes = tuple(getattr(self.steam_tracker, "scopes", ()))
        perf_active = False
        perf_ids = ()
        if self.config.performance_apps:
            try:
                perf_result = self.perf_detector.scan()
                perf_active = bool(perf_result.active)
                perf_ids = tuple(perf_result.matched_apps)
            except Exception as error:  # noqa: BLE001
                self.log.warning("Performance-app scan failed: %s", error)
        changed = (
            bool(steam_active) != self.engine.game_active
            or steam_app_ids != self.engine.game_app_ids
            or steam_scopes != self.engine.game_scopes
            or bool(perf_active) != self.engine.perf_apps_active
            or perf_ids != self.engine.perf_app_ids
        )
        if changed:
            self.reconcile(
                reason="activity-poll",
                activity_override=(
                    bool(steam_active),
                    steam_app_ids,
                    steam_uids,
                    bool(perf_active),
                    perf_ids,
                    steam_scopes,
                ),
            )
            return True
        return False

    # ------------------------------------------------------------------
    # Manual selection entry point
    # ------------------------------------------------------------------
    def select_profile(self, profile: str, source: str = "cli") -> dict:
        if profile not in PROFILES:
            raise ValueError(f"unsupported power profile: {profile}")
        return self.reconcile(manual_request=(profile, source), reason=f"manual-{source}")

    # ------------------------------------------------------------------
    # Reconciliation
    # ------------------------------------------------------------------
    def _detect_gnome_manual(
        self,
        current_active: str | None,
        own_now: bool,
        external_now: tuple,
    ) -> bool:
        if self._prev_active_profile is None:
            return False
        if current_active == self._prev_active_profile:
            return False
        if self._prev_own_hold and not own_now:
            return True
        if self._prev_external_holds and not external_now:
            if own_now:
                return False
            if self._last_ppd_base_write is None:
                return False
            if current_active == self._last_ppd_base_write:
                return False
            return True
        if external_now:
            return False
        return True

    def _apply_manual_persistence(self, decision: PolicyDecision, source: str) -> None:
        if decision.persist_config or (decision.recorded_manual and self.config.remember_user_profile):
            self.config = self.engine.config
            try:
                save_policy_config(self.config, self.config_path)
            except OSError as error:
                self.log.warning("Could not persist remembered manual profile: %s", error)
            self._sync_config_components()
        # Keep self.config in sync with engine.config regardless (remember updates).
        if self.engine.config != self.config:
            self.config = self.engine.config
            self._sync_config_components()

    def _osd_source(self, decision: PolicyDecision, manual: bool, source: str | None) -> str:
        if manual:
            mapping = {
                "cli": "CLI",
                "fn+k": "Fn+K",
                "ec": "Fn+K",
                "gnome": "GNOME",
            }
            return mapping.get(source or "", "Manual")
        if decision.active_source == "external-hold":
            return "PPD hold"
        return {
            "game-ac": "Steam",
            "performance-app-ac": "Performance app",
            "low-battery": "Low battery",
            "automatic-ac": "Policy",
            "automatic-battery": "Policy",
            "manual": "Manual",
            "disabled": "Policy",
        }.get(decision.active_source, "Policy")

    def _update_last_stnm(self, profile: str) -> None:
        if profile in PROFILE_TO_STNM:
            self._last_stnm = PROFILE_TO_STNM[profile]

    def _release_own_hold(self) -> bool:
        if not self.ppd.own_hold_present():
            self.ppd.clear_own_hold_tracking()
            self.engine.set_own_hold_active(False)
            return True
        if not self.ppd.release_profile():
            self.engine.set_own_hold_active(True)
            self._record_reconcile_error("PPD hold release failed")
            self.log.warning("Could not release own PPD hold; keeping tracking for retry")
            return False
        self.ppd.clear_own_hold_tracking()
        self.engine.set_own_hold_active(False)
        return True

    def _apply_decision(
        self,
        decision: PolicyDecision,
        *,
        manual: bool,
        source: str | None,
        ppd_already_applied: bool,
    ) -> None:
        ppd_ok = bool(self.ppd_available and self.ppd_synced)
        automatic = self.config.automatic_policy
        if ppd_ok:
            try:
                hold_release_failed = False
                if not manual:
                    if not automatic:
                        # Master toggle off: leave the effective profile
                        # unchanged while releasing automatic holds. PPD
                        # ignores Properties.Set when the requested profile
                        # equals the held effective profile, so release the
                        # hold first and then select that profile as base.
                        if self.ppd.own_hold_present():
                            active = self.ppd.active_profile
                            had_external = bool(self.ppd.external_holds())
                            if self._release_own_hold():
                                if not had_external and active in PROFILES:
                                    if self.ppd.active_profile != active:
                                        self.ppd.set_active_profile(active)
                                    self._last_ppd_base_write = active
                    else:
                        if decision.release_hold and self.ppd.own_hold_present():
                            self._release_own_hold()
                        if decision.need_hold and not self.ppd.own_hold_present():
                            reason = (
                                "Steam game active"
                                if self.engine.game_active
                                else "Performance app active"
                            )
                            self.ppd.hold_profile(
                                "performance", reason, APPLICATION_ID
                            )
                            self.engine.set_own_hold_active(True)
                        if (
                            decision.desired_profile is not None
                            and not decision.external_hold_active
                            and not decision.need_hold
                            and not self.ppd.own_hold_present()
                        ):
                            if self.ppd.active_profile != decision.desired_profile:
                                self.ppd.set_active_profile(decision.desired_profile)
                            self._last_ppd_base_write = decision.desired_profile
                else:
                    if decision.write_profile is not None:
                        self.ppd.set_active_profile(decision.write_profile)
                        self._last_ppd_base_write = decision.write_profile
                        self.ppd.clear_own_hold_tracking()
                        self.engine.set_own_hold_active(False)
                        self.engine.set_external_holds(())
                    elif source == "gnome":
                        if self._release_own_hold():
                            if not self.ppd.external_holds():
                                self._last_ppd_base_write = self.ppd.active_profile
                        else:
                            hold_release_failed = True
                    if decision.need_hold and not self.ppd.own_hold_present():
                        reason = (
                            "Steam game active"
                            if self.engine.game_active
                            else "Performance app active"
                        )
                        self.ppd.hold_profile(
                            "performance", reason, APPLICATION_ID
                        )
                        self.engine.set_own_hold_active(True)
                    elif (
                        not hold_release_failed
                        and not decision.need_hold
                        and self.ppd.own_hold_present()
                    ):
                        if not self._release_own_hold():
                            hold_release_failed = True
                    if (
                        decision.write_profile is None
                        and not decision.need_hold
                        and not self.ppd.own_hold_present()
                        and not decision.external_hold_active
                        and decision.desired_profile is not None
                        and not ppd_already_applied
                        and self.ppd.active_profile != decision.desired_profile
                    ):
                        self.ppd.set_active_profile(decision.desired_profile)
                        self._last_ppd_base_write = decision.desired_profile
                    if (
                        not self.ppd.own_hold_present()
                        and not self.ppd.external_holds()
                        and self.ppd.active_profile in PROFILES
                    ):
                        self._last_ppd_base_write = self.ppd.active_profile
            except Exception as error:  # noqa: BLE001
                self._record_reconcile_error(f"PPD operation failed: {error}")
                self.log.warning("PPD operation failed during reconcile: %s", error)

        if manual:
            target_effective = decision.desired_profile
            if target_effective is None and ppd_ok:
                target_effective = self.ppd.active_profile
        elif automatic:
            target_effective = decision.desired_profile
            if target_effective is None and ppd_ok:
                target_effective = self.ppd.active_profile
        else:
            target_effective = None
            if ppd_ok and self.ppd.active_profile in PROFILES:
                target_effective = self.ppd.active_profile
            elif self.last_effective is not None:
                target_effective = self.last_effective
            elif ppd_ok:
                target_effective = self.ppd.active_profile

        if target_effective in PROFILES and target_effective != self.last_effective:
            try:
                self.backend.apply_profile(target_effective)
            except Exception as error:  # noqa: BLE001
                self._record_reconcile_error(f"hardware apply failed: {error}")
                self.log.error("Failed applying profile %s: %s", target_effective, error)
                return
            self._update_last_stnm(target_effective)
            changed_effective = True
            previous = self.last_effective
            self.last_effective = target_effective
            self.engine.note_effective_profile(target_effective)
            if previous is not None:
                try:
                    self.backend.show_osd(
                        target_effective, self._osd_source(decision, manual, source)
                    )
                except Exception as error:  # noqa: BLE001
                    self.log.warning("Could not display profile OSD: %s", error)
            elif manual:
                try:
                    self.backend.show_osd(
                        target_effective, self._osd_source(decision, manual, source)
                    )
                except Exception as error:  # noqa: BLE001
                    self.log.warning("Could not display profile OSD: %s", error)
        if target_effective in PROFILES:
            self.engine.note_effective_profile(target_effective)
        self.active_source = decision.active_source

    def reconcile(
        self,
        *,
        reason: str | None = None,
        manual_request: tuple[str, str] | None = None,
        _ppd_error: str | None = None,
        activity_override: tuple | None = None,
    ) -> dict:
        if self._stopped:
            return self.last_status or self.get_status_snapshot()
        self._last_reason = reason
        self._reconcile_had_error = False
        automatic = self.config.automatic_policy
        power_state = getattr(self.upower, "state", None)
        if not isinstance(power_state, PowerState):
            power_state = PowerState(on_ac=True)
        new_source = power_state.power_source
        if new_source != self.engine.power_source:
            self.engine.set_power_source(new_source, power_state.percentage)
        elif power_state.percentage is not None:
            self.engine.set_battery_percentage(power_state.percentage)

        if activity_override is not None and automatic:
            values = tuple(activity_override)
            if len(values) >= 6:
                (
                    steam_active,
                    steam_app_ids,
                    steam_uids,
                    perf_active,
                    perf_ids,
                    steam_scopes,
                ) = values[:6]
            else:
                (
                    steam_active,
                    steam_app_ids,
                    steam_uids,
                    perf_active,
                    perf_ids,
                ) = values
                steam_scopes = getattr(self.steam_tracker, "scopes", ())
        elif automatic:
            try:
                steam_active = self.steam_tracker.update(now=self.clock())
            except Exception as error:  # noqa: BLE001
                self.log.warning("Steam activity scan failed: %s", error)
                steam_active = bool(self.engine.game_active)
            steam_uids = getattr(self.steam_tracker, "uids", ())
            steam_app_ids = getattr(self.steam_tracker, "app_ids", ())
            steam_scopes = tuple(getattr(self.steam_tracker, "scopes", ()))
            if self.config.performance_apps:
                try:
                    perf_result = self.perf_detector.scan()
                    perf_active = perf_result.active
                    perf_ids = perf_result.matched_apps
                except Exception as error:  # noqa: BLE001
                    self.log.warning("Performance-app scan failed: %s", error)
                    perf_active = bool(self.engine.perf_apps_active)
                    perf_ids = self.engine.perf_app_ids
            else:
                perf_active = False
                perf_ids = ()
        else:
            # Skip activity and performance-app scanning while automation is off.
            self.steam_tracker.reset()
            steam_active = False
            steam_uids = ()
            steam_app_ids = ()
            steam_scopes = ()
            perf_active = False
            perf_ids = ()
        self.engine.set_activity(
            steam_active, steam_app_ids, perf_active, perf_ids, steam_scopes
        )
        if not automatic or not self.engine.game_active:
            self._optimizulina_fullscreen = False
            self._sensor_last_state = None
            if not automatic:
                self._sensor_available = False
        else:
            self._optimizulina_fullscreen = self._fullscreen_from_sensor()

        ppd_error = _ppd_error
        if self.ppd_available:
            try:
                self.ppd.refresh()
            except Exception as error:  # noqa: BLE001
                ppd_error = str(error)
                self.ppd_synced = False
                self.log.warning("Could not refresh PPD state: %s", error)
                self._schedule_ppd_retry()
            else:
                ppd_error = None
                if not self.ppd_synced:
                    # Baselines from before the failure are stale; resynchronise
                    # before evaluating policy so recovery is not mistaken for a
                    # manual GNOME selection.
                    self._resync_ppd_baselines()
                self.ppd_synced = True
                self._ppd_retry_scheduled = False

        manual_event = None
        if manual_request is not None:
            profile, source = manual_request
            if self.ppd_available and ppd_error is None and self.ppd_synced:
                current_active = self.ppd.active_profile
                own_now = self.ppd.own_hold_present()
                ext_now = self.ppd.external_holds()
                self.engine.set_own_hold_active(own_now)
                self.engine.set_external_holds(list(ext_now))
                self.engine.note_effective_profile(current_active)
                manual_event = {
                    "profile": profile,
                    "source": source,
                    "effective_profile": current_active,
                    "holds_active": own_now or bool(ext_now),
                    "already_applied": False,
                }
            else:
                manual_event = {
                    "profile": profile,
                    "source": source,
                    "effective_profile": self.last_effective,
                    "holds_active": self.engine.own_hold_active or bool(self.engine.external_holds),
                    "already_applied": False,
                }
        elif self.ppd_available and ppd_error is None and self.ppd_synced:
            current_active = self.ppd.active_profile
            own_now = self.ppd.own_hold_present()
            ext_now = self.ppd.external_holds()
            if self._detect_gnome_manual(current_active, own_now, ext_now) and current_active in PROFILES:
                manual_event = {
                    "profile": current_active,
                    "source": "gnome",
                    "effective_profile": self._prev_active_profile,
                    "holds_active": self._prev_own_hold or bool(self._prev_external_holds),
                    "already_applied": True,
                }
            else:
                self.engine.set_own_hold_active(own_now)
                self.engine.set_external_holds(list(ext_now))
                self.engine.note_effective_profile(current_active)

        if manual_event is not None:
            decision = self.engine.manual_selection(
                manual_event["profile"],
                manual_event["source"],
                effective_profile=manual_event["effective_profile"],
                holds_active=manual_event["holds_active"],
            )
            self._apply_manual_persistence(decision, manual_event["source"])
            self._apply_decision(
                decision,
                manual=True,
                source=manual_event["source"],
                ppd_already_applied=manual_event["already_applied"],
            )
        else:
            decision = self.engine.evaluate()
            self._apply_decision(
                decision,
                manual=False,
                source=None,
                ppd_already_applied=False,
            )

        if decision.low_battery_warning:
            pct = self.engine.battery_percentage
            if pct is not None:
                body = f"Battery at {pct:.0f}%. Power Saver will apply after the game exits."
            else:
                body = "Battery is low. Power Saver will apply after the game exits."
            try:
                self.backend.show_warning("Low battery", body)
            except Exception as error:  # noqa: BLE001
                self.log.warning("Could not display low-battery warning: %s", error)

        should_inhibit = bool(
            automatic
            and decision.inhibition
            and self.engine.game_active
        )
        uid = steam_uids[0] if steam_uids else None
        try:
            self.inhibition.reconcile(should_inhibit, uid)
        except Exception as error:  # noqa: BLE001
            self.log.warning("Inhibition reconcile failed: %s", error)

        if self.side_effects is not None:
            try:
                if hasattr(self.side_effects, "set_optimizulina_state"):
                    self.side_effects.set_optimizulina_state(
                        active=bool(automatic and self.engine.game_active),
                        fullscreen=bool(
                            automatic
                            and self.engine.game_active
                            and self._optimizulina_fullscreen
                        ),
                        sensor_available=bool(self._sensor_available),
                    )
                self.side_effects.reconcile(new_source == "battery", self.config)
            except Exception as error:  # noqa: BLE001
                self.log.warning("Side-effect reconcile failed: %s", error)

        self._sync_layout_recheck_schedule()

        if self.ppd_available and ppd_error is None and self.ppd_synced:
            self._prev_active_profile = self.ppd.active_profile
            self._prev_own_hold = self.ppd.own_hold_present()
            self._prev_external_holds = self.ppd.external_holds()
        if ppd_error is None and not self._reconcile_had_error:
            self._last_error = None
        self.active_source = decision.active_source
        snapshot = self._build_snapshot(power_state, ppd_error=ppd_error)
        self.last_status = snapshot
        try:
            write_status_snapshot(snapshot, self.state_path)
        except OSError as error:
            self.log.warning("Could not write status snapshot: %s", error)
        return snapshot

    # ------------------------------------------------------------------
    # Status snapshot
    # ------------------------------------------------------------------
    def _side_effect_status(self) -> dict:
        try:
            status = self.side_effects.status()
        except Exception as error:  # noqa: BLE001
            self.log.warning("Could not collect side-effect status: %s", error)
            status = {}
        return status if isinstance(status, dict) else {}

    def _build_snapshot(self, power_state: PowerState, ppd_error: str | None) -> dict:
        holds = {"own": False, "external": []}
        gnome_profile = None
        if self.ppd_available:
            try:
                gnome_profile = self.ppd.active_profile
                holds = {
                    "own": bool(self.ppd.own_hold_present()),
                    "external": [dict(item) for item in self.ppd.external_holds()],
                }
            except Exception:
                pass
        inhibition_active = bool(getattr(self.inhibition, "active", False))
        activity = self.engine.activity_status()
        activity["inhibition_active"] = inhibition_active
        activity["inhibition_enabled"] = bool(self.config.idle_inhibition_enabled)
        if hasattr(self.steam_tracker, "used_fallback"):
            activity["steam_scope_fallback"] = bool(self.steam_tracker.used_fallback)
        side_effect_status = self._side_effect_status()
        snapshot = {
            "service_running": not self._stopped,
            "updated_at": time.time(),
            "reason": getattr(self, "_last_reason", None),
            "policy_state": self.engine.snapshot_state(),
            "automatic_policy": bool(self.config.automatic_policy),
            "config": self.config.to_dict(),
            "power_source": self.engine.power_source,
            "on_ac": self.engine.power_source == "ac",
            "battery_percentage": self.engine.battery_percentage,
            "battery_state": power_state.battery_state,
            "base_profile": self.engine.base_profile,
            "effective_profile": self.last_effective,
            "gnome_active_profile": gnome_profile,
            "active_policy_source": self.active_source,
            "low_battery": {
                "enabled": bool(self.config.low_battery_enabled),
                "threshold": self.config.low_battery_threshold,
                "active": self.engine.low_battery_active(),
                "manual_during_low_battery": self.engine.manual_during_low_battery,
                "warning_shown": self.engine.low_battery_warning_shown,
                "pending_after_game": self.engine.low_battery_pending_after_game(),
                "game_behavior": "warn-then-apply-after-exit",
                "manual_behavior": "wins-until-ac",
            },
            "activity": activity,
            "optimizulina": self._optimizulina_status(activity, side_effect_status),
            "holds": holds,
            "side_effects": side_effect_status,
            "ppd_error": ppd_error or None,
            "last_error": self._last_error,
        }
        return snapshot

    def _fullscreen_from_sensor(self) -> bool:
        state = self._sensor_last_state
        if state is None:
            return False
        try:
            if not bool(getattr(state, "fullscreen", False)):
                return False
            pid = int(getattr(state, "pid", 0) or 0)
        except (TypeError, ValueError):
            return False
        if pid <= 0:
            return False
        scope = self._pid_scope(pid)
        return bool(scope and scope in self.engine.game_scopes)

    def _log_sensor_unavailable(self, message: str) -> None:
        now = self.clock()
        if (
            self._last_sensor_error_log is None
            or (now - self._last_sensor_error_log) >= 30.0
        ):
            self._last_sensor_error_log = now
            self.log.warning("Fullscreen sensor unavailable: %s", message)

    def _mark_sensor_unavailable(self, error) -> bool:
        self._log_sensor_unavailable(str(error))
        self._sensor_available = False
        self._sensor_last_state = None
        changed = bool(self._optimizulina_fullscreen)
        self._optimizulina_fullscreen = False
        if changed:
            self.reconcile(reason="fullscreen-sensor-loss")
        return changed

    def _mark_sensor_result(self, state) -> bool:
        self._sensor_available = state is not None
        self._sensor_last_state = state
        fullscreen = self._fullscreen_from_sensor()
        changed = fullscreen != self._optimizulina_fullscreen
        self._optimizulina_fullscreen = fullscreen
        if changed:
            self.reconcile(reason="fullscreen-sensor")
        return changed

    def poll_fullscreen(
        self,
        *,
        force: bool = False,
        synchronous: bool | None = None,
    ) -> bool:
        """Poll the fullscreen sensor while a game is active."""
        changed = self._poll_fullscreen_sensor(
            force=force, synchronous=synchronous
        )
        self._maybe_recheck_layout()
        return changed

    def _layout_recheck_active(self) -> bool:
        return bool(
            not self._stopped
            and self.config.automatic_policy
            and self.engine.game_active
            and self._optimizulina_fullscreen
            and self.config.game_disable_fractional_scaling
        )

    def _sync_layout_recheck_schedule(self, now=None) -> None:
        if not self._layout_recheck_active():
            self._layout_recheck_due = None
            return
        current = self.clock() if now is None else now
        self._layout_recheck_due = current + self.layout_recheck_interval

    def _maybe_recheck_layout(self, now=None) -> bool:
        current = self.clock() if now is None else now
        if not self._layout_recheck_active():
            self._layout_recheck_due = None
            return False
        due = self._layout_recheck_due
        if due is None:
            self._layout_recheck_due = current + self.layout_recheck_interval
            return False
        if current < due:
            return False
        self.reconcile(reason="fullscreen-layout-recheck")
        return True

    def _poll_fullscreen_sensor(
        self,
        *,
        force: bool = False,
        synchronous: bool | None = None,
    ) -> bool:
        now = self.clock()
        active = bool(
            not self._stopped
            and self.config.automatic_policy
            and self.engine.game_active
        )
        if not active or self.fullscreen_sensor is None:
            self._sensor_future = None
            if self._optimizulina_fullscreen:
                self._optimizulina_fullscreen = False
                self._sensor_last_state = None
                self.reconcile(reason="fullscreen-inactive")
                return True
            self._sensor_last_state = None
            self._sensor_available = False
            return False
        if self._sensor_future is not None:
            if not self._sensor_future.done():
                return False
            future = self._sensor_future
            self._sensor_future = None
            try:
                state = future.result()
            except Exception as error:  # noqa: BLE001
                return self._mark_sensor_unavailable(error)
            if state is None:
                return self._mark_sensor_unavailable("no sensor result")
            return self._mark_sensor_result(state)
        if not force and self._last_sensor_poll is not None:
            if (now - self._last_sensor_poll) < self.sensor_poll_interval:
                return False
        if synchronous is None:
            synchronous = not self._sensor_async
        self._last_sensor_poll = now
        if synchronous:
            try:
                state = self.fullscreen_sensor.read(timeout=self.sensor_timeout)
            except Exception as error:  # noqa: BLE001
                return self._mark_sensor_unavailable(error)
            if state is None:
                return self._mark_sensor_unavailable("no sensor result")
            return self._mark_sensor_result(state)
        future: concurrent.futures.Future = concurrent.futures.Future()

        def worker():
            try:
                result = self.fullscreen_sensor.read(timeout=self.sensor_timeout)
            except BaseException as error:  # noqa: BLE001
                future.set_exception(error)
            else:
                future.set_result(result)

        self._sensor_future = future
        threading.Thread(
            target=worker, daemon=True, name="tm2119-fullscreen-sensor"
        ).start()
        return False

    def _pid_scope(self, pid: int) -> str | None:
        if self.scope_resolver is not None:
            try:
                scope = self.scope_resolver(pid)
                if scope:
                    return scope
            except Exception:  # noqa: BLE001
                pass
        for mapped_pid, scope in getattr(self.steam_tracker, "pid_scopes", ()) or ():
            if mapped_pid == pid and scope:
                return scope
        tracker_pids = tuple(getattr(self.steam_tracker, "pids", ()) or ())
        tracker_scopes = tuple(getattr(self.steam_tracker, "scopes", ()) or ())
        if pid in tracker_pids and len(tracker_scopes) == 1:
            return tracker_scopes[0]
        return optimizulina.pid_to_scope(pid, self.proc_root)

    def _optimizulina_status(self, activity: dict, side_status: dict) -> dict:
        automatic = bool(self.config.automatic_policy)
        active = bool(not self._stopped and automatic and self.engine.game_active)
        fullscreen = bool(active and self._optimizulina_fullscreen)
        scaling = side_status.get("scaling") if isinstance(side_status, dict) else None
        scaling = scaling if isinstance(scaling, dict) else {}
        scaling_block = {
            "enabled": bool(scaling.get("enabled", False)),
            "active": bool(scaling.get("active", False)),
            "state": scaling.get("state", "inactive"),
            "error": scaling.get("error"),
        }
        for key in ("pending", "connector", "prior_scale"):
            if key in scaling:
                scaling_block[key] = scaling[key]
        return {
            "active": active,
            "fullscreen": fullscreen,
            "game_scopes": list(activity.get("game_scopes", [])) if active else [],
            "game_app_ids": list(self.engine.game_app_ids) if active else [],
            "performance_apps_active": bool(
                automatic
                and self.engine.perf_apps_active
                and self.config.performance_apps
            ),
            "scaling": scaling_block,
        }
