/*
  Arduino -> step/dir stepper driver — serial motion controller

  The Arduino acts as a "dumb" pulse generator: it receives line-based serial
  commands and produces precisely timed STEP/DIR pulses for an external
  step/dir stepper driver (DM556, TB6600, A4988, DRV8825, ...). The driver is
  driver-agnostic; only the STEP (PUL) and DIR lines are used.

  Wiring:
    D2 -> PUL+ (STEP+)
    D3 -> DIR+

    PUL- (STEP-) -> GND Arduino
    DIR-         -> GND Arduino

  ENA is NOT used in this firmware.
  Driver enable/disable is handled externally or hardwired on the driver side.

  Serial commands, 115200 baud (terminate each command with '\n'):
    PING
    STATUS
    STOP

    MOVE steps=128000 speed=5067 dir=1 ramp=0
    MOVE steps=128000 speed=5067 dir=-1 ramp=8000 start_speed=500

  Parameters:
    steps       - number of STEP pulses to generate
    speed       - target speed in steps/second
    dir         - 1 or -1
    ramp        - optional, number of steps for acceleration and deceleration
    start_speed - optional, start speed for ramp in steps/second
    pulse_us    - optional, STEP HIGH duration in microseconds

  Responses:
    READY                 - printed once after boot
    PONG                  - reply to PING
    OK MOVING ...         - move accepted, motion started
    DONE steps=...        - move finished normally
    STOPPED reason=...    - motion stopped (CMD = STOP command)
    STATUS state=...      - reply to STATUS
    ERR ...               - command rejected / error
*/

#include <Arduino.h>

// ===== Pins =====
const byte PUL_PIN = 2;
const byte DIR_PIN = 3;

// ===== Serial =====
const unsigned long SERIAL_BAUD = 115200;

// ===== Limits =====
const unsigned long MAX_SPEED_SPS = 10000UL;
const unsigned int DEFAULT_PULSE_US = 10;
const unsigned int MIN_PULSE_US = 3;
const unsigned int MAX_PULSE_US = 1000;

// ===== Line buffer =====
const byte LINE_MAX = 128;
char lineBuf[LINE_MAX];
byte lineLen = 0;

// ===== Motion state =====
enum MotionState : byte {
  IDLE = 0,
  MOVING = 1
};

MotionState motionState = IDLE;

unsigned long stepsTotal = 0;
unsigned long stepsDone = 0;

unsigned long targetSpeedSps = 0;
unsigned long startSpeedSps = 0;
unsigned long rampSteps = 0;

unsigned int pulseHighUs = DEFAULT_PULSE_US;

bool pulseIsHigh = false;

int currentDir = 1;

unsigned long nextPulseAtUs = 0;
unsigned long pulseFallAtUs = 0;

// ===== Utility =====

bool timeReached(unsigned long now, unsigned long target) {
  return (long)(now - target) >= 0;
}

bool isSeparator(char c) {
  return c == ' ' || c == '\t' || c == ',';
}

bool commandEquals(const char* s, const char* cmd) {
  while (*s == ' ' || *s == '\t') s++;

  while (*cmd) {
    if (*s != *cmd) return false;
    s++;
    cmd++;
  }

  return *s == '\0' || isSeparator(*s);
}

bool getLongKV(const char* s, const char* key, long& out) {
  size_t keyLen = strlen(key);
  const char* p = s;

  while (*p) {
    while (*p && isSeparator(*p)) p++;

    if (strncmp(p, key, keyLen) == 0 && p[keyLen] == '=') {
      p += keyLen + 1;

      char* endp = nullptr;
      long value = strtol(p, &endp, 10);

      if (endp == p) return false;

      out = value;
      return true;
    }

    while (*p && !isSeparator(*p)) p++;
  }

  return false;
}

void printStatus() {
  Serial.print(F("STATUS state="));
  Serial.print(motionState == MOVING ? F("MOVING") : F("IDLE"));

  Serial.print(F(" steps_done="));
  Serial.print(stepsDone);

  Serial.print(F(" steps_total="));
  Serial.print(stepsTotal);

  Serial.print(F(" speed="));
  Serial.print(targetSpeedSps);

  Serial.print(F(" dir="));
  Serial.print(currentDir);

  Serial.print(F(" ramp="));
  Serial.print(rampSteps);

  Serial.println();
}

