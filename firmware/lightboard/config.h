// Lightboard module – board configuration. Edit to match the KiCad schematic.
#pragma once
#include <stdint.h>

#define MODULE_ID  "LIGHTBOARD"
#define FW_VERSION "1.0"
#define TD_USE_WDT 1

// ------------------------------------------------------------------------------- pins
// 7 x TPIC6B595 (56 lamp drains, 12 V AD16 lamps): SER IN = D11, SRCK = D13. TPIC1 (lamp row 1)
// is first in the chain. Board: Lightboard stripboard rev A (10 k pull-up on OE).
const uint8_t PIN_LAMP_LATCH = 10;
const int8_t  PIN_LAMP_OE    = 9;
const uint8_t LAMP_CHIPS     = 7;
const uint8_t LAMP_BRIGHTNESS = 255;

// 3 x MCP23017 for the 42 toggles (A0..A2 strapped 000, 001, 010)
const uint8_t MCP_ADDRS[3] = {0x20, 0x21, 0x22};
const uint16_t DEBOUNCE_MS = 30;

// Cartridge ejector solenoid (logic-level MOSFET), fired by CMD:EJECT from the Q
const int8_t   PIN_EJECT      = 6;
const uint16_t EJECT_PULSE_MS = 400;

// Seven-segment display for the radio passcode (typed on the Uno Q's numpad; the Q sends
// what to show with CMD:SEG / CMD:SEGBLINK). Pick the driver chip on your module:
//   SEG_MAX7219  red 8-digit "MAX7219" module: DIN, CLK, CS (any pins, bit-banged)
//   SEG_TM1637   4/6-digit "TM1637" module: CLK, DIO
//   SEG_NONE     no display on this board
#define SEG_NONE    0
#define SEG_MAX7219 1
#define SEG_TM1637  2
#define SEG_DRIVER  SEG_TM1637

const uint8_t PIN_SEG_DIN = 2;    // TM1637 DIO   | MAX7219 DIN
const uint8_t PIN_SEG_CLK = 3;    // TM1637 CLK   | MAX7219 CLK
const uint8_t PIN_SEG_CS  = 4;    // MAX7219 CS/LOAD only (unused for TM1637)
const uint8_t SEG_DIGITS  = 6;    // digits on the module (TM1637 up to 6, MAX7219 up to 8).
                                  // The 5-digit passcode needs the 6-digit TM1637 module.
const bool    SEG_RIGHT_ALIGN = true;   // short text sits at the right end, like a safe
const uint8_t SEG_BRIGHTNESS  = 5;      // TM1637 0..7, MAX7219 0..15
// SEG_DIGIT_MAP[position] = the chip's digit number for that position, positions counted
// left to right. The common 6-digit TM1637 module is wired {2,1,0,5,4,3}; some are
// {0,1,2,3,4,5}; 4-digit ones {0,1,2,3}. 8-digit MAX7219 modules: {7,6,5,4,3,2,1,0}.
// CMD:SEGTEST lights each position in turn (left to right) so you can check the order:
// if the "8." doesn't walk left to right, fix this table.
const uint8_t SEG_DIGIT_MAP[8] = {2, 1, 0, 5, 4, 3, 6, 7};

// ----------------------------------------------------------------------------- wiring
// Lamp index = row * 8 + col (row 0 = top, col 0 = left).  LAMP_OUTPUT[i] = TPIC bit.
const uint8_t LAMP_OUTPUT[56] = {
     0,  1,  2,  3,  4,  5,  6,  7,
     8,  9, 10, 11, 12, 13, 14, 15,
    16, 17, 18, 19, 20, 21, 22, 23,
    24, 25, 26, 27, 28, 29, 30, 31,
    32, 33, 34, 35, 36, 37, 38, 39,
    40, 41, 42, 43, 44, 45, 46, 47,
    48, 49, 50, 51, 52, 53, 54, 55,
};
// Toggle index = y * 7 + x: the switch between lamps (x, y), (x+1, y), (x, y+1), (x+1, y+1).
// TOGGLE_INPUT[t] = expander input bit (chip * 16 + pin; GPA0..7 = 0..7, GPB0..7 = 8..15).
// Wiring (Lightboard stripboard rev A): toggle row 1 = MCP 0x20 port A, row 2 = 0x20 port B,
// rows 3/4 = 0x21 A/B, rows 5/6 = 0x22 A/B; toggle 1 (left) = GPx0 ... toggle 7 = GPx6.
const uint8_t TOGGLE_INPUT[42] = {
     0,  1,  2,  3,  4,  5,  6,   // row 1: 0x20 GPA0-6
     8,  9, 10, 11, 12, 13, 14,   // row 2: 0x20 GPB0-6
    16, 17, 18, 19, 20, 21, 22,   // row 3: 0x21 GPA0-6
    24, 25, 26, 27, 28, 29, 30,   // row 4: 0x21 GPB0-6
    32, 33, 34, 35, 36, 37, 38,   // row 5: 0x22 GPA0-6
    40, 41, 42, 43, 44, 45, 46,   // row 6: 0x22 GPB0-6
};

// ---------------------------------------------------------------------------- puzzles
// A puzzle = the set of toggles the players must flip (relative to wherever the switches
// are when the game starts). Always solvable, and that set is the only solution.
// Match these to the physical clue stickers. DIFF:1..3 from the Q picks the row.
#define T(x, y) (1ULL << ((y) * 7 + (x)))
const uint64_t PUZZLES[3] = {
    /* 1 easy   */ T(1, 1) | T(5, 2) | T(3, 4),
    /* 2 normal */ T(0, 0) | T(2, 1) | T(4, 3) | T(6, 2) | T(1, 5),
    /* 3 hard   */ T(1, 0) | T(3, 1) | T(5, 1) | T(0, 3) | T(2, 3) | T(6, 4) | T(4, 5) | T(2, 5),
};
#undef T

// Lamps the players are aiming for (bit = row * 8 + col). 0 = all lamps off.
const uint64_t TARGET_PATTERN = 0;

// true: ignore PUZZLES and generate a random puzzle with this many toggles per DIFF
// (only sensible if the clues don't depend on a specific puzzle).
const bool    RANDOM_PUZZLE = false;
const uint8_t RANDOM_TOGGLES[3] = {3, 5, 8};
