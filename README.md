# Mycodo Stepper via Arduino (UART)

A [Mycodo](https://github.com/kizniche/Mycodo) custom **Output** that drives a
real stepper motor through an **Arduino over USB serial (UART)**. The Arduino
runs a small firmware that turns line-based serial commands into precisely timed
**step/dir** pulses for an external stepper driver (DM556, TB6600, A4988,
DRV8825, ...).

On top of plain open-loop motion it adds **optional closed-loop indexing**: step
to the next *index position* using a digital mark sensor (for example a Hall
sensor on a PCF8574 I/O expander), with **jam recovery** (back-off + retries)
and an **error latch**.

The package ships three pieces:

| Piece | Path |
|---|---|
| Arduino firmware | [`firmware/stepper_serial/stepper_serial.ino`](firmware/stepper_serial/stepper_serial.ino) |
| Mycodo Output | [`mycodo/outputs/stepper_arduino_serial.py`](mycodo/outputs/stepper_arduino_serial.py) |
| Mycodo dashboard widget | [`mycodo/widgets/widget_stepper_arduino_control.py`](mycodo/widgets/widget_stepper_arduino_control.py) |

## What it is for

This turns a stepper motor into a Mycodo-controllable actuator with both
continuous rotation and discrete, repeatable positioning. Typical uses:

- rotary tables / turntables,
- filter wheels and sample/cuvette wheels,
- carousels and dispensers,
- linear sliders and rails (via a lead screw),
- anything that needs *"advance one position"* on a schedule, on an event, or
  from a dashboard button.

With a mark sensor and the closed-loop channels, each *index position* lands on a
physical reference (the index mark), so position does not drift over many moves,
and a stall is detected and recovered instead of silently losing steps.

## Why drive the stepper from an Arduino over serial

Generating clean step pulses needs tight, jitter-free timing. Doing that on a
Linux host (where Mycodo usually runs) competes with the OS scheduler and the
rest of Mycodo. Offloading the pulse train to a dedicated microcontroller gives:

- **Deterministic timing** — the Arduino does nothing but emit pulses, so step
  timing stays clean even while the host is busy.
- **Proper drivers** — you use standard industrial step/dir drivers (DM556,
  TB6600, ...) with real current control and microstepping, instead of bit-
  banging GPIO.
- **No host GPIO needed** — the host only needs a USB port. Useful when the
  GPIO header is already full or the host has none.

The Arduino is a *dumb* pulse generator. All policy (geometry, speed, indexing,
recovery) lives in the Mycodo Output in Python.

## Hardware and wiring

Minimal wiring between the Arduino and a step/dir driver:

```
Arduino D2 ----> PUL+ (STEP+)
Arduino D3 ----> DIR+
Arduino GND ---> PUL- (STEP-)
Arduino GND ---> DIR-
```

- `ENA` is **not** used by the firmware. Leave the driver enabled (hardwired) or
  manage enable externally.
- The driver is **driver-agnostic** — anything that takes step/dir works.
- Power the motor from the driver's own supply, sized for your motor. The
  Arduino is powered over USB from the host.
- The Arduino board and the driver must share a **common ground**.

Optional **index sensor** (only for closed-loop CH4/CH5): any digital sensor that
goes active at a known mechanical reference. A common arrangement is a Hall
sensor (or several) read through a PCF8574 I2C expander, exposed to Mycodo as a
regular **Input**. The Output reads its I2C address/bus/pin straight from that
Input — see [docs/wiring.md](docs/wiring.md) for details and an example.

## Installation

1. **Flash the firmware.** Open
   [`firmware/stepper_serial/stepper_serial.ino`](firmware/stepper_serial/stepper_serial.ino)
   in the Arduino IDE and upload it to the board. It runs at **115200 baud**.

2. **Install the Output.** Copy the Output module to Mycodo's custom outputs
   directory and the widget to the custom widgets directory:

   ```bash
   sudo cp mycodo/outputs/stepper_arduino_serial.py \
       /opt/Mycodo/mycodo/outputs/custom_outputs/
   sudo cp mycodo/widgets/widget_stepper_arduino_control.py \
       /opt/Mycodo/mycodo/widgets/custom_widgets/
   ```

3. **Generate widget HTML.** After adding a custom *widget*, Mycodo must
   regenerate the dashboard widget HTML once:

   ```bash
   sudo /opt/Mycodo/env/bin/python /opt/Mycodo/mycodo/scripts/generate_widget_html.py
   ```

4. **Restart Mycodo:**

   ```bash
   sudo service mycodo restart
   sudo service mycodoflask restart
   ```

5. **Add it in the UI.** In Mycodo, add the Output *"Stepper motor via Arduino
   (UART)"*, set the options (serial device, geometry, etc.), then add the
   *"Stepper control"* widget to a dashboard and point its channel selectors at
   the Output's channels.

The Output depends on `pyserial` (declared in the module; Mycodo installs it on
first add). Closed-loop indexing additionally uses `smbus2` for I2C, which ships
with Mycodo.

## Stable serial device

USB serial names like `/dev/ttyUSB0` can change between reboots or when other USB
devices are present. Create a stable `udev` symlink and point the **Serial
device** option at it. A full, generic example (by USB VID:PID or by serial
number) is in [docs/udev.md](docs/udev.md).

## Options reference

Set on the Output's configuration page:

| Option | Default | Meaning |
|---|---|---|
| Serial device | `/dev/ttyUSB0` | Serial path to the Arduino (use a udev symlink). |
| Baud rate | `115200` | Must match the firmware. |
| Motor steps per revolution | `1600` | Driver microstepping (pulses per motor revolution). |
| Gear ratio motor → output | `1.0` | Total mechanical reduction (1.0 = direct drive). |
| Index positions per revolution | `12` | Evenly spaced positions in one output revolution. |
| Ramp steps (accel/decel) | `4000` | Steps used to accelerate and decelerate. |
| Max speed (steps/s safety cap) | `10000` | Hard cap; must not exceed firmware `MAX_SPEED_SPS`. |
| Initial speed (output RPM) | `0.5` | Speed used until changed via CH2. |
| Initial direction | Forward | Direction used until changed via CH2 sign. |
| Index sensor channel | *(none)* | Optional Input measurement for the mark sensor; I2C address/bus/pin auto-read from it. Required for CH4/CH5. |
| Sensor active-low (mark = 0) | `True` | Sensor reads 0 when an index mark is present. |
| Seek speed (output RPM) | `0.4` | Low speed used while indexing. |
| Seek timeout (s) | `5.0` | No-trigger time before treating a seek as a jam. |
| Seek max travel (index positions) | `1.3` | Safety bound on one seek move. |
| Sensor overshoot (steps after trigger) | `0` | Extra steps after the trigger to center the mark. |
| Jam back-off (index positions) | `0.15` | Small reverse nudge between retries. |
| Seek attempts before error | `3` | Total tries before the ERROR latch. |

**Speed math.** Requested RPM is converted to a step rate:

```
steps_per_second = RPM × microsteps × gear_ratio / 60
```

clamped to the *Max speed* cap. One *index position* is
`microsteps × gear_ratio / positions_per_rev` steps. With the defaults above:
1600 steps/rev → ≈133 steps/position, ≈26.7 steps/s per RPM, and the 10000
steps/s cap allows up to ≈375 output RPM. RPM here is the **output** shaft speed,
after the gear ratio.

### Output channels

| Channel | Type | Action |
|---|---|---|
| CH0 | on/off | Run until STOP at the current speed/direction (ON = run, OFF = STOP). |
| CH1 | value | Rotate by N **signed** index positions (negative = reverse), open loop. |
| CH2 | value | Set **signed** RPM; the sign sets the direction used by CH0/CH1. |
| CH3 | on/off | Emergency STOP (from any state). |
| CH4 | on/off | Index +1 position by the sensor (closed loop, with recovery + latch). |
| CH5 | on/off | Calibrate to the nearest index mark. |
| CH6 | on/off | Reset the error latch. |

The Output's own config page also has manual buttons (Run, Rotate N, +1, Stop,
Ping, Status, Calibrate, Index +1, Reset) plus speed/positions/direction fields,
so you can test without the widget.

