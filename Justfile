set shell := ["bash", "-eu", "-o", "pipefail", "-c"]
set positional-arguments

default:
    @just --list

# Copy the library from a reviewed jit-blood checkout.
prepare checkout:
    @bash scripts/prepare.sh "$1"

# The session library can be tested before preparing the native workspace.
test *args:
    @if [[ -f workspace.blood ]]; then blood --frozen test rlm "$@"; else cd rlm && blood --frozen test "$@"; fi

check:
    @if [[ ! -f workspace.blood ]]; then cd rlm; fi; blood --frozen check && blood --frozen lint
    @just test

build:
    @test -f workspace.blood || { echo "Run just prepare /path/to/jit-blood first" >&2; exit 1; }
    @mkdir -p build
    blood --frozen build rlm_kernel.main -o build/rlm-blood

# Run only in an environment suitable for the cells being evaluated.
start: build
    @build/rlm-blood

# Run the synthetic transcript and check every event.
smoke: build
    @build/rlm-blood < tests/session.jsonl | diff -u tests/expected.jsonl -

verify: check smoke

fmt-check:
    @just --unstable --fmt --check
    @nixfmt --check flake.nix
    @shfmt -ln bash -i 2 -d scripts/prepare.sh
    @biome format biome.json
