# coding=utf-8
#
#  stepper_arduino_serial.py - Mycodo custom Output that drives a stepper motor
#  through an Arduino (USB serial / UART) acting as a step/dir pulse generator.
#
#  The Arduino runs the companion firmware (firmware/stepper_serial) and speaks
#  a simple line protocol (MOVE / STOP / STATUS / PING) at 115200 baud. Mycodo
#  talks to it over a serial device such as /dev/ttyUSB0 (preferably a stable
#  udev symlink - see docs/udev.md).
#
#  Two modes of operation:
#    - Open loop: send a number of motor steps for a requested distance/speed.
#    - Optional closed loop: index by one position to the next index mark using
#      a digital sensor (e.g. a Hall sensor behind a PCF8574 I2C expander),
#      with jam recovery (back-off + retries) and an error latch.
#
#  Channels (so the controls can live on a DASHBOARD widget, driven via
#  Mycodo's /output_mod endpoint):
#    CH0  on_off : run until STOP at the current speed/direction (ON = run,
#                  OFF = STOP).
#    CH1  value  : rotate by N signed index positions (negative = reverse),
#                  open loop, at the current speed.
#    CH2  value  : set signed speed (RPM). The sign sets the direction used by
#                  CH0 / CH1.
#    CH3  on_off : emergency STOP (any state -> STOP).
#    CH4  on_off : index +1 position by the sensor (closed loop: seek the next
#                  index mark, with recovery and error latch).
#    CH5  on_off : calibrate to the nearest index mark.
#    CH6  on_off : reset the error latch.
#  The companion dashboard widget "widget_stepper_arduino_control" sends these.
#  The Output config page keeps only manual control and diagnostics.
#
#  Speed math: steps/s = RPM * microsteps * gear_ratio / 60, capped at the
#  firmware MAX_SPEED_SPS. RPM refers to the output shaft (after the gear
#  ratio). One index position = steps_per_rev / positions_per_rev steps.
#
import threading
import time

from flask_babel import lazy_gettext

from mycodo.outputs.base_output import AbstractOutput
from mycodo.utils.constraints_pass import constraints_pass_positive_value

measurements_dict = {
    0: {'measurement': 'duration_time', 'unit': 's'},
    1: {'measurement': 'rotation', 'unit': 'steps'},
    2: {'measurement': 'rotation', 'unit': 'steps'},
    3: {'measurement': 'duration_time', 'unit': 's'},
    4: {'measurement': 'duration_time', 'unit': 's'},
    5: {'measurement': 'duration_time', 'unit': 's'},
    6: {'measurement': 'duration_time', 'unit': 's'},
}

channels_dict = {
    0: {'types': ['on_off'], 'name': 'Run (on/off)', 'measurements': [0]},
    1: {'types': ['value'], 'name': 'Rotate (signed index positions)', 'measurements': [1]},
    2: {'types': ['value'], 'name': 'Set speed (signed RPM)', 'measurements': [2]},
    3: {'types': ['on_off'], 'name': 'Emergency STOP', 'measurements': [3]},
    4: {'types': ['on_off'], 'name': 'Index +1 by sensor', 'measurements': [4]},
    5: {'types': ['on_off'], 'name': 'Calibrate to index mark', 'measurements': [5]},
    6: {'types': ['on_off'], 'name': 'Reset error latch', 'measurements': [6]},
}

