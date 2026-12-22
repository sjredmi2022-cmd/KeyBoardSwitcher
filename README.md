# Bluetooth Keyboard-Mouse Switcher

Automatically connects or disconnects your Bluetooth mouse whenever your Bluetooth keyboard connects or disconnects on **Ubuntu (Linux)** or **Windows**.

## How It Works
- **Keyboard connects** to this computer -> **Mouse automatically connects**.
- **Keyboard disconnects** (e.g., you switch your keyboard to another device) -> **Mouse automatically disconnects**.

## Configuration
Edit `config.json` with your paired Bluetooth device names (partial match works) or MAC addresses:

```json
{
  "keyboard": "Keychron K2",
  "mouse": "MX Master 3",
  "poll_interval_seconds": 2.0
}
```

## Usage

### Ubuntu (Linux)
Requires Python 3 and `bluez` (`bluetoothctl`, pre-installed on Ubuntu):
```bash
python3 switcher.py
```

Or pass device names directly:
```bash
python3 switcher.py --keyboard "Keychron K2" --mouse "MX Master 3"
```

### Windows
Requires Python 3. Run in **Administrator** PowerShell/Terminal (needed by `pnputil` to enable/disable the Bluetooth mouse device):
```powershell
python switcher.py
```

### Options
- `--config PATH` — Path to a custom `config.json`
- `--keyboard NAME_OR_MAC` — Override keyboard name/MAC
- `--mouse NAME_OR_MAC` — Override mouse name/MAC
- `--interval SECONDS` — Polling interval (default `2.0`)
- `--once` — Run a single sync check and exit
