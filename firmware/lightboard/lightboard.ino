// TeamDefuse – Lightboard module (Arduino Nano R4).
// 8 x 7 lamps, 42 toggles; each toggle inverts the 4 lamps around it.
// Logic: libraries/TeamDefuse/src/td_core/LightboardLogic.h (unit-tested on a laptop).
//
// It also drives the seven-segment display for the radio passcode: the Uno Q reads the
// numpad and sends what to show. The display works whatever state the puzzle is in.
//
// From the Uno Q: ARM (pick puzzle by DIFF) -> ENABLE (lamps on, play) -> CMD:EJECT after SOLVED
//                 CMD:SEG:<text> (show steady), CMD:SEGBLINK:<text> (blink), CMD:SEG: (blank)
//                 CAPTCHA clues: CMD:CURSOR:<x>:<y>:<size> (blink the square being aimed at,
//                 size 0 = off), CMD:PROBE:<x>:<y>:<size> (scan a 2x2 or 3x3 square),
//                 CMD:FAULTS (sweep the board, then blink up to 4 wrong lamps)
// Reports:        PROG:<lamps correct>:56, SOLVED, EVT:PROBE:<n correct>, EVT:PROBE_DONE,
//                 LAMPS:<hex> (the puzzle's lamp pattern, for the CAPTCHA radar; no clue
//                 animations) on every change, at most every 200 ms, and every 2 s anyway
// Bench commands: ARM, ENABLE, CMD:TEST (lamp chase), CMD:EJECT, CMD:SOLVE,
//   CMD:SEGTEST (each display digit in turn, to check SEG_DIGIT_MAP),
//   CMD:DEBUG:1 (LOG:TOGGLE:<t>:<0|1> on every flip, LOG:SEG:<text> on every display change)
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
SegText segText(SEG_DIGITS, SEG_RIGHT_ALIGN);
#if SEG_DRIVER == SEG_MAX7219
Max7219 segDisplay(PIN_SEG_DIN, PIN_SEG_CLK, PIN_SEG_CS);
#elif SEG_DRIVER == SEG_TM1637
Tm1637 segDisplay(PIN_SEG_CLK, PIN_SEG_DIN);
#endif

bool ioOk = false, debug = false;
uint32_t nextRead = 0, nextRetry = 0, testUntil = 0, segTestUntil = 0, segRefresh = 0;
uint32_t lampsAt = 0;
uint64_t lampsSent = ~0ULL;

// The puzzle's lamps (not the clue animations) for the Q's CAPTCHA radar.
void reportLamps(uint32_t now) {
  if (board.phase() == LightboardLogic::Phase::Off) return;
  uint64_t l = board.solved() ? LightboardLogic::lampMask() : board.current();
  uint32_t age = now - lampsAt;
  if ((l != lampsSent && age >= 200) || age >= 2000) {
    qlink.lamps(l);
    lampsSent = l;
    lampsAt = now;
  }
}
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
    else if (!strcmp(name, "PROBE")) {          // CAPTCHA clue: arg "<x>:<y>[:<size>]"
      int x = -1, y = -1, size = 2;
      if (sscanf(arg, "%d:%d:%d", &x, &y, &size) >= 2 && x >= 0 && y >= 0 &&
          board.probe((uint8_t)x, (uint8_t)y, now, (uint8_t)size) < 0)
        qlink.event("PROBE_DONE");              // can't run now: don't leave the Q waiting
    } else if (!strcmp(name, "FAULTS")) {       // CAPTCHA clue: show up to 4 wrong lamps
      if (board.faults(now, entropySeed() ^ now) < 0) qlink.event("PROBE_DONE");
    } else if (!strcmp(name, "CURSOR")) {       // arg "<x>:<y>:<size>", size 0 = off
      int x = 0, y = 0, size = 0;
      if (sscanf(arg, "%d:%d:%d", &x, &y, &size) == 3 && x >= 0 && y >= 0 && size >= 0)
        board.setCursor((uint8_t)x, (uint8_t)y, (uint8_t)size, now);
    }
    else if (!strcmp(name, "TEST")) testUntil = now + 56 * 120;
    else if (!strcmp(name, "DEBUG")) debug = atoi(arg) != 0;
    else if (!strcmp(name, "SEG") || !strcmp(name, "SEGBLINK")) {
      segText.set(arg, name[3] == 'B', now);
      segTestUntil = 0;
      if (debug) {
        snprintf(msg, sizeof msg, "SEG:%s%s", arg, name[3] == 'B' ? ":BLINK" : "");
        qlink.log(msg);
      }
    } else if (!strcmp(name, "SEGTEST")) segTestUntil = now + SEG_DIGITS * 600;
  }
} handler;

// Seven-segment display: written when the picture changes (blink) and re-sent every
// second anyway so a glitch can't leave it wrong.
void updateDisplay(uint32_t now) {
#if SEG_DRIVER != SEG_NONE
  uint8_t pats[SegText::MAX_DIGITS];
  bool changed = segText.frame(now, pats);
  if ((int32_t)(segTestUntil - now) > 0) {   // CMD:SEGTEST: "8." on one position at a time
    uint8_t pos = (uint8_t)(SEG_DIGITS - 1 - ((segTestUntil - now) / 600) % SEG_DIGITS);
    for (uint8_t i = 0; i < SEG_DIGITS; i++) pats[i] = i == pos ? 0xFF : 0;
    changed = true;
  }
  if (!changed && (int32_t)(now - segRefresh) < 0) return;
  segDisplay.write(pats, SEG_DIGIT_MAP);
  segRefresh = now + 1000;
#else
  (void)now;
#endif
}

void forwardEvents() {
  Event e;
  while (board.events().pop(e)) {
    if (e.type == Ev::Progress) qlink.progress(e.a, e.b);
    else if (e.type == Ev::Solved) qlink.solved();
    else if (e.type == Ev::Probe) qlink.event("PROBE", e.a);
    else if (e.type == Ev::ProbeDone) qlink.event("PROBE_DONE");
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
#if SEG_DRIVER != SEG_NONE
  segDisplay.begin(SEG_DIGITS, SEG_BRIGHTNESS);
#endif
  segText.clear(millis());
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
  reportLamps(now);
  ejector.update(now);
  updateDisplay(now);

  uint64_t l = board.lamps(now);
  if ((int32_t)(testUntil - now) > 0) l = 1ULL << (55 - ((testUntil - now) / 120) % 56);
  lamps.write(remap(l, LAMP_OUTPUT), now);
  led.update(now, qlink.fault(), qlink.hostLost());
}
