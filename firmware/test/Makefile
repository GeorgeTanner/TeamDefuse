# Laptop tests for module firmware logic:  make
CXX ?= g++
CXXFLAGS ?= -std=c++14 -Wall -Wextra -Werror -O1 -g -fsanitize=address,undefined
INC = -I../libraries/TeamDefuse/src

test: test_main
	./test_main

test_main: test_main.cpp $(wildcard ../libraries/TeamDefuse/src/td_core/*.h)
	$(CXX) $(CXXFLAGS) $(INC) -o $@ test_main.cpp

clean:
	rm -f test_main
.PHONY: test clean
