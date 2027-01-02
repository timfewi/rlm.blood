"""Run fixed tasks on one or more kernels and compare answers, questions and time.

    python3 bench/tasks.py build/rlm-blood [other-kernel ...]

The host in this file reads each answer from the text itself after a fixed delay, like a model
that is never wrong. The result shows what kernel and cells do, not how good a model is. It is
made for builds of this repository and is no full test of the protocol. A task that needs a
feature which a kernel does not name in its `ready` event is left out for it.
"""

import argparse
import contextlib
import heapq
import json
import os
import random
import re
import select
import signal
import statistics
import subprocess
import sys
import threading
import time

QUESTION = "Is this severe? Answer yes or no."
CAUSE_QUESTION = "What is the cause? Answer with one word."


class Refused(Exception):
    """The kernel ended a request with an error."""


class Broken(Exception):
    """The kernel ended, hangs or breaks the protocol, so that nothing more can be measured."""


class Kernel:
    def __init__(self, path, delay, limit=60):
        # The kernel leads a group of its own, so that its cells can be ended with it. Their
        # filter does not let them leave it.
        self.process = subprocess.Popen([os.path.abspath(path)], stdin=subprocess.PIPE, stdout=subprocess.PIPE, start_new_session=True)
        self.delay = delay
        self.limit = limit
        self.deadline = None
        self.buffer = b""
        self.requests = 0
        self.questions = 0
        try:
            with self.watched():
                ready = self.event()
                if ready["event"] != "ready":
                    raise Broken(f"unexpected event {ready}")
                self.version = str(ready.get("version", "before 0.1.12"))
                features = ready.get("features", ["ask"])
                if not isinstance(features, list):
                    raise TypeError(f"features is {features!r}")
                self.features = set(features)
        except BaseException:
            self.discard()
            raise

    @contextlib.contextmanager
    def watched(self):
        """Limit the time of the block. Killing the kernel ends each wait for it, also a write."""
        self.deadline = time.monotonic() + self.limit
        timer = threading.Timer(self.limit, self.kill)
        timer.start()
        try:
            yield
            if self.is_late():
                raise self.gone()
        except BrokenPipeError:
            raise self.gone() from None
        except (AttributeError, LookupError, TypeError, ValueError) as error:
            raise Broken(f"malformed event, {error!r}") from None
        finally:
            timer.cancel()

    def is_late(self):
        return time.monotonic() >= self.deadline

    def kill(self):
        if self.process.returncode is None:
            with contextlib.suppress(ProcessLookupError):
                os.killpg(self.process.pid, signal.SIGKILL)

    def reap(self):
        """Wait for the kernel, then kill what it left behind while its number is still taken."""
        if self.process.returncode is None:
            os.waitid(os.P_PID, self.process.pid, os.WEXITED | os.WNOWAIT)
            self.kill()
            self.process.wait()
        return self.process.returncode

    def ending(self):
        """Wait for the end and say what was wrong with it, or None if it came in time and without a failure."""
        status = self.reap()
        if self.is_late():
            return f"no answer within {self.limit} s"
        return f"the kernel ended with {status}" if status else None

    def gone(self):
        if self.is_late():
            self.kill()
        return Broken(self.ending() or "the kernel ended too early")

    def read(self, due=None):
        """Read once. False once the time `due` has come, None at the end of the output."""
        output = self.process.stdout.fileno()
        until = self.deadline if due is None else min(due, self.deadline)
        if not select.select([output], [], [], max(0, until - time.monotonic()))[0]:
            if self.is_late():
                raise self.gone()
            return False
        part = os.read(output, 1 << 20)
        self.buffer += part
        return True if part else None

    def event(self, due=None):
        """The next event, or None once the time `due` has come."""
        while b"\n" not in self.buffer:
            found = self.read(due)
            if found is None:
                raise self.gone()
            if not found:
                return None
        line, self.buffer = self.buffer.split(b"\n", 1)
        event = json.loads(line)
        if not isinstance(event, dict):
            raise TypeError(f"{event!r} is not an object")
        return event

    def send(self, message):
        self.process.stdin.write(json.dumps(message).encode() + b"\n")
        self.process.stdin.flush()

    def call(self, **request):
        """Send one request, answer its questions and return the text of its result."""
        with self.watched():
            return self.settle(request)

    def check_quiet(self):
        """Nothing may come between the end of a request and the next one."""
        while (found := self.read(0)):
            pass
        if self.buffer:
            raise Broken(f"unexpected output {self.buffer[:200]!r}")
        if found is None:
            raise self.gone()

    def settle(self, request):
        self.check_quiet()
        self.requests += 1
        request["id"] = f"r{self.requests}"
        self.send(request)
        text, error, replies = None, None, []
        while True:
            event = self.event(replies[0][0] if replies else None)
            if event is None:
                self.send(heapq.heappop(replies)[2])
            elif event["event"] == "host_request" and request["type"] == "execute":
                self.questions += 1
                name = text_in(event, "id")
                if not 1 <= len(name.encode()) <= 128:
                    raise ValueError(f"id is {name!r}")
                reply = {"type": "host_reply", "id": name, "data": answer(event["data"])}
                heapq.heappush(replies, (time.monotonic() + self.delay, self.questions, reply))
            elif event.get("id") != request["id"]:
                raise Broken(f"unexpected event {event}")
            elif event["event"] == "result" and text is None:
                text = text_in(event, "text")
            elif event["event"] == "error":
                error = f"{event['ename']}: {event['evalue']}"
            elif event["event"] == "done":
                if error is not None or event["status"] != "ok":
                    raise Refused(error or "the request failed without an error")
                return text
            else:
                raise Broken(f"unexpected event {event}")

    def close(self):
        """End the input. The kernel has to end without a failure and without more output."""
        with self.watched():
            self.process.stdin.close()
            while self.read():
                pass
            if self.buffer:
                raise Broken(f"unexpected output {self.buffer[:200]!r}")
            reason = self.ending()
        if reason:
            raise Broken(reason)

    def discard(self):
        """Leave no process and no pipe behind."""
        self.kill()
        self.reap()
        for pipe in (self.process.stdin, self.process.stdout):
            with contextlib.suppress(OSError):
                pipe.close()


