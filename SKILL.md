---
name: ch9114f-gpio
description: >-
  Control WCH CH9114F / BES_DEBUG_TOOL_V1.0 GPIO pins (D0/D1/D6/D7 and GPIO0-15)
  via CLI or Python: list devices, read pin levels/config, drive high/low/Hi-Z/toggle,
  atomic multi-pin mask updates, timed pulses, pin probing, shorted-pin loopback
  self-test, and BES EVB powerkey/reset key simulation with UART flashing loop.
  Triggers: CH9114F, GPIO, IO control, BES_DEBUG_TOOL, powerkey, reset, 模拟按键,
  自动复位, 自动开关机, 自动烧录, 引脚电平, 高阻, 脉冲, 短接自检.
metadata:
  author: KversK
---

# CH9114F GPIO & EVB Key Control Skill

Control WCH **CH9114F** GPIO pins on **BES_DEBUG_TOOL_V1.0** (purple debug board, bottom header `GND GND D0 D1 D6 D7` → `GPIO0/1/6/7`, chip supports 16 GPIOs `GPIO0`–`GPIO15`) via a self-contained CLI and Python driver. Supports general-purpose GPIO I/O, shorted-pin hardware loopback verification, and one-command BES EVB **powerkey / reset** simulation.

The directory is **fully self-contained** (driver, CLI, 64/32-bit `CH343PT*.DLL`, USB installer `Driver.rar`, `wiring.png`, and API reference) so it runs standalone on any Windows machine or inside any agent workspace.

## Invocation

Run with Python 3.8+ (never `pythonw.exe`). Every CLI command prints machine-parseable JSON (`{"ok": true, ...}` or `{"ok": false, "error": "..."}`) to `stdout`; diagnostics go to `stderr`.

```powershell
$PY = "python"
$CLI = "scripts/ch9114f_cli.py"
```

- Pass `--mock` on any subcommand to dry-run without hardware attached.
- Pass `--port COMx` to target a specific port (default `auto`: tries `UART-D → C → B → A`, automatically skipping busy UART ports).
- **VDI Serial-Port Passthrough (`串口穿透`)**: When COM ports are forwarded into a VDI without USB VID/PID descriptors, `list` returns `count: 0` with `user_port_required: true` and `available_com_ports`. **Ask the user which COM port belongs to CH9114F and pass `--port COMx` explicitly** (direct open by COM name works without USB VID/PID).
- Pin arguments accept integer, `D`-label, or `GPIO`-label interchangeably (`0`, `D0`, `GPIO0`).

## Hardware Safety Rules (Mandatory)

1. **Voltage jumper first**: Confirm the board jumper is set to **`1v8`** for 1.8 V BES EVB boards before connecting any GPIO wire (3.3 V / 5 V will damage 1.8 V I/O).
2. **Never drive two shorted pins as outputs simultaneously**: When verifying a shorted pair (e.g. `D0`–`D1`) or connecting to an externally driven line, switch the receiver to `hiz` before driving the transmitter.
3. **True Hi-Z release**: Always release keys / idle lines with `hiz` (`gpio_func=True`, `direction=input`). CH9114F has no internal pull-up/pull-down API; if a line floats after `hiz`, add an external resistor or use `--release idle`.
4. **Exception-safe pulses**: `pulse`, `powerkey`, `reset`, `probe`, and `loopback` enforce `try ... finally` release so interrupted runs never leave a pin stuck active.
5. **Sibling-pin RMW & glitch-free drive**: The bundled driver automatically performs Read-Modify-Write on `CH910x_GpioConfig` (preventing CH9114F sibling-pin overwrite across `GPIO0/1` or `GPIO6/7`) and pre-latches `CH910x_GpioSet` before switching to output.

## Quick Command Reference

1. **Discover & inspect (read-only, zero pin changes)**:
   ```powershell
   & $PY $CLI list
   & $PY $CLI info
   & $PY $CLI get D0 D1 D6 D7
   & $PY $CLI get --all
   ```
2. **Single-pin & atomic multi-pin GPIO control**:
   ```powershell
   & $PY $CLI set D0 high
   & $PY $CLI set D0 low
   & $PY $CLI set D0 toggle
   & $PY $CLI set D0 hiz
   & $PY $CLI set-many --high D6 --low D7 --hiz D0,D1
   ```