OUTPUT_INFORMATION = {
    'output_name_unique': 'stepper_arduino_serial',
    'output_name': 'Stepper motor via Arduino (UART)',
    'output_library': 'pyserial',
    'measurements_dict': measurements_dict,
    'channels_dict': channels_dict,
    'output_types': ['on_off', 'value'],
    'interfaces': ['UART'],

    'message': 'Drives a stepper motor via an Arduino (USB serial / UART) that generates step/dir '
               'pulses for an external driver (DM556, TB6600, A4988, ...). Place the companion '
               '"Stepper control" dashboard widget for operation (speed / positions fields + '
               'buttons). Channels: CH0 on/off = run/stop; CH1 value = rotate signed index '
               'positions; CH2 value = set signed RPM (sign = direction); CH3 on/off = emergency '
               'stop; CH4 on/off = index +1 by sensor (closed loop); CH5 on/off = calibrate to '
               'index mark; CH6 on/off = reset error latch. Closed-loop indexing requires an '
               'index-sensor Input to be selected in the options below.',

    'options_enabled': ['button_on'],
    'options_disabled': ['interface'],

    'dependencies_module': [
        ('pip-pypi', 'serial', 'pyserial==3.5')
    ],

    'custom_options': [
        {'id': 'serial_device', 'type': 'text', 'default_value': '/dev/ttyUSB0',
         'name': 'Serial device', 'phrase': 'Serial path to the Arduino; a stable udev symlink is '
                                            'recommended (see docs/udev.md)'},
        {'id': 'baud', 'type': 'integer', 'default_value': 115200,
         'name': 'Baud rate', 'phrase': 'Must match the firmware (115200)',
         'constraints_pass': constraints_pass_positive_value},
        {'id': 'microsteps', 'type': 'integer', 'default_value': 1600,
         'name': 'Motor steps per revolution', 'phrase': 'Driver microstepping (pulses per motor revolution)',
         'constraints_pass': constraints_pass_positive_value},
        {'id': 'gear_ratio', 'type': 'float', 'default_value': 1.0,
         'name': 'Gear ratio motor -> output', 'phrase': 'Total mechanical reduction from motor shaft '
                                                         'to output shaft (1.0 = direct drive)',
         'constraints_pass': constraints_pass_positive_value},
        {'id': 'positions_per_rev', 'type': 'integer', 'default_value': 12,
         'name': 'Index positions per revolution', 'phrase': 'Number of evenly spaced index positions '
                                                            'in one output revolution',
         'constraints_pass': constraints_pass_positive_value},
        {'id': 'ramp_steps', 'type': 'integer', 'default_value': 4000,
         'name': 'Ramp steps (accel/decel)', 'phrase': 'Steps used for acceleration and deceleration'},
        {'id': 'max_speed_sps', 'type': 'integer', 'default_value': 10000,
         'name': 'Max speed (steps/s safety cap)', 'phrase': 'Hard cap; must not exceed firmware MAX_SPEED_SPS',
         'constraints_pass': constraints_pass_positive_value},
        {'id': 'default_speed_rpm', 'type': 'float', 'default_value': 0.5,
         'name': 'Initial speed (output RPM)', 'phrase': 'Speed used until changed via CH2',
         'constraints_pass': constraints_pass_positive_value},
        {'id': 'default_direction', 'type': 'select', 'default_value': '1',
         'options_select': [('1', 'Forward (CW)'), ('-1', 'Reverse (CCW)')],
         'name': 'Initial direction', 'phrase': 'Direction used until changed via CH2 sign'},
        {'id': 'index_measurement', 'type': 'select_measurement', 'default_value': '',
         'options_select': ['Input'],
         'name': 'Index sensor channel',
         'phrase': 'Optional: select an Input measurement for the index sensor (e.g. a Hall sensor on '
                   'a PCF8574 expander). The I2C address / bus / pin are auto-read from it. Required '
                   'for closed-loop indexing (CH4 / CH5).'},
        {'id': 'sensor_active_low', 'type': 'bool', 'default_value': True,
         'name': 'Sensor active-low (index mark = 0)', 'phrase': 'Sensor reads 0 when an index mark is '
                                                                'present (typical for many digital sensors)'},
        {'id': 'seek_speed_rpm', 'type': 'float', 'default_value': 0.4,
         'name': 'Seek speed (output RPM)', 'phrase': 'Low speed used for closed-loop indexing',
         'constraints_pass': constraints_pass_positive_value},
        {'id': 'seek_timeout_s', 'type': 'float', 'default_value': 5.0,
         'name': 'Seek timeout (s)', 'phrase': 'No-trigger time before treating a seek as a jam',
         'constraints_pass': constraints_pass_positive_value},
        {'id': 'seek_max_positions', 'type': 'float', 'default_value': 1.3,
         'name': 'Seek max travel (index positions)', 'phrase': 'Safety bound on one seek move',
         'constraints_pass': constraints_pass_positive_value},
        {'id': 'sensor_overshoot_steps', 'type': 'integer', 'default_value': 0,
         'name': 'Sensor overshoot (steps after trigger)',
         'phrase': 'Continue this many steps AFTER the sensor triggers, to center the index mark '
                   'under the sensor'},
        {'id': 'backoff_positions', 'type': 'float', 'default_value': 0.15,
         'name': 'Jam back-off (index positions)', 'phrase': 'Small reverse nudge between retries'},
        {'id': 'seek_retries', 'type': 'integer', 'default_value': 3,
         'name': 'Seek attempts before error', 'phrase': 'Total tries before the ERROR latch',
         'constraints_pass': constraints_pass_positive_value},
    ],

    'custom_commands_message':
        'Manual control for setup/testing (the same actions are on the dashboard widget). '
        'Speed = output RPM; distance = index positions; direction 1 = forward, -1 = reverse.',

    'custom_commands': [
        {'type': 'message', 'default_value': 'Manual control:'},
        {'id': 'cmd_speed_rpm', 'type': 'float', 'default_value': 0.5,
         'name': 'Speed (output RPM)', 'phrase': 'Rotation speed of the output shaft in RPM'},
        {'id': 'cmd_positions', 'type': 'float', 'default_value': 1.0,
         'name': 'Distance (index positions)', 'phrase': 'How many index positions to rotate'},
        {'id': 'cmd_direction', 'type': 'select', 'default_value': '1',
         'options_select': [('1', 'Forward (CW)'), ('-1', 'Reverse (CCW)')],
         'name': 'Direction'},
        {'id': 'run_start', 'type': 'button', 'name': 'Run (rotate until STOP)'},
        {'id': 'rotate_positions', 'type': 'button', 'name': 'Rotate N positions'},
        {'id': 'rotate_one', 'type': 'button', 'name': 'Rotate +1 position'},
        {'id': 'motion_stop', 'type': 'button', 'name': 'STOP'},
        {'id': 'motion_ping', 'type': 'button', 'name': 'Ping'},
        {'id': 'motion_status', 'type': 'button', 'name': 'Status'},
        {'type': 'message', 'default_value': 'Closed-loop indexing (uses the index sensor channel above):'},
        {'id': 'calibrate_to_mark', 'type': 'button', 'name': 'Calibrate to nearest index mark'},
        {'id': 'index_one_by_sensor', 'type': 'button', 'name': 'Index +1 position by sensor'},
        {'id': 'reset_error', 'type': 'button', 'name': 'Reset error latch'},
    ],
}


