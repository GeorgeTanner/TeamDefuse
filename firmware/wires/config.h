// Cut-the-wire finale module – board configuration. Edit to match the build.
#pragma once
#include <stdint.h>

#define MODULE_ID  "WIRES"
#define FW_VERSION "1.0"
#define TD_USE_WDT 1

// ------------------------------------------------------------------------------- pins
// 3 x MCP23017 = 48 channels. Each wire runs from an input (pull-up) to GND:
// intact = LOW, cut = HIGH.
const uint8_t MCP_ADDRS[3] = {0x20, 0x21, 0x22};
// Cutting can make a wire bounce/touch for a while: require a long stable time.
const uint16_t DEBOUNCE_MS = 80;

// Optional: solenoid lock on the wire panel cover, released on ENABLE (finale).
// -1 = no lock fitted.
const int8_t   PIN_COVER_LOCK  = -1;
const bool     COVER_LOCK_ACTIVE_HIGH = true;   // energised = UNlocked

// ----------------------------------------------------------------------------- wiring
// Number of wires actually fitted (channels 0 .. WIRES_FITTED-1). Unused channels ignored.
const uint8_t WIRES_FITTED = 32;
// WIRE_INPUT[w] = expander input bit (chip * 16 + pin) for wire w. Identity by default.
const uint8_t WIRE_INPUT[48] = {
     0,  1,  2,  3,  4,  5,  6,  7,  8,  9, 10, 11, 12, 13, 14, 15,
    16, 17, 18, 19, 20, 21, 22, 23, 24, 25, 26, 27, 28, 29, 30, 31,
    32, 33, 34, 35, 36, 37, 38, 39, 40, 41, 42, 43, 44, 45, 46, 47,
};

// ------------------------------------------------------------------------------ rules
// Wires (0-based channel numbers) that must be cut. DIFF:1..3 from the Q picks the rule.
// PLACEHOLDERS: set these to match the instructions printed on the cartridges.
const uint8_t RULE_EASY[]   = {3, 7, 12};
const uint8_t RULE_NORMAL[] = {5, 11, 18, 2};
const uint8_t RULE_HARD[]   = {1, 9, 14, 22, 27, 30};

struct Rule {
  const uint8_t* wires;
  uint8_t len;
  bool ordered;   // true: cutting a listed wire out of turn is a strike
};
const Rule RULES[3] = {
    {RULE_EASY, sizeof RULE_EASY, false},
    {RULE_NORMAL, sizeof RULE_NORMAL, true},
    {RULE_HARD, sizeof RULE_HARD, true},
};
