"""Check that the benchmark notices kernels that fail, hang or ask more than they should."""

import contextlib
import io
import os
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

import tasks

# A kernel that answers each `execute` with 4. A test fills in what it does at the start, for
# each request and at the end.
FAKE = """#!{python}
import json, os, subprocess, sys, time
def put(**event): print(json.dumps(event), flush=True)
def leave_child():
    child = subprocess.Popen(["sleep", "60"])
    with open(__file__ + ".child", "w") as file: file.write(str(child.pid))
{start}
saves = runs = 0
for line in sys.stdin:
    request = json.loads(line)
    id, status = request["id"], "ok"
    if request["type"] == "host_reply": continue
    saves += "save" in request
    runs += request["type"] == "execute"
    {special}
    if status == "ok": put(event="result", id=id, text="4")
    else: put(event="error", id=id, ename="RequestError", evalue="refused")
    put(event="done", id=id, status=status)
{end}
"""
READY = 'put(event="ready", version="fake", features=["ask", "saved_texts"])'


def asks(id='"host-1"', question=repr(tasks.CAUSE_QUESTION), text='"cause=x"'):
    """Code of a fake kernel that puts one question. The arguments are code too."""
    return f'put(event="host_request", id={id}, data=dict(question={question}, text={text}))'


# A whole run and one more event in the same write.
BEHIND = (
    'print("\\n".join(json.dumps(event) for event in [dict(event="result", id=id, text="4"), dict(event="done", id=id, status="ok"),'
    f' dict(event="host_request", id="host-1", data=dict(question={tasks.CAUSE_QUESTION!r}, text="cause=x"))]), flush=True)'
)
NODES = " ".join(["4"] * 10)


def is_running(process):
    try:
        with open(f"/proc/{process}/stat") as file:
            return file.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (FileNotFoundError, ProcessLookupError):
        return False


