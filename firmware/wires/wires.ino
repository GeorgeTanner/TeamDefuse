// TeamDefuse – Cut-the-wire finale module (Arduino Nano R4).
// Up to 48 wire channels on 3 x MCP23017; intact = LOW, cut = HIGH.
// Logic: libraries/TeamDefuse/src/td_core/WiresLogic.h (unit-tested on a laptop).
//
// From the Uno Q: ARM (pick rule by DIFF; any cut wire -> STATE:FAULT) -> ENABLE (finale)
// Reports:        EVT:CUT:<w>, PROG:n:total, STRIKE:WRONG_WIRE:<w>, STRIKE:WRONG_ORDER:<w>, SOLVED
// Between sessions: re-clamp the cut segments; STATE goes FAULT -> ARMED when all intact.
// Bench commands: ARM, ENABLE, CMD:SOLVE, CMD:DEBUG:1 (LOG:WIRE:<w>:<0|1> on every change)
#include "config.h"
#include <TeamDefuse.h>
#if TD_USE_WDT
#include <WDT.h>
#endif

using namespace td;

SerialIO<decltype(Serial)> io(Serial);
Link qlink(MODULE_ID, FW_VERSION);
WiresLogic wires;
ExpanderBank<3> inputs(MCP_ADDRS);
Debouncer<48> cuts(DEBOUNCE_MS);
StatusLed led;

bool ioOk = false, debug = false, ruleOk = true;
uint32_t nextRead = 0, nextRetry = 0;
char msg[64];

void setCover(bool unlocked) {
  if (PIN_COVER_LOCK < 0) return;
  digitalWrite(PIN_COVER_LOCK, unlocked == COVER_LOCK_ACTIVE_HIGH ? HIGH : LOW);
}

void chooseRule() {
  int d = qlink.difficulty();
  const Rule& r = RULES[(d < 1 ? 1 : d > 3 ? 3 : d) - 1];
  ruleOk = wires.setRule(r.wires, r.len, r.ordered);
  if (!ruleOk) qlink.log("BAD_RULE:wire not fitted or repeated");
}

// "WIRES_CUT:3,7,12" so the facilitator log says exactly which segments to re-clamp.
void reportCutWires() {
  int n = snprintf(msg, sizeof msg, "WIRES_CUT:");
  uint64_t c = cuts.stable() & wires.populated();
  for (uint8_t w = 0; w < 48 && n < (int)sizeof msg - 4; w++)
    if (c & bit64(w)) n += snprintf(msg + n, sizeof msg - n, "%d,", w);
  if (msg[n - 1] == ',') msg[n - 1] = 0;
  qlink.log(msg);
}

struct Handler : LinkHandler {
  void onArm() override {
    chooseRule();
    wires.arm(cuts.stable());
    setCover(false);
    if (wires.fault()) reportCutWires();
    qlink.setFault(wires.fault() || !ioOk || !ruleOk);
  }
  void onEnable() override {
    setCover(true);
    wires.enable(cuts.stable(), millis());
  }
  void onDisable() override { wires.disable(); }
  void onDifficulty(int) override {
    if (!qlink.enabled() && !wires.solved()) chooseRule();
  }
  void onCommand(const char* name, const char* arg) override {
    if (!strcmp(name, "SOLVE")) wires.forceSolve();
    else if (!strcmp(name, "DEBUG")) debug = atoi(arg) != 0;
  }
} handler;

void forwardEvents() {
  Event e;
  while (wires.events().pop(e)) {
    switch (e.type) {
      case Ev::Cut:      qlink.event("CUT", e.a); break;
      case Ev::Progress: qlink.progress(e.a, e.b); break;
      case Ev::Strike:   qlink.strike(strikeName(e.a), e.b); break;
      case Ev::Solved:   qlink.solved(); break;
      case Ev::Fault:
        if (e.a) reportCutWires();
        qlink.setFault(e.a || !ioOk || !ruleOk);
        break;
      default: break;
    }
  }
}

void pollInputs(uint32_t now) {
  if (!ioOk) {
    if ((int32_t)(now - nextRetry) < 0) return;
    nextRetry = now + 2000;
    ioOk = inputs.begin();
    uint64_t raw;
    if (ioOk && inputs.read(raw, false)) {  // cut = HIGH: no inversion
      cuts.reset(gather(raw, WIRE_INPUT), now);
      wires.update(cuts.stable(), now);
    } else {
      ioOk = false;
      snprintf(msg, sizeof msg, "EXPANDER_MISSING:0x%02X", inputs.missing());
      qlink.log(msg);
    }
    qlink.setFault(!ioOk || wires.fault() || !ruleOk);
    return;
  }
  if ((int32_t)(now - nextRead) < 0) return;
  nextRead = now + 5;
  uint64_t raw;
  if (!inputs.read(raw, false)) {
    ioOk = false;
    qlink.setFault(true);
    return;
  }
  uint64_t changed = cuts.update(gather(raw, WIRE_INPUT), now);
  if (debug && changed) {
    for (uint8_t w = 0; w < 48; w++)
      if (changed & bit64(w)) {
        snprintf(msg, sizeof msg, "WIRE:%d:%d", w, (int)((cuts.stable() >> w) & 1));
        qlink.log(msg);
      }
  }
}

void setup() {
  Serial.begin(115200);
  Wire.begin();
  Wire.setClock(400000);
  if (PIN_COVER_LOCK >= 0) pinMode(PIN_COVER_LOCK, OUTPUT);
  setCover(false);
  led.begin();
  wires.configure(lowMask(WIRES_FITTED));
  qlink.begin(io, handler, millis());
  chooseRule();
  wires.arm(0);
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
  if (ioOk) wires.update(cuts.stable(), now);
  forwardEvents();
  led.update(now, qlink.fault(), qlink.hostLost());
}
