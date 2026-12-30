set shell := ["bash", "-eu", "-o", "pipefail", "-c"]
set positional-arguments

default:
    @just --list

# Check out the pinned jit-blood revision.
setup:
    git submodule update --init vendor/jit-blood

test *args:
    @blood --frozen test rlm "$@"

check:
    @blood --frozen check && blood --frozen lint
    @just test

build:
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
    @biome format biome.json

# Refresh and open the local Tabula overview.
tabula-view:
    @tabula view . --open
