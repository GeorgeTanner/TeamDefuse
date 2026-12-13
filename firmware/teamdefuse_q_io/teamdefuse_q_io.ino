// TeamDefuse – Uno Q STM32U585 side: I/O handled directly on the main controller.
//   * cartridge slot sensors (switch to GND, INPUT_PULLUP: LOW = cartridge present)
//   * slot lock solenoids (via logic-level MOSFETs, HIGH = energised = locked)
//   * hidden compartment latch (pulsed to release)
//   * CAPTCHA keyswitch + coloured answer buttons
//   * cartridge ejector(s) (pulsed)
//
// Talks to the Linux side (teamdefuse/hardware.py) over the Arduino Bridge:
//   Linux -> MCU : set_lock(slot, on), compartment(locked), eject(index), get_inputs()
//   MCU -> Linux : notify "hw_event"(kind, a, b) on every debounced input change
//
// PIN NUMBERS ARE PLACEHOLDERS – match them to your KiCad schematic.
// Verify the Bridge API against the Arduino_RouterBridge version installed by App Lab.

#include <Arduino_RouterBridge.h>

// ---------------------------------------------------------------- pins (placeholders)
const uint8_t SLOT_PINS[]    = {2, 3, 4};        // cartridge present switches
const uint8_t LOCK_PINS[]    = {5, 6, 7};        // lock solenoid MOSFET gates
const uint8_t LATCH_PIN      = 8;                // compartment latch solenoid
const uint8_t KEY_PIN        = 9;                // CAPTCHA spring-return keyswitch (to GND while turned)
const uint8_t BUTTON_PINS[]  = {10, 11, 12, 13}; // RED, GREEN, BLUE, YELLOW (order = captcha.buttons)
const uint8_t EJECT_PINS[]   = {A0};             // index 0 = CAPTCHA (see EJECTORS in hardware.py)

const uint8_t N_SLOTS   = sizeof(SLOT_PINS);
const uint8_t N_BUTTONS = sizeof(BUTTON_PINS);
const uint8_t N_EJECT   = sizeof(EJECT_PINS);

// ---------------------------------------------------------------- timing
const uint32_t DEBOUNCE_MS     = 30;
const uint32_t LATCH_PULSE_MS  = 1500;   // power-to-release latch: never hold it on
const uint32_t EJECT_PULSE_MS  = 400;
const bool     LOCK_ACTIVE_HIGH = true;  // flip if your lock is energised-to-UNlock

// ---------------------------------------------------------------- debounced input
struct Input {
  uint8_t pin;
  bool stable;       // true = active (pulled LOW)
  bool lastRaw;
  uint32_t changedAt;
};

Input slots[sizeof(SLOT_PINS)];
Input buttons[sizeof(BUTTON_PINS)];
Input keyswitch;

uint32_t latchOffAt = 0;
uint32_t ejectOffAt[sizeof(EJECT_PINS)] = {0};

void initInput(Input &in, uint8_t pin) {
  pinMode(pin, INPUT_PULLUP);
  in.pin = pin;
  in.lastRaw = in.stable = (digitalRead(pin) == LOW);
  in.changedAt = millis();
}

// Returns true when the debounced state changed.
bool updateInput(Input &in, uint32_t now) {
  bool raw = (digitalRead(in.pin) == LOW);
  if (raw != in.lastRaw) {
    in.lastRaw = raw;
    in.changedAt = now;
  } else if (raw != in.stable && now - in.changedAt >= DEBOUNCE_MS) {
    in.stable = raw;
    return true;
  }
  return false;
}

// ---------------------------------------------------------------- RPC handlers (keep them fast)
void set_lock(int slot, int on) {
  if (slot < 0 || slot >= N_SLOTS) return;
  digitalWrite(LOCK_PINS[slot], (on != 0) == LOCK_ACTIVE_HIGH ? HIGH : LOW);
}

void compartment(int locked) {
  if (!locked) {                       // release: pulse, the main loop switches it off
    digitalWrite(LATCH_PIN, HIGH);
    latchOffAt = millis() + LATCH_PULSE_MS;
  }
  // locked = latch de-energised; the lid re-latches when closed
}

void eject(int index) {
  if (index < 0 || index >= N_EJECT) return;
  digitalWrite(EJECT_PINS[index], HIGH);
  ejectOffAt[index] = millis() + EJECT_PULSE_MS;
}

int get_inputs() {
  int mask = 0;
  for (uint8_t i = 0; i < N_SLOTS; i++) if (slots[i].stable) mask |= (1 << i);
  if (keyswitch.stable) mask |= (1 << 8);
  return mask;
}

// ---------------------------------------------------------------- setup / loop
void setup() {
  for (uint8_t i = 0; i < N_SLOTS; i++) {
    initInput(slots[i], SLOT_PINS[i]);
    pinMode(LOCK_PINS[i], OUTPUT);
    set_lock(i, 0);                     // boot = known state: everything unlocked
  }
  for (uint8_t i = 0; i < N_BUTTONS; i++) initInput(buttons[i], BUTTON_PINS[i]);
  initInput(keyswitch, KEY_PIN);
  pinMode(LATCH_PIN, OUTPUT);
  digitalWrite(LATCH_PIN, LOW);
  for (uint8_t i = 0; i < N_EJECT; i++) {
    pinMode(EJECT_PINS[i], OUTPUT);
    digitalWrite(EJECT_PINS[i], LOW);
  }

  Bridge.begin();
  Bridge.provide("set_lock", set_lock);
  Bridge.provide("compartment", compartment);
  Bridge.provide("eject", eject);
  Bridge.provide("get_inputs", get_inputs);
}

void loop() {
  uint32_t now = millis();

  for (uint8_t i = 0; i < N_SLOTS; i++)
    if (updateInput(slots[i], now)) Bridge.notify("hw_event", "slot", i, slots[i].stable ? 1 : 0);

  if (updateInput(keyswitch, now)) Bridge.notify("hw_event", "captcha_key", keyswitch.stable ? 1 : 0, 0);

  for (uint8_t i = 0; i < N_BUTTONS; i++)
    if (updateInput(buttons[i], now) && buttons[i].stable)   // press edge only
      Bridge.notify("hw_event", "captcha_button", i, 0);

  // Timed pulse outputs (signed compare survives millis() wrap)
  if (latchOffAt && (int32_t)(now - latchOffAt) >= 0) {
    digitalWrite(LATCH_PIN, LOW);
    latchOffAt = 0;
  }
  for (uint8_t i = 0; i < N_EJECT; i++) {
    if (ejectOffAt[i] && (int32_t)(now - ejectOffAt[i]) >= 0) {
      digitalWrite(EJECT_PINS[i], LOW);
      ejectOffAt[i] = 0;
    }
  }
}
