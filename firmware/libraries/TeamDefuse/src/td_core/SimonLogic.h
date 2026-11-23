// Simon Says (all-hands "self-destruct sequence") puzzle logic. Plain C++.
//
// 24 buttons in 4 hidden groups of 6 (group = button / 6). Each button carries one of 12
// symbols; every symbol appears exactly twice, in two DIFFERENT groups. When a button
// lights, the correct press is its partner: the other button with the same symbol, on
// someone else's panel. Pressing the lit button itself is a mistake.
//
// Classic Simon rounds: round r shows the first r steps of the sequence, players
// reproduce them (by partner), the sequence grows until `total` rounds are done.
// Wrong press -> strike, error flash, replay the round. No press for a while -> replay.
#pragma once
#include "Core.h"

namespace td {

class SimonLogic {
 public:
  static const uint8_t N = 24;
  static const uint8_t GROUP = 6;
  static const uint8_t SYMBOLS = 12;
  static const uint8_t MAX_ROUNDS = 16;
  static const uint32_t ALL = (1UL << N) - 1;

  // Fixed timings (ms)
  static const uint16_t LEADIN_MS = 900;
  static const uint16_t FLASH_MS = 220;
  static const uint16_t ROUND_OK_MS = 700;
  static const uint16_t ERROR_MS = 1200;
  static const uint16_t SOLVED_MS = 2400;
  static const uint16_t INPUT_TIMEOUT_MS = 12000;

  enum class Phase : uint8_t { Idle, LeadIn, Showing, Input, RoundOk, Error, SolvedAnim, Done };

  struct Level {
    uint16_t onMs, gapMs;
    uint8_t roundsFull, roundsShort;
  };

  // Returns 0 if the symbol table is valid, otherwise 1 + the first offending button.
  int configure(const uint8_t symbolOf[N]) {
    configured_ = false;
    for (uint8_t i = 0; i < N; i++) partner_[i] = 255;
    for (uint8_t i = 0; i < N; i++) {
      if (symbolOf[i] >= SYMBOLS) return i + 1;
      for (uint8_t j = i + 1; j < N; j++) {
        if (symbolOf[j] != symbolOf[i]) continue;
        if (partner_[i] != 255 || partner_[j] != 255) return j + 1;  // symbol used > twice
        if (i / GROUP == j / GROUP) return j + 1;                    // partner on same panel
        partner_[i] = j;
        partner_[j] = i;
      }
    }
    for (uint8_t i = 0; i < N; i++)
      if (partner_[i] == 255) return i + 1;  // symbol used once
    configured_ = true;
    return 0;
  }

  void setDifficulty(int d) {
    static const Level levels[3] = {
        {700, 300, 6, 3},  // 1 easy
        {550, 220, 8, 4},  // 2 normal
        {430, 170, 10, 5}, // 3 hard
    };
    level_ = levels[d < 1 ? 0 : d > 3 ? 2 : d - 1];
  }

  void reset() {
    phase_ = Phase::Idle;
    round_ = total_ = idx_ = 0;
    flashUntil_ = 0;
    events_.clear();
  }

  bool running() const { return phase_ != Phase::Idle && phase_ != Phase::Done; }

  void start(bool shortMode, uint32_t seed, uint32_t now) {
    if (running() || !configured_) return;
    rng_.seed(seed);
    total_ = shortMode ? level_.roundsShort : level_.roundsFull;
    if (total_ > MAX_ROUNDS) total_ = MAX_ROUNDS;
    seq_[0] = (uint8_t)rng_.below(N);
    for (uint8_t i = 1; i < total_; i++) {
      uint8_t x;
      do x = (uint8_t)rng_.below(N);
      while (x == seq_[i - 1]);
      seq_[i] = x;
    }
    round_ = 1;
    idx_ = 0;
    events_.push(Ev::Progress, 0, total_);
    enter(Phase::LeadIn, now);
  }

  void forceSolve(uint32_t now) {
    if (running() && phase_ != Phase::SolvedAnim) solve(now);
  }

  // Call with each debounced press edge.
  void press(uint8_t b, uint32_t now) {
    if (b >= N) return;
    if (phase_ != Phase::Input) return;  // presses during playback/pauses are ignored
    lastPress_ = now;
    flashBtn_ = b;
    flashUntil_ = now + FLASH_MS;
    if (b == partner_[seq_[idx_]]) {
      if (++idx_ >= round_) {
        events_.push(Ev::Progress, round_, total_);
        if (round_ >= total_) {
          solve(now);
        } else {
          round_++;
          enter(Phase::RoundOk, now);
        }
      }
    } else {
      events_.push(Ev::Strike, WrongButton, b);
      enter(Phase::Error, now);
    }
  }

  void update(uint32_t now) {
    uint32_t el = now - since_;
    switch (phase_) {
      case Phase::LeadIn:
        if (el >= LEADIN_MS) enter(Phase::Showing, now);
        break;
      case Phase::Showing:
        if (el >= (uint32_t)round_ * stepMs()) {
          idx_ = 0;
          lastPress_ = now;
          enter(Phase::Input, now);
        }
        break;
      case Phase::Input:
        if ((uint32_t)(now - lastPress_) >= INPUT_TIMEOUT_MS) enter(Phase::LeadIn, now);  // replay
        break;
      case Phase::RoundOk:
        if (el >= ROUND_OK_MS) enter(Phase::Showing, now);
        break;
      case Phase::Error:
        if (el >= ERROR_MS) enter(Phase::LeadIn, now);
        break;
      case Phase::SolvedAnim:
        if (el >= SOLVED_MS) enter(Phase::Done, now);
        break;
      default:
        break;
    }
  }

  // Lamp bitmask (bit i = button i) for this instant.
  uint32_t lamps(uint32_t now) const {
    uint32_t el = now - since_;
    switch (phase_) {
      case Phase::Showing: {
        uint32_t step = el / stepMs();
        if (step < round_ && el % stepMs() < level_.onMs) return 1UL << seq_[step];
        return 0;
      }
      case Phase::Input:
      case Phase::RoundOk:
        return (int32_t)(flashUntil_ - now) > 0 ? 1UL << flashBtn_ : 0;
      case Phase::Error:
        return (el / 150) % 2 == 0 && el < 900 ? ALL : 0;
      case Phase::SolvedAnim: {
        if (el < 1200) return 1UL << ((el / 50) % N);  // chase
        return (el / 200) % 2 == 0 ? ALL : 0;          // then flash
      }
      default:
        return 0;
    }
  }

  EventQueue<16>& events() { return events_; }
  Phase phase() const { return phase_; }
  uint8_t round() const { return round_; }
  uint8_t total() const { return total_; }
  uint8_t partner(uint8_t b) const { return partner_[b]; }
  uint8_t step(uint8_t i) const { return seq_[i]; }
  const Level& level() const { return level_; }
  uint32_t stepMs() const { return (uint32_t)level_.onMs + level_.gapMs; }

 private:
  void enter(Phase p, uint32_t now) {
    phase_ = p;
    since_ = now;
  }
  void solve(uint32_t now) {
    events_.push(Ev::Solved);
    enter(Phase::SolvedAnim, now);
  }

  Level level_ = {550, 220, 8, 4};
  Phase phase_ = Phase::Idle;
  bool configured_ = false;
  uint8_t partner_[N];
  uint8_t seq_[MAX_ROUNDS] = {};
  uint8_t round_ = 0, total_ = 0, idx_ = 0, flashBtn_ = 0;
  uint32_t since_ = 0, lastPress_ = 0, flashUntil_ = 0;
  Rng rng_;
  EventQueue<16> events_;
};

}  // namespace td