3. **Timed pulses**:
   ```powershell
   & $PY $CLI pulse D0 --active low --ms 800 --release hiz
   & $PY $CLI pulse D1 --active high --ms 100 --release hiz
   & $PY $CLI pulse D6 --active high --ms 50 --drive-idle --release idle
   ```
4. **BES EVB key presets** (override `--pin`, `--active`, `--ms`, `--release` for other boards without editing code):
   ```powershell
   & $PY $CLI reset                      # D1 (GPIO1) HIGH 100ms -> hiz
   & $PY $CLI reset --ms 300             # custom reset width
   & $PY $CLI powerkey                   # D0 (GPIO0) LOW 800ms -> hiz
   & $PY $CLI powerkey --ms 2000         # long-press powerkey 2s
   & $PY $CLI probe                      # pulse D0/D1/D6/D7 LOW 1s each for multimeter mapping
   ```
5. **Shorted-pin hardware loopback self-test** (e.g. `D0` externally shorted to `D1`):
   ```powershell
   & $PY $CLI loopback --pin-a D0 --pin-b D1 --cycles 3 --pulse-ms 50
   & $PY $CLI loopback --pin-a D0 --pin-b D1 --check-sibling D6,D7
   ```

## Hardware Wiring (BES_DEBUG_TOOL_V1.0 → BES2800BP EVB)

Full schematic: [wiring.png](wiring.png). Header silkscreen (left → right): `GND  GND  D0  D1  D6  D7`.

| Tool Board Pin | Wire Color | BES2800BP EVB | Notes |
|---|---|---|---|
| `D0` (`GPIO0`) | Orange | `pwrkey` **1.8 V side** (not 0 V side) | Active-low (`LOW` = pressed, `hiz` = released) |
| `D1` (`GPIO1`) | Yellow | `reset` **near-0 V side** (~0.5 V, not 5 V side) | Active-high (`HIGH` = reset, `hiz` = released) |
| `GND` | Black | `GND` | Common ground required |
| `5v` | Red | `vsys` | Optional 5 V power supply to EVB |
| `uart1-4 TX / RX` | Green / Purple | `uart0-tx / uart0-rx` | Cross-connect TX↔RX per silkscreen for flashing & logs |
| `type-c` | Blue | PC | Single USB cable for 4× UART + 4× header GPIO |

**UART flashing & closed-loop automation**: CH9114F provides **4 independent UART ports** (`UART-A` ~ `UART-D`) alongside `D0/D1/D6/D7`. Combining `uart0` flashing with `powerkey`/`reset` GPIO control enables full hands-free `reset → flash → reboot → capture logs` loops (and multi-DUT expansion).

## Python Library Usage

```python
import sys
from pathlib import Path

sys.path.insert(0, str(Path("scripts").resolve()))
from ch9114f import CH9114F

with CH9114F(port="auto") as io:
    io.low(0)       # press active-low powerkey
    io.hiz(0)       # release to Hi-Z
    io.high(1)      # assert active-high reset
    io.hiz(1)
```

## Troubleshooting & References

| Symptom | Cause & Fix |
|---|---|
| `No CH9114F device detected` | Check USB cable; on a new PC extract [Driver.rar](Driver.rar) and run `CH343SER\Driver\SETUP.EXE` (VID `1A86` / PID `55E8`). |
| `Failed to load CH343PT DLL` | Verify `CH343SER/Driver/CH343PTA64.DLL` (64-bit) or `CH343PT.DLL` (32-bit) exists in this skill folder. |
| `CreateFileW error 5 (port busy)` | Specified COM port is opened by another terminal; omit `--port` (use `auto` to skip busy UARTs) or close the serial monitor. |
| Key press has no effect | Run `probe` with a multimeter to verify `Dx` mapping; confirm wire is on the active key side and `GND` is shared; verify polarity (`--active high` vs `low`). |
| EVB stays in reset after release | Line floats high in Hi-Z without pull-down; pass `--release idle` or add an external pull-down resistor. |

- Full Python API & hardware notes: [references/io_guide.md](references/io_guide.md)
- Standalone quickstart & colleague sharing guide: [README.md](README.md)
- Wiring diagram: [wiring.png](wiring.png)
- USB driver installer: [Driver.rar](Driver.rar)