class OutputModule(AbstractOutput):
    """Drive a stepper motor via the Arduino serial firmware (multi-channel)."""

    def __init__(self, output, testing=False):
        super().__init__(output, testing=testing, name=__name__)

        # Populate self.output_states (and related dicts) for ALL channels from
        # channels_dict; without this the controller rejects channel ops with
        # "output channel doesn't exist" (base_output.output_on_off check).
        self.setup_output_variables(OUTPUT_INFORMATION)

        self.ser = None
        self.lock = threading.Lock()

        self.serial_device = None
        self.baud = None
        self.microsteps = None
        self.gear_ratio = None
        self.positions_per_rev = None
        self.ramp_steps = None
        self.max_speed_sps = None
        self.default_speed_rpm = None
        self.default_direction = None

        # live state (mutated by CH2 set-speed)
        self.current_rpm = 0.5
        self.current_dir = 1

        # closed-loop indexing state
        self.error_state = False
        self.seek_busy = False
        self.i2c = None
        self.sensor_addr = None
        self.sensor_bus = None
        self.sensor_pin = None
        self.sensor_active_low = True
        self.seek_speed_rpm = 0.4
        self.seek_timeout_s = 5.0
        self.seek_max_positions = 1.3
        self.backoff_positions = 0.15
        self.seek_retries = 3
        self.sensor_overshoot_steps = 0

        if not testing:
            self._read_options()
            self.current_rpm = self.default_speed_rpm
            self.current_dir = self.default_direction
            self.initialize()
            self._setup_sensor()

    # ---------- setup ----------
    def _read_options(self):
        self.serial_device = self.get_custom_option('serial_device', '/dev/ttyUSB0')
        self.baud = int(self.get_custom_option('baud', 115200))
        self.microsteps = int(self.get_custom_option('microsteps', 1600))
        self.gear_ratio = float(self.get_custom_option('gear_ratio', 1.0))
        self.positions_per_rev = int(self.get_custom_option('positions_per_rev', 12))
        self.ramp_steps = int(self.get_custom_option('ramp_steps', 4000))
        self.max_speed_sps = int(self.get_custom_option('max_speed_sps', 10000))
        self.default_speed_rpm = float(self.get_custom_option('default_speed_rpm', 0.5))
        try:
            self.default_direction = int(self.get_custom_option('default_direction', 1))
        except (TypeError, ValueError):
            self.default_direction = 1
        self.sensor_active_low = bool(self.get_custom_option('sensor_active_low', True))
        self.seek_speed_rpm = float(self.get_custom_option('seek_speed_rpm', 0.4))
        self.seek_timeout_s = float(self.get_custom_option('seek_timeout_s', 5.0))
        self.seek_max_positions = float(self.get_custom_option('seek_max_positions', 1.3))
        self.backoff_positions = float(self.get_custom_option('backoff_positions', 0.15))
        self.seek_retries = int(self.get_custom_option('seek_retries', 3))
        self.sensor_overshoot_steps = int(self.get_custom_option('sensor_overshoot_steps', 0))

    def initialize(self):
        self._open_serial()

    def _open_serial(self):
        if self.ser is not None:
            return
        if self.serial_device is None:
            self._read_options()
        try:
            import serial
            self.ser = serial.Serial(port=self.serial_device, baudrate=int(self.baud), timeout=1)
            time.sleep(2)  # Arduino auto-reset on port open
            try:
                self.ser.reset_input_buffer()
            except Exception:
                pass
            self.output_setup = True
            self.logger.info(
                "Stepper connected on {} @ {} baud; {} steps/position, "
                "{:.1f} sps/RPM, max ~{:.2f} RPM".format(
                    self.serial_device, self.baud, self._steps_per_position(),
                    self._sps_per_rpm(), self._max_rpm()))
        except Exception as err:
            self.ser = None
            self.output_setup = False
            self.logger.error("Could not open serial {}: {}".format(self.serial_device, err))

    # ---------- math ----------
    def _steps_per_rev(self):
        return self.microsteps * float(self.gear_ratio)

    def _steps_per_position(self):
        try:
            return max(1, int(round(self._steps_per_rev() / int(self.positions_per_rev))))
        except Exception:
            return 1

    def _sps_per_rpm(self):
        return self._steps_per_rev() / 60.0

    def _max_rpm(self):
        try:
            return int(self.max_speed_sps) / self._sps_per_rpm()
        except Exception:
            return 0.0

    def _rpm_to_sps(self, rpm):
        sps = int(round(abs(float(rpm)) * self._sps_per_rpm()))
        if sps < 1:
            sps = 1
        if sps > int(self.max_speed_sps):
            sps = int(self.max_speed_sps)
        return sps

    # ---------- serial ----------
    def _send(self, line, wait=0.3):
        self._open_serial()
        if not self.ser:
            return "ERR not connected"
        with self.lock:
            try:
                self.ser.reset_input_buffer()
                self.ser.write((line + "\n").encode("ascii"))
                self.ser.flush()
                time.sleep(wait)
                resp = b""
                deadline = time.time() + 1.0
                while time.time() < deadline:
                    n = self.ser.in_waiting
                    if n:
                        resp += self.ser.read(n)
                        time.sleep(0.03)
                    else:
                        break
                text = resp.decode("ascii", "ignore").replace("\r", "").strip()
                self.logger.debug("TX '{}' -> RX '{}'".format(line, text))
                return text if text else "(no reply)"
            except Exception as err:
                self.logger.error("Serial error on '{}': {}".format(line, err))
                try:
                    self.ser.close()
                except Exception:
                    pass
                self.ser = None
                return "ERR {}".format(err)

    def _move(self, steps, sps, direction, ramp):
        if self.error_state:
            return "ERR error latched - reset required"
        steps = int(steps)
        if steps <= 0:
            return "ERR steps must be > 0"
        direction = 1 if int(direction) >= 0 else -1
        cmd = "MOVE steps={} speed={} dir={} ramp={}".format(steps, int(sps), direction, int(ramp))
        return self._send(cmd)

    # ---------- channel dispatch ----------
    def output_switch(self, state, output_type=None, amount=None, output_channel=None):
        ch = 0 if output_channel is None else int(output_channel)

        if ch == 0:  # run on/off
            if state == 'on':
                sps = self._rpm_to_sps(self.current_rpm)
                resp = self._move(1000000000, sps, self.current_dir, self.ramp_steps)
                self.output_states[0] = True
                self.logger.info("Run ON: {} RPM ({} sps) dir={} -> {}".format(
                    self.current_rpm, sps, self.current_dir, resp))
            elif state == 'off':
                resp = self._send("STOP")
                self.output_states[0] = False
                self.logger.info("STOP -> {}".format(resp))

        elif ch == 1:  # rotate signed index positions
            try:
                positions = float(amount)
            except (TypeError, ValueError):
                positions = 0.0
            if positions == 0:
                self.logger.info("Rotate: 0 positions, ignored")
                return
            direction = 1 if positions >= 0 else -1
            steps = int(round(abs(positions) * self._steps_per_position()))
            sps = self._rpm_to_sps(self.current_rpm)
            resp = self._move(steps, sps, direction, self.ramp_steps)
            self.logger.info("Rotate {} positions = {} steps @ {} RPM ({} sps) dir={} -> {}".format(
                positions, steps, self.current_rpm, sps, direction, resp))

        elif ch == 2:  # set speed (signed RPM -> speed + direction)
            try:
                val = float(amount)
            except (TypeError, ValueError):
                val = 0.0
            if val != 0:
                self.current_rpm = abs(val)
                self.current_dir = 1 if val >= 0 else -1
                self.logger.info("Set speed: {} RPM, dir={}".format(self.current_rpm, self.current_dir))

        elif ch == 3:  # emergency stop (any state -> STOP)
            resp = self._send("STOP")
            self.output_states[0] = False
            self.logger.info("EMERGENCY STOP (CH3) -> {}".format(resp))

        elif ch == 4:  # index +1 position by sensor (async; can take seconds)
            if state == 'on':
                self._run_bg(self.index_one_by_sensor)

        elif ch == 5:  # calibrate to nearest index mark (async)
            if state == 'on':
                self._run_bg(self.calibrate_to_mark)

        elif ch == 6:  # reset error latch
            if state == 'on':
                self.reset_error()
        return

    def is_on(self, output_channel=None):
        ch = 0 if output_channel is None else int(output_channel)
        if ch == 0:
            return self.output_states.get(0, False)
        return False

    def is_setup(self):
        return self.ser is not None

    def stop_output(self):
        try:
            self._send("STOP")
        except Exception:
            pass
        self.output_states[0] = False
        self.running = False

    def _run_bg(self, target):
        """Run a long motion (seek/calibrate) in a background thread so the
        web/daemon call returns immediately instead of blocking ~seconds."""
        if self.seek_busy:
            self.logger.info("Motion already running; ignored")
            return

        def runner():
            self.seek_busy = True
            try:
                target()
            except Exception as err:
                self.logger.error("Background motion error: {}".format(err))
            finally:
                self.seek_busy = False

        threading.Thread(target=runner, daemon=True).start()

    # ---------- manual control (config page buttons) ----------
    def run_start(self, args_dict):
        rpm = float(args_dict.get('cmd_speed_rpm', self.current_rpm))
        direction = int(args_dict.get('cmd_direction', self.current_dir))
        self.current_rpm = abs(rpm)
        self.current_dir = 1 if direction >= 0 else -1
        sps = self._rpm_to_sps(self.current_rpm)
        resp = self._move(1000000000, sps, self.current_dir, self.ramp_steps)
        self.output_states[0] = True
        msg = "Run: {} RPM ({} sps) dir={} -> {}".format(
            self.current_rpm, sps, self.current_dir, resp)
        self.logger.info(msg)
        return msg

    def rotate_positions(self, args_dict):
        rpm = float(args_dict.get('cmd_speed_rpm', self.current_rpm))
        positions = float(args_dict.get('cmd_positions', 1.0))
        direction = int(args_dict.get('cmd_direction', self.current_dir))
        self.current_rpm = abs(rpm)
        self.current_dir = 1 if direction >= 0 else -1
        steps = int(round(abs(positions) * self._steps_per_position()))
        sps = self._rpm_to_sps(self.current_rpm)
        resp = self._move(steps, sps, self.current_dir, self.ramp_steps)
        msg = "Rotate {} positions = {} steps @ {} RPM dir={} -> {}".format(
            positions, steps, self.current_rpm, self.current_dir, resp)
        self.logger.info(msg)
        return msg

    def rotate_one(self, args_dict):
        rpm = float(args_dict.get('cmd_speed_rpm', self.current_rpm))
        direction = int(args_dict.get('cmd_direction', self.current_dir))
        self.current_rpm = abs(rpm)
        self.current_dir = 1 if direction >= 0 else -1
        steps = self._steps_per_position()
        sps = self._rpm_to_sps(self.current_rpm)
        resp = self._move(steps, sps, self.current_dir, self.ramp_steps)
        msg = "+1 position = {} steps @ {} RPM dir={} -> {}".format(
            steps, self.current_rpm, self.current_dir, resp)
        self.logger.info(msg)
        return msg

    # ---------- diagnostics (config page buttons) ----------
    def motion_ping(self, args_dict):
        resp = self._send("PING")
        self.logger.info("PING -> {}".format(resp))
        return resp

    def motion_status(self, args_dict):
        resp = self._send("STATUS")
        self.logger.info("STATUS -> {}".format(resp))
        return resp

    def motion_stop(self, args_dict):
        resp = self._send("STOP")
        self.output_states[0] = False
        msg = "EMERGENCY STOP -> {}".format(resp)
        self.logger.info(msg)
        return msg

    # ---------- closed-loop indexing (seek to index mark) ----------
    def _setup_sensor(self):
        """Resolve the index-sensor I2C address/bus/pin from the selected input.
        Example: a Hall sensor wired to a PCF8574 I2C expander, exposed in
        Mycodo as an Input measurement (one bit per channel)."""
        self.sensor_addr = None
        self.sensor_bus = None
        self.sensor_pin = None
        self.i2c = None
        opt = self.get_custom_option('index_measurement')
        if not opt or ',' not in opt:
            self.logger.info("Index sensor not configured; seek/calibrate disabled")
            return
        try:
            from mycodo.databases.models import Input, DeviceMeasurements
            from mycodo.utils.database import db_retrieve_table_daemon
            import smbus2
            dev_id = opt.split(',')[0]
            meas_id = opt.split(',')[1]
            inp = db_retrieve_table_daemon(Input, unique_id=dev_id)
            meas = db_retrieve_table_daemon(DeviceMeasurements, unique_id=meas_id)
            self.sensor_addr = int(str(inp.i2c_location), 16)
            self.sensor_bus = int(inp.i2c_bus)
            self.sensor_pin = int(meas.channel)
            self.i2c = smbus2.SMBus(self.sensor_bus)
            self.logger.info(
                "Index sensor configured: I2C 0x{:02x} bus {} pin {} active_low={}".format(
                    self.sensor_addr, self.sensor_bus, self.sensor_pin, self.sensor_active_low))
        except Exception as err:
            self.i2c = None
            self.logger.error("Index sensor setup failed ({}); seek/calibrate disabled".format(err))

    def _read_sensor(self):
        """True if an index mark is present, False if not, None if unavailable."""
        if self.i2c is None or self.sensor_addr is None or self.sensor_pin is None:
            return None
        try:
            with self.lock:
                byte = self.i2c.read_byte(self.sensor_addr)
            bit = (byte >> self.sensor_pin) & 1
            return (bit == 0) if self.sensor_active_low else (bit == 1)
        except Exception as err:
            self.logger.error("Index sensor read error: {}".format(err))
            return None

    def _wait_move_done(self, steps, sps):
        time.sleep(min(steps / float(max(1, sps)) + 0.6, 30.0))

    def _seek(self, direction, leave_first):
        """Bounded move that polls the index sensor and STOPs on the next mark.
        If leave_first, first wait until the current mark is left (signal
        inactive) before looking for the next. Returns True on success."""
        sps = self._rpm_to_sps(self.seek_speed_rpm)
        bound_steps = int(round(self.seek_max_positions * self._steps_per_position()))
        self._move(bound_steps, sps, direction, 0)  # bounded, no ramp
        left = not leave_first
        start = time.time()
        while time.time() - start < self.seek_timeout_s:
            present = self._read_sensor()
            if present is None:
                self._send("STOP")
                self.logger.error("Seek aborted: index sensor unavailable")
                return False
            if not left:
                if not present:
                    left = True
            elif present:
                self._send("STOP")
                if self.sensor_overshoot_steps > 0:
                    self._move(self.sensor_overshoot_steps, sps, direction, 0)
                    self._wait_move_done(self.sensor_overshoot_steps, sps)
                return True
            time.sleep(0.03)
        self._send("STOP")
        return False

    def calibrate_to_mark(self, args_dict=None):
        if self.error_state:
            return "Stepper in ERROR state - reset required"
        if self.i2c is None:
            return "Index sensor not configured"
        if self._read_sensor():
            return "Already at an index mark"
        if self._seek(self.default_direction, leave_first=False):
            self.logger.info("Calibrated to index mark")
            return "Calibrated (at index mark)"
        self.error_state = True
        self._send("STOP")
        return "Calibration failed (no index mark in range) -> ERROR latched"

    def index_one_by_sensor(self, args_dict=None):
        if self.error_state:
            return "Stepper in ERROR state - reset required"
        if self.i2c is None:
            return "Index sensor not configured"
        direction = self.default_direction
        attempts = max(1, int(self.seek_retries))
        backoff_steps = int(round(self.backoff_positions * self._steps_per_position()))
        sps = self._rpm_to_sps(self.seek_speed_rpm)
        for i in range(attempts):
            if i > 0 and backoff_steps > 0:
                self.logger.warning("Seek retry {}: backing off {} steps".format(i + 1, backoff_steps))
                self._move(backoff_steps, sps, -direction, 0)
                self._wait_move_done(backoff_steps, sps)
            if self._seek(direction, leave_first=True):
                msg = "Index OK (attempt {}/{})".format(i + 1, attempts)
                self.logger.info(msg)
                return msg
        self.error_state = True
        self._send("STOP")
        msg = "JAM: no index mark after {} attempts -> ERROR latched (reset required)".format(attempts)
        self.logger.error(msg)
        return msg

    def reset_error(self, args_dict=None):
        self.error_state = False
        self.logger.info("Error latch cleared")
        return "Error latch cleared"
