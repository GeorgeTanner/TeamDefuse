#pragma once
struct MockWDT { bool begin(unsigned) { return true; } void refresh() {} };
static MockWDT WDT;
