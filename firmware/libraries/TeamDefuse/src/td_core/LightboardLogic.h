// Lightboard (solo, Lights-Out style) puzzle logic. Plain C++.
//
// 8 x 7 grid of lamps (lamp index = row * 8 + col). A toggle switch sits at every
// interior corner where four lamps meet: 7 x 6 = 42 toggles (toggle index = y * 7 + x).
// Flipping a toggle inverts the four lamps around it.
//
// Toggles are latching, so the lamp pattern is a pure function of the switch positions:
//     lamps = start XOR effect(switches XOR baseline)
// `baseline` is captured when the board is first enabled after ARM, so it never matters
// where the previous team left the switches: nobody has to reset them between sessions.
//
// A puzzle is defined by the set of toggles the players must flip (`solution`), so it is
// always solvable: start = target XOR effect(solution). The 2x2 toggle map is injective
// (the corner lamp has exactly one toggle), so that solution is also the only one.
//
// Pause (DISABLE mid-game, e.g. while Simon runs): lamps go dark and flips made while
// paused are ignored: on re-enable the baseline absorbs them, so the board resumes exactly
// where it was.
//
// CAPTCHA clues (the Q banks answers and sends these; the clue is only ever shown here):
//  * Cursor (CMD:CURSOR:<x>:<y>:<size>, size 2 or 3, 0 = off): when it first appears, a
//    ripple of rings spreads out across the whole board; then the board goes dark except
//    the size x size square with top left lamp (x, y), which blinks while the players aim.
//    Moving it restarts the blink so it shows straight away.
//  * Probe (CMD:PROBE:<x>:<y>:<size>): that square runs a "scan": its outer lamps chase
//    clockwise like a loading circle for two turns, then the whole square flashes once per
//    lamp in it that matches the target (counted when the probe starts), or stays dark for
//    5 s if none do.
//  * Faults (CMD:FAULTS): the whole board lights, then the ripple, which turns into rain;
//    the last drops land on (up to) four wrong lamps, picked at random, which stay lit and
//    then blink.
// The rest of the board stays dark from aiming until a probe ends. Each reports
// EVT:PROBE:<n> at the start (n = lamps right, or wrong lamps shown) and EVT:PROBE_DONE at
// the end (also when DISABLE or solving cuts it short).
#pragma once
#include <math.h>
#include "Core.h"

namespace td {

class LightboardLogic {
 public:
  static const uint8_t COLS = 8, ROWS = 7, LAMPS = COLS * ROWS;
  static const uint8_t TCOLS = COLS - 1, TROWS = ROWS - 1, TOGGLES = TCOLS * TROWS;
  static const uint16_t SOLVED_FLASH_MS = 3200;
  static const uint16_t PROGRESS_MIN_MS = 300;
  static const uint16_t PROBE_STEP_MS = 150;     // one lamp of the clockwise chase
  static const uint8_t PROBE_TURNS = 2;
  static const uint16_t PROBE_GAP_MS = 500;      // dark between the chase and the flashes
  static const uint16_t PROBE_FLASH_ON_MS = 350, PROBE_FLASH_OFF_MS = 350;
  static const uint16_t PROBE_NONE_MS = 5000;    // none correct: dark this long
  static const uint16_t CURSOR_BLINK_MS = 300;
  static const uint16_t FAULT_LIT_MS = 600;      // faults: whole board lit before the ripple
  static const uint16_t RIPPLE_MS = 2400;        // the ripple intro (aiming and faults)
  static const uint16_t RIPPLE_FADE_MS = 300;    //   dark at its end
  static const uint8_t RIPPLE_SPEED = 5, RIPPLE_GAP = 26, RIPPLE_WIDTH = 9;   // tenths of a lamp
  static const uint8_t FAULT_SHOW = 4, FAULT_BLINKS = 6;
  // Faults: rain takes over from the ripple; its last drops land on the wrong lamps.
  static const uint16_t RAIN_OVERLAP_MS = 600;   // rain starts this long before the ripple ends
  static const uint16_t RAIN_MS = 2000;          // rain, from its start until every drop has landed
  static const uint8_t RAIN_SPEED = 10;          // rows per second
  static const uint8_t RAIN_TAIL = 2;            // lamps trailing each drop
  static const uint8_t RAIN_DROPS = 14;          // background drops
  static const uint16_t RAIN_DROPS_UNTIL = 1000; // background drops start before this
  static const uint16_t RAIN_LAND_FROM = 500, RAIN_LAND_STEP = 220;   // landing drops' starts

