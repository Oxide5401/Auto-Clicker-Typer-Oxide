# AutoClicker Pro by Oxide

![Python](https://img.shields.io/badge/Python-3.9%2B-3776AB?style=for-the-badge&logo=python&logoColor=white)
![CustomTkinter](https://img.shields.io/badge/UI-CustomTkinter-0ea5e9?style=for-the-badge)
![Platform](https://img.shields.io/badge/Platform-Windows%20%7C%20macOS%20%7C%20Linux-22c55e?style=for-the-badge)

A polished desktop auto-clicker and key-presser built with Python, CustomTkinter, and pynput. AutoClicker Pro gives you precise control over mouse clicks, keyboard presses, hotkeys, timing, repeats, failsafes, and reusable settings from one clean interface.

## Highlights

- **Mouse automation** with left, right, or middle click support.
- **Single or double clicks** at the current cursor location or a fixed screen coordinate.
- **Hover-to-capture positioning** with a countdown-based coordinate picker.
- **Keyboard automation** for characters and common special keys.
- **Modifier support** for Ctrl, Alt, Shift, and Win/Cmd key combinations.
- **Precise intervals** using hours, minutes, seconds, and milliseconds.
- **Randomized timing** with configurable minimum and maximum delay.
- **Repeat modes** for infinite runs or a fixed number of actions.
- **Global hotkeys** for quick start and stop, even when the app is not focused.
- **Corner failsafe** that stops automation when the mouse reaches a screen corner.
- **Persistent settings** with import and export support.
- **Independent clicker and key-presser workers** so both tools can run at the same time.

## Preview

```text
AutoClicker Pro
├─ Mouse Clicker
│  ├─ Button: Left / Right / Middle
│  ├─ Click type: Single / Double
│  ├─ Position: Current cursor / Fixed coordinates
│  └─ Timing: Fixed interval / Randomized range
├─ Key Presser
│  ├─ Key or character
│  ├─ Optional modifiers
│  └─ Repeat and timing controls
└─ Settings
   ├─ Theme
   ├─ Failsafe
   └─ Import / Export configuration
```

## Requirements

- Python 3.9 or newer
- Tkinter
- `customtkinter`
- `pynput`

Install Python packages:

```bash
pip install -r requirements.txt
```

Linux users may need to install Tkinter separately:

```bash
sudo apt install python3-tk
```

Fedora:

```bash
sudo dnf install python3-tkinter
```

## Run

```bash
python autoclicker_pro.py
```

On Linux or macOS, you may prefer:

```bash
python3 autoclicker_pro.py
```

## Default Hotkeys

| Tool | Hotkey |
| --- | --- |
| Mouse clicker | `F6` |
| Key presser | `F7` |

Click the hotkey badge inside the app to record a new hotkey.

## Configuration

Settings are saved automatically to:

```text
~/.autoclicker_pro_config.json
```

You can also export and import settings from the Settings tab.

## Platform Notes

### Windows

AutoClicker Pro should work out of the box. To automate an application running as Administrator, run AutoClicker Pro as Administrator too.

### macOS

Grant Accessibility permission to your terminal or Python executable:

```text
System Settings > Privacy & Security > Accessibility
```

Without this permission, simulated clicks, key presses, and global hotkeys may be blocked.

### Linux

The app works best under X11. Some Wayland compositors block simulated input or global listeners for security reasons. If hotkeys do not work, the in-app Start and Stop buttons can still be used.

## Safety

- Keep the corner failsafe enabled for quick emergency stopping.
- Test automation on a harmless window before using it in another app.
- Check the rules or terms of any game, website, or service before using automated input.

## Project Structure

```text
.
├─ autoclicker_pro.py   # Main desktop application
├─ requirements.txt     # Python dependencies
└─ README.md            # Project documentation
```

## License

No license file has been added yet. Add one before distributing or accepting contributions.