## Dashboard widget

The *"Stepper control"* widget is a small panel with **Speed (RPM)**,
**Distance (positions)** and **Direction** fields and buttons:

**Run · Rotate N · +1 · STOP · Index +1 · Calibrate · Reset**

Point each of the widget's channel selectors at the matching Output channel
(CH0 on/off, CH1 rotate value, CH2 set-speed value, and optionally CH4/CH5/CH6
for the closed-loop buttons). Run / Rotate N / +1 first push the signed RPM to
CH2, then trigger the action. Every button fires a Mycodo `/output_mod` GET
request.

> Remember to run `generate_widget_html.py` (installation step 3) after copying
> the widget, otherwise it will not render on the dashboard.

## Command reference (Arduino serial protocol)

115200 baud, one command per line terminated with `\n`:

| Command | Meaning |
|---|---|
| `PING` | Liveness check. Replies `PONG`. |
| `STATUS` | Report state. Replies `STATUS state=IDLE|MOVING ...`. |
| `STOP` | Stop motion immediately. Replies `STOPPED reason=CMD`. |
| `MOVE steps=<n> speed=<sps> dir=<1|-1> ramp=<n> [start_speed=<sps>] [pulse_us=<us>]` | Move `steps` pulses at `speed` steps/s in `dir`, with an optional trapezoidal accel/decel `ramp` and optional `pulse_us` STEP-high width. |