  enum class Phase : uint8_t { Off, Playing, SolvedAnim, Solved };

  static uint64_t lampMask() { return lowMask(LAMPS); }
  static uint64_t toggleMask() { return lowMask(TOGGLES); }
  static uint64_t lamp(uint8_t col, uint8_t row) { return bit64(row * COLS + col); }
  static uint64_t toggle(uint8_t x, uint8_t y) { return bit64(y * TCOLS + x); }

  static uint64_t toggleEffect(uint8_t t) {
    uint8_t x = t % TCOLS, y = t / TCOLS;
    return lamp(x, y) | lamp(x + 1, y) | lamp(x, y + 1) | lamp(x + 1, y + 1);
  }

  static uint64_t effect(uint64_t toggles) {
    uint64_t out = 0;
    for (uint8_t t = 0; t < TOGGLES; t++)
      if (toggles & bit64(t)) out ^= toggleEffect(t);
    return out;
  }

  // `count` distinct random toggles (difficulty ~ how many switches must be flipped).
  static uint64_t randomPuzzle(Rng& rng, uint8_t count) {
    uint64_t s = 0;
    if (count > TOGGLES) count = TOGGLES;
    while (popcount64(s) < count) s |= bit64((uint8_t)rng.below(TOGGLES));
    return s;
  }

  void setPuzzle(uint64_t solution, uint64_t target = 0) {
    solution_ = solution & toggleMask();
    target_ = target & lampMask();
  }

  void arm() {
    phase_ = Phase::Off;
    enabled_ = baselineSet_ = paused_ = probing_ = false;
    cursorSize_ = 0;
    lastSent_ = -1;
    events_.clear();
  }

  void enable(uint64_t switches, uint32_t now) {
    switches &= toggleMask();
    if (phase_ == Phase::Off) {
      if (!baselineSet_) {
        baseline_ = switches;
        baselineSet_ = true;
      }
      start_ = target_ ^ effect(solution_);
      phase_ = Phase::Playing;
    } else if (paused_) {
      baseline_ ^= switches ^ pausedAt_;  // ignore flips made while paused
    }
    paused_ = false;
    enabled_ = true;
    update(switches, now);
  }

  // The lamps of the size x size square with top left lamp (x, y).
  static uint64_t square(uint8_t x, uint8_t y, uint8_t size = 2) {
    uint64_t m = 0;
    for (uint8_t r = 0; r < size; r++)
      for (uint8_t c = 0; c < size; c++) m |= lamp(x + c, y + r);
    return m;
  }
  static bool fits(uint8_t x, uint8_t y, uint8_t size) {
    return (size == 2 || size == 3) && x + size <= COLS && y + size <= ROWS;
  }

  // How long a probe runs: size 2 or 3, or 0 for faults (n = wrong lamps shown).
  static uint32_t probeDuration(int n, uint8_t size = 2) {
    uint32_t flashes = (uint32_t)PROBE_FLASH_ON_MS + PROBE_FLASH_OFF_MS;
    if (size == 0)
      return FAULT_LIT_MS + RIPPLE_MS - RAIN_OVERLAP_MS + RAIN_MS + PROBE_GAP_MS + FAULT_BLINKS * flashes;
    uint32_t chase = (uint32_t)PROBE_STEP_MS * (size == 3 ? 8 : 4) * PROBE_TURNS;
    return chase + PROBE_GAP_MS + (n > 0 ? (uint32_t)n * flashes : PROBE_NONE_MS);
  }

