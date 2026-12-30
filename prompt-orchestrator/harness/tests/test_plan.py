"""The plan of the day: slots from the table, the board, the turn end, the status, and an evening replayed."""
import datetime as dt
import json
import time
import unittest
from pathlib import Path

from gov import SCRIPTS, Gov, h

import book
import history
import ledger
import orders
import plan
import rotation
from test_history import called, iso, report, typed

HEAD = "| Time | Who | Item | Proof | Drop rule | Needs the user |\n|---|---|---|---|---|---|\n"
ROWS = [
    "| 16:30 to 17:30 | B1 | one release build | release sums | not green 17:00, out | none |",
    "| 20:50 to 21:10 | E6 | part F | codes | | |",
    "| 21:10 to 21:45 | F4, user | image pull, allow list, first start | `Healthy` | after 23:00, out | panel password |",
    "| 21:45 to 22:15 | F4 | access roles | proofs a, b | failed proof, old rules | |",
    "| 20:30 to 01:00 | M1, A11 | gate, then the trial | pictures, green | 40 minutes each | |",
    "| 00:55 to 05:05 | D10 | readings | figures | none | |",
    "| 05:10 | E6 | trim | pool | | |",
    "| 08:30 to 09:45 | A11 | names | read back | | |"]
DAY = dt.date(2099, 12, 30)  # far ahead, so no real clock closes a slot


def at(clock, days=0):
    hour, minute = map(int, clock.split(":"))
    return dt.datetime(2099, 12, 30, hour, minute).timestamp() + days * 86400


class Plan(Gov):
    title = "Orchestrator 42"

    def setUp(self):
        super().setUp()
        self.rows = [{"type": "custom-title", "customTitle": self.title},
                     called(time.time() - 900, "mcp__ccd_session__start_session", title="Team lead F4"),
                     report(time.time() - 800, "F4: ready")]
        self.file = self.repo / "night-plan.md"
        self.put(ROWS)
        self.save()
        self.seat()

    def put(self, rows, tail=""):
        self.file.write_text("# Plan\n\n" + HEAD + "\n".join(rows) + "\n\n" + tail)

    def save(self, *more):
        self.rows += more
        self.transcript.write_text("".join(json.dumps(r) + "\n" for r in self.rows))

    def seat(self, sid=None, **sprint):
        with h.lock(sid or self.sid):
            ctx = ledger.Ctx(sid or self.sid)
            ctx.session["book"] = {"read": True, "worked": True, "noted": time.time(), "offset": 0}
            ctx.session["sprint"] = sprint
            ctx.save()

    @property
    def data(self):
        return self.payload("Stop")

    @property
    def here(self):
        return book.folder(self.data)

    def load(self):
        said = plan.load(self.data, str(self.file), DAY.isoformat())
        self.assertIn("plan: loaded", said)
        return said

    def user_says(self, text, when=None):
        self.save(typed(when or time.time(), text))


