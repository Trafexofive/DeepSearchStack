# Builds the `dss` terminal client into ../bin with the compiler on this machine.
# `make client` in the folder above does it in a container.
CXX ?= g++
CXXFLAGS ?= -O2
FLAGS := -std=c++17 -Wall -Wextra -Wpedantic -pthread -Isrc -Ibuild/inkcell/include
STATIC ?= -static-libstdc++ -static-libgcc

# The terminal library, at a fixed commit. A local clone works too: INKCELL_REPO=~/src/inkcell
INKCELL_REPO ?= https://github.com/Trafexofive/inkcell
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

fetch: build/inkcell.ready

test: build/test
	build/test

.PHONY: all fetch test