  bool setCursor(uint8_t x, uint8_t y, uint8_t size, uint32_t now) {
    if (size == 0) {
      cursorSize_ = 0;
      return true;
    }
    if (!fits(x, y, size)) return false;
    if (!cursorSize_) cursorSweepAt_ = now;       // newly shown: ripple across the board first
    cursorX_ = x;
    cursorY_ = y;
    cursorSize_ = size;
    cursorAt_ = now;
    return true;
  }
  uint8_t cursorSize() const { return cursorSize_; }

  // Start a scan of a square. Returns how many of its lamps match the target, or -1 if it
  // can't run now (not playing, paused, or outside the grid). A new probe replaces one
  // still running; it also clears the cursor.
  int probe(uint8_t x, uint8_t y, uint32_t now, uint8_t size = 2) {
    if (phase_ != Phase::Playing || !enabled_ || !fits(x, y, size)) return -1;
    uint64_t sq = square(x, y, size);
    return startProbe(x, y, size, size * size - popcount64((current_ ^ target_) & sq), now);
  }

  // Faults: show up to FAULT_SHOW wrong lamps (random ones if there are more). Returns how
  // many are shown, or -1 if it can't run now.
  int faults(uint32_t now, uint32_t seed) {
    if (phase_ != Phase::Playing || !enabled_) return -1;
    uint64_t wrong = (current_ ^ target_) & lampMask();
    Rng rng(seed);
    faultMask_ = 0;
    while (popcount64(faultMask_) < FAULT_SHOW && popcount64(faultMask_) < popcount64(wrong)) {
      uint8_t i = (uint8_t)rng.below(LAMPS);
      if (wrong & bit64(i)) faultMask_ |= bit64(i);
    }
    for (uint8_t k = 0; k < RAIN_DROPS; k++) {
      rainCol_[k] = (uint8_t)rng.below(COLS);
      rainAt_[k] = (uint16_t)rng.below(RAIN_DROPS_UNTIL);
    }
    return startProbe(0, 0, 0, popcount64(faultMask_), now);
  }
  uint64_t faultMask() const { return faultMask_; }

  // One drop in column `col` that started `start` ms into the rain, t ms in: its head
  // and the lamps trailing above it. If it lands (row < ROWS), it stops on that row and
  // its tail drains into it.
  static uint64_t drop(uint8_t col, uint32_t start, uint32_t t, int8_t land = ROWS) {
    if (t < start) return 0;
    int32_t head = (int32_t)((t - start) * RAIN_SPEED / 1000);
    uint64_t lit = 0;
    for (int32_t r = head - RAIN_TAIL; r <= head; r++) {
      if (r < 0) continue;
      if (r >= land && land < ROWS) {
        lit |= lamp(col, (uint8_t)land);
        continue;
      }
      if (r < ROWS) lit |= lamp(col, (uint8_t)r);
    }
    if (land < ROWS && head >= land) lit |= lamp(col, (uint8_t)land);
    return lit;
  }

  bool probing() const { return probing_; }

  void disable() {
    endProbe();
    if (enabled_ && phase_ == Phase::Playing) {
      paused_ = true;
      pausedAt_ = switches_;
    }
    enabled_ = false;
  }

  void update(uint64_t switches, uint32_t now) {
    switches_ = switches & toggleMask();
    if (phase_ == Phase::Playing && enabled_) {
      current_ = start_ ^ effect(switches_ ^ baseline_);
      int correct = LAMPS - popcount64(current_ ^ target_);
      if (correct == LAMPS) {
        events_.push(Ev::Progress, LAMPS, LAMPS);
        solve(now);
        return;
      }
      if (correct != lastSent_ && (uint32_t)(now - lastSentAt_) >= PROGRESS_MIN_MS) {
        lastSent_ = correct;
        lastSentAt_ = now;
        events_.push(Ev::Progress, correct, LAMPS);
      }
    } else if (phase_ == Phase::SolvedAnim && (uint32_t)(now - since_) >= SOLVED_FLASH_MS) {
      phase_ = Phase::Solved;
    }
    if (probing_ && (uint32_t)(now - probeAt_) >= probeDuration(probeN_, probeSize_)) endProbe();
  }