class Table(Plan):
    def test_the_rows_are_copied_word_for_word_and_midnight_rolls(self):
        self.assertIn("loaded 8 rows, 8 new", self.load())
        slots = plan.state(self.here)["slots"]
        self.assertEqual("image pull, allow list, first start", slots["L-3"]["text"])
        self.assertEqual((at("20:30"), at("01:00", 1)), (slots["L-5"]["start"], slots["L-5"]["end"]))
        self.assertEqual((at("00:55", 1), at("05:05", 1)), (slots["L-6"]["start"], slots["L-6"]["end"]))
        self.assertEqual((at("05:10", 1), at("05:40", 1)), (slots["L-7"]["start"], slots["L-7"]["end"]))
        self.assertEqual(["L-3"], [k for k, s in slots.items() if s["user"]])
        self.assertEqual(7, slots["L-3"]["refs"][0]["line"])

    def test_one_bad_row_refuses_the_whole_load_and_is_named(self):
        for bad, part in (("| 22:20, 00:10 | M1 | image build | sums | | |", "22:20, 00:10"),
                          ("| 25:00 | M1 | image build | sums | | |", "25:00"),
                          ("| 22:20 | M1 | image build | sums | |", "5 cells"),
                          ("| 22:20 | user | first start | sums | | |", "holds no reason"),
                          ("| 22:20 | M1 | | sums | | |", "Who and Item")):
            with self.subTest(bad=bad):
                self.put([*ROWS, bad])
                said = plan.load(self.data, str(self.file), DAY.isoformat())
                self.assertIn("refused, nothing loaded: line 13", said)
                self.assertIn(part, said)
                self.assertEqual({}, plan.state(self.here)["slots"])

    def test_a_second_load_keeps_unchanged_slots_and_names_the_replaced_ones(self):
        self.load()
        self.save(called(time.time(), "Bash", command="make"), report(time.time() + 1, "B1: release sums are equal"))
        self.assertEqual("plan: L-1 done", plan.change(self.data, "done", "L-1", proof="release sums are equal"))
        self.put([*ROWS[:3], "| 22:00 to 22:30 | F4 | access roles | proofs a, b | | |", *ROWS[4:]])
        said = self.load()
        self.assertIn("8 rows, 1 new", said)
        self.assertIn("L-4 access roles", said)
        slots = plan.state(self.here)["slots"]
        self.assertEqual(("done", "replaced", "open"), tuple(slots[k]["state"] for k in ("L-1", "L-4", "L-9")))

    def test_older_code_skips_the_new_kinds(self):
        self.load()
        for kind in book.KINDS:
            self.assertEqual([], [i for i in book.alive(self.here) if i["kind"] == kind])
        self.assertIn("kind must be", book.add_item(self.data, "slot", "x"))


class Board(Plan):
    def test_the_board_names_late_running_and_next_slots(self):
        self.load()
        first = plan.board(self.here, at("21:10"))
        self.assertIn("LATE L-1 16:30 one release build", first)
        self.assertIn('NOW L-3 21:10 to 21:45 image pull, allow list, first start (F4, user) proof "`Healthy`"', first)
        self.assertIn("NEXT L-4 21:45 access roles", first)
        self.assertIn("LATE L-3 21:10", plan.board(self.here, at("21:46")))
        whole = book.board(self.data, at("21:46"))
        self.assertIn("plan: LATE", whole)
        self.assertIn("open demands", whole)
        self.assertLessEqual(len(whole), 900)

    def test_no_plan_means_no_text(self):
        self.assertEqual("", plan.board(self.here, at("21:10")))
        self.assertNotIn("plan:", book.board(self.data))

    def test_a_changed_table_is_named_and_other_text_is_not(self):
        self.load()
        self.put(ROWS, tail="A note of the planner.\n")
        self.assertNotIn("load again", plan.board(self.here, at("21:10")))
        self.put(ROWS[1:])
        self.assertIn("plan file changed, load again", plan.board(self.here, at("21:10")))

    def test_the_prompt_hook_and_the_ledger_carry_the_plan(self):
        self.load()
        out = self.hook("book.py", self.payload("UserPromptSubmit", prompt="go on"), "brief")
        self.assertIn("plan: NEXT L-1 16:30", out)
        text = Path(book.render(self.data)).read_text()
        self.assertRegex(text, r"## Plan\n- \*\*L-1\*\* NEXT 30/12 16:30 to 17:30 one release build \| B1")
        self.assertIn("needs the user: panel password", text)
        self.assertIn("night-plan.md#L7", text)


