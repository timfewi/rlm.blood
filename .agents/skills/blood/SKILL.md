---
name: blood
description: Develop and verify the Blood runtime, session library and kernel in this repository.
---

# Blood

Use `nix develop` at the repository root. Check `blood --version` against the pin in
`flake.nix`. Read `blood guide` and `blood guide std` before editing Blood code.
Use `blood guide effects` for service wiring, `blood guide packages` for dependencies
and `blood show --docs NAME` for the installed standard library.

Run `just test` while iterating and `just check` before handoff. Run
`just setup` once to check out the JIT submodule. For native changes run `just build`.
Execute unfamiliar cells only in a disposable, offline VM. Keep raw context and
model credentials out of fixtures and error reports.
