# CH9114F GPIO Python API 与硬件参考

> 适用于 `scripts/ch9114f.py`（自包含驱动，与 KK_Lab 工程 `instruments/MCU_IO/ch9114f.py` 同源）。

## 1. 环境与目录约定

1. **Windows 串口驱动**：首次在新电脑接入 BES_DEBUG_TOOL_V1.0（CH9114F，VID `0x1A86` / PID `0x55E8`）时，解压技能根目录下的 [Driver.rar](../Driver.rar) 并运行 `CH343SER/Driver/SETUP.EXE`。安装后设备管理器出现 4 个 CH9114 串口（`SERIAL-A` ~ `SERIAL-D`）。
2. **Python 依赖**：Python 3.8+ 与 `pyserial>=3.4`（`pip install pyserial`）。
3. **DLL 自动加载**：`scripts/ch9114f.py` 按 Python 位数自动优先加载 64 位 `CH343PTA64.DLL` 或 32 位 `CH343PT.DLL`，兼容两种目录布局：
   - 技能完整目录：`ch9114f-gpio/scripts/ch9114f.py` + `ch9114f-gpio/CH343SER/Driver/*.DLL`
   - 独立拷贝目录：`<workdir>/ch9114f.py` + `<workdir>/CH343SER/Driver/*.DLL`

## 2. 快速上手

```python
from ch9114f import CH9114F, HIGH, LOW

# port="auto" 会按 UART-D -> UART-C -> UART-B -> UART-A 倒序自动避让已被占用的串口
with CH9114F(port="auto") as io:
    print(io.identify())
    io.high(0)          # D0 (GPIO0) 输出高电平
    print(io.read(0))   # 读回 1
    io.low(0)           # D0 输出低电平
    io.hiz(0)           # 释放为高阻输入
```

显式指定串口：`CH9114F(port="COM42")`。

## 3. 端口探测

```python
from ch9114f import (
    list_ch9114f_devices,
    list_ch9114f_ports,
    find_ch9114f_port,
    find_ch9114f_last_port,
)

devices = list_ch9114f_devices()  # 含 port / uart / description / serial_number / location
ports = list_ch9114f_ports()      # 按 UART-A..D 排序的 COM 名列表
```

- CH9114F 的 4 路串口（UART-A ~ UART-D）均可操作同一组片上 GPIO。
- 默认 `port="auto"` 优先选择最后一个口（UART-D），以避开常用的 UART-A/B 烧录与日志口；若 UART-D 正被串口工具占用，驱动会自动倒序尝试 UART-C/B/A。

## 4. 输出、输入、翻转与高阻

| 类别 | 方法 | 说明 |
|---|---|---|
| 输出 | `out(pin, 0/1)` / `high(pin)` / `low(pin)` | 先预写输出锁存器再按需切输出方向（无毛刺） |
| 快捷输出 | `set_gpio(pin, level)` / `setGPIO0..31(level)` | 未连接时自动临时建连并断开 |
| 输入 | `set_input(pin)` / `read(pin)` / `read_all()` | `read()` 不改方向；`read_input(pin)` 先置输入再读 |
| 快捷输入 | `get_gpio(pin)` / `getGPIO0..31()` | 自动会话读取 |
| 翻转 | `toggle(pin)` / `toggle_gpio(pin)` / `toggleGPIO0..31()` | 读取当前电平并取反输出 |
| 高阻释放 | `hiz(pin)` / `in_pull(pin, "none")` | 保持 `gpio_func=True` 且置 `DIR_INPUT`（浮空高阻） |
| 状态读回 | `get_config(pin)` | 返回 `{'gpio_func': bool, 'direction': 0/1, 'level': 0/1}` |
| 脉冲 | `pulse(pin, width_ms=10, active=1, release_high_z=True, drive_idle=True)` | 支持浮点毫秒；`try...finally` 保证异常退出也释放 |
| 批量掩码 | `config_mask(enable, func, dir_out)` / `set_mask(enable, data_out)` | bit N 对应 GPIO N；`config_mask` 内置 RMW |

## 5. 硬件与驱动关键约束（实测确认）

1. **高阻态语义**：`CH910x_GpioConfig` 中 `iFuncSet=0` 会把引脚交回芯片默认复用功能，并非高阻；真正的三态高阻必须保持 `gpio_func=True` + `direction=DIR_INPUT`（请始终用 `hiz(pin)`）。
2. **无内部上下拉**：CH343PT DLL 不提供上下拉寄存器接口，`in_pull(pin, "up"/"down")` 均按浮空输入处理；需要确定空闲电平请配外部电阻或在 `pulse` 中使用 `--release idle`。
3. **同组引脚 RMW 保护**：实测 CH9114F 硬件/DLL 在 `CH910x_GpioConfig` 单脚写入时会清零同组兄弟脚（如 GPIO0/1、GPIO6/7）的 `gpio_func` 与 `direction`。驱动已在 `config_mask()` 内实现先 `CH910x_GetGpioConfig` 读-改-写（RMW）并保留全部已启用 `cur_func` 位，多脚并发操作互不串扰。
4. **无毛刺输出切换**：实测 CH9114F 支持在输入/非 GPIO 态下预写输出锁存器。`out()` 先调 `CH910x_GpioSet` 再按需切 `DIR_OUTPUT`，消除高阻切输出瞬间的旧电平毛刺。
5. **电气安全**：切为输出前必须确认外部引脚未连接强驱动源或短接另一输出脚，避免推挽对顶短路；BES2800BP EVB 务必把紫板电平跳线设为 `1v8`。
