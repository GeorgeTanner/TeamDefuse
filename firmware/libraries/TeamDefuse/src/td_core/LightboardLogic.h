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
// Probe (a CAPTCHA clue, CMD:PROBE:<x>:<y> from the Q): the 2x2 square of lamps whose top
// left lamp is (x, y) runs a "scan": the four lamps chase clockwise like a loading circle
// for two turns, then all four flash once per lamp in the square that matches the target
// (counted when the probe starts), or stay dark for 5 s if none do. The rest of the board
// keeps showing as normal. Reports EVT:PROBE:<n> at the start and EVT:PROBE_DONE at the end
// (also if it's cut short by DISABLE or by the puzzle being solved).
#pragma once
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

  // The four lamps of the square with top left lamp (x, y), x 0..6, y 0..5.
  static uint64_t square(uint8_t x, uint8_t y) {
    return lamp(x, y) | lamp(x + 1, y) | lamp(x, y + 1) | lamp(x + 1, y + 1);
  }

  static uint32_t probeDuration(int correct) {
    return (uint32_t)PROBE_STEP_MS * 4 * PROBE_TURNS + PROBE_GAP_MS +
           (correct > 0 ? (uint32_t)correct * (PROBE_FLASH_ON_MS + PROBE_FLASH_OFF_MS) : PROBE_NONE_MS);
  }

  // Start a scan of a 2x2 square. Returns how many of its lamps match the target, or -1
  // if it can't run now (not playing, paused, or outside the grid). A new probe replaces
  // one still running.
  int probe(uint8_t x, uint8_t y, uint32_t now) {
    if (phase_ != Phase::Playing || !enabled_ || x >= TCOLS || y >= TROWS) return -1;
    if (probing_) events_.push(Ev::ProbeDone);
    uint64_t sq = square(x, y);
    probeX_ = x;
    probeY_ = y;
    probeN_ = 4 - popcount64((current_ ^ target_) & sq);
    probeAt_ = now;
    probing_ = true;
    events_.push(Ev::Probe, probeN_);
    return probeN_;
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
    if (probing_ && (uint32_t)(now - probeAt_) >= probeDuration(probeN_)) endProbe();
  }

  void forceSolve(uint32_t now) {
    if (phase_ == Phase::Playing || phase_ == Phase::Off) solve(now);
  }

  uint64_t lamps(uint32_t now) const {
    if (!enabled_) return 0;
    switch (phase_) {
      case Phase::Playing: return probing_ ? probeLamps(now) : current_;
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
  // Clockwise from the top left: TL, TR, BR, BL.
  uint64_t probeLamps(uint32_t now) const {
    uint64_t sq = square(probeX_, probeY_);
    uint64_t lit = 0;
    uint32_t t = now - probeAt_;
    uint32_t chase = (uint32_t)PROBE_STEP_MS * 4 * PROBE_TURNS;
    if (t < chase) {
      switch ((t / PROBE_STEP_MS) % 4) {
        case 0: lit = lamp(probeX_, probeY_); break;
        case 1: lit = lamp(probeX_ + 1, probeY_); break;
        case 2: lit = lamp(probeX_ + 1, probeY_ + 1); break;
        default: lit = lamp(probeX_, probeY_ + 1); break;
      }
    } else if (t >= chase + PROBE_GAP_MS && probeN_ > 0) {
      uint32_t f = t - chase - PROBE_GAP_MS, period = PROBE_FLASH_ON_MS + PROBE_FLASH_OFF_MS;
      if (f / period < (uint32_t)probeN_ && f % period < PROBE_FLASH_ON_MS) lit = sq;
    }
    return (current_ & ~sq) | lit;
  }

  void endProbe() {
    if (!probing_) return;
    probing_ = false;
    events_.push(Ev::ProbeDone);
  }

  void solve(uint32_t now) {
    endProbe();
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
  uint8_t probeX_ = 0, probeY_ = 0;
  int probeN_ = 0;
  uint32_t probeAt_ = 0;
  uint32_t lastSentAt_ = 0, since_ = 0;
  EventQueue<16> events_;
};

}  // namespace td
