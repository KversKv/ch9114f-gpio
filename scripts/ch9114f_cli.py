#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""CH9114F GPIO & EVB Key Automation CLI (JSON stdout, logs on stderr).

Supports full CH9114F GPIO control (list / info / get / set / set-many / pulse /
probe / loopback) plus EVB key presets (powerkey / reset). Works standalone with
the bundled CH343SER DLLs or with --mock for hardware-free dry runs.
"""

from __future__ import annotations

import argparse
import json
import logging
import os
import re
import sys
import time
from typing import Any

_SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
if _SCRIPT_DIR not in sys.path:
    sys.path.insert(0, _SCRIPT_DIR)

from ch9114f import (  # noqa: E402
    CH9114F,
    CH9114_GPIO_COUNT,
    DIR_INPUT,
    DIR_OUTPUT,
    InstrumentError,
    list_all_serial_ports,
    list_ch9114f_devices,
)

# BES_DEBUG_TOOL_V1.0 紫板底部排针丝印：GND GND D0 D1 D6 D7
BOARD_HEADER_PINS = (0, 1, 6, 7)

# BES2800BP EVB 实测默认按键映射与极性
EVB_KEY_PRESETS: dict[str, dict[str, Any]] = {
    "powerkey": {"pin": 0, "active": "low", "ms": 800.0, "release": "hiz"},
    "reset": {"pin": 1, "active": "high", "ms": 100.0, "release": "hiz"},
}

_PIN_TOKEN_RE = re.compile(r"^(?:GPIO|D)?(\d+)$", re.IGNORECASE)


class _MockCH9114F:
    """Self-contained Mock CH9114F with optional shorted-pin net simulation."""

    def __init__(self, port: str = "MOCK_COM42", shorted_pair: tuple[int, int] | None = None):
        self.port = "MOCK_COM42" if str(port).strip().lower() == "auto" else str(port)
        self._connected = False
        self._gpio_count = CH9114_GPIO_COUNT
        self._func: dict[int, bool] = {p: True for p in BOARD_HEADER_PINS}
        self._dir: dict[int, int] = {p: DIR_INPUT for p in range(self._gpio_count)}
        self._latch: dict[int, int] = {p: 1 for p in range(self._gpio_count)}
        self._shorted_pair = shorted_pair

    def connect(self) -> bool:
        self._connected = True
        return True

    def disconnect(self) -> None:
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected

    def __enter__(self) -> "_MockCH9114F":
        self.connect()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> bool:
        self.disconnect()
        return False

    @property
    def gpio_count(self) -> int:
        return self._gpio_count

    @property
    def chip_type(self) -> str:
        return "Mock CH9114F"

    @property
    def firmware_version(self) -> str:
        return "MOCK-1.3"

    def identify(self) -> str:
        return f"Mock CH9114F GPIO ({self.port}, fw={self.firmware_version}, pins={self._gpio_count})"

    def _validate(self, pin: int) -> int:
        p = int(pin)
        if p < 0 or p >= self._gpio_count:
            raise InstrumentError(f"GPIO pin out of range (0-{self._gpio_count - 1}): {p}")
        return p

    def _check_bus_contention(self) -> None:
        if not self._shorted_pair:
            return
        a, b = self._shorted_pair
        if self._dir.get(a) == DIR_OUTPUT and self._dir.get(b) == DIR_OUTPUT:
            if self._latch.get(a, 1) != self._latch.get(b, 1):
                raise InstrumentError(
                    f"Mock short-circuit contention: GPIO{a} and GPIO{b} both OUTPUT with opposite levels"
                )

    def _effective_level(self, pin: int) -> int:
        if self._dir.get(pin, DIR_INPUT) == DIR_OUTPUT:
            return self._latch.get(pin, 1)
        if self._shorted_pair and pin in self._shorted_pair:
            other = self._shorted_pair[1] if pin == self._shorted_pair[0] else self._shorted_pair[0]
            if self._dir.get(other, DIR_INPUT) == DIR_OUTPUT:
                return self._latch.get(other, 1)
        return 1  # floating weak pull-up idle model

    def config(self, pin: int, direction: int = DIR_OUTPUT, gpio_func: bool = True) -> None:
        p = self._validate(pin)
        self._func[p] = bool(gpio_func)
        self._dir[p] = DIR_OUTPUT if direction == DIR_OUTPUT else DIR_INPUT
        self._check_bus_contention()

    def set_output(self, pin: int) -> None:
        self.config(pin, direction=DIR_OUTPUT, gpio_func=True)

    def set_input(self, pin: int, gpio_func: bool = True) -> None:
        self.config(pin, direction=DIR_INPUT, gpio_func=gpio_func)

    def hiz(self, pin: int) -> None:
        self.config(pin, direction=DIR_INPUT, gpio_func=True)

    def out(self, pin: int, value: int) -> None:
        p = self._validate(pin)
        self._latch[p] = 1 if int(value) else 0
        self._func[p] = True
        self._dir[p] = DIR_OUTPUT
        self._check_bus_contention()

    def high(self, pin: int) -> None:
        self.out(pin, 1)

    def low(self, pin: int) -> None:
        self.out(pin, 0)

    def toggle(self, pin: int) -> None:
        self.out(pin, 0 if self.read(pin) else 1)

    def read(self, pin: int) -> int:
        p = self._validate(pin)
        return self._effective_level(p)

    def read_all(self) -> int:
        val = 0
        for p in range(self._gpio_count):
            if self._effective_level(p):
                val |= 1 << p
        return val

    def get_config(self, pin: int) -> dict[str, Any]:
        p = self._validate(pin)
        return {
            "gpio_func": bool(self._func.get(p, False)),
            "direction": self._dir.get(p, DIR_INPUT),
            "level": self._effective_level(p),
        }

    def config_mask(self, enable_mask: int, func_mask: int, dir_out_mask: int) -> None:
        for p in range(self._gpio_count):
            bit = 1 << p
            if enable_mask & bit:
                self._func[p] = bool(func_mask & bit)
                self._dir[p] = DIR_OUTPUT if (dir_out_mask & bit) else DIR_INPUT
        self._check_bus_contention()

    def set_mask(self, enable_mask: int, data_out_mask: int) -> None:
        for p in range(self._gpio_count):
            bit = 1 << p
            if enable_mask & bit:
                self._latch[p] = 1 if (data_out_mask & bit) else 0
        self._check_bus_contention()

    def pulse(
        self,
        pin: int,
        width_ms: float = 10,
        active: int = 1,
        release_high_z: bool = True,
        drive_idle: bool = True,
    ) -> None:
        active_level = 1 if int(active) else 0
        idle_level = 0 if active_level else 1
        duration_s = max(0.0, float(width_ms)) / 1000.0
        try:
            if drive_idle:
                self.out(pin, idle_level)
            self.out(pin, active_level)
            if duration_s > 0:
                time.sleep(min(duration_s, 0.05))
            if drive_idle:
                self.out(pin, idle_level)
        finally:
            if release_high_z:
                self.hiz(pin)
            elif not drive_idle:
                self.out(pin, idle_level)


def parse_pin(token: str, max_pin: int = CH9114_GPIO_COUNT - 1) -> int:
    text = str(token).strip()
    m = _PIN_TOKEN_RE.match(text)
    if not m:
        raise ValueError(f"Invalid pin '{token}'; expected 0..{max_pin}, D0..D{max_pin}, or GPIO0..GPIO{max_pin}")
    pin = int(m.group(1))
    if pin < 0 or pin > max_pin:
        raise ValueError(f"Pin {pin} out of range (0..{max_pin})")
    return pin


def parse_pin_list(spec: str | list[str] | None, max_pin: int = CH9114_GPIO_COUNT - 1) -> list[int]:
    if not spec:
        return []
    tokens: list[str] = []
    if isinstance(spec, str):
        tokens = [t for t in re.split(r"[\s,]+", spec.strip()) if t]
    else:
        for item in spec:
            tokens.extend(t for t in re.split(r"[\s,]+", str(item).strip()) if t)
    pins: list[int] = []
    seen: set[int] = set()
    for tok in tokens:
        p = parse_pin(tok, max_pin=max_pin)
        if p not in seen:
            pins.append(p)
            seen.add(p)
    return pins


def _level_to_int(name: str) -> int:
    norm = str(name).strip().lower()
    if norm in ("1", "high", "hi", "h"):
        return 1
    if norm in ("0", "low", "lo", "l"):
        return 0
    raise ValueError(f"Invalid level '{name}'; expected high/low or 1/0")


def _pin_snapshot(io: Any, pin: int) -> dict[str, Any]:
    cfg = io.get_config(pin)
    level = io.read(pin)
    direction = "output" if cfg["direction"] == DIR_OUTPUT else "input"
    if not cfg["gpio_func"]:
        mode = "alt_func"
    elif direction == "output":
        mode = "high" if level else "low"
    else:
        mode = "hiz"
    return {
        "pin": pin,
        "label": f"D{pin}" if pin in BOARD_HEADER_PINS else f"GPIO{pin}",
        "gpio_func": bool(cfg["gpio_func"]),
        "direction": direction,
        "mode": mode,
        "level": int(level),
    }


def _open_device(port: str, mock: bool, shorted_pair: tuple[int, int] | None = None):
    if mock:
        return _MockCH9114F(port=port, shorted_pair=shorted_pair)
    return CH9114F(port=port)


def _cmd_list(args: argparse.Namespace) -> dict[str, Any]:
    if args.mock:
        devices = [
            {
                "port": f"MOCK_COM4{idx + 1}",
                "uart": f"UART-{chr(ord('A') + idx)}",
                "uart_index": idx,
                "description": f"USB-Enhanced-SERIAL-{chr(ord('A') + idx)} CH9114 (MOCK)",
                "serial_number": "MOCK-CH9114F",
                "location": f"mock:x.{idx * 2}",
            }
            for idx in range(4)
        ]
    else:
        devices = list_ch9114f_devices()
    out: dict[str, Any] = {
        "ok": True,
        "command": "list",
        "mock": bool(args.mock),
        "count": len(devices),
        "auto_port": devices[-1]["port"] if devices else None,
        "devices": devices,
    }
    if not args.mock and not devices:
        out["auto_detect_failed"] = True
        out["user_port_required"] = True
        out["available_com_ports"] = list_all_serial_ports()
        out["hint"] = (
            "No CH9114F device auto-detected by USB VID/PID (common in VDI serial-port passthrough "
            "where USB descriptors are stripped). Ask the user to specify the CH9114F COM port "
            "explicitly via --port COMx (or --ch9114f-port COMx in bes-hil-loop)."
        )
    return out


def _cmd_info(args: argparse.Namespace) -> dict[str, Any]:
    pins = parse_pin_list(args.pins) if args.pins else list(BOARD_HEADER_PINS)
    with _open_device(args.port, args.mock) as io:
        return {
            "ok": True,
            "command": "info",
            "mock": bool(args.mock),
            "port": io.port,
            "identify": io.identify(),
            "chip_type": getattr(io, "chip_type", "CH9114F"),
            "firmware_version": getattr(io, "firmware_version", ""),
            "gpio_count": io.gpio_count,
            "board_header_pins": list(BOARD_HEADER_PINS),
            "pins": [_pin_snapshot(io, p) for p in pins],
            "read_all_hex": f"0x{io.read_all():04X}",
        }


def _cmd_get(args: argparse.Namespace) -> dict[str, Any]:
    with _open_device(args.port, args.mock) as io:
        if args.all:
            pins = list(range(io.gpio_count or CH9114_GPIO_COUNT))
        elif args.pins:
            pins = parse_pin_list(args.pins, max_pin=(io.gpio_count or CH9114_GPIO_COUNT) - 1)
        else:
            pins = list(BOARD_HEADER_PINS)
        if args.as_input:
            mask = 0
            for p in pins:
                mask |= 1 << p
            io.config_mask(mask, mask, 0)
        return {
            "ok": True,
            "command": "get",
            "mock": bool(args.mock),
            "port": io.port,
            "as_input": bool(args.as_input),
            "pins": [_pin_snapshot(io, p) for p in pins],
            "read_all_hex": f"0x{io.read_all():04X}",
        }


def _cmd_set(args: argparse.Namespace) -> dict[str, Any]:
    pin = parse_pin(args.pin)
    state = args.state.lower()
    with _open_device(args.port, args.mock) as io:
        before = _pin_snapshot(io, pin)
        if state == "high":
            io.high(pin)
        elif state == "low":
            io.low(pin)
        elif state == "hiz":
            io.hiz(pin)
        elif state == "toggle":
            io.toggle(pin)
        else:
            raise ValueError(f"Unsupported state '{args.state}'")
        after = _pin_snapshot(io, pin)
        return {
            "ok": True,
            "command": "set",
            "mock": bool(args.mock),
            "port": io.port,
            "pin": pin,
            "action": state,
            "before": before,
            "after": after,
        }


def _cmd_set_many(args: argparse.Namespace) -> dict[str, Any]:
    high_pins = parse_pin_list(args.high)
    low_pins = parse_pin_list(args.low)
    hiz_pins = parse_pin_list(args.hiz)
    if not (high_pins or low_pins or hiz_pins):
        raise ValueError("Specify at least one of --high, --low, or --hiz")
    all_sets = [("high", set(high_pins)), ("low", set(low_pins)), ("hiz", set(hiz_pins))]
    for i in range(len(all_sets)):
        for j in range(i + 1, len(all_sets)):
            overlap = sorted(all_sets[i][1] & all_sets[j][1])
            if overlap:
                raise ValueError(
                    f"Pin conflict between --{all_sets[i][0]} and --{all_sets[j][0]}: {overlap}"
                )

    out_mask = 0
    data_mask = 0
    hiz_mask = 0
    for p in high_pins:
        out_mask |= 1 << p
        data_mask |= 1 << p
    for p in low_pins:
        out_mask |= 1 << p
    for p in hiz_pins:
        hiz_mask |= 1 << p
    enable_mask = out_mask | hiz_mask

    with _open_device(args.port, args.mock) as io:
        # 先预写输出锁存，再原子 RMW 配置所有方向，零毛刺且不串扰其他引脚
        if out_mask:
            io.set_mask(out_mask, data_mask)
        io.config_mask(enable_mask, enable_mask, out_mask)
        touched = sorted(set(high_pins) | set(low_pins) | set(hiz_pins))
        return {
            "ok": True,
            "command": "set-many",
            "mock": bool(args.mock),
            "port": io.port,
            "high": high_pins,
            "low": low_pins,
            "hiz": hiz_pins,
            "pins": [_pin_snapshot(io, p) for p in touched],
        }


def _execute_pulse(
    io: Any,
    pin: int,
    active_int: int,
    width_ms: float,
    release: str,
    drive_idle: bool,
) -> dict[str, Any]:
    if width_ms < 0:
        raise ValueError(f"--ms must be >= 0, got {width_ms}")
    idle_int = 0 if active_int else 1
    before = _pin_snapshot(io, pin)
    t0 = time.perf_counter()
    try:
        if drive_idle:
            io.out(pin, idle_int)
        io.out(pin, active_int)
        if width_ms > 0:
            time.sleep(width_ms / 1000.0)
        elapsed_ms = (time.perf_counter() - t0) * 1000.0
        if release == "idle" or drive_idle:
            io.out(pin, idle_int)
    finally:
        if release == "hiz":
            io.hiz(pin)
        elif release == "idle":
            io.out(pin, idle_int)
        # release == "keep": intentionally keep output at active_int
    after = _pin_snapshot(io, pin)
    return {
        "pin": pin,
        "active": "high" if active_int else "low",
        "width_ms_requested": float(width_ms),
        "width_ms_measured": round(elapsed_ms, 2),
        "release": release,
        "drive_idle": bool(drive_idle),
        "before": before,
        "after": after,
    }


def _cmd_pulse(args: argparse.Namespace) -> dict[str, Any]:
    pin = parse_pin(args.pin)
    active_int = _level_to_int(args.active)
    with _open_device(args.port, args.mock) as io:
        res = _execute_pulse(
            io,
            pin=pin,
            active_int=active_int,
            width_ms=float(args.ms),
            release=args.release,
            drive_idle=bool(args.drive_idle),
        )
        return {
            "ok": True,
            "command": "pulse",
            "mock": bool(args.mock),
            "port": io.port,
            **res,
        }


def _cmd_key(args: argparse.Namespace, key_name: str) -> dict[str, Any]:
    preset = EVB_KEY_PRESETS[key_name]
    pin = parse_pin(args.pin) if args.pin is not None else preset["pin"]
    active_str = args.active if args.active is not None else preset["active"]
    active_int = _level_to_int(active_str)
    ms = float(args.ms) if args.ms is not None else float(preset["ms"])
    release = args.release if args.release is not None else preset["release"]
    with _open_device(args.port, args.mock) as io:
        res = _execute_pulse(
            io,
            pin=pin,
            active_int=active_int,
            width_ms=ms,
            release=release,
            drive_idle=False,
        )
        return {
            "ok": True,
            "command": key_name,
            "key": key_name,
            "mock": bool(args.mock),
            "port": io.port,
            **res,
        }


def _cmd_probe(args: argparse.Namespace) -> dict[str, Any]:
    pins = parse_pin_list(args.pins) if args.pins else list(BOARD_HEADER_PINS)
    active_int = _level_to_int(args.active)
    ms = float(args.ms)
    gap_ms = float(args.gap_ms)
    if ms < 0 or gap_ms < 0:
        raise ValueError("--ms and --gap-ms must be >= 0")

    steps: list[dict[str, Any]] = []
    with _open_device(args.port, args.mock) as io:
        try:
            for idx, pin in enumerate(pins):
                io.out(pin, active_int)
                t0 = time.perf_counter()
                if ms > 0:
                    time.sleep(ms / 1000.0)
                readback = io.read(pin)
                held_ms = round((time.perf_counter() - t0) * 1000.0, 2)
                io.hiz(pin)
                steps.append(
                    {
                        "pin": pin,
                        "label": f"D{pin}" if pin in BOARD_HEADER_PINS else f"GPIO{pin}",
                        "driven": active_int,
                        "readback": readback,
                        "held_ms": held_ms,
                    }
                )
                if gap_ms > 0 and idx + 1 < len(pins):
                    time.sleep(gap_ms / 1000.0)
        finally:
            mask = 0
            for p in pins:
                mask |= 1 << p
            if mask:
                io.config_mask(mask, mask, 0)
        return {
            "ok": True,
            "command": "probe",
            "mock": bool(args.mock),
            "port": io.port,
            "active": "high" if active_int else "low",
            "steps": steps,
            "all_released_hiz": True,
        }


def _cmd_loopback(args: argparse.Namespace) -> dict[str, Any]:
    pin_a = parse_pin(args.pin_a)
    pin_b = parse_pin(args.pin_b)
    if pin_a == pin_b:
        raise ValueError("--pin-a and --pin-b must be different pins")
    cycles = int(args.cycles)
    pulse_ms = float(args.pulse_ms)
    settle_s = max(0.0, float(args.settle_ms)) / 1000.0
    if cycles < 1:
        raise ValueError("--cycles must be >= 1")

    sibling_pins: list[int] = []
    if args.check_sibling:
        sibling_pins = parse_pin_list(args.check_sibling)
        if len(sibling_pins) != 2 or sibling_pins[0] == sibling_pins[1]:
            raise ValueError("--check-sibling requires exactly two distinct pins, e.g. D6,D7")
        if set(sibling_pins) & {pin_a, pin_b}:
            raise ValueError("--check-sibling pins must not overlap with --pin-a/--pin-b")

    checks: list[dict[str, Any]] = []

    def _record(name: str, passed: bool, detail: dict[str, Any]) -> None:
        checks.append({"name": name, "passed": bool(passed), **detail})

    with _open_device(args.port, args.mock, shorted_pair=(pin_a, pin_b)) as io:
        all_touched = [pin_a, pin_b, *sibling_pins]
        touch_mask = 0
        for p in all_touched:
            touch_mask |= 1 << p
        try:
            # 起始将测试引脚全部设为 Hi-Z 输入，防止对顶短路
            io.config_mask(touch_mask, touch_mask, 0)

            # 1. A -> B 双向多轮电平校验（同时检查 B 的 gpio_func 未被 RMW 清零）
            ab_ok = True
            ab_samples = []
            for _ in range(cycles):
                io.hiz(pin_b)
                for target in (1, 0):
                    io.out(pin_a, target)
                    if settle_s > 0:
                        time.sleep(settle_s)
                    rb = io.read(pin_b)
                    cfg_b = io.get_config(pin_b)
                    ab_samples.append({"drive": target, "read": rb, "rx_gpio_func": cfg_b["gpio_func"]})
                    if rb != target or not cfg_b["gpio_func"] or cfg_b["direction"] != DIR_INPUT:
                        ab_ok = False
            io.hiz(pin_a)
            _record("drive_a_to_b", ab_ok, {"tx": pin_a, "rx": pin_b, "cycles": cycles, "samples": ab_samples})

            # 2. B -> A 双向多轮电平校验
            ba_ok = True
            ba_samples = []
            for _ in range(cycles):
                io.hiz(pin_a)
                for target in (1, 0):
                    io.out(pin_b, target)
                    if settle_s > 0:
                        time.sleep(settle_s)
                    ra = io.read(pin_a)
                    cfg_a = io.get_config(pin_a)
                    ba_samples.append({"drive": target, "read": ra, "rx_gpio_func": cfg_a["gpio_func"]})
                    if ra != target or not cfg_a["gpio_func"] or cfg_a["direction"] != DIR_INPUT:
                        ba_ok = False
            io.hiz(pin_b)
            _record("drive_b_to_a", ba_ok, {"tx": pin_b, "rx": pin_a, "cycles": cycles, "samples": ba_samples})

            # 3. 预锁存无毛刺切换校验（从 Hi-Z 切换输出到与旧锁存相反的电平）
            io.hiz(pin_b)
            io.out(pin_a, 1)
            io.hiz(pin_a)
            io.out(pin_a, 0)
            if settle_s > 0:
                time.sleep(settle_s)
            pre0_rx = io.read(pin_b)
            io.hiz(pin_a)
            io.out(pin_a, 1)
            if settle_s > 0:
                time.sleep(settle_s)
            pre1_rx = io.read(pin_b)
            io.hiz(pin_a)
            _record(
                "glitch_free_hiz_to_out",
                pre0_rx == 0 and pre1_rx == 1,
                {"hiz_after_1_to_out_0_read": pre0_rx, "hiz_after_0_to_out_1_read": pre1_rx},
            )

            # 4. Toggle 翻转校验
            io.hiz(pin_b)
            io.out(pin_a, 0)
            if settle_s > 0:
                time.sleep(settle_s)
            t0_rx = io.read(pin_b)
            io.toggle(pin_a)
            if settle_s > 0:
                time.sleep(settle_s)
            t1_rx = io.read(pin_b)
            io.toggle(pin_a)
            if settle_s > 0:
                time.sleep(settle_s)
            t2_rx = io.read(pin_b)
            io.hiz(pin_a)
            _record(
                "toggle_a_to_b",
                (t0_rx, t1_rx, t2_rx) == (0, 1, 0),
                {"sequence_read": [t0_rx, t1_rx, t2_rx], "expected": [0, 1, 0]},
            )

            # 5. Pulse 脉冲与释放 Hi-Z 校验（低有效 & 高有效）
            io.hiz(pin_b)
            p_low = _execute_pulse(io, pin_a, active_int=0, width_ms=pulse_ms, release="hiz", drive_idle=False)
            p_high = _execute_pulse(io, pin_b, active_int=1, width_ms=pulse_ms, release="hiz", drive_idle=False)
            pulse_ok = (
                p_low["after"]["mode"] == "hiz"
                and p_high["after"]["mode"] == "hiz"
                and p_low["width_ms_measured"] >= (0.0 if args.mock else pulse_ms * 0.7)
                and p_high["width_ms_measured"] >= (0.0 if args.mock else pulse_ms * 0.7)
            )
            _record(
                "pulse_and_hiz_release",
                pulse_ok,
                {
                    "pin_a_low_pulse_ms": p_low["width_ms_measured"],
                    "pin_b_high_pulse_ms": p_high["width_ms_measured"],
                    "pin_a_after": p_low["after"]["mode"],
                    "pin_b_after": p_high["after"]["mode"],
                },
            )

            # 6. 可选同组空闲脚 RMW 隔离校验（例如 D6 与 D7）
            if sibling_pins:
                s0, s1 = sibling_pins
                io.out(s1, 0)
                io.hiz(s0)
                cfg_s1_after_hiz = io.get_config(s1)
                io.out(s0, 1)
                cfg_s1_after_out = io.get_config(s1)
                rmw_ok = (
                    cfg_s1_after_hiz["gpio_func"]
                    and cfg_s1_after_hiz["direction"] == DIR_OUTPUT
                    and cfg_s1_after_hiz["level"] == 0
                    and cfg_s1_after_out["gpio_func"]
                    and cfg_s1_after_out["direction"] == DIR_OUTPUT
                    and cfg_s1_after_out["level"] == 0
                )
                io.hiz(s0)
                io.hiz(s1)
                _record(
                    "rmw_sibling_isolation",
                    rmw_ok,
                    {
                        "driven_pin": s0,
                        "held_pin": s1,
                        "held_after_sibling_hiz": cfg_s1_after_hiz,
                        "held_after_sibling_out": cfg_s1_after_out,
                    },
                )
        finally:
            io.config_mask(touch_mask, touch_mask, 0)

        final_states = [_pin_snapshot(io, p) for p in all_touched]
        all_passed = all(item["passed"] for item in checks)
        return {
            "ok": all_passed,
            "command": "loopback",
            "mock": bool(args.mock),
            "port": io.port,
            "identify": io.identify(),
            "pin_a": pin_a,
            "pin_b": pin_b,
            "passed_count": sum(1 for c in checks if c["passed"]),
            "total_count": len(checks),
            "checks": checks,
            "final_states": final_states,
        }


def _build_parser() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--port",
        default=argparse.SUPPRESS,
        help='CH9114F COM port (default: "auto", tries UART-D..A)',
    )
    common.add_argument(
        "--mock",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Run against built-in mock CH9114F without hardware",
    )
    common.add_argument(
        "--verbose",
        action="store_true",
        default=argparse.SUPPRESS,
        help="Enable debug logging to stderr",
    )

    parser = argparse.ArgumentParser(
        prog="ch9114f_cli.py",
        description="CH9114F GPIO & BES EVB key automation CLI (JSON stdout).",
        parents=[common],
    )
    # Note: Do NOT call parser.set_defaults(port="auto", ...) here!
    # In Python argparse, set_defaults() mutates Action.default on the shared
    # `common` parent actions from argparse.SUPPRESS to "auto", causing every
    # subparser to overwrite root-level `--port COMx` back to "auto".
    # Defaults are applied in main() after parse_args().

    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("list", parents=[common], help="List detected CH9114F UART ports")

    p_info = sub.add_parser("info", parents=[common], help="Read device info and pin snapshot (read-only)")
    p_info.add_argument("--pins", default=None, help="Comma-separated pins to inspect (default: D0,D1,D6,D7)")

    p_get = sub.add_parser("get", parents=[common], help="Read GPIO pin levels and config")
    p_get.add_argument("pins", nargs="*", help="Pins to read (e.g. D0 D1 or 0 1; default: D0,D1,D6,D7)")
    p_get.add_argument("--all", action="store_true", help="Read all chip GPIO pins (0..gpio_count-1)")
    p_get.add_argument("--as-input", action="store_true", help="Switch target pins to Hi-Z input before reading")

    p_set = sub.add_parser("set", parents=[common], help="Set a single GPIO pin state")
    p_set.add_argument("pin", help="Pin number or label (e.g. 0, D0, GPIO0)")
    p_set.add_argument("state", choices=["high", "low", "hiz", "toggle"], help="Target state")

    p_many = sub.add_parser("set-many", parents=[common], help="Atomically configure multiple pins")
    p_many.add_argument("--high", default=None, help="Comma-separated pins to drive HIGH")
    p_many.add_argument("--low", default=None, help="Comma-separated pins to drive LOW")
    p_many.add_argument("--hiz", default=None, help="Comma-separated pins to release Hi-Z")

    p_pulse = sub.add_parser("pulse", parents=[common], help="Send a timed GPIO pulse with safe cleanup")
    p_pulse.add_argument("pin", help="Pin number or label (e.g. D0)")
    p_pulse.add_argument("--active", choices=["high", "low"], default="high", help="Active level (default: high)")
    p_pulse.add_argument("--ms", type=float, default=100.0, help="Pulse duration in milliseconds (default: 100)")
    p_pulse.add_argument(
        "--release",
        choices=["hiz", "idle", "keep"],
        default="hiz",
        help="Pin state after pulse (default: hiz)",
    )
    p_pulse.add_argument(
        "--drive-idle",
        action="store_true",
        help="Drive idle level before and after active phase (push-pull style)",
    )

    for key_name in ("powerkey", "reset"):
        preset = EVB_KEY_PRESETS[key_name]
        p_key = sub.add_parser(
            key_name,
            parents=[common],
            help=(
                f"Simulate EVB {key_name} press "
                f"(default: D{preset['pin']} {preset['active']} {int(preset['ms'])}ms -> {preset['release']})"
            ),
        )
        p_key.add_argument("--pin", default=None, help=f"Override pin (default: D{preset['pin']})")
        p_key.add_argument("--active", choices=["high", "low"], default=None, help=f"Override polarity (default: {preset['active']})")
        p_key.add_argument("--ms", type=float, default=None, help=f"Press duration in ms (default: {preset['ms']})")
        p_key.add_argument(
            "--release",
            choices=["hiz", "idle", "keep"],
            default=None,
            help=f"Release mode (default: {preset['release']})",
        )

    p_key_gen = sub.add_parser("key", parents=[common], help="Simulate EVB key by preset name")
    p_key_gen.add_argument("name", choices=list(EVB_KEY_PRESETS.keys()), help="Key preset name")
    p_key_gen.add_argument("--pin", default=None, help="Override pin")
    p_key_gen.add_argument("--active", choices=["high", "low"], default=None, help="Override polarity")
    p_key_gen.add_argument("--ms", type=float, default=None, help="Override duration in ms")
    p_key_gen.add_argument("--release", choices=["hiz", "idle", "keep"], default=None, help="Override release mode")

    p_probe = sub.add_parser("probe", parents=[common], help="Sequentially pulse candidate pins for multimeter mapping")
    p_probe.add_argument("--pins", default="0,1,6,7", help="Comma-separated pins to probe (default: 0,1,6,7)")
    p_probe.add_argument("--active", choices=["high", "low"], default="low", help="Probe level (default: low)")
    p_probe.add_argument("--ms", type=float, default=1000.0, help="Hold time per pin in ms (default: 1000)")
    p_probe.add_argument("--gap-ms", type=float, default=300.0, help="Gap between pins in ms (default: 300)")

    p_lb = sub.add_parser("loopback", parents=[common], help="Verify live hardware with two externally shorted pins")
    p_lb.add_argument("--pin-a", default="D0", help="First shorted pin (default: D0)")
    p_lb.add_argument("--pin-b", default="D1", help="Second shorted pin (default: D1)")
    p_lb.add_argument("--cycles", type=int, default=3, help="High/low cycles per direction (default: 3)")
    p_lb.add_argument("--pulse-ms", type=float, default=50.0, help="Pulse test duration in ms (default: 50)")
    p_lb.add_argument("--settle-ms", type=float, default=2.0, help="Settle delay before readback in ms (default: 2)")
    p_lb.add_argument(
        "--check-sibling",
        default=None,
        help="Optional pair of unconnected sibling pins (e.g. D6,D7) to verify RMW isolation",
    )

    return parser


def main(argv: list[str] | None = None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if not hasattr(args, "port"):
        args.port = "auto"
    if not hasattr(args, "mock"):
        args.mock = False
    if not hasattr(args, "verbose"):
        args.verbose = False

    logging.basicConfig(
        level=logging.DEBUG if args.verbose else logging.WARNING,
        stream=sys.stderr,
        format="%(levelname)s %(name)s: %(message)s",
    )

    try:
        cmd = args.command
        if cmd == "list":
            payload = _cmd_list(args)
        elif cmd == "info":
            payload = _cmd_info(args)
        elif cmd == "get":
            payload = _cmd_get(args)
        elif cmd == "set":
            payload = _cmd_set(args)
        elif cmd == "set-many":
            payload = _cmd_set_many(args)
        elif cmd == "pulse":
            payload = _cmd_pulse(args)
        elif cmd in EVB_KEY_PRESETS:
            payload = _cmd_key(args, cmd)
        elif cmd == "key":
            payload = _cmd_key(args, args.name)
        elif cmd == "probe":
            payload = _cmd_probe(args)
        elif cmd == "loopback":
            payload = _cmd_loopback(args)
        else:
            raise ValueError(f"Unknown command: {cmd}")
        sys.stdout.write(json.dumps(payload, ensure_ascii=False, indent=2) + "\n")
        return 0 if payload.get("ok") else 1
    except Exception as exc:
        err_payload = {
            "ok": False,
            "command": getattr(args, "command", None),
            "error": str(exc),
        }
        sys.stdout.write(json.dumps(err_payload, ensure_ascii=False, indent=2) + "\n")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
