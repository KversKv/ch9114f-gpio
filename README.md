# ch9114f-gpio

An AI Agent Skill, JSON-first CLI, and Python library for controlling **WCH CH9114F** / **BES_DEBUG_TOOL_V1.0** GPIO pins (`D0`/`D1`/`D6`/`D7` and `GPIO0`–`GPIO15`) — including glitch-free drive, Read-Modify-Write sibling-pin protection, true Hi-Z release, atomic multi-pin masks, timed pulses, shorted-pin loopback self-test, and one-command EVB `powerkey` / `reset` simulation.

Fully self-contained for Windows (bundles `CH343PTA64.DLL` / `CH343PT.DLL`, `Driver.rar`, `wiring.png`, and `--mock` dry-run mode).

---

## Features

- **General-purpose GPIO**: `list`, `info`, `get`, `set` (`high` / `low` / `toggle` / `hiz`), atomic `set-many`, timed `pulse`.
- **Hardware-safe driver**:
  - Automatic Read-Modify-Write on `CH910x_GpioConfig` (prevents CH9114F sibling-pin overwrite across `GPIO0/1` and `GPIO6/7`).
  - Pre-latches `CH910x_GpioSet` before switching direction to output (glitch-free transitions).
  - Exception-safe `try ... finally` release on `pulse`, `powerkey`, `reset`, `probe`, and `loopback`.
- **EVB Key Presets**: One-command `powerkey` (`D0` active-low 800 ms -> Hi-Z) and `reset` (`D1` active-high 100 ms -> Hi-Z), overridable via flags for any board.
- **Built-in Mock (`--mock`)**: Test every CLI command and automation script without hardware attached.

---

## Installation

### 1. Driver & Python Dependency (Windows, Python 3.8+)

1. **First time on a new PC**: Extract [Driver.rar](./Driver.rar) and run `CH343SER\Driver\SETUP.EXE` (`VID_1A86` / `PID_55E8`).
2. Install `pyserial`:
   ```bash
   git clone https://github.com/KversKv/ch9114f-gpio.git
   cd ch9114f-gpio
   pip install -r requirements.txt
   ```

### 2. Use as an AI Agent Skill

Compatible with Antigravity, Claude Code, Codex, Trae, Cursor, and any `SKILL.md`-compatible agent:

```bash
git clone https://github.com/KversKv/ch9114f-gpio.git .agents/skills/ch9114f-gpio
```

---

## Hardware Wiring (`BES_DEBUG_TOOL_V1.0` -> EVB)

![Wiring Diagram](./wiring.png)

Header silkscreen (left -> right): `GND  GND  D0  D1  D6  D7` (`GPIO0 / GPIO1 / GPIO6 / GPIO7`).

- **Voltage jumper**: Set to **`1v8`** for 1.8 V EVB boards before connecting any GPIO wire.
- `D0` (`GPIO0`) -> `pwrkey` (1.8 V side, active-low -> Hi-Z)
- `D1` (`GPIO1`) -> `reset` (near-0 V side, active-high -> Hi-Z)
- `GND` -> EVB `GND` (common ground required)

---

## Quick Start (CLI)

Every command outputs structured UTF-8 JSON to `stdout` (pass `--mock` to test without hardware):

```bash
python scripts/ch9114f_cli.py list
python scripts/ch9114f_cli.py info
python scripts/ch9114f_cli.py get D0 D1 D6 D7
python scripts/ch9114f_cli.py set D0 low
python scripts/ch9114f_cli.py set D0 hiz
python scripts/ch9114f_cli.py set-many --high D6 --low D7 --hiz D0,D1
python scripts/ch9114f_cli.py reset
python scripts/ch9114f_cli.py powerkey --ms 2000
python scripts/ch9114f_cli.py loopback --pin-a D0 --pin-b D1
```

## Python Library Usage

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path("scripts").resolve()))
from ch9114f import CH9114F

with CH9114F(port="auto") as io:
    io.low(0)
    io.hiz(0)
    print(io.read(1))
```

See [SKILL.md](./SKILL.md) and [references/io_guide.md](./references/io_guide.md) for full CLI and API documentation.

---

## License & Third-Party Binaries

- Source code and documentation in this repository are licensed under the [MIT License](./LICENSE) (c) 2026 KversKv.
- Bundled WCH driver files (`CH343SER/Driver/CH343PT.DLL`, `CH343SER/Driver/CH343PTA64.DLL`, `Driver.rar`) are copyright Nanjing Qinheng Microelectronics Co., Ltd. (WCH) and are redistributed for convenience under WCH's original driver terms.