  void forceSolve(uint32_t now) {
    if (phase_ == Phase::Playing || phase_ == Phase::Off) solve(now);
  }

  uint64_t lamps(uint32_t now) const {
    if (!enabled_) return 0;
    switch (phase_) {
      case Phase::Playing:
        if (probing_) return probeSize_ ? probeLamps(now) : faultLamps(now);
        if (cursorSize_) {
          uint32_t t = now - cursorSweepAt_;
          if (t < RIPPLE_MS) return rippleLamps(t);
          bool on = ((now - cursorAt_) / CURSOR_BLINK_MS) % 2 == 0;
          return on ? square(cursorX_, cursorY_, cursorSize_) : 0;   // the rest of the board dark
        }
        return current_;
      case Phase::SolvedAnim: return ((now - since_) / 250) % 2 == 0 ? lampMask() : 0;
      case Phase::Solved: return lampMask();  // all lamps lit = grid stable
      default: return 0;
    }
  }

  EventQueue<16>& events() { return events_; }
  Phase phase() const { return phase_; }
  uint64_t solution() const { return solution_; }
  uint64_t current() const { return current_; }
  bool solved() const { return phase_ == Phase::SolvedAnim || phase_ == Phase::Solved; }

 private:
  int startProbe(uint8_t x, uint8_t y, uint8_t size, int n, uint32_t now) {
    if (probing_) events_.push(Ev::ProbeDone);
    cursorSize_ = 0;
    probeX_ = x;
    probeY_ = y;
    probeSize_ = size;
    probeN_ = n;
    probeAt_ = now;
    probing_ = true;
    events_.push(Ev::Probe, n);
    return n;
  }

  // n flashes of `mask` (PROBE_FLASH_ON/OFF), f ms after they start.
  static uint64_t flashes(uint64_t mask, int n, uint32_t f) {
    uint32_t period = (uint32_t)PROBE_FLASH_ON_MS + PROBE_FLASH_OFF_MS;
    return (f / period < (uint32_t)n && f % period < PROBE_FLASH_ON_MS) ? mask : 0;
  }

  // The outer lamps of a square, clockwise from the top left.
  uint64_t chaseLamp(uint8_t step) const {
    static const uint8_t RING2[4][2] = {{0, 0}, {1, 0}, {1, 1}, {0, 1}};
    static const uint8_t RING3[8][2] = {{0, 0}, {1, 0}, {2, 0}, {2, 1}, {2, 2}, {1, 2}, {0, 2}, {0, 1}};
    const uint8_t* p = probeSize_ == 3 ? RING3[step % 8] : RING2[step % 4];
    return lamp(probeX_ + p[0], probeY_ + p[1]);
  }

  uint64_t probeLamps(uint32_t now) const {
    uint64_t sq = square(probeX_, probeY_, probeSize_), lit = 0;
    uint32_t t = now - probeAt_;
    uint32_t chase = (uint32_t)PROBE_STEP_MS * (probeSize_ == 3 ? 8 : 4) * PROBE_TURNS;
    if (t < chase) lit = chaseLamp((uint8_t)(t / PROBE_STEP_MS));
    else if (t >= chase + PROBE_GAP_MS) lit = flashes(sq, probeN_, t - chase - PROBE_GAP_MS);
    return lit;                                   // the rest of the board stays dark
  }

