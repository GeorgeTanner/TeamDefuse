// TeamDefuse – Simon Says module (Arduino Nano R4).
// 24 lamp buttons in 4 hidden groups; press the PARTNER of the lit symbol.
// Logic: libraries/TeamDefuse/src/td_core/SimonLogic.h (unit-tested on a laptop).
//
// From the Uno Q: ARM -> ENABLE -> CMD:START:FULL | CMD:START:SHORT  (DIFF:1..3 sets speed/length)
//                 CMD:DNP = the DO NOT PUSH button was pressed (a step where every lamp lights)
// Reports:        PROG:round:total, STRIKE:WRONG_BUTTON:<button, 24 = DO NOT PUSH>, SOLVED
// Bench commands (type in Serial Monitor, 115200, newline): ARM, ENABLE, CMD:START:FULL,
//   CMD:TEST (lamp chase), CMD:DEBUG:1 (log every button press as LOG:BTN:<n>)
#include "config.h"
#include <TeamDefuse.h>
#if TD_USE_WDT
#include <WDT.h>
#endif

using namespace td;

SerialIO<decltype(Serial)> io(Serial);
Link qlink(MODULE_ID, FW_VERSION);
SimonLogic simon;
ExpanderBank<MCP_COUNT> inputs(MCP_ADDRS);
TPIC6B595Chain lamps(LAMP_CHIPS, PIN_LAMP_LATCH, PIN_LAMP_OE);
Debouncer<24> buttons(DEBOUNCE_MS);
StatusLed led(PIN_LAMP_DATA != LED_BUILTIN && PIN_LAMP_CLOCK != LED_BUILTIN);  // D13 carries lamp data, so no status blink

bool tableOk = false, ioOk = false, debug = false;
uint32_t nextRead = 0, nextRetry = 0, testUntil = 0;
char msg[48];

struct Handler : LinkHandler {
  void onArm() override { simon.reset(); }
  void onDisable() override { simon.reset(); }
  void onDifficulty(int d) override { simon.setDifficulty(d); }
  void onCommand(const char* name, const char* arg) override {
    uint32_t now = millis();
    if (!strcmp(name, "START")) {
      if (!qlink.enabled() || !tableOk || simon.running()) return;
      qlink.restart();  // Simon can run again after a SOLVED (short repeat)
      simon.start(!strcmp(arg, "SHORT"), entropySeed(), now);
    } else if (!strcmp(name, "DNP")) {  // DO NOT PUSH pressed (it's wired to the Uno Q)
      if (qlink.enabled()) simon.press(SimonLogic::DNP, now);
    } else if (!strcmp(name, "SOLVE")) {
      simon.forceSolve(now);
    } else if (!strcmp(name, "TEST")) {
      testUntil = now + 24 * 200;
    } else if (!strcmp(name, "DEBUG")) {
      debug = atoi(arg) != 0;
    }
  }
} handler;

void forwardEvents() {
  Event e;
  while (simon.events().pop(e)) {
    switch (e.type) {
      case Ev::Progress: qlink.progress(e.a, e.b); break;
      case Ev::Strike:   qlink.strike(strikeName(e.a), e.b); break;
      case Ev::Solved:   qlink.solved(); break;
      default: break;
    }
  }
}

void pollInputs(uint32_t now) {
  if (!ioOk) {
    if ((int32_t)(now - nextRetry) < 0) return;
    nextRetry = now + 2000;
    ioOk = inputs.begin();
    if (!ioOk) {
      snprintf(msg, sizeof msg, "EXPANDER_MISSING:0x%02X", inputs.missing());
      qlink.log(msg);
    } else {
      uint64_t raw;
      if (inputs.read(raw, true)) buttons.reset(gather(raw, BUTTON_INPUT), now);
    }
    qlink.setFault(!ioOk || !tableOk);
    return;
  }
  if ((int32_t)(now - nextRead) < 0) return;
  nextRead = now + 4;
  uint64_t raw;
  if (!inputs.read(raw, true)) {  // buttons pull to GND: invert so pressed = 1
    ioOk = false;
    qlink.setFault(true);
    return;
  }
  uint64_t changed = buttons.update(gather(raw, BUTTON_INPUT), now);
  uint64_t pressed = changed & buttons.stable();
  for (uint8_t i = 0; pressed && i < 24; i++) {
    if (!(pressed & bit64(i))) continue;
    if (debug) {
      snprintf(msg, sizeof msg, "BTN:%d", i);
      qlink.log(msg);
    }
    if (qlink.enabled()) simon.press(i, now);
  }
}

void setup() {
  Serial.begin(115200);
  Wire.begin();
  Wire.setClock(400000);
  lamps.useSoftware(PIN_LAMP_DATA, PIN_LAMP_CLOCK);
  lamps.begin();
  lamps.setBrightness(LAMP_BRIGHTNESS);
  led.begin();
  simon.setDifficulty(2);
  int bad = simon.configure(SYMBOL_OF);
  tableOk = bad == 0;
  qlink.begin(io, handler, millis());
  if (!tableOk) {
    snprintf(msg, sizeof msg, "BAD_SYMBOL_TABLE:button %d", bad - 1);
    qlink.log(msg);
  }
  qlink.setFault(!tableOk);
#if TD_USE_WDT
  WDT.begin(2000);
#endif
}

void loop() {
  uint32_t now = millis();
#if TD_USE_WDT
  WDT.refresh();
#endif
  qlink.poll(now);
  pollInputs(now);
  simon.update(now);
  forwardEvents();

  uint32_t l = simon.lamps(now);
  if ((int32_t)(testUntil - now) > 0) l = 1UL << (((testUntil - now) / 200) % 24);
  lamps.write(remap((uint64_t)l, BUTTON_LAMP), now);
  led.update(now, qlink.fault(), qlink.hostLost());
}
