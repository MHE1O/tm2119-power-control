"""Pure policy state machine for automatic TM2119 power-profile selection."""

from __future__ import annotations

from dataclasses import dataclass, replace

from .config import PROFILES, PolicyConfig

_AC = "ac"
_BATTERY = "battery"
_SOURCES = (_AC, _BATTERY)


@dataclass(frozen=True)
class PolicyDecision:
    desired_profile: str | None
    local_profile: str | None
    active_source: str
    base_profile: str
    need_hold: bool = False
    release_hold: bool = False
    write_profile: str | None = None
    manual_apply: bool = False
    recorded_manual: bool = False
    no_op: bool = False
    suppressed_activity: bool = False
    inhibition: bool = False
    side_effects: bool = True
    low_battery_active: bool = False
    low_battery_warning: bool = False
    external_hold_active: bool = False
    persist_config: bool = False


class PolicyEngine:
    """State machine independent of D-Bus, sysfs, or process I/O."""

    def __init__(
        self,
        config: PolicyConfig | None = None,
        *,
        power_source: str = _AC,
        battery_percentage: float | None = None,
        effective_profile: str | None = None,
    ):
        if power_source not in _SOURCES:
            raise ValueError(f"unsupported power source: {power_source}")
        self.config = config or PolicyConfig()
        self.power_source = power_source
        self.battery_percentage = battery_percentage
        self.effective_profile = effective_profile
        self.manual_base: dict[str, str] = {}
        self.low_battery_override_active = False
        self.low_battery_warning_shown = False
        self.manual_during_low_battery = False
        self.suppress_activity = False
        self.game_active = False
        self.game_app_ids: tuple[str, ...] = ()
        self.game_scopes: tuple[str, ...] = ()
        self.perf_apps_active = False
        self.perf_app_ids: tuple[str, ...] = ()
        self.external_holds: tuple[dict, ...] = ()
        self.own_hold_active = False

    # ------------------------------------------------------------------
    # Inputs
    # ------------------------------------------------------------------
    def replace_config(self, config: PolicyConfig) -> None:
        self.config = config
        # Keep temporary manual bases until the next power transition unless
        # the newly configured state is no longer valid (validated upstream).

    def set_power_source(
        self, power_source: str, percentage: float | None | object = ...
    ) -> None:
        if power_source not in _SOURCES:
            raise ValueError(f"unsupported power source: {power_source}")
        if power_source != self.power_source:
            # Unremembered manual selections are temporary for one power state.
            self.manual_base.clear()
            # AC connection clears the low-battery override/exception; a later
            # unplug at/below the threshold re-arms the rule.
            self.low_battery_override_active = False
            self.low_battery_warning_shown = False
            self.manual_during_low_battery = False
        self.power_source = power_source
        if percentage is not ...:
            self.battery_percentage = percentage

    def set_battery_percentage(self, percentage: float | None) -> None:
        self.battery_percentage = percentage

    def set_activity(
        self,
        game_active: bool,
        game_app_ids=(),
        perf_apps_active: bool = False,
        perf_app_ids=(),
        game_scopes=(),
    ) -> None:
        self.game_active = bool(game_active)
        self.game_app_ids = tuple(str(item) for item in game_app_ids)
        self.game_scopes = tuple(str(item) for item in game_scopes)
        self.perf_apps_active = bool(perf_apps_active)
        self.perf_app_ids = tuple(str(item) for item in perf_app_ids)
        if not self._activity_effective():
            self.suppress_activity = False

    def set_external_holds(self, holds) -> None:
        normalized = []
        for hold in holds or ():
            if not isinstance(hold, dict):
                hold = dict(hold)
            profile = hold.get("profile")
            if profile not in PROFILES:
                continue
            normalized.append({
                "application_id": str(hold.get("application_id", "")),
                "profile": profile,
                "reason": str(hold.get("reason", "")),
            })
        self.external_holds = tuple(normalized)

    def set_own_hold_active(self, active: bool) -> None:
        self.own_hold_active = bool(active)

    def note_effective_profile(self, profile: str | None) -> None:
        if profile in PROFILES or profile is None:
            self.effective_profile = profile

    # ------------------------------------------------------------------
    # Snapshot / restore
    # ------------------------------------------------------------------
    def snapshot_state(self) -> dict:
        return {
            "power_source": self.power_source,
            "manual_base": dict(self.manual_base),
            "manual_during_low_battery": self.manual_during_low_battery,
            "low_battery_override_active": self.low_battery_override_active,
            "low_battery_warning_shown": self.low_battery_warning_shown,
            "suppress_activity": self.suppress_activity,
        }

    def restore_snapshot(self, snapshot: dict | None) -> bool:
        if not isinstance(snapshot, dict):
            return False
        if snapshot.get("power_source") != self.power_source:
            return False
        manual_base = snapshot.get("manual_base")
        if isinstance(manual_base, dict):
            for key, value in manual_base.items():
                if key in _SOURCES and value in PROFILES:
                    self.manual_base[key] = value
        self.manual_during_low_battery = bool(snapshot.get("manual_during_low_battery", False))
        self.low_battery_override_active = bool(snapshot.get("low_battery_override_active", False))
        self.low_battery_warning_shown = bool(snapshot.get("low_battery_warning_shown", False))
        self.suppress_activity = bool(snapshot.get("suppress_activity", False))
        return True

    # ------------------------------------------------------------------
    # Derived state
    # ------------------------------------------------------------------
    def _base_key(self) -> str:
        return _AC if self.power_source == _AC else _BATTERY

    @property
    def base_profile(self) -> str:
        key = self._base_key()
        if key in self.manual_base:
            return self.manual_base[key]
        return self.config.ac_profile if key == _AC else self.config.battery_profile

    def _activity_effective(self) -> bool:
        perf_active = self.perf_apps_active and bool(self.config.performance_apps)
        return self.game_active or perf_active

    def _low_battery_condition(self) -> bool:
        return bool(
            self.power_source == _BATTERY
            and self.config.low_battery_enabled
            and self.battery_percentage is not None
            and self.battery_percentage <= self.config.low_battery_threshold
        )

    def low_battery_pending_after_game(self) -> bool:
        return bool(
            self.config.automatic_policy
            and self._low_battery_condition()
            and not self.manual_during_low_battery
            and self.game_active
            and not self.low_battery_override_active
        )

    def low_battery_active(self) -> bool:
        return bool(
            self.config.automatic_policy
            and self._low_battery_condition()
            and not self.manual_during_low_battery
            and self.low_battery_override_active
        )

    def activity_status(self) -> dict:
        return {
            "game_active": self.game_active,
            "game_app_ids": list(self.game_app_ids),
            "game_scopes": list(self.game_scopes),
            "performance_apps_active": bool(self.perf_apps_active and self.config.performance_apps),
            "performance_app_ids": list(self.perf_app_ids),
            "configuration_game_behavior": "performance-hold-on-ac-unchanged-on-battery",
            "configuration_low_battery_game_behavior": "warn-then-apply-after-exit",
        }

    # ------------------------------------------------------------------
    # Evaluation
    # ------------------------------------------------------------------
    def _apply_low_battery_transitions(self) -> tuple[bool, bool]:
        """Update low-battery latch state; return (active, warning_emitted)."""
        warning = False
        if not self.config.automatic_policy:
            self.low_battery_override_active = False
            return False, False
        condition = self._low_battery_condition()
        if condition and not self.manual_during_low_battery:
            if self.game_active:
                if not self.low_battery_warning_shown:
                    self.low_battery_warning_shown = True
                    warning = True
            else:
                self.low_battery_override_active = True
        else:
            if not condition:
                self.low_battery_override_active = False
                if not self.manual_during_low_battery:
                    self.low_battery_warning_shown = False
            elif self.manual_during_low_battery:
                self.low_battery_override_active = False
        active = bool(
            condition
            and not self.manual_during_low_battery
            and self.low_battery_override_active
        )
        return active, warning

    def _decision_from_state(
        self,
        *,
        local_profile: str,
        active_source: str,
        low_active: bool,
        warning: bool,
        need_hold: bool,
        inhibition: bool,
        external_active: bool | None = None,
    ) -> PolicyDecision:
        ext_profiles = {hold["profile"] for hold in self.external_holds}
        external_active = bool(ext_profiles) if external_active is None else external_active
        desired = local_profile
        source = active_source
        if external_active:
            if "power-saver" in ext_profiles:
                desired = "power-saver"
                source = "external-hold"
            elif "performance" in ext_profiles:
                desired = "performance"
                if not (need_hold and local_profile == "performance"):
                    source = "external-hold"
        return PolicyDecision(
            desired_profile=desired,
            local_profile=local_profile,
            active_source=source,
            base_profile=self.base_profile,
            need_hold=need_hold,
            release_hold=not need_hold,
            suppressed_activity=self.suppress_activity,
            inhibition=inhibition,
            side_effects=True,
            low_battery_active=low_active,
            low_battery_warning=warning,
            external_hold_active=external_active,
        )

    def evaluate(self) -> PolicyDecision:
        base = self.base_profile
        if not self.config.automatic_policy:
            self.low_battery_override_active = False
            active_source = (
                "external-hold" if self.external_holds else "disabled"
            )
            return PolicyDecision(
                desired_profile=None,
                local_profile=None,
                active_source=active_source,
                base_profile=base,
                need_hold=False,
                release_hold=self.own_hold_active,
                suppressed_activity=self.suppress_activity,
                inhibition=False,
                side_effects=False,
                low_battery_active=False,
                external_hold_active=bool(self.external_holds),
            )

        low_active, warning = self._apply_low_battery_transitions()
        activity = self._activity_effective()
        need_hold = bool(
            self.power_source == _AC and activity and not self.suppress_activity
        )
        if low_active:
            local_profile = "power-saver"
            active_source = "low-battery"
        elif need_hold:
            local_profile = "performance"
            active_source = "game-ac" if self.game_active else "performance-app-ac"
        else:
            local_profile = base
            if self._base_key() in self.manual_base:
                active_source = "manual"
            else:
                active_source = "automatic-ac" if self.power_source == _AC else "automatic-battery"
        inhibition = bool(self.game_active and self.config.idle_inhibition_enabled)
        return self._decision_from_state(
            local_profile=local_profile,
            active_source=active_source,
            low_active=low_active,
            warning=warning,
            need_hold=need_hold,
            inhibition=inhibition,
        )

    def manual_selection(
        self,
        profile: str,
        source: str,
        *,
        effective_profile: str | None = None,
        holds_active: bool | None = None,
    ) -> PolicyDecision:
        """Record an explicit manual profile selection.

        ``source`` is one of ``"gnome"``, ``"fn+k"``, ``"ec"``, or ``"cli"``.
        PPD applies GNOME Quick Settings changes itself; CLI/Fn+K/EC selections
        are written by the caller using ``decision.write_profile``.
        """
        if profile not in PROFILES:
            raise ValueError(f"unsupported power profile: {profile}")
        previous = self.effective_profile if effective_profile is None else effective_profile
        if holds_active is None:
            holds_active = self.own_hold_active or bool(self.external_holds)
        had_hold = bool(self.own_hold_active or holds_active)
        if source == "gnome" and holds_active and profile == previous:
            # PPD returns early for a matching effective profile: no signal and
            # no base update can be observed from Quick Settings.
            current = self.evaluate()
            return replace(
                current,
                no_op=True,
                recorded_manual=False,
                write_profile=None,
                manual_apply=False,
                persist_config=False,
                low_battery_warning=False,
            )

        # Manual choice at/below threshold on battery wins for this discharge.
        if self._low_battery_condition():
            self.manual_during_low_battery = True
            self.low_battery_override_active = False

        key = self._base_key()
        persist = False
        if self.config.remember_user_profile:
            attribute = "ac_profile" if key == _AC else "battery_profile"
            if getattr(self.config, attribute) != profile:
                self.config = replace(self.config, **{attribute: profile})
            self.manual_base.pop(key, None)
            persist = True
        else:
            self.manual_base[key] = profile

        activity = self._activity_effective()
        write_profile = None
        if profile != previous:
            # A changed manual selection overrides any current activity
            # override, even if the daemon has not acquired its PPD hold yet
            # (for example when activity was detected in this reconcile).
            if activity:
                self.suppress_activity = True
            self.own_hold_active = False
            self.external_holds = ()
            if source != "gnome":
                write_profile = profile
            # For source == "gnome", PPD already applied the profile property
            # change (which also releases holds).
        elif activity and not holds_active:
            # Selecting the current profile while activity just became
            # effective must not be immediately overridden by a game/app hold.
            self.suppress_activity = True

        manual_apply = bool(profile != previous)
        if not self.config.automatic_policy:
            return PolicyDecision(
                desired_profile=profile,
                local_profile=profile,
                active_source="manual",
                base_profile=self.base_profile,
                need_hold=False,
                release_hold=had_hold,
                write_profile=write_profile,
                manual_apply=manual_apply,
                recorded_manual=True,
                suppressed_activity=self.suppress_activity,
                inhibition=False,
                side_effects=False,
                low_battery_active=False,
                external_hold_active=bool(self.external_holds),
                persist_config=persist,
            )

        low_active, _warning = self._apply_low_battery_transitions()
        need_hold = bool(
            self.power_source == _AC and activity and not self.suppress_activity
        )
        if low_active:
            local_profile = "power-saver"
            active_source = "low-battery"
        elif need_hold:
            local_profile = "performance"
            active_source = "game-ac" if self.game_active else "performance-app-ac"
        else:
            local_profile = self.base_profile
            active_source = "manual"
            # For a manual event, report the manual source unless a policy
            # override is actually in force.
            if low_active:
                active_source = "low-battery"
        base_decision = self._decision_from_state(
            local_profile=local_profile,
            active_source=active_source,
            low_active=low_active,
            warning=False,
            need_hold=need_hold,
            inhibition=bool(self.game_active and self.config.idle_inhibition_enabled),
        )
        # An explicit manual selection should not be hidden by a stale
        # external-hold label when the write released holds.
        if source != "gnome" and write_profile is not None:
            desired = write_profile
            source_label = "manual"
        else:
            desired = base_decision.desired_profile
            source_label = active_source if base_decision.active_source != "external-hold" else base_decision.active_source
        return replace(
            base_decision,
            desired_profile=desired,
            active_source=source_label,
            write_profile=write_profile,
            manual_apply=manual_apply,
            recorded_manual=True,
            persist_config=persist,
        )
