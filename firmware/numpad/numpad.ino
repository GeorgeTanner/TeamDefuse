// TeamDefuse – radio keypad (Raspberry Pi Pico, arduino-pico core by Earle Philhower).
// A 3x4 matrix keypad: 0-9, DELETE and ENTER. It is the ONLY input for the radio passcode;
// the Uno Q checks the code and shows it on the Lightboard's seven-segment display.
// Logic: libraries/TeamDefuse/src/td_core/Keypad.h (unit-tested on a laptop).
//
// Reports: EVT:KEY:<0-9|DEL|ENT|CLR> on every press (CLR = DELETE held HOLD_CLEAR_MS).
//          Keys are always sent; the Q ignores them when the radio isn't live.
// Bench:   CMD:DEBUG:1 also logs LOG:KEY:<row>:<col> for each press, to check the wiring.
#include "config.h"
#include <TeamDefuse.h>

using namespace td;

SerialIO<decltype(Serial)> io(Serial);
Link qlink(MODULE_ID, FW_VERSION);
KeypadLogic keypad(KEYMAP, 12, DEBOUNCE_MS, HOLD_CLEAR_MS);
StatusLed led;

bool debug = false;
uint32_t nextScan = 0;
char msg[32];

struct Handler : LinkHandler {
  void onCommand(const char* name, const char* arg) override {
    if (!strcmp(name, "DEBUG")) debug = atoi(arg) != 0;
  }
} handler;

uint16_t scan() {
  uint16_t raw = 0;
  for (uint8_t r = 0; r < 4; r++) {
    pinMode(ROW_PINS[r], OUTPUT);
    digitalWrite(ROW_PINS[r], LOW);
    delayMicroseconds(10);
    for (uint8_t c = 0; c < 3; c++)
      if (digitalRead(COL_PINS[c]) == LOW) raw |= (uint16_t)(1u << (r * 3 + c));
    pinMode(ROW_PINS[r], INPUT);   // released rows float (no two outputs fight)
  }
  return raw;
}

void setup() {
  Serial.begin(115200);
  for (uint8_t r = 0; r < 4; r++) pinMode(ROW_PINS[r], INPUT);
  for (uint8_t c = 0; c < 3; c++) pinMode(COL_PINS[c], INPUT_PULLUP);
  led.begin();
  qlink.begin(io, handler, millis());
#if TD_USE_WDT && defined(ARDUINO_ARCH_RP2040)
  rp2040.wdt_begin(2000);
#endif
}

void loop() {
  uint32_t now = millis();
#if TD_USE_WDT && defined(ARDUINO_ARCH_RP2040)
  rp2040.wdt_reset();
#endif
  qlink.poll(now);
  if ((int32_t)(now - nextScan) >= 0) {
    nextScan = now + 5;
    uint16_t before = keypad.stable();
    keypad.update(scan(), now);
    uint16_t pressed = keypad.stable() & ~before;
    if (debug && pressed)
      for (uint8_t i = 0; i < 12; i++)
        if (pressed & (1u << i)) {
          snprintf(msg, sizeof msg, "KEY:%d:%d", i / 3, i % 3);
          qlink.log(msg);
        }
    char c, w[2];
    while ((c = keypad.pop()) != 0) {
      const char* word = KeypadLogic::word(c, w);
      if (!word) continue;
      snprintf(msg, sizeof msg, "EVT:KEY:%s", word);
      qlink.send(msg);
    }
  }
  led.update(now, false, qlink.hostLost());
}
