"""The order ledger: typed messages stay open until the hooks find the proof."""
import datetime as dt
import json
import time
import unittest

from gov import Gov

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

    def test_requests_and_questions_are_orders(self):
        for text in ("Check and fix", "Do the deep vetting.", "https://example.com/a/repo vet this repo.",
                     "Certificate fail.", "why is the vault off?", "I want a durable harness",
                     "The bigger problem is the orchestrator keeps forgetting."):
            self.assertTrue(orders.is_order(text), text)

    def test_complaints_and_stray_keys_are_no_orders(self):
        for text in ("Dude, this session is so stupid.", "h5ertuybdsxa", "srt h", "Oh my god, you're so stupid.",
                     "You rotated the wrong name, so I deleted your successor.", "Nuh-uh. Nuh-uh.",
                     "No, this entire session is not useful."):
            self.assertFalse(orders.is_order(text), text)
        self.add(typed(self.now - 5, "Dude, this session is so stupid."))
        orders.sync(self.data())
        self.assertEqual(["open", "open"], self.status())

    def test_a_change_of_folder_keeps_one_ledger(self):
        moved = dict(self.data(), cwd=str(self.home))
        orders.sync(moved)
        self.assertEqual(["open", "open"], [o["status"] for o in orders.read(str(self.home), self.transcript)["orders"]])

    def test_no_wake_after_the_user_says_nothing_must_wake_them(self):
        self.add(typed(self.now - 5, "Make sure nothing wakes me tonight."))
        orders.sync(self.data())
        self.assertEqual("", orders.wake(self.data(), sleep=lambda _: None))

    def test_each_typed_message_is_one_open_order(self):
        orders.sync(self.data())
        self.assertEqual(["open", "open"], self.status())
        self.assertIn("#1 open | Install the harness", orders.listing(self.book()))

    def test_done_counts_only_with_proof_from_a_tool_result(self):
        self.claim(1, "done", "installed 196 tests passed")
        self.assertIn("not found", orders.check(self.data()))
        self.assertEqual("open", self.status()[0])
        self.add(*ran(self.now - 50, "run-tests", "installed 196 tests passed"))
        self.claim(1, "done", "installed 196 tests passed")
        orders.check(self.data())
        self.assertEqual("done", self.status()[0])

    def test_an_echo_of_the_proof_is_no_proof(self):
        self.add(*ran(self.now - 50, 'echo "installed and tested"', "installed and tested"))
        self.claim(1, "done", "installed and tested")
        orders.check(self.data())
        self.assertEqual("open", self.status()[0])

    def test_output_from_before_the_order_is_no_proof(self):
        self.add(*ran(self.now - 500, "run-tests", "all old tests passed"))
        self.claim(1, "done", "all old tests passed")
        orders.check(self.data())
        self.assertEqual("open", self.status()[0])

    def test_a_session_report_is_proof(self):
        self.add(report(self.now - 20, "D2: install checked on the box"))
        self.claim(1, "done", "install checked on the box")
        orders.check(self.data())
        self.assertEqual("done", self.status()[0])

    def test_only_a_question_can_be_answered_and_only_the_user_can_drop(self):
        self.assertIn("holds no question", self.claim(1, "answered"))
        self.claim(2, "answered")
        self.claim(1, "dropped", "forget the install")
        orders.check(self.data())
        self.assertEqual(["open", "answered"], self.status())
        self.add(typed(self.now - 5, "ok forget the install for now"))
        self.claim(1, "dropped", "forget the install")
        orders.check(self.data())
        self.assertEqual("dropped", self.status()[0])

    def test_the_turn_end_is_refused_once_for_untouched_orders(self):
        self.assertIn("Install the harness", orders.check(self.data()))
        self.assertEqual("", orders.check(self.data()))

    def test_an_idle_manager_with_open_orders_is_woken_a_few_times(self):
        woken = [orders.wake(self.data(), sleep=lambda _: None) for _ in range(5)]
        self.assertEqual(3, len([w for w in woken if w]))
        self.assertIn("open orders", woken[0])

    def test_stop_from_the_user_ends_the_wakes(self):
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
