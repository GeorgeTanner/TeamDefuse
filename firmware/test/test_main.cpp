// Laptop unit tests for the module firmware logic (no Arduino needed).
//   cd firmware/test && make
#include <cstdio>
#include <string>
#include <vector>

#include "td_core/Core.h"
#include "td_core/LightboardLogic.h"
#include "td_core/Keypad.h"
#include "td_core/Link.h"
#include "td_core/SevenSeg.h"
#include "td_core/SimonLogic.h"
#include "td_core/WiresLogic.h"

using namespace td;

static int g_fail = 0, g_checks = 0;
#define CHECK(cond)                                                     \
  do {                                                                  \
    g_checks++;                                                         \
    if (!(cond)) {                                                      \
      g_fail++;                                                         \
      std::printf("  FAIL %s:%d  %s\n", __FILE__, __LINE__, #cond);     \
    }                                                                   \
  } while (0)
#define TEST(name) static void name()
#define RUN(name)                      \
  do {                                 \
    std::printf("%s\n", #name);        \
    name();                            \
  } while (0)

// Drain an event queue into a readable list like "PROG:3:8", "STRIKE:1:5", "SOLVED".
template <class Q>
static std::vector<std::string> drain(Q& q) {
  std::vector<std::string> out;
  Event e;
  char buf[48];
  while (q.pop(e)) {
    switch (e.type) {
      case Ev::Progress: std::snprintf(buf, sizeof buf, "PROG:%d:%d", e.a, e.b); break;
      case Ev::Strike: std::snprintf(buf, sizeof buf, "STRIKE:%s:%d", strikeName(e.a), e.b); break;
      case Ev::Solved: std::snprintf(buf, sizeof buf, "SOLVED"); break;
      case Ev::Cut: std::snprintf(buf, sizeof buf, "CUT:%d", e.a); break;
      case Ev::Fault: std::snprintf(buf, sizeof buf, "FAULT:%d", e.a); break;
      case Ev::Probe: std::snprintf(buf, sizeof buf, "PROBE:%d", e.a); break;
      case Ev::ProbeDone: std::snprintf(buf, sizeof buf, "PROBE_DONE"); break;
    }
    out.push_back(buf);
  }
  return out;
}
static bool has(const std::vector<std::string>& v, const std::string& s) {
  for (auto& x : v)
    if (x == s) return true;
  return false;
}

// ================================================================================ link
struct FakeIO : LinkIO {
  std::string in, out;
  bool listening = true;
  int read() override {
    if (in.empty()) return -1;
    char c = in[0];
    in.erase(0, 1);
    return (unsigned char)c;
  }
  int availableForWrite() override { return listening ? 256 : 0; }
  void write(const char* s, size_t n) override { out.append(s, n); }
  std::vector<std::string> lines() {
    std::vector<std::string> v;
    size_t p;
    while ((p = out.find('\n')) != std::string::npos) {
      v.push_back(out.substr(0, p));
      out.erase(0, p + 1);
    }
    return v;
  }
};

struct RecHandler : LinkHandler {
  std::vector<std::string> calls;
  void onArm() override { calls.push_back("arm"); }
  void onEnable() override { calls.push_back("enable"); }
  void onDisable() override { calls.push_back("disable"); }
  void onDifficulty(int d) override { calls.push_back("diff" + std::to_string(d)); }
  void onCommand(const char* n, const char* a) override { calls.push_back(std::string("cmd ") + n + " " + a); }
  void onHostLost() override { calls.push_back("lost"); }
  void onHostBack() override { calls.push_back("back"); }
};

TEST(test_line_parser) {
  LineParser p;
  const char* s = "cmd:START:FULL\r\n";
  int ready = 0;
  for (const char* c = s; *c; c++)
    if (p.feed(*c)) {
      ready++;
      CHECK(p.is("CMD"));
      CHECK(std::string(p.arg(0)) == "START");
      CHECK(std::string(p.arg(1)) == "FULL");
      CHECK(std::string(p.arg(2)) == "");
    }
  CHECK(ready == 1);
  std::string junk(100, 'X');  // over-long line is discarded, next line still works
  for (char c : junk + "\nWHO\n") ready += p.feed(c);
  CHECK(ready == 2 && p.is("WHO"));
  for (char c : std::string("A\x01" "B\nHB\n")) ready += p.feed(c);  // non-printable dropped
  CHECK(ready == 3 && p.is("HB"));
}

TEST(test_link_handshake_and_states) {
  FakeIO io;
  RecHandler h;
  Link link("SIMON", "1.0");
  link.begin(io, h, 0);
  auto l = io.lines();
  CHECK(l.size() == 2 && l[0] == "ID:SIMON:1.0" && l[1] == "STATE:IDLE");

  io.in = "WHO\nDIFF:3\nARM\nENABLE\nCMD:START:SHORT\n";
  link.poll(10);
  l = io.lines();
  CHECK(has(l, "ID:SIMON:1.0"));
  CHECK(has(l, "STATE:ARMED") && has(l, "STATE:ACTIVE"));
  CHECK(link.enabled() && link.difficulty() == 3);
  CHECK(h.calls == (std::vector<std::string>{"diff3", "arm", "enable", "cmd START SHORT"}));

  link.lamps(0x80000000000001ULL);
  CHECK(io.lines() == (std::vector<std::string>{"LAMPS:80000000000001"}));
  link.lamps(0xABCDEF12345678ULL);
  CHECK(io.lines() == (std::vector<std::string>{"LAMPS:ABCDEF12345678"}));
  link.solved();
  l = io.lines();
  CHECK(l == (std::vector<std::string>{"SOLVED", "STATE:SOLVED"}));
  io.in = "DISABLE\nENABLE\n";
  link.poll(20);
  CHECK(link.state() == ModState::Solved);  // solved survives disable/enable
  link.restart();
  CHECK(link.state() == ModState::Active);
}

TEST(test_link_heartbeat_fault_and_host_loss) {
  FakeIO io;
  RecHandler h;
  Link link("WIRES", "1.0");
  link.begin(io, h, 0);
  io.lines();
  link.poll(600);
  CHECK(io.lines() == std::vector<std::string>{"HB"});
  link.setFault(true);
  CHECK(io.lines() == std::vector<std::string>{"STATE:FAULT"});
  io.in = "HB\n";
  link.poll(700);
  link.poll(700 + Link::HOST_TIMEOUT_MS + 1);
  CHECK(link.hostLost() && h.calls.back() == "lost");
  io.in = "HB\n";
  link.poll(9000);
  CHECK(!link.hostLost() && h.calls.back() == "back");
  io.listening = false;  // host gone: nothing blocks, lines are dropped
  link.strike("WRONG_WIRE", 4);
  CHECK(link.dropped() == 1);
}

// =============================================================================== simon
static const uint8_t SYMBOLS[24] = {
    0, 1, 2, 3, 4,  5,   // group 0
    6, 7, 8, 9, 10, 11,  // group 1
    7, 0, 9, 2, 11, 4,   // group 2
    1, 6, 3, 8, 5,  10,  // group 3
};

static void run_until(SimonLogic& s, SimonLogic::Phase p, uint32_t& now, uint32_t limit = 60000) {
  for (uint32_t i = 0; i < limit && s.phase() != p; i += 10) {
    now += 10;
    s.update(now);
  }
}

TEST(test_simon_symbol_table_validation) {
  SimonLogic s;
  CHECK(s.configure(SYMBOLS) == 0);
  for (uint8_t i = 0; i < 24; i++) {
    CHECK(s.partner(s.partner(i)) == i);
    CHECK(s.partner(i) / 6 != i / 6);  // always on another panel
  }
  uint8_t bad[24];
  memcpy(bad, SYMBOLS, 24);
  bad[1] = 0;  // symbol 0 now on buttons 0 and 1 (same group) and 13
  CHECK(s.configure(bad) != 0);
  memcpy(bad, SYMBOLS, 24);
  bad[23] = 12;  // out of range
  CHECK(s.configure(bad) == 24);
}

TEST(test_simon_full_run_solves) {
  SimonLogic s;
  s.configure(SYMBOLS);
  s.setDifficulty(1);
  uint32_t now = 1000;
  s.start(false, 1234, now);
  CHECK(s.total() == 6);
  CHECK(drain(s.events()) == std::vector<std::string>{"PROG:0:6"});
  bool sawLamp = false;
  for (uint8_t r = 1; r <= s.total(); r++) {
    run_until(s, SimonLogic::Phase::Showing, now);
    if (r == 1) {  // first step (never a DNP step) is lit early in Showing
      sawLamp = s.step(0) != SimonLogic::DNP && s.lamps(now + 10) == (1UL << s.step(0));
    }
    run_until(s, SimonLogic::Phase::Input, now);
    for (uint8_t i = 0; i < r; i++) {
      s.press(s.expected(s.step(i)), now);
      now += 150;
    }
  }
  CHECK(sawLamp);
  auto ev = drain(s.events());
  CHECK(has(ev, "PROG:6:6") && has(ev, "SOLVED"));
  CHECK(s.phase() == SimonLogic::Phase::SolvedAnim);
  run_until(s, SimonLogic::Phase::Done, now);
  CHECK(!s.running());
}

TEST(test_simon_pressing_lit_button_is_a_strike) {
  SimonLogic s;
  s.configure(SYMBOLS);
  uint32_t now = 0;
  s.start(true, 99, now);
  drain(s.events());
  run_until(s, SimonLogic::Phase::Input, now);
  s.press(s.step(0), now);  // the lit button itself, not its partner
  auto ev = drain(s.events());
  CHECK(ev.size() == 1 && ev[0].rfind("STRIKE:WRONG_BUTTON", 0) == 0);
  CHECK(s.phase() == SimonLogic::Phase::Error);
  CHECK(s.lamps(now + 10) == SimonLogic::ALL);  // error flash on every panel
  run_until(s, SimonLogic::Phase::Input, now);  // replays the same round
  CHECK(s.round() == 1);
  s.press(s.partner(s.step(0)), now);
  CHECK(drain(s.events()) == std::vector<std::string>{"PROG:1:4"});
}

TEST(test_simon_do_not_push_steps) {
  SimonLogic s;
  s.configure(SYMBOLS);
  s.setDifficulty(3);
  uint32_t now = 0;
  s.start(false, 4242, now);
  int dnp = -1, count = 0;
  for (uint8_t i = 0; i < s.total(); i++)
    if (s.step(i) == SimonLogic::DNP) {
      if (dnp < 0) dnp = i;
      count++;
      CHECK(i > 0 && s.step(i - 1) != SimonLogic::DNP);
    }
  CHECK(count == 2);  // hard full run: two DO NOT PUSH steps
  drain(s.events());
  // Play correctly up to the round that first contains the DNP step.
  for (uint8_t r = 1; r <= dnp + 1; r++) {
    run_until(s, SimonLogic::Phase::Showing, now);
    if (r == dnp + 1) {  // the DNP step lights every lamp, steadily
      uint32_t t = now + dnp * s.stepMs() + 10;
      CHECK(s.lamps(t) == SimonLogic::ALL && s.lamps(t + 200) == SimonLogic::ALL);
    }
    run_until(s, SimonLogic::Phase::Input, now);
    for (uint8_t i = 0; i < r; i++) {
      if (r == dnp + 1 && i == dnp) {
        s.press(s.partner(0), now);  // a button instead of DO NOT PUSH: strike
        CHECK(s.phase() == SimonLogic::Phase::Error);
        break;
      }
      s.press(s.expected(s.step(i)), now);
      now += 150;
    }
  }
  auto ev = drain(s.events());
  CHECK(has(ev, "STRIKE:WRONG_BUTTON:" + std::to_string(s.partner(0))));
  run_until(s, SimonLogic::Phase::Input, now);  // round replays; now answer properly
  for (uint8_t i = 0; i <= dnp; i++) {
    s.press(s.expected(s.step(i)), now);
    now += 150;
  }
  ev = drain(s.events());
  CHECK(has(ev, "PROG:" + std::to_string(dnp + 1) + ":10"));
  // DO NOT PUSH on a normal step is a strike
  run_until(s, SimonLogic::Phase::Input, now);
  s.press(SimonLogic::DNP, now);
  CHECK(has(drain(s.events()), "STRIKE:WRONG_BUTTON:24"));
}

TEST(test_simon_presses_ignored_during_playback_and_timeout_replays) {
  SimonLogic s;
  s.configure(SYMBOLS);
  uint32_t now = 0;
  s.start(false, 5, now);
  drain(s.events());
  run_until(s, SimonLogic::Phase::Showing, now);
  s.press(s.partner(s.step(0)), now);  // during playback: ignored
  CHECK(s.events().size() == 0);
  run_until(s, SimonLogic::Phase::Input, now);
  now += SimonLogic::INPUT_TIMEOUT_MS + 10;
  s.update(now);
  CHECK(s.phase() == SimonLogic::Phase::LeadIn);  // replay, no strike
  CHECK(s.events().size() == 0);
}

TEST(test_simon_start_ignored_while_running_and_force_solve) {
  SimonLogic s;
  s.configure(SYMBOLS);
  uint32_t now = 0;
  s.start(false, 5, now);
  uint8_t first = s.step(0);
  s.start(true, 77, now);  // repeated START (e.g. Q resync) doesn't restart
  CHECK(s.step(0) == first && s.total() == 8);
  s.forceSolve(now);
  CHECK(has(drain(s.events()), "SOLVED"));
  s.reset();
  CHECK(s.phase() == SimonLogic::Phase::Idle && s.lamps(now) == 0);
}

// ========================================================================== lightboard
TEST(test_lightboard_geometry) {
  CHECK(LightboardLogic::TOGGLES == 42 && LightboardLogic::LAMPS == 56);
  CHECK(LightboardLogic::toggleEffect(0) ==
        (LightboardLogic::lamp(0, 0) | LightboardLogic::lamp(1, 0) | LightboardLogic::lamp(0, 1) |
         LightboardLogic::lamp(1, 1)));
  CHECK(popcount64(LightboardLogic::toggleEffect(41)) == 4);
  CHECK(LightboardLogic::toggleEffect(41) & LightboardLogic::lamp(7, 6));
  // Injective: no non-empty toggle set has zero effect (checked over all single/pair sets)
  for (uint8_t a = 0; a < 42; a++)
    for (uint8_t b = a; b < 42; b++) {
      uint64_t set = bit64(a) | bit64(b);
      CHECK(LightboardLogic::effect(set) != 0);
    }
}

TEST(test_lightboard_solve_relative_to_any_switch_positions) {
  LightboardLogic lb;
  uint64_t sol = LightboardLogic::toggle(1, 1) | LightboardLogic::toggle(4, 2) | LightboardLogic::toggle(6, 5);
  lb.setPuzzle(sol, 0);
  lb.arm();
  uint64_t sw = 0x2A5A5A5A5ULL & LightboardLogic::toggleMask();  // whatever last team left
  uint32_t now = 0;
  lb.enable(sw, now);
  CHECK(lb.current() == LightboardLogic::effect(sol));
  CHECK(lb.lamps(now) == lb.current());
  drain(lb.events());
  sw ^= LightboardLogic::toggle(1, 1);
  now += 400;
  lb.update(sw, now);
  sw ^= LightboardLogic::toggle(0, 0);  // a wrong flip
  now += 400;
  lb.update(sw, now);
  CHECK(!lb.solved());
  sw ^= LightboardLogic::toggle(0, 0) ^ LightboardLogic::toggle(4, 2) ^ LightboardLogic::toggle(6, 5);
  now += 400;
  lb.update(sw, now);
  CHECK(lb.solved());
  auto ev = drain(lb.events());
  CHECK(has(ev, "PROG:56:56") && has(ev, "SOLVED"));
  CHECK(lb.lamps(now) == LightboardLogic::lampMask());  // flashing starts lit
  now += LightboardLogic::SOLVED_FLASH_MS + 1;
  lb.update(sw, now);
  CHECK(lb.phase() == LightboardLogic::Phase::Solved);
  sw ^= LightboardLogic::toggle(2, 2);  // flipping after solve changes nothing
  lb.update(sw, now + 10);
  CHECK(lb.solved() && lb.events().size() == 0);
}

TEST(test_lightboard_switches_moved_before_enable_dont_count) {
  LightboardLogic lb;
  uint64_t sol = LightboardLogic::toggle(3, 3);
  lb.setPuzzle(sol, 0);
  lb.arm();
  lb.update(sol, 0);  // flipped in standby while disabled
  CHECK(lb.lamps(0) == 0);
  lb.enable(sol, 10);  // baseline taken now
  CHECK(!lb.solved());
  lb.update(0, 15);  // flip it back while playing: solved
  CHECK(lb.solved());
}

TEST(test_lightboard_flips_during_pause_are_ignored) {
  LightboardLogic lb;
  uint64_t a = LightboardLogic::toggle(1, 1), b = LightboardLogic::toggle(5, 4);
  lb.setPuzzle(a | b, 0);
  lb.arm();
  lb.enable(0, 0);
  lb.update(a, 400);  // half solved
  uint64_t before = lb.current();
  lb.disable();       // Simon starts: board paused, lamps dark
  CHECK(lb.lamps(500) == 0);
  lb.update(a | b, 600);  // someone flips the last switch during Simon
  lb.enable(a | b, 900);  // resumed: that flip doesn't count
  CHECK(!lb.solved() && lb.current() == before);
  lb.update(a, 1300);  // flipping it back now completes the puzzle
  CHECK(lb.solved());
}

TEST(test_lightboard_progress_is_throttled) {
  LightboardLogic lb;
  lb.setPuzzle(LightboardLogic::toggle(0, 0) | LightboardLogic::toggle(5, 5), 0);
  lb.arm();
  lb.enable(0, 1000);
  drain(lb.events());
  lb.update(LightboardLogic::toggle(3, 3), 1010);  // within 300 ms of the first report
  CHECK(lb.events().size() == 0);
  lb.update(LightboardLogic::toggle(3, 3), 1400);
  CHECK(lb.events().size() == 1);
}

TEST(test_lightboard_probe_counts_and_animates) {
  typedef LightboardLogic L;
  L lb;
  // Target all off; the solution is toggle (2,1), so lamps (2,1) (3,1) (2,2) (3,2) start lit
  // (wrong) and every other lamp is right.
  lb.setPuzzle(L::toggle(2, 1), 0);
  lb.arm();
  lb.enable(0, 0);
  lb.update(0, 500);           // first progress report
  drain(lb.events());
  uint64_t board = lb.current();
  CHECK(lb.probe(7, 0, 100) == -1 && lb.probe(0, 6, 100) == -1);   // off the grid
  CHECK(!lb.probing());
  // Square (1,1) = lamps (1,1) (2,1) (1,2) (2,2): two of them right
  uint32_t t0 = 1000;
  CHECK(lb.probe(1, 1, t0) == 2);
  CHECK(drain(lb.events()) == std::vector<std::string>{"PROBE:2"});
  uint64_t sq = L::square(1, 1);
  // Clockwise chase: TL, TR, BR, BL, twice; the rest of the board is dark
  CHECK(lb.lamps(t0) == (L::lamp(1, 1)));
  CHECK(lb.lamps(t0 + 150) == (L::lamp(2, 1)));
  CHECK(lb.lamps(t0 + 300) == (L::lamp(2, 2)));
  CHECK(lb.lamps(t0 + 450) == (L::lamp(1, 2)));
  CHECK(lb.lamps(t0 + 600 + 450) == (L::lamp(1, 2)));     // second turn
  CHECK(lb.lamps(t0 + 1250) == 0);                             // gap: square dark
  // Then two flashes of all four
  CHECK(lb.lamps(t0 + 1700) == sq && lb.lamps(t0 + 2100) == 0);
  CHECK(lb.lamps(t0 + 2400) == sq && lb.lamps(t0 + 2800) == 0);
  lb.update(0, t0 + 3000);
  CHECK(lb.probing() && lb.events().size() == 0);
  lb.update(0, t0 + L::probeDuration(2));
  CHECK(!lb.probing() && drain(lb.events()) == std::vector<std::string>{"PROBE_DONE"});
  CHECK(lb.lamps(t0 + 4000) == board);

  // None right: chase, then dark for 5 s
  t0 = 10000;
  CHECK(lb.probe(2, 1, t0) == 0);
  CHECK(lb.lamps(t0 + 1300) == 0);
  CHECK(lb.lamps(t0 + 6000) == 0);
  CHECK(L::probeDuration(0) == 1200 + 500 + 5000);
  lb.update(0, t0 + L::probeDuration(0) - 1);
  CHECK(lb.probing());
  lb.update(0, t0 + L::probeDuration(0));
  CHECK(!lb.probing());
  CHECK(lb.probe(5, 4, t0 + 9000) == 4);                          // all four right
  drain(lb.events());
  lb.disable();                                                   // Simon cuts it short
  CHECK(!lb.probing() && has(drain(lb.events()), "PROBE_DONE"));
  CHECK(lb.probe(5, 4, t0 + 9100) == -1);                         // paused: can't probe
}

TEST(test_lightboard_cursor_3x3_probe_and_faults) {
  typedef LightboardLogic L;
  L lb;
  lb.setPuzzle(L::toggle(2, 1), 0);   // wrong lamps: (2,1) (3,1) (2,2) (3,2)
  lb.arm();
  lb.enable(0, 0);
  lb.update(0, 500);
  drain(lb.events());
  CHECK(lb.current() != 0);   // the board has lit (wrong) lamps, none shown while aiming or scanning
  // Cursor: the 3x3 square at (1,0) blinks; off the grid is refused
  CHECK(!lb.setCursor(6, 0, 3, 1000) && lb.cursorSize() == 0);
  CHECK(lb.setCursor(1, 0, 3, 1000));
  uint64_t sq = L::square(1, 0, 3);
  CHECK(popcount64(sq) == 9);
  // First the ripple: at 0.2 s the first ring is round the middle, corners dark
  uint64_t rp = lb.lamps(1200);
  CHECK((rp & L::lamp(3, 3)) && (rp & L::lamp(4, 3)) && !(rp & L::lamp(0, 0)) && !(rp & L::lamp(7, 6)));
  CHECK(lb.lamps(3000) & L::lamp(0, 0));          // 2 s: a ring has reached the corners
  CHECK(lb.lamps(1000 + 2400) == sq && lb.lamps(1000 + 2400 + 300) == 0);   // then only the cursor blinks
  CHECK(lb.setCursor(2, 0, 3, 3750));             // moved: shows at once, no new sweep
  CHECK(lb.lamps(3750) == L::square(2, 0, 3));
  CHECK(lb.setCursor(1, 0, 3, 3800));
  // 3x3 probe at (1,0): lamps x 1..3, y 0..2 hold the 4 wrong ones -> 5 right; clears the cursor
  uint32_t t0 = 2000;
  CHECK(lb.probe(1, 0, t0, 3) == 5 && lb.cursorSize() == 0);
  CHECK(lb.lamps(t0) == (L::lamp(1, 0)));
  CHECK(lb.lamps(t0 + 150 * 3) == (L::lamp(3, 1)));     // 4th step: right side
  CHECK(lb.lamps(t0 + 150 * 7) == (L::lamp(1, 1)));     // 8th: left middle
  uint32_t fl = t0 + 150 * 8 * 2 + 500;
  CHECK(lb.lamps(fl) == sq && lb.lamps(fl + 400) == 0);
  CHECK(L::probeDuration(5, 3) == 2400 + 500 + 5 * 700);
  lb.update(0, t0 + L::probeDuration(5, 3));
  CHECK(!lb.probing());
  drain(lb.events());
  // Faults: all four wrong lamps (fewer than 4 would show only those)
  t0 = 20000;
  CHECK(lb.faults(t0, 1234) == 4);
  CHECK(lb.faultMask() == L::effect(L::toggle(2, 1)));
  CHECK(lb.lamps(t0 + 100) == L::lampMask());                             // all lit
  CHECK(lb.lamps(t0 + 600 + 10) == 0);                 // the ripple starts dark
  uint64_t rp2 = lb.lamps(t0 + 600 + 200);              // a ring round the middle
  CHECK((rp2 & L::lamp(3, 3)) && !(rp2 & L::lamp(0, 0)));
  // Rain takes over 0.6 s before the ripple ends; drops fall from the top row
  uint32_t rain = t0 + 600 + 1800;
  CHECK(L::drop(2, 0, 0) == L::lamp(2, 0) && L::drop(2, 0, 250) == (L::lamp(2, 0) | L::lamp(2, 1) | L::lamp(2, 2)));
  CHECK(L::drop(2, 0, 2000) == 0);                                        // fallen off the bottom
  CHECK(L::drop(2, 0, 2000, 3) == L::lamp(2, 3));                         // a landing drop stays put
  uint64_t mid = 0;
  for (uint32_t t = rain; t < rain + 1500; t += 50) mid |= lb.lamps(t);
  CHECK(popcount64(mid) > 12);                                           // it really rains
  // By the end of the rain every drop has landed: only the wrong lamps are lit
  uint32_t landed = rain + 2000;
  CHECK(lb.lamps(landed - 10) == lb.faultMask() && lb.lamps(landed + 100) == lb.faultMask());
  uint32_t bl = landed + 500;
  CHECK(lb.lamps(bl) == lb.faultMask() && lb.lamps(bl + 400) == 0);       // then they blink
  CHECK(L::probeDuration(4, 0) == 600 + 1800 + 2000 + 500 + 6 * 700);
}

// =============================================================================== wires
TEST(test_wires_unordered) {
  WiresLogic w;
  w.configure(lowMask(32));
  const uint8_t rule[] = {3, 7, 12};
  CHECK(w.setRule(rule, 3, false));
  w.arm(0);
  CHECK(!w.fault());
  w.enable(0, 0);
  w.update(bit64(12), 10);
  w.update(bit64(12) | bit64(3), 20);
  w.update(bit64(12) | bit64(3) | bit64(5), 30);  // wrong wire
  w.update(bit64(12) | bit64(3), 40);             // wire 5 "touches" again: still cut
  w.update(bit64(12) | bit64(3) | bit64(5), 50);  // no second strike
  w.update(bit64(12) | bit64(3) | bit64(5) | bit64(7), 60);
  auto ev = drain(w.events());
  std::vector<std::string> want = {"CUT:12", "PROG:1:3", "CUT:3",  "PROG:2:3",
                                   "CUT:5",  "STRIKE:WRONG_WIRE:5", "CUT:7", "PROG:3:3", "SOLVED"};
  CHECK(ev == want);
}

TEST(test_wires_ordered_strike_but_still_solvable) {
  WiresLogic w;
  w.configure(lowMask(32));
  const uint8_t rule[] = {5, 11, 18};
  CHECK(w.setRule(rule, 3, true));
  w.arm(0);
  w.enable(0, 0);
  w.update(bit64(11), 10);  // too early
  w.update(bit64(11) | bit64(5), 20);
  w.update(bit64(11) | bit64(5) | bit64(18), 30);
  auto ev = drain(w.events());
  CHECK(has(ev, "STRIKE:WRONG_ORDER:11"));
  CHECK(!has(ev, "STRIKE:WRONG_ORDER:5") && !has(ev, "STRIKE:WRONG_ORDER:18"));
  CHECK(has(ev, "SOLVED"));
}

TEST(test_wires_fault_when_not_reset_and_early_cuts) {
  WiresLogic w;
  w.configure(lowMask(32));
  const uint8_t rule[] = {1, 2};
  CHECK(w.setRule(rule, 2, true));
  w.arm(bit64(1) | bit64(40));  // 40 isn't fitted: ignored
  CHECK(w.fault());
  CHECK(w.events().size() == 0);
  w.update(0, 5);  // facilitator re-clamped the segment
  CHECK(!w.fault());
  w.update(bit64(2) | bit64(9), 6);  // cut before the finale was enabled
  drain(w.events());
  w.enable(bit64(2) | bit64(9), 10);  // judged at enable, no order strike
  auto ev = drain(w.events());
  CHECK(has(ev, "FAULT:0") && has(ev, "STRIKE:WRONG_WIRE:9") && has(ev, "PROG:1:2"));
  CHECK(!has(ev, "STRIKE:WRONG_ORDER:2"));
  w.update(bit64(2) | bit64(9) | bit64(1), 20);
  CHECK(has(drain(w.events()), "SOLVED"));
}

TEST(test_wires_rule_validation) {
  WiresLogic w;
  w.configure(lowMask(30));
  const uint8_t unfitted[] = {1, 31};
  const uint8_t dup[] = {4, 4};
  CHECK(!w.setRule(unfitted, 2, false));
  CHECK(!w.setRule(dup, 2, false));
}

TEST(test_debouncer) {
  Debouncer<8> d(20);
  d.reset(0, 0);
  CHECK(d.update(0x01, 5) == 0);    // too soon
  CHECK(d.update(0x00, 10) == 0);   // bounce back
  CHECK(d.update(0x01, 12) == 0);
  CHECK(d.update(0x01, 33) == 0x01);
  CHECK(d.stable() == 0x01);
  CHECK(d.update(0x01, 60) == 0);
}

TEST(test_sevenseg_font_and_layout) {
  using namespace seg;
  CHECK(glyph('8') == (A | B | C | D | E | F | G));
  CHECK(glyph('1') == (B | C));
  CHECK(glyph('-') == G);
  CHECK(glyph(' ') == 0 && glyph('#') == 0);
  CHECK(glyph('E') == (A | D | E | F | G) && glyph('r') == (E | G));
  CHECK(toMax7219(A) == 0x40 && toMax7219(G) == 0x01 && toMax7219(DP) == 0x80);
  CHECK(toMax7219(glyph('8')) == 0x7F);

  // 6-digit display, right-aligned: "35---" fills the right five positions.
  SegText t(6, true);
  uint8_t out[8];
  t.set("35---", false, 0);
  CHECK(t.frame(0, out));
  CHECK(out[0] == 0 && out[1] == glyph('3') && out[2] == glyph('5'));
  CHECK(out[3] == G && out[4] == G && out[5] == G);
  CHECK(!t.frame(10, out));                 // unchanged picture: no rewrite needed

  SegText l(6, false);                      // left-aligned
  l.set("Err", false, 0);
  l.frame(0, out);
  CHECK(out[0] == glyph('E') && out[1] == glyph('r') && out[2] == glyph('r') && out[3] == 0);

  t.set("1.5", false, 0);                   // '.' lights the previous digit's point
  t.frame(0, out);
  CHECK(out[4] == (glyph('1') | DP) && out[5] == glyph('5'));

  t.set("1234567890", false, 0);            // too long: first six characters shown
  t.frame(0, out);
  CHECK(out[0] == glyph('1') && out[5] == glyph('6'));

  t.set("", false, 0);                      // blank
  t.frame(0, out);
  bool blank = true;
  for (int i = 0; i < 6; i++) blank &= out[i] == 0;
  CHECK(blank);
}

TEST(test_sevenseg_blink) {
  SegText t(6, true);
  uint8_t out[8];
  t.set("Err", true, 1000);
  CHECK(t.frame(1000, out) && out[3] == seg::glyph('E'));   // on first
  CHECK(!t.frame(1100, out));
  CHECK(t.frame(1260, out) && out[3] == 0);                 // off after 250 ms
  CHECK(t.frame(1510, out) && out[3] == seg::glyph('E'));   // back on
  t.set("-----", false, 1600);                              // steady again
  CHECK(t.frame(1600, out) && out[1] == seg::G);
  CHECK(!t.frame(1900, out) && out[1] == seg::G);
}

TEST(test_keypad_presses_debounce_and_hold_to_clear) {
  static const char MAP[12] = {'1', '2', '3', '4', '5', '6', '7', '8', '9', 'D', '0', 'E'};
  KeypadLogic k(MAP, 12, 20, 800);
  char w[2];
  k.update(1u << 4, 0);                 // '5' down: not yet (bounce window)
  CHECK(k.pop() == 0);
  k.update(0, 5);                       // bounce
  k.update(1u << 4, 10);
  k.update(1u << 4, 31);                // steady 21 ms
  CHECK(k.pop() == '5' && k.pop() == 0);
  k.update(1u << 4, 500);               // held: no repeat
  CHECK(k.pop() == 0);
  k.update(0, 510);
  k.update(0, 540);
  k.update(1u << 11, 600);
  k.update(1u << 11, 625);              // ENTER
  CHECK(!strcmp(KeypadLogic::word(k.pop(), w), "ENT"));
  k.update(0, 700);
  k.update(0, 730);
  k.update(1u << 9, 800);
  k.update(1u << 9, 825);               // DELETE: one delete at once...
  CHECK(!strcmp(KeypadLogic::word(k.pop(), w), "DEL") && k.pop() == 0);
  k.update(1u << 9, 1500);
  CHECK(k.pop() == 0);
  k.update(1u << 9, 1626);              // ...and CLEAR once held 800 ms
  CHECK(!strcmp(KeypadLogic::word(k.pop(), w), "CLR"));
  k.update(1u << 9, 3000);              // only once
  CHECK(k.pop() == 0);
  CHECK(!strcmp(KeypadLogic::word('7', w), "7") && KeypadLogic::word('x', w) == nullptr);
}

int main() {
  RUN(test_line_parser);
  RUN(test_link_handshake_and_states);
  RUN(test_link_heartbeat_fault_and_host_loss);
  RUN(test_simon_symbol_table_validation);
  RUN(test_simon_full_run_solves);
  RUN(test_simon_pressing_lit_button_is_a_strike);
  RUN(test_simon_do_not_push_steps);
  RUN(test_simon_presses_ignored_during_playback_and_timeout_replays);
  RUN(test_simon_start_ignored_while_running_and_force_solve);
  RUN(test_lightboard_geometry);
  RUN(test_lightboard_solve_relative_to_any_switch_positions);
  RUN(test_lightboard_switches_moved_before_enable_dont_count);
  RUN(test_lightboard_flips_during_pause_are_ignored);
  RUN(test_lightboard_progress_is_throttled);
  RUN(test_lightboard_probe_counts_and_animates);
  RUN(test_lightboard_cursor_3x3_probe_and_faults);
  RUN(test_wires_unordered);
  RUN(test_wires_ordered_strike_but_still_solvable);
  RUN(test_wires_fault_when_not_reset_and_early_cuts);
  RUN(test_wires_rule_validation);
  RUN(test_debouncer);
  RUN(test_sevenseg_font_and_layout);
  RUN(test_sevenseg_blink);
  RUN(test_keypad_presses_debounce_and_hold_to_clear);
  std::printf("\n%d checks, %d failed\n", g_checks, g_fail);
  return g_fail ? 1 : 0;
}
