// Simon Says module – board configuration. Edit to match the KiCad schematic.
#pragma once
#include <stdint.h>

#define MODULE_ID  "SIMON"
#define FW_VERSION "1.0"
#define TD_USE_WDT 1             // hardware watchdog (Renesas WDT library), 2 s

// ------------------------------------------------------------------------------- pins
// Matches the Simon Says wiring guide rev E: four identical group boards, chained
//   Nano R4 -> board 1 -> board 2 -> board 3 -> board 4
// Each board = one MCP23017 (switches) + one TPIC6B595 (button LEDs).
// TPIC6B595 chain, sent in software (not hardware SPI): SER IN = D13, SRCK = D2, RCK = D3.
// Board 1 is the first chip in the chain (chip 0 = board 1). G is tied to 0 V on every
// board, so no OE pin.
const uint8_t PIN_LAMP_DATA  = 13;   // SER IN -> board 1 "DATA in" (also the onboard LED)
const uint8_t PIN_LAMP_CLOCK = 2;    // SRCK   -> board 1 "CLK in"
const uint8_t PIN_LAMP_LATCH = 3;    // RCK    -> board 1 "LAT in"
const int8_t  PIN_LAMP_OE    = -1;   // G tied to 0 V on the boards (no dimming)
const uint8_t LAMP_CHIPS     = 4;    // one per board
const uint8_t LAMP_BRIGHTNESS = 255; // unused while PIN_LAMP_OE = -1

// MCP23017 switch inputs (I2C on A4/A5): board 1..4 = 0x20..0x23 (address links A0/A1).
// Only port A is used: GPA0..GPA5 = switches a..f (LOW = pressed).
#define MCP_COUNT 4
const uint8_t MCP_ADDRS[MCP_COUNT] = {0x20, 0x21, 0x22, 0x23};
const uint16_t DEBOUNCE_MS = 25;

// ----------------------------------------------------------------------------- wiring
// Button i (0..23): group g = i / 6 (board g+1), letter = i % 6 (0 = a ... 5 = f).
// BUTTON_INPUT[i] = expander input bit (chip * 16 + pin; GPA0..7 = 0..7, GPB0..7 = 8..15).
// Letter k is on GPAk of its board's MCP.
const uint8_t BUTTON_INPUT[24] = {
     0,  1,  2,  3,  4,  5,   // group 0 (board 1): 0x20 GPA0..5 = a..f
    16, 17, 18, 19, 20, 21,   // group 1 (board 2): 0x21 GPA0..5
    32, 33, 34, 35, 36, 37,   // group 2 (board 3): 0x22 GPA0..5
    48, 49, 50, 51, 52, 53,   // group 3 (board 4): 0x23 GPA0..5
};
// BUTTON_LAMP[i] = TPIC6B595 output bit (chip * 8 + drain) for button i's LED.
// The drains are NOT in letter order (connector pin order on the board):
//   a = DRAIN3, b = DRAIN2, c = DRAIN1, d = DRAIN0, e = DRAIN4, f = DRAIN5
const uint8_t BUTTON_LAMP[24] = {
     3,  2,  1,  0,  4,  5,   // group 0 (board 1, chip 0)
    11, 10,  9,  8, 12, 13,   // group 1 (board 2, chip 1)
    19, 18, 17, 16, 20, 21,   // group 2 (board 3, chip 2)
    27, 26, 25, 24, 28, 29,   // group 3 (board 4, chip 3)
};

// ---------------------------------------------------------------------------- symbols
// Symbol (0..11) printed on each button. Every symbol must appear exactly twice, on two
// DIFFERENT groups: when a button lights, the player holding the other copy presses it.
// The firmware refuses to run (STATE:FAULT) if this table breaks that rule.
// Name your 12 symbols here for the build sheet:
//   0 TRIANGLE  1 CIRCLE  2 SQUARE  3 CROSS   4 STAR    5 MOON
//   6 SUN       7 WAVE    8 BOLT    9 EYE    10 SKULL  11 KEY
const uint8_t SYMBOL_OF[24] = {
    0, 1, 2, 3,  4,  5,   // group 0
    6, 7, 8, 9, 10, 11,   // group 1
    7, 0, 9, 2, 11,  4,   // group 2
    1, 6, 3, 8,  5, 10,   // group 3
};
