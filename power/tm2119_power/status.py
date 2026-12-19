"""Formatting helpers for `tm2119-power-profile status`."""

from __future__ import annotations


def _bool_word(value) -> str:
    return "yes" if value else "no"


def _on_off(value: bool) -> str:
    return "enabled" if value else "disabled"


def format_policy_status(snapshot: dict | None) -> list[str]:
    if not isinstance(snapshot, dict):
        return [
            "Policy state: unavailable (service not running)",
            "Side-effect state: unavailable (service not running)",
        ]
    lines: list[str] = []
    running = snapshot.get("service_running", True)
    lines.append(
        "Policy state: " + ("running" if running else "stopped (last snapshot)")
    )
    power_source = str(snapshot.get("power_source", "unknown")).upper()
    percentage = snapshot.get("battery_percentage")
    battery_state = snapshot.get("battery_state", "unknown")
    battery = f"{percentage:.0f}% ({battery_state})" if isinstance(percentage, (int, float)) else "unavailable"
    lines.append(f"Power source: {power_source}")
    lines.append(f"Battery: {battery}")
    lines.append(f"Automatic policy: {_on_off(bool(snapshot.get('automatic_policy', True)))}")
    lines.append(f"Base profile: {snapshot.get('base_profile', 'unknown')}")
    lines.append(f"Effective profile: {snapshot.get('effective_profile', 'unknown')}")
    lines.append(f"Active policy source: {snapshot.get('active_policy_source', 'unknown')}")

    low = snapshot.get("low_battery") or {}
    threshold = low.get("threshold", 20)
    lines.append(
        "Low-battery override: "
        + ("active" if low.get("active") else "inactive")
        + f" (threshold {threshold}%, rule {_on_off(bool(low.get('enabled', True)))})"
    )
    lines.append(
        "Low-battery warning: "
        + ("shown" if low.get("warning_shown") else "not shown")
    )
    lines.append(
        "Low-battery manual choice: "
        + ("wins until AC" if low.get("manual_during_low_battery") else "none")
    )
    lines.append(
        "Low-battery pending after game: "
        + _bool_word(low.get("pending_after_game"))
    )

    activity = snapshot.get("activity") or {}
    game_apps = activity.get("game_app_ids") or []
    game_text = "active" if activity.get("game_active") else "inactive"
    if game_apps:
        game_text += " [" + ", ".join(str(item) for item in game_apps) + "]"
    if activity.get("steam_scope_fallback"):
        game_text += " (fallback scan)"
    lines.append(f"Game activity: {game_text}")
    optimizulina = snapshot.get("optimizulina") or {}
    opt_active = bool(optimizulina.get("active", activity.get("game_active")))
    opt_fullscreen = bool(optimizulina.get("fullscreen", False))
    opt_scopes = optimizulina.get("game_scopes") or activity.get("game_scopes") or []
    opt_app_ids = optimizulina.get("game_app_ids") or activity.get("game_app_ids") or []
    opt_text = "active" if opt_active else "inactive"
    if opt_active:
        opt_text += ", fullscreen" if opt_fullscreen else ", windowed"
    if opt_scopes:
        opt_text += " [scopes: " + ", ".join(str(item) for item in opt_scopes) + "]"
    if opt_app_ids:
        opt_text += " [app IDs: " + ", ".join(str(item) for item in opt_app_ids) + "]"
    lines.append(f"Optimizulina: {opt_text}")
    perf_apps = activity.get("performance_app_ids") or []
    perf_text = "active" if activity.get("performance_apps_active") else "inactive"
    if perf_apps:
        perf_text += " [" + ", ".join(str(item) for item in perf_apps) + "]"
    lines.append(f"Performance apps: {perf_text}")
    lines.append(
        "Idle/screensaver inhibition: "
        + ("active" if activity.get("inhibition_active") else "inactive")
        + f" (policy {_on_off(bool(activity.get('inhibition_enabled', True)))})"
    )

    holds = snapshot.get("holds") or {}
    external = holds.get("external") or []
    external_text = ", ".join(
        f"{item.get('application_id', '?')}:{item.get('profile', '?')}"
        for item in external
        if isinstance(item, dict)
    )
    lines.append(
        "PPD holds: own=" + ("yes" if holds.get("own") else "no")
        + f", external={len(external)}"
        + (f" ({external_text})" if external_text else "")
    )

    side = snapshot.get("side_effects") or {}

    refresh = side.get("refresh") or {}
    refresh_active = bool(refresh.get("active"))
    refresh_state = "active" if refresh_active else "inactive"
    if refresh_active and refresh.get("target_mode"):
        refresh_state += f" ({refresh.get('target_mode')}"
        if refresh.get("prior_mode"):
            refresh_state += f" from {refresh.get('prior_mode')}"
        refresh_state += ")"
    if refresh.get("pending"):
        refresh_state += " [retry pending]"
    lines.append(
        f"Refresh: {refresh_state} (policy {_on_off(bool(refresh.get('enabled', True)))})"
    )

    brightness = side.get("brightness") or {}
    brightness_active = bool(brightness.get("active"))
    brightness_state = "active" if brightness_active else "inactive"
    if brightness.get("pending"):
        brightness_state += " [retry pending]"
    lines.append(
        f"Brightness cap: {brightness_state} "
        f"({brightness.get('percent', 80)}%, policy "
        f"{_on_off(bool(brightness.get('enabled', False)))})"
    )

    usb = side.get("usb") or {}
    active_usb = usb.get("active_devices") or {}
    usb_names = ", ".join(sorted(active_usb.keys())) if isinstance(active_usb, dict) else ""
    usb_state = "active" if usb_names else "inactive"
    if usb_names:
        usb_state += f" ({usb_names})"
    if usb.get("pending"):
        usb_state += " [retry pending]"
    lines.append(
        f"USB autosuspend: {usb_state} (policy "
        f"{_on_off(bool(usb.get('enabled', True)))})"
    )

    xray = side.get("xray") or {}
    xray_active = bool(xray.get("active"))
    xray_state = "active" if xray_active else "inactive"
    if xray_active:
        xray_state += f" ({xray.get('interval_seconds', 30)}s)"
    if xray.get("pending"):
        xray_state += " [retry pending]"
    lines.append(
        f"Xray timer: {xray_state} (policy "
        f"{_on_off(bool(xray.get('enabled', True)))})"
    )

    scaling = side.get("scaling") or {}
    scaling_state = str(
        scaling.get("state")
        or ("applied" if scaling.get("active") else "inactive")
    )
    scaling_text = scaling_state
    if scaling.get("active") and scaling.get("connector") and scaling.get("prior_scale"):
        scaling_text += (
            f" ({scaling.get('connector')} scale 1 from {scaling.get('prior_scale')})"
        )
    if scaling.get("pending") or scaling_state == "pending":
        scaling_text += " [retry pending]"
    lines.append(
        f"Fullscreen scaling: {scaling_text} (policy "
        f"{_on_off(bool(scaling.get('enabled', False)))})"
    )

    action = side.get("amdgpu_dpm") or {}
    if action.get("supported") is False:
        action_state = "unsupported by PPD"
    else:
        current = action.get("current_enabled")
        action_state = (
            "enabled" if current is True
            else "disabled" if current is False
            else "unknown"
        )
    prior = action.get("prior_enabled")
    prior_text = "unknown" if prior is None else ("enabled" if prior else "disabled")
    lines.append(
        f"amdgpu_dpm: {action_state} "
        f"(toggle {_on_off(bool(action.get('toggle_enabled', True)))}, prior {prior_text})"
    )
    return lines


def format_full_status(system_lines: list[str], snapshot: dict | None) -> str:
    return "\n".join([*system_lines, *format_policy_status(snapshot)])