class TurnEnd(Plan):
    def setUp(self):
        super().setUp()
        self.load()

    def accept(self):
        self.user_says("yes, I do the panel step", time.time() + 1)
        self.assertEqual("plan: accepted L-3", plan.accept(self.data, "I do the panel step"))

    def test_a_slot_end_is_asked_once(self):
        self.accept()
        said = plan.check(self.data, at("17:31"))
        self.assertIn("harness plan: L-1 ended 17:30 with no proof. Run", said)
        self.assertEqual("", plan.check(self.data, at("17:40")))
        later = plan.check(self.data, at("22:20"))
        self.assertIn("L-2 ended 21:10 with no proof. L-3 ended 21:45 with no proof. L-4 ended 22:15", later)
        self.assertEqual(1, later.count("plan done"))

    def test_the_proof_must_exist_after_the_load(self):
        self.assertIn("no tool result", plan.change(self.data, "done", "L-1", proof="release sums are equal"))
        self.assertIn("8 characters", plan.change(self.data, "done", "L-1", proof="ok"))
        self.save(report(time.time() + 1, "B1: release sums are equal"))
        self.assertEqual("plan: L-1 done", plan.change(self.data, "done", "L-1", proof="release sums are equal"))
        self.assertIn("already done", plan.change(self.data, "drop", "L-1"))

    def test_reading_the_plan_is_no_proof(self):
        def result(name, text, **given):
            call = called(time.time() + 1, name, **given)
            call["message"]["content"][0]["id"] = name + text[:4]
            return call, {"type": "user", "timestamp": iso(time.time() + 1), "message": {"content": [
                {"type": "tool_result", "tool_use_id": name + text[:4], "content": text}]}}
        self.save(*result("Read", "| release sums |", file_path=str(self.file)))
        self.assertIn("refused", plan.change(self.data, "done", "L-1", proof="release sums"))
        self.save(*result("Bash", "release sums: equal", command="make check"))
        self.assertEqual("plan: L-1 done", plan.change(self.data, "done", "L-1", proof="release sums"))

    def test_user_rows_need_the_users_yes(self):
        said = plan.check(self.data, at("16:00"))
        self.assertIn("1 row gives work to the user without the user's yes: L-3 image pull", said)
        self.assertIn('("panel password")', said)
        self.assertEqual("", plan.check(self.data, at("16:01")))
        self.assertIn("never typed", plan.accept(self.data, "yes to all of it"))
        self.accept()

    def test_a_step_that_waits_for_a_silent_user_is_named(self):
        self.accept()
        self.assertNotIn("waits for", plan.check(self.data, at("21:20")))
        said = plan.check(self.data, at("21:25"))
        self.assertIn('L-3 waits for the user since 21:10. The user typed nothing here since then. Reason on file: '
                      '"panel password"', said)
        self.assertEqual("", plan.check(self.data, at("21:30")))

    def test_a_user_who_typed_is_not_waited_for(self):
        self.accept()
        self.user_says("I am at the panel now", at("21:12"))
        history.keep(self.data)  # the hook copies the new rows before the check
        self.assertNotIn("waits for", plan.check(self.data, at("21:30")))

    def test_a_later_order_asks_for_the_slots_it_changes(self):
        self.accept()
        plan.check(self.data, at("16:00"))
        self.user_says("move the names to tonight", time.time() + 2)
        orders.mark(self.data, "demand", "move the names to tonight")
        number = orders.read(str(self.repo), self.transcript)["orders"][-1]["id"]
        said = plan.check(self.data, at("16:01"))
        self.assertIn(f"order #{number} came after the plan load", said)
        self.assertEqual("", plan.check(self.data, at("16:02")))
        (self.here / "plan-state.json").unlink()  # asked again only while the order is unsettled
        self.assertIn("never typed", plan.change(self.data, "move", "L-8", at="22:30", quote="names at once"))
        self.assertIn("plan: L-8 move to 22:30 to 23:45",
                      plan.change(self.data, "move", "L-8", at="2099-12-30 22:30", quote="names to tonight"))
        self.assertEqual("", plan.check(self.data, at("16:03")))

    def test_keep_settles_an_order(self):
        self.accept()
        self.user_says("check the fan as well", time.time() + 2)
        orders.mark(self.data, "demand", "check the fan as well")
        number = orders.read(str(self.repo), self.transcript)["orders"][-1]["id"]
        self.assertIn("changes no slot", plan.keep(self.data, number))
        self.assertEqual("", plan.check(self.data, at("16:00")))

    def test_a_new_slot_needs_the_users_words(self):
        given = {"time": "2099-12-30 23:00", "who": "F4", "item": "fan", "proof": "", "drop": "", "needs": ""}
        self.assertIn("never typed", plan.add(self.data, dict(given), "check the fan"))
        self.user_says("check the fan as well", time.time() + 2)
        self.assertIn("plan: L-9 added, 23:00 to 23:30", plan.add(self.data, dict(given), "check the fan"))
        self.assertEqual("open", plan.state(self.here)["slots"]["L-9"]["state"])

    def test_only_the_session_in_charge_is_asked(self):
        for sprint in ({"stood_down": True}, {"paused": True}):
            with self.subTest(sprint=sprint):
                self.seat(**sprint)
                self.assertEqual(("", ""), (plan.check(self.data, at("23:00")), plan.report(self.data, at("23:00"))))
        self.seat()
        ctx = ledger.Ctx(self.sid)
        ctx.session["book"]["worked"] = False  # a standby that only read the ledger
        ctx.save()
        self.assertEqual("", plan.check(self.data, at("23:00")))
        self.seat()
        self.rows[0]["customTitle"] = "Team lead F4"
        self.save()
        self.assertEqual("", plan.check(self.data, at("23:00")))

    def test_the_stop_hook_refuses_first_and_shows_the_status_after(self):
        first = json.loads(self.hook("book.py", self.payload("Stop"), "check"))
        self.assertIn("harness plan: 1 row gives work", first["reason"])
        self.assertNotIn("systemMessage", first)
        second = json.loads(self.hook("book.py", self.payload("Stop"), "check"))
        self.assertTrue(second["systemMessage"].startswith("Plan "))
        self.assertIn("\nNEXT L-1 16:30 one release build | B1", second["systemMessage"])
        self.assertEqual("", self.hook("book.py", self.payload("Stop"), "check"))

    def test_an_open_plan_ends_the_30_minute_refusal(self):
        (self.repo / ".harness.toml").write_text('[sprint]\nuntil = "2099-12-31 10:00"\n')
        self.assertNotIn("no status", book.check(self.data))
        for name in list(plan.state(self.here)["slots"]):
            plan.change(self.data, "drop", name)
        self.assertIn("no status", book.check(self.data))


