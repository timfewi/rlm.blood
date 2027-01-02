set shell := ["bash", "-euo", "pipefail", "-c"]
set positional-arguments

[private]
default:
    @printf '%s  ·  just <recipe>\n' "${PWD##*/}"
    @just --list --unsorted --list-heading ''

# ── Development ───────────────────────────────────────────────────────────────

# Check out the pinned jit-blood revision; run once after cloning.
[group('Development')]
setup:
    @git submodule update --init vendor/jit-blood

# Run the kernel on stdin; use an isolated environment for untrusted cells.
[group('Development')]
start: build
    @build/rlm-blood

# Run session library tests; accepts filters such as -k TEXT.
[group('Development')]
test *args:
    @blood --frozen test rlm "$@"

# Run native cells through the kernel, including a 64 MiB scan.
[group('Development')]
test-kernel *args:
    @blood --frozen test rlm_kernel "$@"

# Build the native kernel as build/rlm-blood.
[group('Development')]
build:
    @mkdir -p build
    @blood --frozen build rlm_kernel.main -o build/rlm-blood >&2

# Run fixed tasks on build/rlm-blood and on other kernels given by path.
[group('Development')]
bench *args: build
    @python3 -I bench/tasks.py build/rlm-blood "$@"

# ── Checks ────────────────────────────────────────────────────────────────────

# Check and lint the workspace, then test the session library.
[group('Checks')]
check:
    @blood --frozen check
    @blood --frozen lint
    @just test

# Check the formatting of the Justfile, flake and Biome configuration.
[group('Checks')]
fmt-check:
    @just --unstable --fmt --check
    @nixfmt --check flake.nix
    @biome format biome.json

# Test the benchmark itself with kernels that fail or hang.
[group('Checks')]
test-bench:
    @python3 -B bench/tasks_tests.py

# Run the synthetic transcript and compare every event.
[group('Checks')]
smoke:
    @just start < tests/session.jsonl | diff -u tests/expected.jsonl -

# Include formatting, native tests, the transcript, short fixed tasks and the flake.
[group('Checks')]
verify: check fmt-check test-kernel smoke test-bench (bench "--size" "1" "--runs" "1" "--delay" "1")
    @nix flake check --no-write-lock-file .
