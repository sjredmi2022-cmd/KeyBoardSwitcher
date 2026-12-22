#!/usr/bin/env python3
"""
Bluetooth Keyboard-Mouse Switcher
Automatically connects or disconnects a Bluetooth mouse based on whether
the configured Bluetooth keyboard is connected to this computer.

Supports Ubuntu (Linux via bluetoothctl) and Windows (via PowerShell/PnP).
"""

import argparse
import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
import time
from pathlib import Path
from typing import Optional

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("switcher")

MAC_RE = re.compile(r"^([0-9A-Fa-f]{2}[:-]){5}([0-9A-Fa-f]{2})$")


def run_cmd(cmd: list[str], timeout: int = 10) -> tuple[int, str, str]:
    """Run a subprocess command and return (returncode, stdout, stderr)."""
    try:
        proc = subprocess.run(
            cmd,
            capture_output=True,
            text=True,
            timeout=timeout,
            check=False,
        )
        return proc.returncode, proc.stdout.strip(), proc.stderr.strip()
    except subprocess.TimeoutExpired:
        return 1, "", f"Command timed out: {' '.join(cmd)}"
    except FileNotFoundError as exc:
        return 1, "", str(exc)


class LinuxBluetoothBackend:
    """BlueZ backend using bluetoothctl on Ubuntu/Linux."""

    def __init__(self) -> None:
        if not shutil.which("bluetoothctl"):
            raise RuntimeError(
                "bluetoothctl not found. Install bluez: sudo apt install bluez"
            )

    def resolve_device(self, identifier: str) -> Optional[str]:
        """Resolve a device name or MAC address to a MAC address."""
        if MAC_RE.match(identifier):
            return identifier.upper().replace("-", ":")

        code, out, err = run_cmd(["bluetoothctl", "devices"])
        if code != 0:
            log.error("Failed to list Bluetooth devices: %s", err or out)
            return None

        target = identifier.lower()
        for line in out.splitlines():
            # Format: Device AA:BB:CC:DD:EE:FF Device Name
            parts = line.split(maxsplit=2)
            if len(parts) >= 3 and parts[0] == "Device":
                mac, name = parts[1], parts[2]
                if target == name.lower() or target in name.lower():
                    return mac.upper()
        return None

    def is_connected(self, mac: str) -> Optional[bool]:
        """Return True if connected, False if disconnected, None on error."""
        code, out, err = run_cmd(["bluetoothctl", "info", mac])
        if code != 0:
            log.debug("bluetoothctl info %s failed: %s", mac, err or out)
            return None
        for line in out.splitlines():
            stripped = line.strip()
            if stripped.startswith("Connected:"):
                return stripped.split(":", 1)[1].strip().lower() == "yes"
        return False

    def connect(self, mac: str) -> bool:
        run_cmd(["bluetoothctl", "unblock", mac], timeout=10)
        code, out, err = run_cmd(["bluetoothctl", "connect", mac], timeout=15)
        if code == 0:
            return True
        log.warning("Failed to connect %s: %s", mac, err or out)
        return False

    def disconnect(self, mac: str) -> bool:
        code, out, err = run_cmd(["bluetoothctl", "disconnect", mac], timeout=15)
        if code != 0:
            log.warning("Failed to disconnect %s: %s", mac, err or out)
            return False
        # Block to prevent the BLE mouse from immediately auto-reconnecting
        run_cmd(["bluetoothctl", "block", mac], timeout=10)
        return True


class WindowsBluetoothBackend:
    """Windows backend using PowerShell PnP device queries and pnputil/btcom."""

    def __init__(self) -> None:
        self._has_btcom = shutil.which("btcom") is not None

    def _ps(self, script: str, timeout: int = 15) -> tuple[int, str, str]:
        return run_cmd(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script],
            timeout=timeout,
        )

    def resolve_device(self, identifier: str) -> Optional[str]:
        """Resolve a device name to its Windows PnP InstanceId."""
        escaped = identifier.replace("'", "''")
        script = (
            f"Get-PnpDevice -Class Bluetooth | "
            f"Where-Object {{ $_.FriendlyName -like '*{escaped}*' }} | "
            f"Select-Object -First 1 -ExpandProperty InstanceId"
        )
        code, out, err = self._ps(script)
        if code != 0 or not out:
            if err:
                log.debug("PowerShell resolve_device error: %s", err)
            return None
        return out.splitlines()[0].strip()

    def is_connected(self, instance_id: str) -> Optional[bool]:
        """Check DEVPKEY_Device_IsConnected via Get-PnpDeviceProperty."""
        escaped = instance_id.replace("'", "''")
        script = (
            f"$p = Get-PnpDeviceProperty -InstanceId '{escaped}' "
            f"-KeyName '{{83DA6326-97A6-4088-9453-A1923F573B29}} 15' -ErrorAction SilentlyContinue; "
            f"if ($p) {{ $p.Data }} else {{ 'False' }}"
        )
        code, out, err = self._ps(script)
        if code != 0:
            log.debug("PowerShell is_connected error: %s", err)
            return None
        return out.strip().lower() == "true"

    def connect(self, instance_id: str) -> bool:
        code, out, err = run_cmd(["pnputil", "/enable-device", instance_id], timeout=15)
        if code == 0:
            return True
        log.warning(
            "Failed to enable/connect %s (run as Administrator?): %s",
            instance_id,
            err or out,
        )
        return False

    def disconnect(self, instance_id: str) -> bool:
        code, out, err = run_cmd(["pnputil", "/disable-device", instance_id], timeout=15)
        if code == 0:
            return True
        log.warning(
            "Failed to disable/disconnect %s (run as Administrator?): %s",
            instance_id,
            err or out,
        )
        return False


