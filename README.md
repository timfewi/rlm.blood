# rlm.blood

A session kernel for recursive language models, written in Blood. Keep a document
in the kernel, run a small program over its bytes, then pass just the selected
excerpt to a child agent. The host chooses the model and owns child sessions.

The library runs with any implementation of `rlm.Engine`. The native adapter
uses jit-blood on Linux x86-64. This is an early prototype. It implements a
subset of [Prime Agent's protocol v3](https://github.com/PrimeIntellect-ai/prime-agent/blob/f607828c5d60fb5d49470f638a214855f30857ff/prime-agent-runtime/src/rlm/repl.md)
and adds requests for context and child agents. Prime still needs an adapter
to select the kernel, skip the Python bootstrap and expose the Blood requests.

## Try the library

Use `nix develop` on Linux x86-64, or install [Blood 0.0.26](https://github.com/anomalyco/blood/releases/tag/v0.0.26),
Clang 16 or newer, Bash and Just. The session tests supply a deterministic
engine and simulated host replies. They require no credentials and never run
native code. The workspace includes jit-blood as a Git submodule, so check it
out once with `just setup`.

```sh
nix develop
just setup
just check
```

## Build the native kernel

The kernel compiles cells with [jit-blood](https://github.com/timfewi/jit-blood).
The submodule in `vendor/jit-blood` pins its revision, because Blood refuses
packages with raw memory access from outside the workspace. The jit-blood
README lists the [supported language](https://github.com/timfewi/jit-blood#supported-language).

```sh
just build
```

To move to the latest `main`, update the submodule, review its changes and
repeat the checks before committing the new revision.

```sh
git submodule update --remote vendor/jit-blood
git diff --submodule=log
just check build
```

**Isolation:** The kernel runs native code in its own process and does not
provide a security sandbox. Run it in an offline disposable VM with external
memory and time limits before accepting untrusted input. Keep credentials
and private data out of the guest. The example uses synthetic data only.

Inside the isolated environment, `just smoke` compares the [complete
session](tests/session.jsonl) with the [expected events](tests/expected.jsonl).
For interactive use, run `build/rlm-blood` and send one UTF-8 JSON object
per line on stdin. The kernel writes events to stdout.

## Count matches and reuse the answer

```jsonl
{"type":"context","id":"load","text":"ok\nERR\nok\nERR\n"}
{"type":"execute","id":"count","code":"fn main(ctx: [u8], n: u64) -> u64 {\n    let total = n\n    for i in 0..ctx.len() {\n        if ctx[i] == 'E' { total += 1 }\n    }\n    total\n}","args":[0],"chunk":4,"save":"errors"}
{"type":"execute","id":"double","code":"fn main(n: u64) -> u64 { n * 2 }","args":["errors"]}
{"type":"shutdown"}
```

The first cell counts the two bytes equal to `E`. The second returns `4`.
Each cell needs a `main` function returning `u64` or `[u8]`. Numbers in `args` are
literal arguments. Strings refer to previously saved integers. An optional
`[u8]` parameter receives the context without consuming an argument.

A positive `chunk` size compiles the function once and runs it over consecutive
byte ranges. The first argument is the initial accumulator. Each return value
replaces that argument for the next chunk. The empty context runs once.
Chunks may split characters or lines. Use a whole-context scan for patterns
that span boundaries. Only a successful final result updates `save`.

A `[u8]` result arrives as the `text` of the `result` event. It must be valid
UTF-8 of at most 64 KiB and cannot be saved or used with `chunk`. For example,
this cell returns the first line.

```jsonl
{"type":"execute","id":"first","code":"fn main(ctx: [u8]) -> [u8] { ctx[0..ctx.find_byte(0, ctx.len(), 10)] }"}
```

## Protocol

The handshake is `{"event":"ready","protocol":3,"language":"blood"}`.
Use a unique string ID of 1–128 bytes for each request. Send one request at
a time. Results carry text, errors carry a name and message, and `done`
completes the request. Invalid frames without a usable ID produce an error
with a null ID. EOF or `shutdown` ends the session and discards all state.
`shutdown` and `interrupt` get no `done` of their own, even with an ID. A host
request that is still pending then ends with an error and its own `done`.

| Request | Fields and behavior |
| --- | --- |
| `context` | `text` replaces the context. Set `append` to true to extend it. Returns the byte count. Saved integers survive replacement. |
| `slice` | `start` inclusive and `end` exclusive, each a byte offset or a saved name. Both must fall on UTF-8 boundaries. |
| `execute` | `code` and optional `args`, `chunk`, `save`, `fuel`. A compile error or trap leaves the session usable. |
| `list_names` | Returns saved names on the `done` event. |
| `spawn` | `name`, `question`, `start`, `end`. Sends the question and excerpt to the host as `rlm.run`. |
| `collect` | `target` selects a child. Sends a nonblocking `rlm.collect` request. |
| `host_reply` | Echo the `host_request` ID with `data.status` and, on success, `data.result`. Stale IDs are ignored. |
| `interrupt` | Cancels a pending host wait by request ID or the current wait if omitted. Native execution is synchronous and bounded by fuel. |

For example, after loading the sample context, send the first error to a child.

```jsonl
{"type":"spawn","id":"review","name":"reader","question":"Which status?","start":3,"end":6}
```

The host receives the excerpt `ERR` and a correlation ID. A simulated response
for the first host request looks like this.

```jsonl
{"type":"host_reply","id":"host-1","data":{"status":"ok","result":{"name":"reader"}}}
```

The kernel returns the result as JSON text under the original ID `review`.
The host must enforce permissions, recursion depth and model budgets,
including the number of requests per session.
The kernel has no provider, shell, Python imports or disk snapshots.

## Limits

| Resource | Limit |
| --- | --- |
| Frame / accumulated context | 1 MiB / 64 MiB |
| Source / excerpt / text result | 64 KiB / 4 KiB / 64 KiB |
| Saved integers / name | 256 / 64 bytes |
| Chunks / arguments | 4,096 / 64 per cell |
| Native stack limit / call depth | 8 MiB / 128 |
| Fuel | Up to 20 billion per cell, further capped so that a cell executes about 500 billion bytes of machine code at most. Each entry consumes one unit, including each chunk. |
| Host reply | 64 KiB |

Fuel bounds execution work, not time. The default allows a cell to split
64 MiB into lines and words, which took under a second. An endless cell can
run for half a minute or longer before `fuel_exhausted`. Set a lower `fuel` to
stop sooner. Compilation and elapsed time need separate supervision. This
kernel does not run the JIT certificate checker.