class Status(Plan):
    def test_the_text_is_built_from_the_slots(self):
        self.load()
        self.save(report(time.time() + 1, "E6: codes read PASS"))
        for name in ("L-1", "L-5", "L-6", "L-7", "L-8"):
            plan.change(self.data, "drop", name)
        h.write_json(plan.shown_path(self.here), {"shown_at": time.time()})
        time.sleep(0.01)
        plan.change(self.data, "done", "L-2", proof="codes read PASS")
        since = plan.clock(h.read_json(plan.shown_path(self.here), {})["shown_at"])
        self.assertEqual(
            "Plan 30/12 21:50\n"
            "LATE L-3 21:10 image pull, allow list, first start | F4, user | 5 min over\n"
            "NOW  L-4 21:45 to 22:15 access roles | F4\n"
            'Needs you: L-3 ("panel password")\n'
            f'Changed since {since}: L-2 done ("codes read PASS")', plan.status(self.here, at("21:50")))

    def test_the_status_comes_on_a_change_and_after_30_minutes(self):
        self.load()
        self.assertTrue(plan.report(self.data, at("21:11")))
        self.assertEqual("", plan.report(self.data, at("21:30")))
        self.assertTrue(plan.report(self.data, at("21:41")))  # 30 minutes
        self.assertTrue(plan.report(self.data, at("21:45")))  # L-3 ended, L-4 began
        self.assertEqual("", plan.report(self.data, at("21:46")))
        book.add_item(self.data, "problem", "the image pull failed", evidence=["src/a.py:1"])
        self.assertTrue(plan.report(self.data, at("21:47")))  # a fault counts as a change

    def test_a_finished_plan_is_shown_once_more_and_then_not(self):
        self.load()
        for name in list(plan.state(self.here)["slots"]):
            plan.change(self.data, "drop", name)
        self.assertIn("dropped", plan.report(self.data, at("21:00")))
        self.assertEqual("", plan.report(self.data, at("23:00")))

    def test_the_command_line(self):
        projects = self.home / ".claude" / "projects" / self.home.name
        projects.mkdir(parents=True)
        self.transcript = projects / f"{self.sid}.jsonl"  # where the command looks the session up
        self.save()
        self.assertIn("no plan is loaded", self.ctl("plan", "status").stdout)
        self.assertEqual(2, self.ctl("plan", "load", "night-plan.md").returncode)
        done = self.ctl("plan", "load", "night-plan.md", "--day", "2099-12-30")
        self.assertEqual((0, True), (done.returncode, "loaded 8 rows" in done.stdout), done.stderr)
        self.assertIn("NEXT L-1", self.ctl("plan", "status").stdout)
        self.assertEqual(0, self.ctl("plan", "drop", "L-1").returncode)
        self.assertEqual(2, self.ctl("plan", "drop", "L-1").returncode)
        self.assertNotIn("**L-1**", (self.repo / "ignore" / "ledger" / "LEDGER.md").read_text())