unsigned long interpolateSpeed(unsigned long fromSpeed,
                               unsigned long toSpeed,
                               unsigned long pos,
                               unsigned long length) {
  if (length == 0) return toSpeed;

  if (pos >= length) return toSpeed;

  if (toSpeed >= fromSpeed) {
    unsigned long diff = toSpeed - fromSpeed;
    return fromSpeed + (unsigned long)(((uint64_t)diff * pos) / length);
  } else {
    unsigned long diff = fromSpeed - toSpeed;
    return fromSpeed - (unsigned long)(((uint64_t)diff * pos) / length);
  }
}

unsigned long getCurrentSpeedSps() {
  if (rampSteps == 0) return targetSpeedSps;
  if (startSpeedSps >= targetSpeedSps) return targetSpeedSps;

  unsigned long effectiveRamp = rampSteps;

  // Acceleration + deceleration must fit inside total movement
  if (effectiveRamp > stepsTotal / 2) {
    effectiveRamp = stepsTotal / 2;
  }

  if (effectiveRamp == 0) return targetSpeedSps;

  // Acceleration zone
  if (stepsDone < effectiveRamp) {
    return interpolateSpeed(startSpeedSps, targetSpeedSps, stepsDone, effectiveRamp);
  }

  // Deceleration zone
  unsigned long stepsLeft = stepsTotal - stepsDone;
  if (stepsLeft < effectiveRamp) {
    return interpolateSpeed(startSpeedSps, targetSpeedSps, stepsLeft, effectiveRamp);
  }

  // Constant speed zone
  return targetSpeedSps;
}

void finishMoveDone() {
  digitalWrite(PUL_PIN, LOW);
  pulseIsHigh = false;
  motionState = IDLE;

  Serial.print(F("DONE steps="));
  Serial.println(stepsDone);
}

void stopMotion(const __FlashStringHelper* reason) {
  digitalWrite(PUL_PIN, LOW);
  pulseIsHigh = false;
  motionState = IDLE;

  Serial.print(F("STOPPED reason="));
  Serial.println(reason);
}

void startMove(unsigned long steps,
               unsigned long speed,
               int dir,
               unsigned long ramp,
               unsigned long startSpeed,
               unsigned int pulseUs) {
  stepsTotal = steps;
  stepsDone = 0;

  targetSpeedSps = speed;
  startSpeedSps = startSpeed;
  rampSteps = ramp;

  currentDir = dir;
  pulseHighUs = pulseUs;

  pulseIsHigh = false;

  digitalWrite(PUL_PIN, LOW);
  digitalWrite(DIR_PIN, currentDir > 0 ? LOW : HIGH);

  // Small direction setup pause before first pulse
  delayMicroseconds(20);

  unsigned long now = micros();
  nextPulseAtUs = now + 1000UL;
  pulseFallAtUs = now;

  motionState = MOVING;

  Serial.print(F("OK MOVING steps="));
  Serial.print(stepsTotal);

  Serial.print(F(" speed="));
  Serial.print(targetSpeedSps);

  Serial.print(F(" dir="));
  Serial.print(currentDir);

  Serial.print(F(" ramp="));
  Serial.print(rampSteps);

  Serial.print(F(" start_speed="));
  Serial.print(startSpeedSps);

  Serial.print(F(" pulse_us="));
  Serial.print(pulseHighUs);

  Serial.println();
}

void updateMotion() {
  if (motionState != MOVING) return;

  unsigned long now = micros();

  // End HIGH part of pulse
  if (pulseIsHigh) {
    if (timeReached(now, pulseFallAtUs)) {
      digitalWrite(PUL_PIN, LOW);
      pulseIsHigh = false;

      stepsDone++;

      if (stepsDone >= stepsTotal) {
        finishMoveDone();
      }
    }

    return;
  }

  // Start next pulse
  if (timeReached(now, nextPulseAtUs)) {
    unsigned long currentSpeed = getCurrentSpeedSps();

    if (currentSpeed < 1) currentSpeed = 1;

    unsigned long intervalUs = 1000000UL / currentSpeed;

    // Safety: keep enough LOW time after HIGH pulse
    if (intervalUs <= (unsigned long)pulseHighUs + 5UL) {
      intervalUs = (unsigned long)pulseHighUs + 5UL;
    }

    digitalWrite(PUL_PIN, HIGH);
    pulseIsHigh = true;

    pulseFallAtUs = now + pulseHighUs;
    nextPulseAtUs = now + intervalUs;
  }
}

