# Build each module sketch natively against the Arduino mock (compile check + bench runs).
CXX ?= g++
CXXFLAGS ?= -std=c++14 -Wall -Wextra -Werror -O1 -g
LIB = ../../libraries/TeamDefuse/src
MODULES = simon lightboard wires numpad
DEPS = mock.cpp Arduino.h Wire.h SPI.h WDT.h $(wildcard $(LIB)/*.h $(LIB)/*/*.h)

all: $(MODULES:%=%_native)

define native_rule
$(1)_native: ../../$(1)/$(1).ino ../../$(1)/config.h $(DEPS)
	$$(CXX) $$(CXXFLAGS) -I. -I$(LIB) -I../../$(1) -include Arduino.h -x c++ ../../$(1)/$(1).ino -x c++ mock.cpp -o $$@
endef
$(foreach m,$(MODULES),$(eval $(call native_rule,$(m))))

clean:
	$(RM) $(MODULES:%=%_native)
.PHONY: all clean