  // Distance of each lamp from the board's centre, in tenths of a lamp.
  static uint8_t lampDist(uint8_t i) {
    static uint8_t table[LAMPS];
    static bool ready = false;
    if (!ready) {
      for (uint8_t k = 0; k < LAMPS; k++) {
        float dx = (k % COLS) - (COLS - 1) / 2.0f, dy = (k / COLS) - (ROWS - 1) / 2.0f;
        table[k] = (uint8_t)(sqrtf(dx * dx + dy * dy) * 10.0f + 0.5f);
      }
      ready = true;
    }
    return table[i];
  }

  // Ripple: rings of light spread out from the middle of the board, t ms in. A ring moves
  // RIPPLE_SPEED tenths of a lamp per 100 ms; a new one every RIPPLE_GAP tenths; each ring
  // is RIPPLE_WIDTH tenths thick. Dark for the last RIPPLE_FADE_MS.
  static uint64_t rippleLamps(uint32_t t) {
    if (t + RIPPLE_FADE_MS >= RIPPLE_MS) return 0;
    int32_t front = (int32_t)(t * RIPPLE_SPEED / 100);
    uint64_t lit = 0;
    for (uint8_t i = 0; i < LAMPS; i++) {
      int32_t x = front - lampDist(i);
      if (x > 0 && x % RIPPLE_GAP < RIPPLE_WIDTH) lit |= bit64(i);
    }
    return lit;
  }

  // Faults: whole board lit, then the ripple, a gap, then only the chosen wrong lamps blink.
  uint64_t faultLamps(uint32_t now) const {
    uint32_t t = now - probeAt_;
    if (t < FAULT_LIT_MS) return lampMask();
    t -= FAULT_LIT_MS;
    uint64_t lit = t < RIPPLE_MS ? rippleLamps(t) : 0;
    uint32_t rainStart = RIPPLE_MS - RAIN_OVERLAP_MS;
    if (t < rainStart) return lit;
    t -= rainStart;
    if (t < RAIN_MS) return lit | rainLamps(t);
    t -= RAIN_MS;
    if (t < PROBE_GAP_MS) return faultMask_;          // landed: the wrong lamps hold, then blink
    return flashes(faultMask_, FAULT_BLINKS, t - PROBE_GAP_MS);
  }

  uint64_t rainLamps(uint32_t t) const {
    uint64_t lit = 0;
    for (uint8_t k = 0; k < RAIN_DROPS; k++) lit |= drop(rainCol_[k], rainAt_[k], t);
    uint8_t k = 0;
    for (uint8_t i = 0; i < LAMPS; i++)              // one drop lands on each wrong lamp
      if (faultMask_ & bit64(i))
        lit |= drop(i % COLS, RAIN_LAND_FROM + RAIN_LAND_STEP * k++, t, (int8_t)(i / COLS));
    return lit;
  }

  void endProbe() {
    if (!probing_) return;
    probing_ = false;
    events_.push(Ev::ProbeDone);
  }

  void solve(uint32_t now) {
    endProbe();
    cursorSize_ = 0;
    current_ = target_;
    events_.push(Ev::Solved);
    phase_ = Phase::SolvedAnim;
    since_ = now;
  }

  Phase phase_ = Phase::Off;
  bool enabled_ = false, baselineSet_ = false, paused_ = false;
  uint64_t solution_ = 0, target_ = 0, start_ = 0, baseline_ = 0, switches_ = 0, current_ = 0, pausedAt_ = 0;
  int lastSent_ = -1;
  bool probing_ = false;
  uint8_t probeX_ = 0, probeY_ = 0, probeSize_ = 2;
  uint8_t cursorX_ = 0, cursorY_ = 0, cursorSize_ = 0;
  uint32_t cursorAt_ = 0, cursorSweepAt_ = 0;
  uint64_t faultMask_ = 0;
  uint8_t rainCol_[RAIN_DROPS] = {0};
  uint16_t rainAt_[RAIN_DROPS] = {0};
  int probeN_ = 0;
  uint32_t probeAt_ = 0;
  uint32_t lastSentAt_ = 0, since_ = 0;
  EventQueue<16> events_;
};

}  // namespace td
