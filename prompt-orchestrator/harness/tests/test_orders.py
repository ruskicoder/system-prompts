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
        return [o["status"] for o in orders.read(str(self.repo))["orders"]]

    def claim(self, number, verb, proof=""):
        return orders.claim(str(self.repo), number, verb, proof, "s1")

    def test_each_typed_message_is_one_open_order(self):
        orders.sync(self.data())
        self.assertEqual(["open", "open"], self.status())
        self.assertIn("#1 open | Install the harness", orders.listing(orders.read(str(self.repo))))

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


if __name__ == "__main__":
    unittest.main()
