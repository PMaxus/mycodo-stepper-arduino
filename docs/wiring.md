# Wiring

This page covers the Arduino-to-driver wiring and the optional index sensor.
Everything here is generic — pick parts and values to match your own build.

## Arduino → step/dir driver

The firmware uses only two output pins plus ground:

```
Arduino D2 ----> PUL+ (STEP+)     step pulse
Arduino D3 ----> DIR+             direction
Arduino GND ---> PUL- (STEP-)
Arduino GND ---> DIR-
```

Notes:

- **`ENA` is not used.** Leave the driver permanently enabled (per its manual)
  or control enable through some other means.
- The driver is **driver-agnostic**: DM556, TB6600, A4988, DRV8825 and similar
  step/dir drivers all work. Set microstepping on the driver and enter the same
  value as *Motor steps per revolution* in the Output options.
- **Common ground is required** between the Arduino and the driver's logic
  ground.
- The Arduino is powered over USB by the host. The **motor** is powered by the
  driver's own supply — size it for your motor's voltage/current and set the
  driver's current limit to the motor rating.
- If your driver inputs are opto-isolated and expect a different common
  (e.g. PUL+/DIR+ to +5 V and pulses pulling the `-` pins low), follow the
  driver's manual; the firmware simply toggles D2/D3, so adapt the common side
  accordingly.

## Power and grounding

```
        +Vmotor ──► Driver V+        Driver ──► Stepper A+/A-/B+/B-
        GNDmotor ─► Driver V-
        Driver GND ── common ── Arduino GND
        Host USB ─────────────► Arduino
```

Keep motor power wiring away from the signal wires, and keep the step/dir leads
short. A shared, low-impedance ground between the Arduino and the driver avoids
missed or false steps.

## Optional index sensor (closed-loop indexing)

Closed-loop channels (CH4 "Index +1", CH5 "Calibrate") need a digital sensor
that goes active at a known mechanical reference — the **index mark**. Any of
these works:

- a Hall-effect sensor that triggers on a small magnet at each position,
- an optical slot/reflective sensor and a flag/notch,
- a microswitch or proximity sensor.

A convenient pattern is to read the sensor through a **PCF8574 I2C I/O
expander**, expose it to Mycodo as a normal **Input**, and let the Output reuse
that Input's connection details. The Output reads the Input's I2C
**address**, **bus** and the measurement's **pin (bit)** automatically — you do
not enter them twice.

Example only (substitute your own values): a PCF8574 at I2C address `0x27` on
bus `1`, with the sensor on the expander's **pin 0**, configured in Mycodo as a
PCF8574 Input. In the Output options you then select that Input's measurement as
the *Index sensor channel*. The *Sensor active-low* option tells the Output
which logic level means "mark present" (active-low / `0` is typical for many
digital sensors with a pull-up).

```
Sensor ──► PCF8574 P0 ... P7        PCF8574 SDA/SCL ──► Host I2C (with pull-ups)
                                    PCF8574 VCC/GND   ──► Host 3V3-or-5V / GND
```

If the mark does not sit exactly under the sensor when it triggers, use the
*Sensor overshoot (steps after trigger)* option to advance a few extra steps and
center it.