def get_backend():
    system = platform.system()
    if system == "Linux":
        return LinuxBluetoothBackend()
    if system == "Windows":
        return WindowsBluetoothBackend()
    raise RuntimeError(f"Unsupported OS: {system}. Only Linux (Ubuntu) and Windows are supported.")


def load_config(config_path: Path) -> dict:
    if not config_path.exists():
        return {}
    with config_path.open("r", encoding="utf-8") as f:
        return json.load(f)


def sync_once(backend, kb_id: str, mouse_id: str) -> None:
    kb_connected = backend.is_connected(kb_id)
    mouse_connected = backend.is_connected(mouse_id)
    log.debug("State check: kb_connected=%s, mouse_connected=%s", kb_connected, mouse_connected)

    if kb_connected is None:
        log.warning("Could not determine keyboard state.")
        return

    if kb_connected and not mouse_connected:
        log.info("Keyboard is CONNECTED -> connecting mouse...")
        backend.connect(mouse_id)
    elif not kb_connected and mouse_connected is not False:
        log.info("Keyboard is DISCONNECTED -> disconnecting mouse...")
        backend.disconnect(mouse_id)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Automatically connect/disconnect a Bluetooth mouse based on keyboard state."
    )
    parser.add_argument(
        "--config",
        type=Path,
        default=Path(__file__).with_name("config.json"),
        help="Path to config.json (default: ./config.json)",
    )
    parser.add_argument("--keyboard", help="Keyboard device name or MAC address")
    parser.add_argument("--mouse", help="Mouse device name or MAC address")
    parser.add_argument(
        "--interval",
        type=float,
        help="Polling interval in seconds (default: 2.0)",
    )
    parser.add_argument(
        "--once",
        action="store_true",
        help="Run a single sync check and exit",
    )
    parser.add_argument(
        "--debug",
        action="store_true",
        help="Enable debug logging",
    )
    args = parser.parse_args()

    if args.debug:
        log.setLevel(logging.DEBUG)

    cfg = load_config(args.config)
    kb_query = args.keyboard or cfg.get("keyboard")
    mouse_query = args.mouse or cfg.get("mouse")
    interval = args.interval or float(cfg.get("poll_interval_seconds", 2.0))

    if not kb_query or not mouse_query:
        log.error("Both 'keyboard' and 'mouse' must be specified in config.json or CLI args.")
        return 1

    backend = get_backend()
    kb_id = backend.resolve_device(kb_query)
    mouse_id = backend.resolve_device(mouse_query)

    if not kb_id:
        log.error("Could not find paired Bluetooth keyboard matching: %s", kb_query)
        return 1
    if not mouse_id:
        log.error("Could not find paired Bluetooth mouse matching: %s", mouse_query)
        return 1

    log.info("Resolved keyboard: %s -> %s", kb_query, kb_id)
    log.info("Resolved mouse:    %s -> %s", mouse_query, mouse_id)

    if args.once:
        sync_once(backend, kb_id, mouse_id)
        return 0

    log.info("Watching keyboard state every %.1fs (Ctrl+C to stop)...", interval)
    last_kb_state: Optional[bool] = None
    try:
        while True:
            kb_connected = backend.is_connected(kb_id)
            if kb_connected is not None and kb_connected != last_kb_state:
                log.info(
                    "Keyboard state changed: %s",
                    "CONNECTED" if kb_connected else "DISCONNECTED",
                )
                sync_once(backend, kb_id, mouse_id)
                last_kb_state = kb_connected
            time.sleep(interval)
    except KeyboardInterrupt:
        log.info("Stopped.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