class Replay(Plan):
    """The evening of orchestrator 44 with a fixed clock. 42 loaded the plan, 43 closed the earlier slots."""

    def test_the_successor_meets_each_check_at_its_minute(self):
        self.load()
        self.user_says("fine, the panel step is mine", time.time() + 1)
        plan.accept(self.data, "the panel step is mine")
        for name in ("L-1", "L-2"):
            plan.change(self.data, "drop", name)
        self.seat(stood_down=True)
        self.sid, self.transcript = "s44", self.transcript.with_name("s44.jsonl")
        self.rows = [{"type": "custom-title", "customTitle": "Orchestrator 44 (standby)"},
                     report(time.time(), "take over")]
        self.save()
        self.seat()
        self.assertIn("NEXT L-3 21:10 image pull", plan.board(self.here, at("20:42")))
        self.assertEqual("", plan.check(self.data, at("20:46")))
        shown = [m for m in range(20 * 60 + 46, 22 * 60 + 12, 2)
                 if plan.report(self.data, at(f"{m // 60}:{m % 60:02d}"))]
        self.assertTrue(4 <= len(shown) <= 6, shown)  # 43 model texts in the real evening
        self.assertIn("L-3 waits for the user since 21:10", plan.check(self.data, at("21:25")))
        self.assertIn("L-3 ended 21:45 with no proof", plan.check(self.data, at("21:50")))
        self.assertRegex(plan.status(self.here, at("22:24")), r"LATE L-3 .*39 min over")
        self.user_says("I need it under its name", time.time() + 3)
        orders.mark(self.data, "demand", "I need it under its name")
        self.assertIn("came after the plan load", plan.check(self.data, at("22:26")))


class Handover(unittest.TestCase):
    def test_the_handover_file_is_short_and_the_ledger_holds_the_rest(self):
        for part in ("8 KB at most", "LEDGER.md", "In a project without that ledger", "no other file first"):
            self.assertIn(part, rotation.HOW)
        skill = " ".join((SCRIPTS.parent / "skills" / "governance.md").read_text(encoding="utf-8").split())
        for part in ("8 KB at most", "do not copy the ledger", "plan load"):
            self.assertIn(part, skill)


if __name__ == "__main__":
    unittest.main()