def answer(data):
    """What the host replies. It refuses lines about a secret."""
    question, text = text_in(data, "question"), text_in(data, "text")
    if question not in (QUESTION, CAUSE_QUESTION):
        raise ValueError(f"unknown question {question!r}")
    if question == CAUSE_QUESTION:
        return {"status": "ok", "result": re.search(r"\bcause=(\S+)", text)[1]}
    if "secret" in text:
        return {"status": "error", "error": "not allowed"}
    return {"status": "ok", "result": "yes" if is_severe(text) else "no"}


def text_in(event, name):
    """A field that has to be a text."""
    if not isinstance(event[name], str):
        raise TypeError(f"{name} is {event[name]!r}")
    return event[name]


def is_severe(line):
    return "disk" in line or "memory" in line


def make_log(size, errors):
    """A log with `errors` lines that begin with ERR and one that begins with FATAL."""
    chance = random.Random(7)
    lines = [f"INFO ms={chance.randrange(900)} item={chance.randrange(10**6)} served from cache" for _ in range(size // 45)]
    causes = ["disk full", "memory low", "slow peer", "bad header", "secret found"]
    for place in chance.sample(range(len(lines)), errors):
        lines[place] = f"ERR node={chance.randrange(40)} {chance.choice(causes)}"
    lines.insert(chance.randrange(len(lines)), "FATAL node=7 cause=overheating shutting down")
    return lines


# Visits each line that begins with ERR. A task fills in what comes before, inside and after.
EACH_ERROR = """fn main(ctx: [u8]) -> RESULT {
    BEFORE
    let pos: u64 = 0
    while pos < ctx.len() {
        let end = ctx.find_byte(pos, ctx.len(), 10)
        if ctx[pos..end].starts_with(b"ERR ") {
            INSIDE
        }
        pos = end + 1
    }
    AFTER
}"""


def each_error(result, before, inside, after):
    code = EACH_ERROR.replace("RESULT", result)
    for name, lines in (("BEFORE", before), ("INSIDE", inside), ("AFTER", after)):
        indent = " " * (12 if name == "INSIDE" else 4)
        code = code.replace(name, lines.strip("\n").replace("\n", "\n" + indent))
    return code


COUNT = each_error("u64", "let n: u64 = 0", "n += 1", "n")
ASK = each_error("u64", "let n: u64 = 0", f'if ask(b"{QUESTION}", ctx[pos..end]) == b"yes" {{ n += 1 }}', "n")
ASK_LATER = each_error(
    "str",
    "let asked: u64 = 0",
    f'let _ = ask_later(b"{QUESTION}", ctx[pos..end])\nasked += 1',
    """
let severe: u64 = 0
let refused: u64 = 0
for number in 0..asked {
    let reply: [u8] = try_answer_to(number) catch { Refused => b"refused" }
    if reply == b"yes" { severe += 1 }
    if reply == b"refused" { refused += 1 }
}
"$severe severe, $refused refused"
""",
)
KEEP = each_error("str", 'let found = ""', 'let line = ctx[pos..end].to_str() ?? "?"\nfound.push("$line\\n")', "found")
SUM = """fn number(text: [u8]) -> u64 fails { std.Malformed, std.Overflow } {
    std.num.parse_u64(std.text.from_utf8_slice(text)?)?
}

fn main(ctx: [u8]) -> u64 {
    let total: u64 = 0
    let pos: u64 = 0
    while pos < ctx.len() {
        let end = ctx.find_byte(pos, ctx.len(), 10)
        if ctx[pos..end].starts_with(b"INFO ms=") {
            total += number(ctx[pos + 8..ctx.find_byte(pos + 8, end, 32)]) ?? 0
        }
        pos = end + 1
    }
    total
}"""
CAUSE = f"""fn main(ctx: [u8]) -> [u8] {{
    let start = ctx.find(0, ctx.len(), b"FATAL ")
    ask(b"{CAUSE_QUESTION}", ctx[start..ctx.find_byte(start, ctx.len(), 10)])
}}"""


def scan(kernel, parallel):
    return kernel.call(type="execute", code=COUNT)


def add_up(kernel, parallel):
    return kernel.call(type="execute", code=SUM)


def add_up_split(kernel, parallel):
    return kernel.call(type="execute", code=SUM, split=8)


def find_cause(kernel, parallel):
    return kernel.call(type="execute", code=CAUSE)


def classify(kernel, parallel):
    """The host refuses some lines, which ends a cell with `ask`, so this one sees only the others."""
    return kernel.call(type="execute", code=ASK.replace('b"ERR ")', 'b"ERR ") && ctx.find(pos, end, b"secret") == end'))


def classify_later(kernel, parallel):
    return kernel.call(type="execute", code=ASK_LATER, parallel=parallel)


def count_nodes(kernel, **source):
    counts = [kernel.call(type="execute", code=COUNT.replace('b"ERR ")', f'b"ERR node={node} ")'), **source) for node in range(10)]
    return " ".join(str(count) for count in counts)


def look_again(kernel, parallel):
    return count_nodes(kernel)


def look_again_saved(kernel, parallel):
    kernel.call(type="execute", code=KEEP, save="errors")
    return count_nodes(kernel, **{"from": "errors"})


def make_tasks(lines):
    """Name, needed features, how to solve it and the right answer."""
    errors = [line for line in lines if line.startswith("ERR ")]
    severe = sum(is_severe(line) for line in errors)
    refused = sum("secret" in line for line in errors)
    times = sum(int(line.split()[1][3:]) for line in lines if line.startswith("INFO "))
    nodes = " ".join(str(sum(line.split()[1] == f"node={node}" for line in errors)) for node in range(10))
    return [
        ("count errors", set(), scan, str(len(errors))),
        ("add up times", set(), add_up, str(times)),
        ("add up times, 8 parts", {"split"}, add_up_split, str(times)),
        ("ask once", {"ask"}, find_cause, "overheating"),
        ("ask one by one", {"ask"}, classify, str(severe)),
        ("ask in parallel", {"ask_later"}, classify_later, f"{severe} severe, {refused} refused"),
        ("ten cells, whole text", set(), look_again, nodes),
        ("ten cells, saved text", {"saved_texts"}, look_again_saved, nodes),
    ]


def load(kernel, text):
    size = 900_000
    for start in range(0, len(text), size):
        kernel.call(type="context", text=text[start : start + size], append=start > 0)


def measure(kernel, solve, expected, runs, parallel):
    """Run a task and return its wrong answers, the questions of each run and the times in ms."""
    wrong, questions, times = set(), [], []
    for _ in range(runs):
        before, start = kernel.questions, time.perf_counter()
        try:
            found = solve(kernel, parallel)
        except Refused as error:
            found = f"error, {error}"
        times.append((time.perf_counter() - start) * 1000)
        questions.append(kernel.questions - before)
        if found != expected:
            wrong.add(str(found))
    return wrong, questions, times


def compare(path, options, lines):
    """Print a table for one kernel and return how many tasks went wrong."""
    text = "\n".join(lines) + "\n"
    kernel = Kernel(path, options.delay / 1000, options.limit)
    failed = 0
    try:
        load(kernel, text)
        print(f"{path}, version {kernel.version}, {len(text) / 2**20:.1f} MiB")
        print(f"  {'task':<24}{'answer':<9}{'questions':>9}{'median':>12}{'fastest':>12}")
        for name, needed, solve, expected in make_tasks(lines):
            if not needed <= kernel.features:
                print(f"  {name:<24}{'left out':<9}")
                continue
            wrong, questions, times = measure(kernel, solve, expected, options.runs, options.parallel)
            low, high = min(questions), max(questions)
            asked = str(low) if low == high else f"{low}-{high}"
            print(f"  {name:<24}{'WRONG' if wrong else 'right':<9}{asked:>9}{statistics.median(times):>9.1f} ms{min(times):>9.1f} ms")
            if wrong:
                failed += 1
                print(f"    expected {expected!r}, got {sorted(wrong)}")
        kernel.close()
    finally:
        kernel.discard()
    return failed


def main():
    parser = argparse.ArgumentParser(description="Run fixed tasks on kernels and compare them.")
    parser.add_argument("kernels", nargs="+", help="paths of rlm-blood programs")
    parser.add_argument("--delay", type=float, default=50, help="milliseconds that the host takes for an answer")
    parser.add_argument("--parallel", type=int, default=16, help="questions that the host takes at a time")
    parser.add_argument("--size", type=int, default=16, help="MiB of text")
    parser.add_argument("--errors", type=int, default=40, help="lines that the host is asked about")
    parser.add_argument("--runs", type=int, default=5, help="runs per task, of which the median counts")
    parser.add_argument("--limit", type=float, default=60, help="seconds after which a request or the end counts as hanging")
    options = parser.parse_intermixed_args()
    lines = make_log(options.size << 20, options.errors)
    failed = 0
    for path in options.kernels:
        try:
            failed += compare(path, options, lines)
        except (Broken, Refused, OSError) as error:
            failed += 1
            print(f"{path}: {error}", file=sys.stderr)
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
