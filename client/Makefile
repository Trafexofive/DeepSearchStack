# Builds the `dss` terminal client into ../bin. `make container` needs only docker,
# `make` uses the compiler on this machine.
CXX ?= g++
CXXFLAGS ?= -O2
FLAGS := -std=c++17 -Wall -Wextra -Wpedantic -pthread -Isrc -Ibuild/inkcell/include
STATIC ?= -static-libstdc++ -static-libgcc

# The terminal library, at a fixed commit.
INKCELL_REPO := https://github.com/Trafexofive/inkcell
INKCELL_AT := e14aaf815da7feb9fca233edee0aad03635da4ee

SRC := main cli screen draw
OBJ := $(SRC:%=build/%.o)
LIB := build/terminal_posix.o build/key.o
HEAD := $(wildcard src/*.hpp) build/inkcell.ready

all: ../bin/dss

../bin/dss: $(OBJ) $(LIB)
	@mkdir -p ../bin
	$(CXX) $(FLAGS) $(STATIC) -o $@ $^

build/inkcell.ready: Makefile
	@mkdir -p build
	test -d build/inkcell/.git || git clone -q $(INKCELL_REPO) build/inkcell
	git -C build/inkcell fetch -q origin && git -C build/inkcell checkout -q $(INKCELL_AT)
	@touch $@

build/%.o: src/%.cpp $(HEAD)
	$(CXX) $(FLAGS) $(CXXFLAGS) -c -o $@ $<
build/test.o: tests/test.cpp $(HEAD)
	$(CXX) $(FLAGS) $(CXXFLAGS) -c -o $@ $<
$(LIB): build/%.o: build/inkcell.ready
	$(CXX) $(FLAGS) $(CXXFLAGS) -c -o $@ build/inkcell/src/$*.cpp
build/test: build/test.o build/screen.o build/draw.o $(LIB)
	$(CXX) $(FLAGS) -o $@ $^

test: build/test
	build/test

container:
	docker build -q -o ../bin .
	@echo "bin/dss is ready"

.PHONY: all test container