Responses: `READY` (printed once at boot), `PONG`, `OK MOVING ...`,
`DONE steps=...`, `STOPPED reason=...`, `STATUS state=...`, and `ERR ...` on bad
input. The firmware enforces its own `MAX_SPEED_SPS` and pulse-width limits.

Example:

```
MOVE steps=128000 speed=5067 dir=1 ramp=8000 start_speed=500
```

## How closed-loop indexing works

When an index sensor is configured, CH4 ("Index +1") and CH5 ("Calibrate") run a
**seek** in a background thread (so the web/daemon call returns immediately):

1. **Seek.** Start a bounded move (capped by *Seek max travel*) at *Seek speed*
   and poll the sensor. For "index +1", first wait until the **current** mark is
   *left* (signal inactive), then stop on the **next** mark. For "calibrate",
   stop on the first mark found.
2. **Overshoot.** If *Sensor overshoot* > 0, continue that many steps after the
   trigger to center the mark under the sensor.
3. **Recovery.** If no mark appears within *Seek timeout* / *Seek max travel*,
   the move is treated as a **jam**: the controller backs off by *Jam back-off*
   and retries, up to *Seek attempts*.
4. **Error latch.** If every attempt fails, the Output latches an **ERROR**
   state and refuses further motion until CH6 ("Reset error latch") clears it.
   This prevents grinding against an obstruction.

The mark sensor's I2C address, bus and pin are resolved automatically from the
Mycodo **Input** you select in *Index sensor channel* — you configure the sensor
once as a normal Input and the Output reuses it.

## Compatibility

- Tested against **Mycodo 8.16.x** on **Python 3.11**.
- Output depends on `pyserial`; closed-loop indexing uses `smbus2` (bundled with
  Mycodo).
- Class name stays `OutputModule` and the module calls
  `setup_output_variables(OUTPUT_INFORMATION)` as Mycodo requires.

## Honest positioning

This is **not** a CNC motion controller. It does not do coordinated multi-axis
motion, look-ahead, or G-code. If you need that, use **GRBL** or **FluidNC**.

What this project adds is the *integration*: a stepper as a first-class Mycodo
Output, schedulable and event-drivable like any other actuator, **plus**
robust single-axis indexing against a physical mark with stall recovery. It
complements those motion controllers rather than competing with them.

## Safety

Moving machinery can pinch, crush and entangle. Steppers and their drivers can
also get hot. You are responsible for guarding, current limits, end stops and
e-stops appropriate to your build. The closed-loop error latch reduces the
chance of grinding into an obstruction but is **not** a safety device. Use at
your own risk — see the warranty disclaimer in [LICENSE](LICENSE).

## License

MIT — see [LICENSE](LICENSE).
