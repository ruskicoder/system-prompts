"""The order ledger: typed messages stay open until the hooks find the proof."""
import datetime as dt
import json
import time
import unittest

from gov import Gov, h

import orders


def iso(at):
    return dt.datetime.fromtimestamp(at, dt.timezone.utc).isoformat()


def typed(at, text):
    return {"type": "user", "timestamp": iso(at), "origin": {"kind": "human"}, "message": {"content": text}}


def report(at, text):
    return {"type": "user", "timestamp": iso(at), "isMeta": True, "message": {"content": "..."},
            "origin": {"kind": "peer", "name": "Team lead D2", "body": text}}


def ran(at, command, output, call="c1"):
    return [{"type": "assistant", "timestamp": iso(at), "message": {"content": [
                {"type": "tool_use", "id": call, "name": "Bash", "input": {"command": command}}]}},
            {"type": "user", "timestamp": iso(at + 1), "message": {"content": [
                {"type": "tool_result", "tool_use_id": call, "content": output}]}}]


class Orders(Gov):
    def add(self, *rows):
        with open(self.transcript, "a") as handle:
            handle.writelines(json.dumps(r) + "\n" for r in rows)

    def data(self, event="Stop", **more):
        return {"session_id": "s1", "cwd": str(self.repo), "transcript_path": str(self.transcript),
                "hook_event_name": event, **more}

    def setUp(self):
        super().setUp()
        self.transcript.write_text("")
        self.now = time.time()
        self.add(report(self.now - 100, "D2: ready"), typed(self.now - 90, "Install the harness and test it today."),
                 typed(self.now - 80, "why is the vault off?"))
        orders.sync(self.data())

    def status(self):
        return [o["status"] for o in self.book()["orders"]]

    def book(self):
        return orders.read(str(self.repo), self.transcript)

    def claim(self, number, verb, proof=""):
        return orders.claim(str(self.repo), number, verb, proof, "s1", self.transcript)

    def mark(self, kind, words):
        return orders.mark(self.data(), kind, words)

    def test_the_mark_takes_only_words_of_the_message(self):
        self.assertIn("no typed message", self.mark("demand", "reinstall the harness"))
        self.assertEqual("order #1: demand", self.mark("demand", "Install the harness"))
        self.assertEqual("order #3: demand", self.mark("demand", "test it today"))
        self.assertEqual("order #2: question", self.mark("question", "why is the vault off?"))
        self.assertEqual(["open", "question", "open"], self.status())
        self.assertEqual(["Install the harness", "test it today"],
                         [o["text"] for o in self.book()["orders"] if o["status"] == "open"])
        orders.check(self.data())
        self.assertEqual(["open", "answered", "open"], self.status())

    def test_a_message_without_a_demand_is_marked_none(self):
        self.add(typed(self.now - 5, "Dude, this session is so stupid."))
        self.assertEqual("order #3: none", self.mark("none", "Dude, this session is so stupid."))

    def test_the_list_comes_once_and_then_only_changes(self):
        def said(prompt="go on", **more):
            return self.hook("orders.py", self.data("UserPromptSubmit", prompt=prompt, **more), "show")
        self.mark("demand", "Install the harness")
        first = said()
        self.assertIn("#1 open", first)
        self.assertIn("mark the message", first)
        second = said("and now?")
        self.assertIn("mark this message", second)
        self.assertNotIn("#1 open", second)
        self.assertLess(len(second), 400)
        self.assertEqual("", said('<cross-session-message from="local_1">done</cross-session-message>'))
        book = self.book()
        book["orders"][0].update(status="done", sid="s2", proof="4 passed")
        h.write_json(orders.path_of(str(self.repo), self.transcript), book)
        self.assertIn("#1 done", said('<cross-session-message from="local_1">done</cross-session-message>'))
        self.hook("orders.py", self.data("SessionStart", source="compact"), "show")
        self.assertIn("do the open ones", said())

    def test_a_parallel_hook_does_not_bring_the_list_back(self):
        """The app runs the prompt hooks at the same time. The mode hook read the session file first, and saved last."""
        import io
        import sys
        from unittest import mock

        import mode_hook
        payload = json.dumps(self.data("UserPromptSubmit", prompt="go on"))
        real = h.compute_mode

        def meanwhile(*args, **more):
            self.hook("orders.py", self.data("UserPromptSubmit", prompt="go on"), "show")
            return real(*args, **more)
        with mock.patch.object(h, "compute_mode", meanwhile), mock.patch.object(sys, "argv", ["mode_hook.py", "prompt"]), \
                mock.patch.object(sys, "stdin", io.StringIO(payload)), mock.patch.object(sys, "stdout", io.StringIO()):
            mode_hook.main()
        self.assertTrue(h.load_session("s1")["orders"]["seen"])
        self.assertTrue(h.load_session("s1")["last_mode"])

    def test_a_deadline_mark_needs_a_schedule_line(self):
        import book
        self.mark("deadline", "test it today")
        self.mark("question", "why is the vault off?")
        self.assertIn("no schedule line", orders.check(self.data()))
        book.add_item(self.data(), "schedule", "Test", quote="test it today", at="2099-01-01 10:00")
        orders.check(self.data())
        self.assertEqual(["filed", "answered"], self.status())

    def test_a_missing_mark_refuses_the_turn_end_three_times(self):
        for _ in range(3):
            self.assertIn("no mark", orders.check(self.data(stop_hook_active=True)))
        self.assertEqual("", orders.check(self.data(stop_hook_active=True)))
        self.assertEqual(["unmarked", "unmarked"], self.status())

    def test_old_open_orders_come_over_unmarked_and_settled_ones_stay(self):
        import history
        old = history.beside(str(self.repo), self.transcript, ".x.orders.json")
        row = {"id": 5, "at": self.now - 90000, "sid": "s1", "text": "Improve the harness.", "status": "open",
               "proof": "", "claim": None, "nagged": True}
        closed = dict(row, id=6, text="Old closed.", status="done")
        again = dict(row, id=7, text="Old closed.")
        old.write_text(json.dumps({"orders": [row, closed, again]}))
        before = old.read_text()
        orders.path_of(str(self.repo), self.transcript).unlink()
        where = history.transcript_of
        history.transcript_of = lambda sid: str(self.transcript)
        try:
            book = orders.sync(self.data())
            book = orders.sync(self.data())
        finally:
            history.transcript_of = where
        texts = [o["text"] for o in book["orders"]]
        self.assertEqual(1, texts.count("Improve the harness."))
        self.assertNotIn("Old closed.", texts)
        self.assertEqual(before, old.read_text())

    def test_a_change_of_folder_keeps_one_ledger(self):
        moved = dict(self.data(), cwd=str(self.home))
        orders.sync(moved)
        self.assertEqual(["unmarked"] * 2, [o["status"] for o in orders.read(str(self.home), self.transcript)["orders"]])

    def test_no_wake_after_the_user_says_nothing_must_wake_them(self):
        self.mark("demand", "Install the harness")
        self.add(typed(self.now - 5, "Make sure nothing wakes me tonight."))
        orders.sync(self.data())
        self.assertEqual("", orders.wake(self.data(), sleep=lambda _: None))

    def test_each_typed_message_is_one_unmarked_entry(self):
        orders.sync(self.data())
        self.assertEqual(["unmarked", "unmarked"], self.status())
        self.assertIn("#1 unmarked | Install the harness", orders.listing(self.book()))
        self.assertIn("mark the message", orders.listing(self.book(), typed=True))

    def test_done_counts_only_with_proof_from_a_tool_result(self):
        self.claim(1, "done", "installed 196 tests passed")
        self.assertIn("not found", orders.check(self.data()))
        self.assertEqual("unmarked", self.status()[0])
        self.add(*ran(self.now - 50, "run-tests", "installed 196 tests passed"))
        self.claim(1, "done", "installed 196 tests passed")
        orders.check(self.data())
        self.assertEqual("done", self.status()[0])

    def test_an_echo_of_the_proof_is_no_proof(self):
        self.add(*ran(self.now - 50, 'echo "installed and tested"', "installed and tested"))
        self.claim(1, "done", "installed and tested")
        orders.check(self.data())
        self.assertEqual("unmarked", self.status()[0])

    def test_output_from_before_the_order_is_no_proof(self):
        self.add(*ran(self.now - 500, "run-tests", "all old tests passed"))
        self.claim(1, "done", "all old tests passed")
        orders.check(self.data())
        self.assertEqual("unmarked", self.status()[0])

    def test_a_session_report_is_proof(self):
        self.add(report(self.now - 20, "D2: install checked on the box"))
        self.claim(1, "done", "install checked on the box")
        orders.check(self.data())
        self.assertEqual("done", self.status()[0])

    def test_only_the_user_can_drop(self):
        self.claim(1, "dropped", "forget the install")
        orders.check(self.data())
        self.assertEqual("unmarked", self.status()[0])
        self.add(typed(self.now - 5, "ok forget the install for now"))
        self.claim(1, "dropped", "forget the install")
        orders.check(self.data())
        self.assertEqual("dropped", self.status()[0])

    def test_the_turn_end_is_refused_once_for_an_untouched_demand(self):
        self.mark("demand", "Install the harness")
        self.mark("question", "why is the vault off?")
        self.assertIn("Install the harness", orders.check(self.data()))
        self.assertEqual("", orders.check(self.data()))

    def test_an_idle_manager_with_open_demands_is_woken_a_few_times(self):
        self.mark("demand", "Install the harness")
        woken = [orders.wake(self.data(), sleep=lambda _: None) for _ in range(5)]
        self.assertEqual(3, len([w for w in woken if w]))
        self.assertIn("open orders", woken[0])

    def test_stop_from_the_user_ends_the_wakes(self):
        self.mark("demand", "Install the harness")
        self.add(typed(self.now - 5, "stop"))
        orders.sync(self.data())
        self.assertEqual("", orders.wake(self.data(), sleep=lambda _: None))

    def test_a_turn_the_user_did_not_start_gets_no_dialog(self):
        import ask
        box = {"type": "assistant", "message": {"content": [
            {"type": "tool_use", "name": "mcp__ccd_turn__wrap_up", "input": {"ask": "Which colour?"}}]}}
        beat = {"type": "user", "isMeta": True, "message": {"content": "PM heartbeat."}}
        self.transcript.write_text("".join(json.dumps(r) + "\n" for r in (beat, box)))
        self.assertEqual("", ask.stop_reason(self.data(), str(self.repo)))
        mine = typed(self.now, "pick a colour")
        self.transcript.write_text("".join(json.dumps(r) + "\n" for r in (mine, box)))
        self.assertIn("harness ask", ask.stop_reason(self.data(), str(self.repo)))


if __name__ == "__main__":
    unittest.main()
