# Blood 0.0.22 is expected on PATH; override with `make BLOOD=/path/to/blood`.
BLOOD ?= blood

BLOOD_URL := https://github.com/anomalyco/blood.git
BLOOD_TAG := v0.0.22
BLOOD_COMMIT := 0d07ddcf89721ce27cff19f8a346029fc0f28937
SRC := .deps/blood-src
PATCH := patches/explore.patch

# Upstream's tests of the code that the patch touches, and the patch's own.
COMPILER_TESTS := \
	compiler/eval/schedule_tests.blood \
	compiler/eval/race_tests.blood \
	compiler/eval/vm_fibers_tests.blood \
	compiler/eval/vm_exec_tests.blood \
	compiler/eval/interp_test_tests.blood \
	compiler/runner/explore_tests.blood \
	compiler/runner/sim_tests.blood \
	compiler/drive/cli_parse_tests.blood
STD_TESTS := std/tasks_tests.blood std/tasks_det_tests.blood std/sync

.PHONY: all build check-fmt lint typecheck markdownlint test test-litmus test-examples test-bounded test-races test-orderings test-compiler test-std test-manday patch

all: check-fmt lint typecheck markdownlint test

$(SRC)/.patched: $(PATCH)
	test -d $(SRC) || git -c advice.detachedHead=false clone -q --depth 1 --branch $(BLOOD_TAG) $(BLOOD_URL) $(SRC)
	test "$$(git -C $(SRC) rev-parse HEAD)" = $(BLOOD_COMMIT)
	test -z "$$(git -C $(SRC) status --porcelain -- compiler std docs)" || \
		{ echo "$(SRC) has changes: save them with 'make patch', or reset it"; exit 1; }
	git -C $(SRC) apply $(CURDIR)/$(PATCH)
	touch $@

# Two stages: the released compiler builds the patched one, which seals its own standard library.
$(SRC)/out/std-store/sysroot.k2: $(SRC)/.patched
	cd $(SRC) && $(BLOOD) build blood.drive.main -o out/bloom
	rm -rf $(SRC)/out/std-store
	mkdir -p $(SRC)/out/std-store
	cd $(SRC) && out/bloom build --std-store out/std-store
	touch $@

build: $(SRC)/out/std-store/sysroot.k2

# Records the changes in the checkout as the patch. An unchanged patch is left alone, so that it
# causes no rebuild.
patch:
	git -C $(SRC) add -N compiler std docs
	git -C $(SRC) diff --binary -- compiler std docs > .deps/explore.patch
	cmp -s .deps/explore.patch $(PATCH) || { cp .deps/explore.patch $(PATCH); touch $(SRC)/.patched; }

# These need no patched compiler, so they stay quick.
check-fmt:
	ruff format --check tools

lint:
	ruff check tools
	cd litmus && $(BLOOD) check . && $(BLOOD) lint .
	cd examples && $(BLOOD) check . && $(BLOOD) lint .

typecheck:
	ty check tools

markdownlint:
	markdownlint-cli2 README.md "docs/**/*.md"

test: test-litmus test-examples test-bounded test-races test-orderings test-compiler test-std

test-litmus: build
	python3 tools/check_litmus.py --blood $(CURDIR)/bin/bloom

# The programs in docs/introduction.md.
test-examples: build
	python3 tools/check_litmus.py --blood $(CURDIR)/bin/bloom --suite examples

test-bounded: build
	python3 tools/check_litmus.py --blood $(CURDIR)/bin/bloom --max-preemptions 2

test-races: build
	python3 tools/check_litmus.py --blood $(CURDIR)/bin/bloom --suite races

# Weakens orderings in copies of the standard library, and expects a data race for each.
test-orderings: build
	python3 tools/check_orderings.py --blood $(CURDIR)/bin/bloom

# Explores Manday, then bugs planted in a copy of it: `make test-manday MANDAY=/path/to/manday`.
# Not part of `test`, as it needs a checkout with the `manday.desk` module.
MANDAY ?= ../manday
test-manday: build
	python3 tools/check_manday.py $(MANDAY) --blood $(CURDIR)/bin/bloom -- --max-preemptions 1

test-compiler: build
	cd $(SRC) && $(BLOOD) test $(COMPILER_TESTS)

# Two of these compile the whole standard library from cold, which can take minutes.
test-std: build
	cd $(SRC) && out/bloom test $(STD_TESTS) --timeout 600
