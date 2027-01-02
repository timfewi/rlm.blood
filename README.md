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

On Linux x86-64, use Nix with flakes enabled. The [flake](flake.nix) and
[lock file](flake.lock) pin Blood, Clang, Just, GNU Make and the formatting tools.
Run these commands from the repository root.

```sh
nix develop
just setup
just check
```

`just setup` checks out the pinned jit-blood submodule once after cloning.
`just check` validates the workspace, runs the linter and tests the session
library. The tests use a deterministic engine and simulated host replies.
They require no credentials and never run native cells.

After setup, you can also run `nix develop -c just check` from the repository
root. Use `just verify` in the shell for the full suite, including formatting,
native tests, the kernel build, the sample session, short runs of the
[benchmark](#compare-kernels) and the flake check.

The [Makefile](Makefile) forwards targets to the same Just recipes. Run
`make` to list them or `make setup check` to get started. If you have GNU Make
on your PATH, you can run these commands outside the shell too. For test
filters, use `just test -k TEXT` in the shell.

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

[Sangulum Build](https://github.com/timfewi/sangulum.build) builds the kernel and
runs all library and kernel tests in a private workspace, without touching
`build/`. Run it inside `nix develop`:

```sh
nix run github:timfewi/sangulum.build -- verify rlm-blood
```

`BUILD.sangulum` and the lists `kernel/kernel.files`, `rlm/rlm.files` and
`vendor/jit-blood.files` name every source. After you add, move or remove a
`.blood` file or update the submodule, run the command with `plan` instead of
`verify`. It fails if a source is missing from the lists or a listed file does
not exist, and says which.

### Compare kernels

`just bench` runs fixed tasks on a generated log and reports for each one whether the
answer was right, how many questions the cells asked and how long it took. Give it the
paths of other kernels to compare them. A wrong answer, an error or a kernel that hangs
ends it with status 1. `just bench --help` lists the options.

```sh
just bench path/to/older/rlm-blood
```

The host of the benchmark reads each answer from the text after a fixed delay, like a model
that is never wrong. So the numbers show the kernel, not how well a model writes cells.
These are from a computer with 16 threads, 15 MiB of text and 50 ms per answer.

| Task | Questions | Time |
| --- | --- | --- |
| Count errors | 0 | 42 ms |
| Add up times / in 8 parts | 0 | 178 ms / 42 ms |
| Ask about 37 lines one by one | 37 | 1,920 ms |
| Ask about 40 lines, 16 at a time | 40 | 161 ms |
| Ten cells on the whole text / on a saved part of it | 0 | 387 ms / 51 ms |

**Isolation:** The kernel gives up access to files, networks and other programs
before it reads the first request. Each cell runs in its own process, which can
only talk to the kernel and use its own memory. Linux enforces both with seccomp
filters and ends a cell that tries anything else. Files and connections that the
host left open are closed at the start, except for the three standard streams.
All this needs Linux 5.9 or newer with seccomp, otherwise the kernel refuses to
start. The filters do not limit memory and do not protect against
bugs in Linux itself or against timing attacks. So run untrusted input in an
offline disposable VM with external memory and time limits, and keep credentials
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
Each cell needs a `main` function returning `u64`, `[u8]` or `str`. Numbers in `args` are
literal arguments. Strings refer to previously saved numbers. An optional
`[u8]` parameter receives the context without consuming an argument.

A positive `chunk` size compiles the function once and runs it over consecutive
byte ranges. The first argument is the initial accumulator. Each return value
replaces that argument for the next chunk. The empty context runs once.
Chunks may split characters or lines. Use a whole-context scan for patterns
that span boundaries. Only a successful final result updates `save`.

A `[u8]` or `str` result arrives as the `text` of the `result` event. It must be
valid UTF-8 of at most 64 KiB and cannot be used with `chunk`. With `save` it
[stays in the kernel](#save-a-text-for-later-cells) instead. For example, this cell
returns the first line.

```jsonl
{"type":"execute","id":"first","code":"fn main(ctx: [u8]) -> [u8] { ctx[0..ctx.find_byte(0, ctx.len(), 10)] }"}
```

### Build a text in a cell

A `[u8]` result is a part of the context, a fixed text or an answer of the host. To
write a text of its own, a cell returns a `str`. This one lists the lines that
start with `ERR` with their numbers.

```blood
fn main(ctx: [u8]) -> str {
    let report = ""
    let line: u64 = 1
    let pos: u64 = 0
    while pos < ctx.len() {
        let end = ctx.find_byte(pos, ctx.len(), 10)
        let text: [u8] = ctx[pos..end]
        if text.starts_with(b"ERR") {
            let shown = text.to_str() ?? "not UTF-8"
            report.push("line $line: $shown\n")
        }
        line += 1
        pos = end + 1
    }
    if report.is_empty() { report.push("no errors") }
    report
}
```

`"$name"` and `"${n + m}"` insert a `str`, `u64`, `u8` or `bool`. A question to the
host can be such a text too, for example `ask("Is line $line severe?", text)`. All
texts that a cell builds share 64 MiB, and a cell that needs more ends with the
error `MemoryError`.

### Group values in a struct

A struct holds values that belong together, and a function can change one that it
takes as `mut`. This cell reads the times in lines such as `ms=40`, skips a line
without a number and returns a text of two lines.

```blood
struct Times { count: u64 = 0, total: u64 = 0, most: u64 = 0, line: u64 = 0 }

fn Times.add(mut times: Times, line: u64, ms: u64) {
    times.count += 1
    times.total += ms
    if times.count == 1 || ms > times.most {
        times.most = ms
        times.line = line
    }
}

fn number(text: [u8]) -> u64 fails { std.Malformed, std.Overflow } {
    std.num.parse_u64(std.text.from_utf8_slice(text)?)?
}

fn main(ctx: [u8]) -> str {
    let times = Times { }
    let line: u64 = 0
    let pos: u64 = 0
    while pos < ctx.len() {
        let end = ctx.find_byte(pos, ctx.len(), 10)
        let text: [u8] = ctx[pos..end]
        pos = end + 1
        line += 1
        if text.starts_with(b"ms=") {
            let ms = number(text[3..text.len()]) ?? continue
            times.add(line, ms)
        }
    }
    if times.count == 0 { return "no times" }
    """
    ${times.count} requests took ${times.total} ms.
    Line ${times.line} was the slowest with ${times.most} ms.
    """
}
```

The closing `"""` sets the indentation that each line loses, and the last line ends
without a newline. In JSON, `"""` stands as `\"\"\"` inside of `code`. For a text with
many quotes or backslashes, a cell can use a raw string such as `r#"a "word""#`, which
inserts nothing. A field can be a number, a `bool`, a `str`, an `Option` or another
struct, but no `[u8]` and no `Vec`. Reading a struct does not copy it, but a second
variable for one with a `str` needs `clone()`. `main` cannot take or return a struct and
has no `mut` parameters.

### Tell cases apart with an enum

An enum lists the cases that a value can be, each with fields of its own. This cell
sorts lines such as `ms=40`, `ERR disk full` and anything else, and `match` handles
each case.

```blood
enum Line { Time(u64), Failed { reason: str }, Other }

fn number(text: [u8]) -> u64 fails { std.Malformed, std.Overflow } {
    std.num.parse_u64(std.text.from_utf8_slice(text)?)?
}

fn read(text: [u8]) -> Line {
    if text.starts_with(b"ms=") {
        let ms = number(text[3..text.len()]) ?? return .Other
        return .Time(ms)
    }
    if text.starts_with(b"ERR ") {
        return .Failed { reason: text[4..text.len()].to_str() ?? "not UTF-8" }
    }
    .Other
}

fn main(ctx: [u8]) -> str {
    let total: u64 = 0
    let other: u64 = 0
    let failed = ""
    let pos: u64 = 0
    while pos < ctx.len() {
        let end = ctx.find_byte(pos, ctx.len(), 10)
        match read(ctx[pos..end]) {
            .Time(ms) => { total += ms }
            .Failed { reason } => { failed.push(" $reason;") }
            .Other => { other += 1 }
        }
        pos = end + 1
    }
    "$total ms, $other other lines, failed:$failed"
}
```

A `match` needs an arm for each case, or `_` for the rest. `if line is .Time(ms)` tests for
one case. Fields can have the same types as in a struct, and a text that should outlive a
change of its enum needs `clone()`. `main` cannot take or return an enum, and an enum
cannot be an error.

Since 0.1.16 a `match` also compares a number, `bool` or text with fixed values or
constants. `|` puts several of them into one arm.

```blood
fn weight(word: str) -> u64 {
    match word {
        "FATAL" => 10
        "ERR" | "ERROR" => 3
        _ => 0
    }
}
```

### Handle errors inside a cell

A function can return an `Option` or fail with an error of its own or of `std`,
and its caller decides what happens then. This cell adds up the times in lines such as `ms=40` and
counts a line without a number as zero.

```blood
fn number(text: [u8]) -> u64 fails { std.Malformed, std.Overflow } {
    std.num.parse_u64(std.text.from_utf8_slice(text)?)?
}

fn main(ctx: [u8]) -> u64 {
    let total: u64 = 0
    let pos: u64 = 0
    while pos < ctx.len() {
        let end = ctx.find_byte(pos, ctx.len(), 10)
        let line: [u8] = ctx[pos..end]
        if line.starts_with(b"ms=") { total += number(line[3..line.len()]) ?? 0 }
        pos = end + 1
    }
    total
}
```

If `main` itself fails, the cell ends with the error `CellError`, which names the
error and its fields, for example `std.Malformed { at: 0 }`.

### Collect values in a list

A `Vec` of `u64`, `u8` or `bool` holds values while a cell runs, such as the start
of each line. Since 0.1.17 it also holds texts. This cell names each kind of failure once.

```blood
fn main(ctx: [u8]) -> str {
    let kinds: Vec<str> = []
    let pos: u64 = 0
    while pos < ctx.len() {
        let end = ctx.find_byte(pos, ctx.len(), 10)
        let line: [u8] = ctx[pos..end]
        if line.starts_with(b"ERR ") {
            let kind = line[4..line.len()].to_str() ?? "not UTF-8"
            if !kinds.contains(kind) { kinds.push(kind.clone()) }
        }
        pos = end + 1
    }
    "${kinds.len()} kinds: ${std.text.join(kinds, ", ")}"
}
```

A text in a variable needs `clone()` to get into a list, which copies nothing. `v[i]`
shows a text of the list, and `v[i].clone()`, `v.get(i)` and `v.pop()` give one of its own.
`contains` looks at one text after the other, so thousands of searches in a list of
thousands take seconds. A [map](#count-with-a-map) finds a text at once.

`main` cannot take or return a list. All lists of a cell share 64 MiB, and so do all its
built texts. A cell that needs more ends with the error `MemoryError`. Like `CellError`,
this keeps the context and all saved values.

### Count with a map

Since 0.1.18 a `Map<str, u64>` keeps a number for each text. This cell counts the lines of
each kind of failure.

```blood
fn main(ctx: [u8]) -> str {
    let counts: Map<str, u64> = []
    let pos: u64 = 0
    while pos < ctx.len() {
        let end = ctx.find_byte(pos, ctx.len(), 10)
        let line: [u8] = ctx[pos..end]
        if line.starts_with(b"ERR ") {
            let kind = line[4..line.len()].to_str() ?? "not UTF-8"
            counts.insert(kind.clone(), (counts.get(kind) ?? 0) + 1)
        }
        pos = end + 1
    }
    let report = ""
    for (kind, n) in counts.entries() { report.push("$kind: $n\n") }
    report
}
```

The entries come in the order of their first `insert`, until `remove` puts the last one
into the gap. There are no maps of other types. `main` cannot take or return a map, and with
`split` each part has one of its own. Maps count as lists for the limit of 64 MiB.

### Save a text for later cells

With `save`, a `[u8]` or `str` result stays in the kernel under a name and can be as long
as 64 MiB. The `result` event then holds its size in bytes. A later cell reads it with
`from` as its `[u8]` parameter in place of the context, so a large document needs to be
filtered only once. This cell keeps the lines that begin with `ERR`.

```blood
fn main(ctx: [u8]) -> str {
    let found = ""
    let pos: u64 = 0
    while pos < ctx.len() {
        let end = ctx.find_byte(pos, ctx.len(), 10)
        let line: [u8] = ctx[pos..end]
        if line.starts_with(b"ERR") {
            let shown = line.to_str() ?? "not UTF-8"
            found.push("$shown\n")
        }
        pos = end + 1
    }
    found
}
```

Sent with `"save":"failures"`, its result is used like this.

```jsonl
{"type":"execute","id":"from-saved","from":"failures","code":"fn main(ctx: [u8]) -> u64 { ctx.count_byte(10) }"}
{"type":"slice","id":"saved-part","from":"failures","start":0,"end":8}
```

`spawn` takes `from` as well. The host can save a text of its own with a `name` on
`context`, for example the answers of earlier cells. A name belongs to a number or a text,
and a new result replaces the old one of either kind. A cell that fails changes nothing.
Saved texts survive a new context. The snapshot has only the numbers.

### Work on a large text with several cores

With `split`, the kernel cuts the text into up to 16 parts of about the same size and runs
the cell for all of them at the same time, each in a process of its own. A `split` of 1 is
the same as none. `main` gets one part, which begins and ends with a whole line, and needs no
change if it looks at each line by itself. The kernel adds up the numbers that the parts
return, or joins their texts in order.

```jsonl
{"type":"execute","id":"lines","split":8,"code":"fn main(ctx: [u8]) -> u64 { ctx.count_byte(10) }"}
```

This pays off from about 1 MiB. Adding up a number from each line of 60 MiB took 0.64 s with
one part and 0.14 s with eight on a computer with 16 threads. Offsets and line numbers count from
the start of a part, so `split` does not suit a cell that returns one. Such a cell also cannot
ask the host or use `chunk`. With `save`, the result of all parts
[is saved](#save-a-text-for-later-cells) for the next cell, which can look at it as a whole.

If one part fails, the cell fails. The kernel takes the results in the order of the parts, so
the error of a later part shows only when those before it have ended, at the latest when
their fuel is used up. Set `timeout_ms` to bound that by time. No further part is started
once the limit is over.

## Protocol

The kernel starts with this handshake. `features` lists what its cells can do, so a host
can choose its instructions for the model without knowing the build.

```jsonl
{"event":"ready","protocol":3,"language":"blood","version":"0.1.18","features":["ask","try_ask","ask_later","saved_texts","split","lists","texts","structs","enums","match_values","text_lists","maps"]}
```

Kernels before 0.1.12 send neither `version` nor `features`. A host should ignore fields
and features that it does not know. The list tells what a kernel can do, not that somebody
tested this build.

Use a unique string ID of 1–128 bytes for each request. Send one request at
a time. Results carry text, errors carry a name and message, and `done`
completes the request. Invalid frames without a usable ID produce an error
with a null ID. EOF or `shutdown` ends the session and discards all state.
The kernel ignores all lines behind a `shutdown`, except an `interrupt` for the cell that
still computes.
[Take a snapshot](#continue-a-session-later) first to continue later.
`shutdown` and `interrupt` get no `done` of their own, even with an ID. A host
request that is still pending then ends with an error and its own `done`.

An error that has a place in the code of the cell also names its `line` and `column`.
Both count from 1, the column in bytes. That is where the expression starts that trapped or
needed too much memory, or what the compiler refused. For a function of `std` it is the call.

```jsonl
{"event":"error","id":"trap","ename":"Trap","evalue":"bounds_check","traceback":[],"line":1,"column":29}
```

| Request | Fields and behavior |
| --- | --- |
| `context` | `text` replaces the context. Set `append` to true to extend it. Returns the byte count. All saved values survive replacement. With `name`, this [saves a text](#save-a-text-for-later-cells) instead and leaves the context as it is. |
| `slice` | `start` inclusive and `end` exclusive, each a byte offset or the name of a saved number. Both must fall on UTF-8 boundaries, except for an empty range of the context. `from` names a saved text to read instead of the context. |
| `execute` | `code` and optional `args`, `chunk`, `save`, `from`, `split`, `fuel`, `timeout_ms`, `parallel`. A compile error, trap or time limit leaves the session usable. The cell can [ask the host](#ask-from-inside-a-cell), and `parallel` sets how many questions the host takes at a time. |
| `list_names` | Returns the `names` of the saved numbers on the `done` event and, if there are any, the saved `texts` with their sizes. |
| `snapshot` | Returns all saved numbers as `values` on the `done` event. |
| `restore` | `values` from a snapshot replaces all saved numbers. Returns their names on the `done` event. |
| `spawn` | `name`, `question`, `start`, `end`. Sends the question and excerpt to the host as `rlm.run`. |
| `collect` | `target` selects a child. Sends a nonblocking `rlm.collect` request. |
| `host_reply` | Echo the `host_request` ID with `data.status` and, on success, `data.result`. Stale IDs are ignored. |
| `interrupt` | Stops the cell or the host wait with this request ID, or the current one if the ID is omitted or `null`. |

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
A host refuses with another `status`, such as `"error"`, and can explain it in
`data.error`, a text of at most 1 KiB that becomes the message of the error.

### Ask from inside a cell

A cell can put questions to the host with `ask(question: [u8], text: [u8]) -> [u8]`,
for example once for each line that starts with `ERR`.

```jsonl
{"type":"execute","id":"judge","code":"fn main(ctx: [u8]) -> u64 {\n    let severe: u64 = 0\n    let pos: u64 = 0\n    while pos < ctx.len() {\n        let end = ctx.find_byte(pos, ctx.len(), 10)\n        let line: [u8] = ctx[pos..end]\n        if line.starts_with(b\"ERR\") {\n            let answer = ask(b\"Is this severe? Answer yes or no.\", line)\n            if answer == b\"yes\" { severe += 1 }\n        }\n        pos = end + 1\n    }\n    severe\n}"}
```

Each call sends a `host_request` of the type `rlm.ask` while `judge` is still open.
The cell waits, so there is never more than one.

```jsonl
{"event":"host_request","id":"host-1","data":{"type":"rlm.ask","question":"Is this severe? Answer yes or no.","text":"ERR disk"}}
{"type":"host_reply","id":"host-1","data":{"status":"ok","result":"yes"}}
```

`rlm.ask` expects the answer itself, unlike `rlm.run`, which may only confirm
that a child has started. A JSON string arrives in the cell as its text and any
other value as JSON. The question takes 1 to 2,048 bytes and the text at most
64 KiB, both valid UTF-8. A refused question or an `interrupt` ends the cell with
an error and keeps the context and all saved values.

To go on after a refusal, call `try_ask` instead. It takes and returns the same
but fails with the error `Refused`. This cell keeps the result up to the point
where the host refuses, for example because a budget is used up.

```blood
fn main(ctx: [u8]) -> u64 {
    let slow: u64 = 0
    let pos: u64 = 0
    while pos < ctx.len() {
        let end = ctx.find_byte(pos, ctx.len(), 10)
        let answer: [u8] = try_ask(b"Is this slow? Answer yes or no.", ctx[pos..end]) ?? break
        if answer == b"yes" { slow += 1 }
        pos = end + 1
    }
    slow
}
```

The host sees the same `rlm.ask` for both. Its text in `data.error` does not reach
a cell that uses `try_ask`, and a reply above 64 KiB counts as a refusal as well. A
cell can ask again after a refusal, so stop one that does not give up with an
`interrupt`. A cell that calls `ask` or
`try_ask` cannot define a function of that name, and `Refused` belongs to `try_ask`.

#### Ask many questions at once

With `ask`, a cell waits for each answer before it puts the next question. A cell that
has many of them puts them with `ask_later(question: [u8], text: [u8]) -> u64`, which
returns at once with the number of the question, counted from 0. `answer_to(number: u64)
-> [u8]` then waits for its answer. This cell asks about all lines and reports in their order.

```blood
fn main(ctx: [u8]) -> str {
    let count: u64 = 0
    let pos: u64 = 0
    while pos < ctx.len() {
        let end = ctx.find_byte(pos, ctx.len(), 10)
        let _ = ask_later(b"Is this severe? Answer yes or no.", ctx[pos..end])
        count += 1
        pos = end + 1
    }
    let report = ""
    for number in 0..count {
        let answer = answer_to(number)
        let shown = answer.to_str() ?? "?"
        report.push("line ${number + 1}: $shown\n")
    }
    report
}
```

The host decides with `parallel` on the `execute` how many of these questions it takes
at a time, from 1 to 64. The kernel keeps the others back and sends the next one after each
reply. It looks at replies only while the cell waits in `answer_to` or `ask`, so a cell
should put its questions before it computes for long. Without the field there is only one
at a time, so a host that answers one after the other needs no change. With `"parallel":2`
the host gets two requests before it replies.

```jsonl
{"event":"host_request","id":"host-1","data":{"type":"rlm.ask","question":"Is this severe? Answer yes or no.","text":"ok"}}
{"event":"host_request","id":"host-2","data":{"type":"rlm.ask","question":"Is this severe? Answer yes or no.","text":"ERR disk"}}
{"type":"host_reply","id":"host-2","data":{"status":"ok","result":"yes"}}
```

Replies can come in any order. A host may write them, or an `interrupt`, before it reads
on, because the kernel keeps reading while its output waits. In that time it takes one reply
to each question and at least 4 MiB or 65,536 lines of other requests. A host that writes
more at once has to read events meanwhile, for example in a thread of its own. When the cell ends, with or without an error, its `done` also
settles the questions that are still open. The host can cancel them, and the kernel ignores
late replies.

A cell can take each answer once and leave others. If the host refuses a question,
`answer_to` ends the cell with the reason. `try_answer_to(number)` fails with `Refused`
instead, as `try_ask` does. Up to 1,024 questions can be open, which means that the cell has
not taken their answers yet. A cell with more of them takes some answers in between. In a
cell with `chunk`, the numbers go on across all chunks.

The host must enforce permissions, recursion depth and model budgets,
including the number of requests per session.
The kernel has no provider, shell or Python imports, and it never writes to disk.

### Continue a session later

A session consists of the context and the saved values. The host already has
the context, so it only needs the numbers to continue in a new kernel, for
example after a restart. Saved texts are not part of a snapshot. Run their cells
again, or read a text in parts with `slice` and send it back with `context` and its `name`.

```jsonl
{"type":"snapshot","id":"store"}
{"event":"done","id":"store","status":"ok","values":{"errors":"2","start":"3"}}
```

Store `values` next to the document. In the new session, load the same document
with `context` and send the values back.

```jsonl
{"type":"restore","id":"resume","values":{"errors":"2","start":"3"}}
{"event":"done","id":"resume","status":"ok","names":["errors","start"]}
```

`restore` replaces all saved numbers. If one name or value is invalid or a saved
text has the name, it changes nothing. The values are decimal text, because many
JSON libraries round large numbers. The kernel cannot tell whether the document is still the same.
Saved byte offsets are wrong if it has changed.

Unlike Prime's requests of the same name, these take no `path`. The kernel has
no access to files, so it refuses one.

## Limits

| Resource | Limit |
| --- | --- |
| Frame / accumulated context | 1 MiB / 64 MiB |
| Source / excerpt / text result | 64 KiB / 4 KiB / 64 KiB |
| Saved numbers and texts / name | 256 together / 64 bytes |
| Saved texts | 64 MiB together |
| Chunks / arguments | 4,096 / 64 per cell |
| Parts with `split` | 16, which share the fuel of the cell equally. All other limits of a cell hold for each part, but the result and the time limit for all together. |
| Native stack limit / call depth | 8 MiB / 128 |
| Fuel | Up to 20 billion per cell, further capped so that a cell executes about 500 billion bytes of machine code at most. Each entry consumes one unit, including each chunk. So do 256 bytes of a text that the cell builds, returns or gets as an answer. |
| Question / text of `ask`, `try_ask` and `ask_later` | 2 KiB / 64 KiB |
| Questions of a cell at the host / open | 1 to 64, set by `parallel` / 1,024 |
| Lists / built texts of a cell | 64 MiB each at one time, otherwise the cell ends with `MemoryError` |
| Time limit | `timeout_ms` from 1 to 3,600,000, none by default |
| Host reply / its error text | 64 KiB / 1 KiB |

### Stop a cell

Each cell runs in its own process. Stopping it keeps the context and all saved
values, so the session goes on with the next request.

```jsonl
{"type":"execute","id":"scan","code":"fn main() -> u64 {\n    while true {}\n    0\n}","timeout_ms":2000}
{"type":"interrupt","id":"scan"}
```

After `timeout_ms` the cell ends with the error `Timeout`. The limit counts from
the start of the cell and includes compilation. Once it is over, the kernel looks a last
time, and a result that is there by then counts. The clock stands still from the moment a
cell needs an answer until it has it, and as long as the host leaves the output of a
computing cell unread. A cell without time left gets no more answers.

An `interrupt` ends the cell at once with the error `Interrupted` and overtakes the lines
that wait behind a computing cell, at least up to 4 MiB and 65,536 lines. All other
requests, `shutdown` and the end of the input wait until the cell has ended. While a
cell waits for an answer, the kernel refuses other requests at once, so an `interrupt`
has nothing to overtake.

If the process of a cell dies, for example because the system runs out of
memory, the cell ends with the error `ProcessError`, also while it waits for an
answer.

Fuel bounds execution work, not time. The default allows a cell to split
64 MiB into lines and words, which took under a second. An endless cell can
run for half a minute before `fuel_exhausted`, and one that keeps building texts
or lists for about half an hour. Set `timeout_ms` to stop by time or a lower
`fuel` to stop sooner by work. This kernel does not run the JIT certificate
checker.
