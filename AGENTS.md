# Contributing to rlm.blood

This repository contains a Blood library for stateful RLM sessions and a
native kernel for Linux x86-64. Read the protocol examples in README.md
before changing message formats.

## Code layout

- `rlm/src/` owns session state, request validation, framing and host messages.
  Keep this package independent of the JIT so its tests run with a test engine.
- `kernel/src/` implements the engine with jit-blood. Keep executable memory,
  the process of each cell, native calls and resource cleanup here. The seccomp
  filters in `sandbox.blood` list every system call that is allowed.
- `vendor/jit-blood` is a Git submodule pinned to a reviewed revision. Change
  the adapter in `kernel/` and contribute compiler changes upstream. Avoid
  editing files under `vendor/jit-blood`.
- `BUILD.sangulum` and the lists `*.files` name every source for Sangulum Build.
  `vendor/jit-blood.files` belongs to this repository, not to the submodule.

## Development

For running a session or integrating a host, see the
[rlm-blood skill](.agents/skills/rlm-blood/SKILL.md) for examples and current limits.

On Linux x86-64, run `nix develop` from the repository root to use the pinned
toolchain. Run `just setup` once after cloning to fetch the JIT submodule.
See `.agents/skills/blood/SKILL.md` for language references.

Run `just test` while iterating and `just check` before submitting a patch.
For native changes, run `just test-kernel` and `just build` as well. For changes that
should make the kernel faster, compare it with the last version through `just bench`.
After you add, move or remove a `.blood` file or update the submodule, adjust the
lists `*.files` and check them with the `plan` command from README.md.

## Invariants

- Keep protocol output on stdout and diagnostics on stderr. Each accepted
  request with an ID ends with exactly one matching `done` event.
- Check limits before allocating or executing. A failed cell must leave
  previously saved values intact. Charge every chunk to the same budget.
- Never grant cells direct access to files, processes, network or credentials.
  Run untrusted code in an isolated offline guest. A new entry in a seccomp
  filter needs a reason and a test in `sandbox_tests.blood`.
- Add a regression test for each new failure path. Update the README and
  examples when the public API or protocol changes.
