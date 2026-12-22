"""Opt-in fullscreen fractional-scaling controller for Optimizulina games."""

from __future__ import annotations

import logging
import subprocess

from .display_layout import (
    DesktopUnavailable,
    DisplayLayout,
    SideEffectError,
    build_gdctl_layout_args,
    parse_display_layout,
)

LOG = logging.getLogger("tm2119-power")
SCALING_KEY = "fullscreen_scaling"
APPLIED_SCALE = "1"
_SCALE_EPSILON = 1e-6


def _scale_value(scale) -> float | None:
    if scale is None:
        return None
    try:
        return float(str(scale))
    except (TypeError, ValueError):
        return None


def is_applied_scale(scale) -> bool:
    value = _scale_value(scale)
    return value is not None and abs(value - 1.0) <= _SCALE_EPSILON


def is_fractional_scale(scale) -> bool:
    value = _scale_value(scale)
    if value is None or value <= 0:
        return False
    return abs(value - round(value)) > _SCALE_EPSILON


def _same_scale(left, right) -> bool:
    left_value = _scale_value(left)
    right_value = _scale_value(right)
    if left_value is not None and right_value is not None:
        return abs(left_value - right_value) <= _SCALE_EPSILON
    return str(left) == str(right)


class FullscreenScalingController:
    """Non-persistent scale-1/restore controller for fullscreen games."""

    KEY = SCALING_KEY

    def __init__(self, runner, store, logger=LOG):
        self.runner = runner
        self.store = store
        self.log = logger
        self.pending = False
        # In-memory manual-override latch for the current fullscreen session. It
        # is independent of runtime-state persistence so a store write failure
        # cannot make a later reconcile re-apply scale 1 over the user's scale.
        self._override_latch = False
        self._override_details: dict | None = None
        self._override_persist_failed = False
        self._record_cleanup_pending = False
        # Built-in scale observed at the start of the current fullscreen session
        # when no applied record exists (integer or multi-monitor layouts). A
        # later different scale is latched as a manual override for the session.
        self._session_baseline_scale: str | None = None
        self._session_baseline_connector: str | None = None
        self._status = {
            "enabled": False,
            "active": False,
            "state": "inactive",
            "pending": False,
            "connector": None,
            "prior_scale": None,
            "current_scale": None,
            "error": None,
            "overridden": False,
        }

    # ------------------------------------------------------------------
    # gdctl helpers
    # ------------------------------------------------------------------
    def _run_ok(self, args: list[str]):
        try:
            result = self.runner.run(args)
        except FileNotFoundError as error:
            raise SideEffectError(f"gdctl not available: {error}") from error
        except (OSError, subprocess.SubprocessError) as error:
            raise DesktopUnavailable(str(error)) from error
        if getattr(result, "returncode", 1) != 0:
            stderr = (getattr(result, "stderr", "") or "").strip()
            raise DesktopUnavailable(stderr or f"gdctl exited with {result.returncode}")
        return result

    def discover(self) -> DisplayLayout:
        show = self._run_ok(["show", "-p"])
        layout = parse_display_layout(getattr(show, "stdout", "") or "")
        if not layout.connectors or not layout.logical_monitors:
            raise SideEffectError("gdctl show -p returned no display layout")
        return layout

    def _apply_layout(self, layout: DisplayLayout, connector: str, scale: str) -> None:
        args = build_gdctl_layout_args(layout, {connector: {"scale": str(scale)}})
        self._run_ok(args)

    # ------------------------------------------------------------------
    # State helpers
    # ------------------------------------------------------------------
    def _load_record(self) -> dict | None:
        stored = self.store.load().get(self.KEY)
        return stored if isinstance(stored, dict) else None

    def _save_record(self, record: dict) -> None:
        self.store.update(**{self.KEY: record})

    def _clear_record(self) -> None:
        self.store.remove(self.KEY)

    def _reset_session_baseline(self) -> None:
        self._session_baseline_scale = None
        self._session_baseline_connector = None

    def _safe_clear_record(self) -> str | None:
        try:
            self._clear_record()
        except OSError as error:
            self.log.warning(
                "Could not clear fullscreen scaling state: %s", error
            )
            self._record_cleanup_pending = True
            return f"could not clear fullscreen scaling state: {error}"
        self._record_cleanup_pending = False
        return None

    def _override_record(self) -> dict:
        details = self._override_details or {}
        return {
            "active": False,
            "overridden": True,
            "connector": details.get("connector"),
            "prior_scale": details.get("prior_scale"),
        }

    def _persist_override_record(self) -> str | None:
        try:
            self._save_record(self._override_record())
        except OSError as error:
            self.log.warning(
                "Could not save fullscreen scaling override state: %s", error
            )
            self._override_persist_failed = True
            return f"could not save fullscreen scaling override state: {error}"
        self._override_persist_failed = False
        self.pending = False
        self._status["error"] = None
        return None

    def _activate_override_latch(self, details: dict) -> dict:
        self._override_latch = True
        self._override_details = {
            "connector": details.get("connector"),
            "prior_scale": details.get("prior_scale"),
        }
        error = self._persist_override_record()
        if error is not None:
            self.pending = True
        self._status.update({
            "active": False,
            "state": "overridden",
            "pending": bool(self.pending),
            "error": error,
            "overridden": True,
            "connector": self._override_details["connector"],
            "prior_scale": self._override_details["prior_scale"],
        })
        return self.status()

    def _reconcile_override_latch(self, fullscreen: bool, enabled: bool) -> dict:
        if not enabled or not fullscreen:
            return self._clear_override_latch()
        if self._override_persist_failed:
            error = self._persist_override_record()
            if error is not None:
                self.pending = True
                self._status["error"] = error
        details = self._override_details or {}
        self._status.update({
            "active": False,
            "state": "overridden",
            "pending": bool(self.pending),
            "error": self._status.get("error"),
            "overridden": True,
            "connector": details.get("connector"),
            "prior_scale": details.get("prior_scale"),
        })
        return self.status()

    def _clear_override_latch(self) -> dict:
        self._override_latch = False
        self._override_details = None
        self._override_persist_failed = False
        self._reset_session_baseline()
        error = self._safe_clear_record()
        self.pending = error is not None
        self._status.update({
            "active": False,
            "state": "inactive",
            "pending": bool(self.pending),
            "error": error,
            "overridden": False,
            "connector": None,
            "prior_scale": None,
            "current_scale": None,
        })
        return self.status()

    def _fail(self, message: str, *, active: bool) -> None:
        self.log.warning("%s; will retry", message)
        self.pending = True
        self._status.update({
            "active": bool(active),
            "state": "pending",
            "pending": True,
            "error": message,
        })

    def _set_inactive(self) -> dict:
        self._reset_session_baseline()
        self.pending = False
        self._status.update({
            "active": False,
            "state": "inactive",
            "pending": False,
            "error": None,
            "overridden": False,
            "prior_scale": None,
        })
        return self.status()

    # ------------------------------------------------------------------
    # Reconciliation
    # ------------------------------------------------------------------
    def reconcile(self, fullscreen: bool, enabled: bool) -> dict:
        fullscreen = bool(fullscreen)
        enabled = bool(enabled)
        self._status["enabled"] = enabled
        if not fullscreen or not enabled:
            self._reset_session_baseline()

        # An in-memory manual-override latch skips apply/restore for this session
        # even if persisting the overridden record failed.
        if self._override_latch:
            return self._reconcile_override_latch(fullscreen, enabled)

        if self._record_cleanup_pending:
            error = self._safe_clear_record()
            if error is not None:
                self._reset_session_baseline()
                self.pending = True
                self._status.update({
                    "active": False,
                    "state": "inactive",
                    "pending": True,
                    "error": error,
                    "overridden": False,
                })
                return self.status()
            self.pending = False
            self._status["error"] = None
            record = None
        else:
            record = self._load_record()

        # A persisted manual-override record latches for the current session.
        if record and record.get("overridden") and not record.get("active"):
            if not enabled or not fullscreen:
                return self._clear_override_latch()
            self._override_latch = True
            self._override_details = {
                "connector": record.get("connector"),
                "prior_scale": record.get("prior_scale"),
            }
            self._override_persist_failed = False
            self._reset_session_baseline()
            self.pending = False
            self._status.update({
                "active": False,
                "state": "overridden",
                "pending": False,
                "error": None,
                "overridden": True,
                "connector": record.get("connector"),
                "prior_scale": record.get("prior_scale"),
            })
            return self.status()

        if record and record.get("active"):
            connector = record.get("connector")
            prior = record.get("prior_scale")
            try:
                layout = self.discover()
            except (DesktopUnavailable, SideEffectError) as error:
                self._fail(f"fullscreen scaling discovery failed: {error}", active=True)
                return self.status()
            builtin = layout.builtin_connector
            logical = layout.builtin_logical if builtin is not None else None
            if builtin is None or logical is None:
                self.log.warning(
                    "Saved fullscreen scaling target no longer present; clearing state"
                )
                self._clear_record()
                self._set_inactive()
                self._status.update({"connector": None, "current_scale": None})
                return self.status()
            observed = logical.scale
            self._status["current_scale"] = observed
            if observed is None:
                self._fail("display layout has no scale for the built-in monitor", active=True)
                return self.status()
            if not is_applied_scale(observed):
                # Manual user scale change wins; never overwrite it. Latch in
                # memory first so a runtime-store write failure cannot let a
                # later reconcile re-apply scale 1 over the user's value.
                self.log.info(
                    "Built-in scale changed manually to %s while applied; "
                    "latching manual override for this fullscreen session",
                    observed,
                )
                if fullscreen and enabled:
                    return self._activate_override_latch({
                        "connector": connector or builtin.name,
                        "prior_scale": prior,
                    })
                error = self._safe_clear_record()
                self.pending = error is not None
                self._status.update({
                    "active": False,
                    "state": "inactive",
                    "pending": bool(self.pending),
                    "error": error,
                    "overridden": False,
                    "prior_scale": prior,
                })
                return self.status()
            if fullscreen and enabled:
                # Latched applied: do not re-run gdctl set while fullscreen holds.
                self.pending = False
                self._status.update({
                    "active": True,
                    "state": "applied",
                    "pending": False,
                    "error": None,
                    "overridden": False,
                    "connector": connector or builtin.name,
                    "prior_scale": prior,
                })
                return self.status()
            # Restoration: compose the prior scale into the current layout.
            target = connector if layout.connector(connector) else builtin.name
            try:
                self._apply_layout(layout, target, str(prior))
            except (DesktopUnavailable, SideEffectError) as error:
                self._fail(f"fullscreen scaling restore failed: {error}", active=True)
                return self.status()
            self._clear_record()
            self.pending = False
            self._status.update({
                "active": False,
                "state": "inactive",
                "pending": False,
                "error": None,
                "overridden": False,
                "connector": target,
                "prior_scale": prior,
                "current_scale": prior,
            })
            return self.status()

        # No active saved state.
        if not enabled or not fullscreen:
            if record is not None:
                self._clear_record()
            self._set_inactive()
            self._status.update({"connector": None, "current_scale": None})
            return self.status()

        try:
            layout = self.discover()
        except (DesktopUnavailable, SideEffectError) as error:
            self._fail(f"fullscreen scaling discovery failed: {error}", active=False)
            return self.status()
        builtin = layout.builtin_connector
        logical = layout.builtin_logical if builtin is not None else None
        if builtin is None or logical is None:
            self._set_inactive()
            self._status.update({"connector": None, "current_scale": None})
            return self.status()
        observed = logical.scale
        self._status["current_scale"] = observed
        if observed is not None:
            baseline = self._session_baseline_scale
            if baseline is None:
                self._session_baseline_scale = observed
                self._session_baseline_connector = builtin.name
            elif not _same_scale(observed, baseline):
                # Manual scale change while scaling was not applied (integer or
                # multi-monitor session): latch the override for this session.
                self.log.info(
                    "Built-in scale changed manually to %s while fullscreen; "
                    "latching manual override for this fullscreen session",
                    observed,
                )
                return self._activate_override_latch({
                    "connector": (
                        self._session_baseline_connector or builtin.name
                    ),
                    "prior_scale": baseline,
                })
        if not layout.is_single_builtin:
            # Multi-monitor/non-single-built-in layouts skip scaling entirely.
            self.pending = False
            self._status.update({
                "active": False,
                "state": "inactive",
                "pending": False,
                "error": None,
                "overridden": False,
                "connector": builtin.name,
                "prior_scale": None,
                "current_scale": observed,
            })
            return self.status()
        if observed is None:
            self._fail("display layout has no scale for the built-in monitor", active=False)
            return self.status()
        if not is_fractional_scale(observed):
            # Already an integer scale: no display change.
            self.pending = False
            self._status.update({
                "active": False,
                "state": "inactive",
                "pending": False,
                "error": None,
                "overridden": False,
                "connector": builtin.name,
                "prior_scale": None,
                "current_scale": observed,
            })
            return self.status()
        prior_scale = str(observed)
        try:
            self._apply_layout(layout, builtin.name, APPLIED_SCALE)
        except (DesktopUnavailable, SideEffectError) as error:
            self._fail(f"fullscreen scaling apply failed: {error}", active=False)
            return self.status()
        try:
            self._save_record({
                "active": True,
                "connector": builtin.name,
                "prior_scale": prior_scale,
                "applied_scale": APPLIED_SCALE,
            })
        except OSError as error:
            self.log.warning("Could not save fullscreen scaling state: %s", error)
            try:
                self._apply_layout(layout, builtin.name, prior_scale)
            except (DesktopUnavailable, SideEffectError):
                pass
            self._fail(f"could not save fullscreen scaling state: {error}", active=False)
            return self.status()
        self.pending = False
        self._status.update({
            "active": True,
            "state": "applied",
            "pending": False,
            "error": None,
            "overridden": False,
            "connector": builtin.name,
            "prior_scale": prior_scale,
            "current_scale": APPLIED_SCALE,
        })
        return self.status()

    # ------------------------------------------------------------------
    # Stop / uninstall restoration
    # ------------------------------------------------------------------
    def restore_saved_state(self) -> bool:
        self._reset_session_baseline()
        if self._override_latch:
            self._clear_override_latch()
            return not self._record_cleanup_pending
        if self._record_cleanup_pending:
            error = self._safe_clear_record()
            if error is not None:
                self.pending = True
                self._status.update({
                    "active": False,
                    "state": "inactive",
                    "pending": True,
                    "error": error,
                    "overridden": False,
                })
                return False
            self._set_inactive()
            self._status.update({"connector": None, "current_scale": None})
            return True
        record = self._load_record()
        if record is None:
            return False
        if record.get("overridden") and not record.get("active"):
            self._clear_record()
            self.pending = False
            self._status.update({
                "active": False,
                "state": "inactive",
                "pending": False,
                "error": None,
                "overridden": False,
            })
            return True
        connector = record.get("connector")
        prior = record.get("prior_scale")
        if not connector or prior is None:
            self._clear_record()
            self.pending = False
            self._set_inactive()
            return True
        try:
            layout = self.discover()
        except (DesktopUnavailable, SideEffectError) as error:
            self.log.warning(
                "Cannot restore saved fullscreen scaling: %s; keeping state",
                error,
            )
            self.pending = True
            self._status.update({
                "active": True,
                "state": "pending",
                "pending": True,
                "error": str(error),
            })
            return False
        builtin = layout.builtin_connector
        logical = layout.builtin_logical if builtin is not None else None
        if builtin is None or logical is None:
            self.log.warning(
                "Saved fullscreen scaling target no longer present; clearing state"
            )
            self._clear_record()
            self._set_inactive()
            self._status.update({"connector": None, "current_scale": None})
            return True
        observed = logical.scale
        if not is_applied_scale(observed):
            # User changed the scale manually; do not overwrite it.
            self.log.info(
                "Built-in scale is %s (not 1); clearing saved fullscreen scaling state",
                observed,
            )
            self._clear_record()
            self._set_inactive()
            self._status.update({
                "connector": connector or builtin.name,
                "prior_scale": prior,
                "current_scale": observed,
            })
            return True
        target = connector if layout.connector(connector) else builtin.name
        try:
            self._apply_layout(layout, target, str(prior))
        except (DesktopUnavailable, SideEffectError) as error:
            self.log.warning(
                "Cannot restore saved fullscreen scale: %s; keeping state", error
            )
            self.pending = True
            self._status.update({
                "active": True,
                "state": "pending",
                "pending": True,
                "error": str(error),
            })
            return False
        self._clear_record()
        self.pending = False
        self._status.update({
            "active": False,
            "state": "inactive",
            "pending": False,
            "error": None,
            "overridden": False,
            "connector": target,
            "prior_scale": prior,
            "current_scale": prior,
        })
        return True

    def status(self) -> dict:
        return {**self._status, "pending": self.pending}
