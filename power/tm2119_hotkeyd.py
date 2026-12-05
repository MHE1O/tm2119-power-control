#!/usr/bin/env python3
"""Read-only TM2119 Fn+K firmware-state monitor for tuned-ppd."""

import argparse
import glob
import os
import pwd
import subprocess
import sys
import time

STNM_ADDRESS = 0xFE0B047E
STNM_TO_PROFILE = {
    0x01: "balanced",
    0x02: "power-saver",
    0x03: "performance",
}
BOOST_PATH = "/sys/devices/system/cpu/cpufreq/boost"
BUSCTL = [
    "busctl", "set-property",
    "net.hadess.PowerProfiles",
    "/net/hadess/PowerProfiles",
    "net.hadess.PowerProfiles",
    "ActiveProfile", "s",
]


class HotkeyMonitor:
    def __init__(self, descriptor, profile_setter=None, osd_handler=None):
        self.descriptor = descriptor
        self.profile_setter = profile_setter or self.set_profile
        self.osd_handler = osd_handler or self.show_osd
        self.last_value = None

    @staticmethod
    def set_profile(profile):
        subprocess.run(BUSCTL + [profile], check=True, timeout=5)

    @staticmethod
    def show_osd(profile):
        command = [
            "gdbus", "call", "--session", "--dest", "org.gnome.Shell",
            "--object-path", "/org/tm2119/PowerProfile", "--method",
            "org.tm2119.PowerProfile.ShowProfile", profile, "Fn+K",
        ]
        for bus in glob.glob("/run/user/[0-9]*/bus"):
            runtime_dir = os.path.dirname(bus)
            uid = int(os.path.basename(runtime_dir))
            if uid < 1000:
                continue
            user = pwd.getpwuid(uid)
            env = {
                "PATH": "/usr/local/bin:/usr/bin:/bin",
                "HOME": user.pw_dir,
                "XDG_RUNTIME_DIR": runtime_dir,
                "DBUS_SESSION_BUS_ADDRESS": f"unix:path={bus}",
            }

            def demote():
                os.setgroups([])
                os.setgid(user.pw_gid)
                os.setuid(uid)

            try:
                subprocess.run(
                    command, env=env, preexec_fn=demote, check=True, timeout=4,
                    stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                )
                print(f"OSD call succeeded for uid {uid}: {profile}", flush=True)
            except (OSError, subprocess.SubprocessError) as error:
                print(f"Could not display OSD for uid {uid}: {error}", file=sys.stderr, flush=True)

    @staticmethod
    def check_boost():
        with open(BOOST_PATH, encoding="ascii") as boost:
            if boost.read().strip() != "0":
                raise RuntimeError("CPU boost must remain disabled")

    def read_value(self):
        value = os.pread(self.descriptor, 1, STNM_ADDRESS)
        if len(value) != 1:
            raise OSError("Cannot read the TM2119 firmware profile byte")
        return value[0]

    def process_value(self, value):
        if value == self.last_value:
            return
        profile = STNM_TO_PROFILE.get(value)
        if profile is None:
            print(f"Ignoring unknown firmware profile 0x{value:02x}", file=sys.stderr, flush=True)
            self.last_value = value
            return
        self.profile_setter(profile)
        self.check_boost()
        self.last_value = value
        print(f"Fn+K selected {profile} (STNM=0x{value:02x})", flush=True)
        self.osd_handler(profile)

    def run(self, interval):
        self.check_boost()
        while True:
            self.process_value(self.read_value())
            time.sleep(interval)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--interval", type=float, default=0.25)
    args = parser.parse_args()
    if args.interval < 0.1:
        parser.error("--interval must be at least 0.1 seconds")

    # This is deliberately read-only. The service never writes physical memory,
    # firmware, ACPI, platform_profile, or CPU boost.
    descriptor = os.open("/dev/mem", os.O_RDONLY)
    try:
        HotkeyMonitor(descriptor).run(args.interval)
    finally:
        os.close(descriptor)


if __name__ == "__main__":
    main()