// ===== Command handling =====

void handleMoveCommand(const char* line) {
  if (motionState == MOVING) {
    Serial.println(F("ERR busy"));
    return;
  }

  long stepsL = 0;
  long speedL = 0;
  long dirL = 0;

  if (!getLongKV(line, "steps", stepsL)) {
    Serial.println(F("ERR missing steps"));
    return;
  }

  if (!getLongKV(line, "speed", speedL)) {
    Serial.println(F("ERR missing speed"));
    return;
  }

  if (!getLongKV(line, "dir", dirL)) {
    Serial.println(F("ERR missing dir"));
    return;
  }

  if (stepsL <= 0) {
    Serial.println(F("ERR steps must be > 0"));
    return;
  }

  if (speedL <= 0) {
    Serial.println(F("ERR speed must be > 0"));
    return;
  }

  if ((unsigned long)speedL > MAX_SPEED_SPS) {
    Serial.println(F("ERR speed too high"));
    return;
  }

  if (!(dirL == 1 || dirL == -1)) {
    Serial.println(F("ERR dir must be 1 or -1"));
    return;
  }

  long rampL = 0;
  long startSpeedL = 0;
  long pulseUsL = DEFAULT_PULSE_US;

  getLongKV(line, "ramp", rampL);
  getLongKV(line, "start_speed", startSpeedL);
  getLongKV(line, "pulse_us", pulseUsL);

  if (rampL < 0) {
    Serial.println(F("ERR ramp must be >= 0"));
    return;
  }

  if (pulseUsL < MIN_PULSE_US || pulseUsL > MAX_PULSE_US) {
    Serial.println(F("ERR pulse_us out of range"));
    return;
  }

  if ((1000000UL / (unsigned long)speedL) <= (unsigned long)pulseUsL + 5UL) {
    Serial.println(F("ERR speed too high for pulse_us"));
    return;
  }

  // If ramp is enabled but start_speed is not provided, use 20% of target speed
  if (rampL > 0 && startSpeedL <= 0) {
    startSpeedL = speedL / 5;
    if (startSpeedL < 100) startSpeedL = 100;
    if (startSpeedL > speedL) startSpeedL = speedL;
  }

  // If ramp is disabled, start speed equals target speed
  if (rampL == 0) {
    startSpeedL = speedL;
  }

  if (startSpeedL <= 0) {
    Serial.println(F("ERR start_speed must be > 0"));
    return;
  }

  if (startSpeedL > speedL) {
    Serial.println(F("ERR start_speed must be <= speed"));
    return;
  }

  startMove(
    (unsigned long)stepsL,
    (unsigned long)speedL,
    (int)dirL,
    (unsigned long)rampL,
    (unsigned long)startSpeedL,
    (unsigned int)pulseUsL
  );
}

void handleLine(char* line) {
  // Ignore empty line
  if (line[0] == '\0') return;

  if (commandEquals(line, "PING")) {
    Serial.println(F("PONG"));
    return;
  }

  if (commandEquals(line, "STATUS")) {
    printStatus();
    return;
  }

  if (commandEquals(line, "STOP")) {
    stopMotion(F("CMD"));
    return;
  }

  if (commandEquals(line, "MOVE")) {
    handleMoveCommand(line);
    return;
  }

  Serial.println(F("ERR unknown command"));
}

void readSerial() {
  while (Serial.available() > 0) {
    char c = (char)Serial.read();

    if (c == '\n' || c == '\r') {
      if (lineLen > 0) {
        lineBuf[lineLen] = '\0';
        handleLine(lineBuf);
        lineLen = 0;
      }
    } else {
      if (lineLen < LINE_MAX - 1) {
        lineBuf[lineLen++] = c;
      } else {
        lineLen = 0;
        Serial.println(F("ERR line too long"));
      }
    }
  }
}

// ===== Setup / Loop =====

void setup() {
  pinMode(PUL_PIN, OUTPUT);
  pinMode(DIR_PIN, OUTPUT);

  digitalWrite(PUL_PIN, LOW);
  digitalWrite(DIR_PIN, LOW);

  Serial.begin(SERIAL_BAUD);

  delay(300);
  Serial.println(F("READY"));
}

void loop() {
  readSerial();
  updateMotion();
}
