// Simon Says module – board configuration. Edit to match the KiCad schematic.
#pragma once
#include <stdint.h>

#define MODULE_ID  "SIMON"
#define FW_VERSION "1.0"
#define TD_USE_WDT 1             // hardware watchdog (Renesas WDT library), 2 s

// ------------------------------------------------------------------------------- pins
// TPIC6B595 chain (3 chips = 24 lamp drains): SER IN = D11 (COPI), SRCK = D13 (SCK)
const uint8_t PIN_LAMP_LATCH = 10;   // RCK
const int8_t  PIN_LAMP_OE    = 9;    // G (PWM, active low). -1 if tied to GND.
const uint8_t LAMP_CHIPS     = 3;
const uint8_t LAMP_BRIGHTNESS = 255; // 0..255 via G PWM

// MCP23017 switch inputs (I2C on A4/A5). Port A of chip 0 = group 0, port B = group 1, ...
const uint8_t MCP_ADDRS[2] = {0x20, 0x21};
const uint16_t DEBOUNCE_MS = 25;

// ----------------------------------------------------------------------------- wiring
// Button i (0..23) belongs to group i / 6 (one Molex Micro-Fit connector per group).
// BUTTON_INPUT[i] = expander input bit (chip * 16 + pin; GPA0..7 = 0..7, GPB0..7 = 8..15).
// Default: group g uses pins 0..5 of one port (GPA of chip 0 = group 0, GPB = group 1, ...).
const uint8_t BUTTON_INPUT[24] = {
     0,  1,  2,  3,  4,  5,   // group 0: chip 0x20 GPA0..5
     8,  9, 10, 11, 12, 13,   // group 1: chip 0x20 GPB0..5
    16, 17, 18, 19, 20, 21,   // group 2: chip 0x21 GPA0..5
    24, 25, 26, 27, 28, 29,   // group 3: chip 0x21 GPB0..5
};
// BUTTON_LAMP[i] = TPIC6B595 output bit (chip * 8 + drain) for button i's lamp.
const uint8_t BUTTON_LAMP[24] = {
     0,  1,  2,  3,  4,  5,
     6,  7,  8,  9, 10, 11,
    12, 13, 14, 15, 16, 17,
    18, 19, 20, 21, 22, 23,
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
