// TeamDefuse – Lightboard module (Arduino Nano R4).
// 8 x 7 lamps, 42 toggles; each toggle inverts the 4 lamps around it.
// Logic: libraries/TeamDefuse/src/td_core/LightboardLogic.h (unit-tested on a laptop).
//
// From the Uno Q: ARM (pick puzzle by DIFF) -> ENABLE (lamps on, play) -> CMD:EJECT after SOLVED
// Reports:        PROG:<lamps correct>:56, SOLVED
// Bench commands: ARM, ENABLE, CMD:TEST (lamp chase), CMD:EJECT, CMD:SOLVE,
//   CMD:DEBUG:1 (LOG:TOGGLE:<t>:<0|1> on every flip)
#include "config.h"
#include <TeamDefuse.h>
#if TD_USE_WDT
#include <WDT.h>
#endif

using namespace td;

SerialIO<decltype(Serial)> io(Serial);
Link qlink(MODULE_ID, FW_VERSION);
LightboardLogic board;
ExpanderBank<3> inputs(MCP_ADDRS);
TPIC6B595Chain lamps(LAMP_CHIPS, PIN_LAMP_LATCH, PIN_LAMP_OE);
Debouncer<42> toggles(DEBOUNCE_MS);
Pulse ejector(PIN_EJECT);
StatusLed led;

bool ioOk = false, debug = false;
uint32_t nextRead = 0, nextRetry = 0, testUntil = 0;
char msg[48];

void choosePuzzle() {
  int d = qlink.difficulty();
  d = d < 1 ? 1 : d > 3 ? 3 : d;
  uint64_t sol = PUZZLES[d - 1];
  if (RANDOM_PUZZLE) {
    Rng rng(entropySeed());
    sol = LightboardLogic::randomPuzzle(rng, RANDOM_TOGGLES[d - 1]);
  }
  board.setPuzzle(sol, TARGET_PATTERN);
}

struct Handler : LinkHandler {
  void onArm() override {
    choosePuzzle();
    board.arm();
  }
  void onEnable() override { board.enable(toggles.stable(), millis()); }
  void onDisable() override { board.disable(); }
  void onDifficulty(int) override {  // a board that rebooted mid-game gets DIFF before ENABLE
    if (board.phase() == LightboardLogic::Phase::Off) choosePuzzle();
  }
  void onCommand(const char* name, const char* arg) override {
    uint32_t now = millis();
    if (!strcmp(name, "EJECT")) ejector.fire(now, EJECT_PULSE_MS);
    else if (!strcmp(name, "SOLVE")) board.forceSolve(now);
    else if (!strcmp(name, "TEST")) testUntil = now + 56 * 120;
    else if (!strcmp(name, "DEBUG")) debug = atoi(arg) != 0;
  }
} handler;

void forwardEvents() {
  Event e;
  while (board.events().pop(e)) {
    if (e.type == Ev::Progress) qlink.progress(e.a, e.b);
    else if (e.type == Ev::Solved) qlink.solved();
  }
}

void pollInputs(uint32_t now) {
  if (!ioOk) {
    if ((int32_t)(now - nextRetry) < 0) return;
    nextRetry = now + 2000;
    ioOk = inputs.begin();
    uint64_t raw;
    if (ioOk && inputs.read(raw, true)) {
      toggles.reset(gather(raw, TOGGLE_INPUT), now);
    } else {
      ioOk = false;
      snprintf(msg, sizeof msg, "EXPANDER_MISSING:0x%02X", inputs.missing());
      qlink.log(msg);
    }
    qlink.setFault(!ioOk);
    return;
  }
  if ((int32_t)(now - nextRead) < 0) return;
  nextRead = now + 5;
  uint64_t raw;
  if (!inputs.read(raw, true)) {
    ioOk = false;
    qlink.setFault(true);
    return;
  }
  uint64_t changed = toggles.update(gather(raw, TOGGLE_INPUT), now);
  if (debug && changed) {
    for (uint8_t t = 0; t < LightboardLogic::TOGGLES; t++)
      if (changed & bit64(t)) {
        snprintf(msg, sizeof msg, "TOGGLE:%d:%d", t, (int)((toggles.stable() >> t) & 1));
        qlink.log(msg);
      }
  }
}

void setup() {
  Serial.begin(115200);
  Wire.begin();
  Wire.setClock(400000);
  lamps.begin();
  lamps.setBrightness(LAMP_BRIGHTNESS);
  ejector.begin();
  led.begin();
  choosePuzzle();
  board.arm();
  qlink.begin(io, handler, millis());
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
  board.update(toggles.stable(), now);
  forwardEvents();
  ejector.update(now);

  uint64_t l = board.lamps(now);
  if ((int32_t)(testUntil - now) > 0) l = 1ULL << (55 - ((testUntil - now) / 120) % 56);
  lamps.write(remap(l, LAMP_OUTPUT), now);
  led.update(now, qlink.fault(), qlink.hostLost());
}