class Tests(unittest.TestCase):
    def fake(self, special="pass", start=READY, end=""):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        path = os.path.join(folder.name, "kernel")
        with open(path, "w") as file:
            file.write(FAKE.format(python=sys.executable, special=special, start=start, end=end))
        os.chmod(path, 0o700)
        return path

    def start(self, special="pass", limit=20, delay=0):
        kernel = tasks.Kernel(self.fake(special), delay, limit)
        self.addCleanup(kernel.discard)
        return kernel

    def run_main(self, path, limit="20", *others):
        """Run the program with one task that needs 4 as its answer and one that is left out."""
        output, errors = io.StringIO(), io.StringIO()
        arguments = ["tasks.py", path, "--size", "1", "--errors", "1", "--runs", "2", "--delay", "0", "--limit", limit, *others]
        found = [("count", {"ask"}, tasks.scan, "4"), ("other", {"missing"}, tasks.scan, "4")]
        with mock.patch.object(sys, "argv", arguments), mock.patch.object(tasks, "make_tasks", lambda _: found):
            with contextlib.redirect_stdout(output), contextlib.redirect_stderr(errors):
                with self.assertRaises(SystemExit) as caught:
                    tasks.main()
        return caught.exception.code, output.getvalue(), errors.getvalue()

    def test_right_answers(self):
        kernel = self.start()
        wrong, questions, times = tasks.measure(kernel, tasks.look_again_saved, NODES, 2, 1)
        self.assertEqual((wrong, questions, len(times)), (set(), [0, 0], 2))
        kernel.close()

    def test_a_second_save_that_fails(self):
        kernel = self.start('if "save" in request and saves == 2: status = "error"')
        wrong, _, _ = tasks.measure(kernel, tasks.look_again_saved, NODES, 2, 1)
        self.assertEqual(wrong, {"error, RequestError: refused"})
        kernel.close()

    def test_a_healthy_kernel_gives_status_0(self):
        status, output, errors = self.run_main(self.fake())
        self.assertEqual((status, errors), (0, ""))
        self.assertRegex(output, r"count +right +0 .* ms")
        self.assertRegex(output, r"other +left out")

    def test_a_kernel_in_the_working_directory(self):
        with contextlib.chdir(os.path.dirname(self.fake())):
            status, output, errors = self.run_main("kernel")
        self.assertEqual((status, errors), (0, ""))
        self.assertIn("version fake", output)

    def test_kernels_before_and_behind_the_options(self):
        status, output, errors = self.run_main(self.fake(), "20", self.fake())
        self.assertEqual((status, errors), (0, ""))
        self.assertEqual(output.count("version fake"), 2)

    def test_a_kernel_behind_one_with_a_malformed_question(self):
        odd = self.fake(f"if runs: {asks(text=repr('no reason'))}")
        status, output, errors = self.run_main(odd, "20", self.fake())
        self.assertEqual(status, 1)
        self.assertIn(f"{odd}: malformed event", errors)
        self.assertRegex(output, r"count +right +0 ")

    def test_an_event_that_is_no_object_while_a_reply_is_due(self):
        kernel = self.start(f'if runs: {asks()}; print("null", flush=True)', delay=0.3)
        with self.assertRaisesRegex(tasks.Broken, "malformed event"):
            tasks.scan(kernel, 1)

    def test_an_answer_after_the_limit(self):
        kernel = self.start("time.sleep(0.5)", limit=5)
        kernel.limit = 0.3
        # Each wait finds something to read, as if the event had come just before a late look.
        found = lambda *wait: ([1] if wait[3] else [], [], [])
        with mock.patch.object(threading, "Timer"), mock.patch.object(tasks.select, "select", found):
            with self.assertRaisesRegex(tasks.Broken, "no answer within"):
                tasks.scan(kernel, 1)

    def test_runs_that_ask_differently_show_a_range(self):
        status, output, _ = self.run_main(self.fake(f"for i in range(runs): {asks(id='str(i)')}"))
        self.assertEqual(status, 0)
        self.assertRegex(output, r"count +right +1-2 ")

    def test_each_failure_gives_status_1(self):
        cases = {
            "a wrong answer": (dict(special='if runs == 2: id = put(event="result", id=id, text="5") or id; put(event="done", id=id, status="ok"); continue'), "WRONG"),
            "a failed request": (dict(special='if runs == 2: status = "error"'), "refused"),
            "a failed context": (dict(special='if request["type"] == "context": status = "error"'), "refused"),
            "no answer": (dict(special='if runs == 2: put(event="done", id=id, status="ok"); continue'), "WRONG"),
            "two results": (dict(special='if runs == 2: put(event="result", id=id, text="5")'), "unexpected event"),
            "an empty result": (dict(special='if runs == 2: put(event="result", id=id, text=None)'), "malformed event"),
            "a question without words": (dict(special=f"if runs == 2: {asks(question='None', text=repr('secret found'))}"), "malformed event"),
            "an unknown question": (dict(special=f"if runs == 2: {asks(question=repr('Why?'))}"), "malformed event"),
            "a question without a text": (dict(special=f"if runs == 2: {asks(text='4')}"), "malformed event"),
            "a question without a cause": (dict(special=f"if runs == 2: {asks(text=repr('cause= x'))}"), "malformed event"),
            "a question without a cell": (dict(special=f'if request["type"] == "context": {asks()}'), "unexpected event"),
            "a question without a name": (dict(special=f"if runs == 2: {asks(id='None')}"), "malformed event"),
            "a question with an empty name": (dict(special=f"if runs == 2: {asks(id=repr(''))}"), "malformed event"),
            "a question with a long name": (dict(special=f"if runs == 2: {asks(id='129 * repr(1)')}"), "malformed event"),
            "a question behind the end": (dict(special=f'if runs == 1 and "code" in request: {BEHIND}; continue'), "unexpected output"),
            "another request": (dict(special='if runs == 2: id = "other"'), "unexpected event"),
            "no ready": (dict(start='put(event="result", id="r1", text="4")'), "unexpected event"),
            "malformed ready": (dict(start='print("{", flush=True)\ntime.sleep(60)'), "malformed event"),
            "malformed features": (dict(start='put(event="ready", features=4)\ntime.sleep(60)'), "malformed event"),
            "features in one text": (dict(start='put(event="ready", features="ask")\ntime.sleep(60)'), "malformed event"),
            "an event without a name": (dict(special='if runs == 2: put(id=id)'), "malformed event"),
            "output at the end": (dict(end='put(event="result", id="r1", text="4")'), "unexpected output"),
            "a failure at the end": (dict(end="sys.exit(3)"), "ended with 3"),
            "a failure in between": (dict(special="if runs == 2: sys.exit(3)"), "ended with 3"),
            "an early end": (dict(special="if runs == 2: break"), "ended too early"),
        }
        for name, (parts, reason) in cases.items():
            with self.subTest(name):
                status, output, errors = self.run_main(self.fake(**parts))
                self.assertEqual(status, 1)
                self.assertIn(reason, output + errors)

    def test_a_kernel_that_hangs_leaves_nothing_behind(self):
        hang = "leave_child(); time.sleep(60)"
        cases = {
            "at the start": dict(start=hang),
            "in a request": dict(special=f"if runs == 2: {hang}"),
            "while the host writes": dict(start=f"{READY}\n{hang}"),
            "at the end": dict(end=hang),
            "without an output": dict(end=f"os.close(1); {hang}"),
        }
        for name, parts in cases.items():
            with self.subTest(name):
                path = self.fake(**parts)
                began = time.monotonic()
                status, _, errors = self.run_main(path, "1")
                self.assertEqual(status, 1)
                self.assertIn("no answer within", errors)
                self.assertLess(time.monotonic() - began, 20)
                self.check_child(path)

    def test_a_child_that_outlives_its_kernel(self):
        """The child keeps the output open, so that only the limit ends the wait for more of it."""
        for end in ("leave_child()", "leave_child(); sys.exit(3)"):
            with self.subTest(end):
                path = self.fake(end=end)
                status, _, errors = self.run_main(path, "1")
                self.assertEqual(status, 1)
                self.assertIn("no answer within", errors)
                self.check_child(path)

    def check_child(self, path):
        with open(path + ".child") as file:
            child = int(file.read())
        for _ in range(100):
            if not is_running(child):
                return
            time.sleep(0.02)
        self.fail("a child of the kernel still runs")


if __name__ == "__main__":
    unittest.main()
