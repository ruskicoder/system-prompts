"""A choice put to the user ends in a question dialog, and a decision table never buries it."""
import json
import unittest

from gov import Gov, h

TABLE = "| Option | Gain |\n|---|---|\n| Small one | light |\n| Big one | screens |\n"
STATUS = "| Item | State |\n|---|---|\n| release | installed |\n"
AUDIT = "| id | decision | tier | undo |\n|---|---|---|---|\n| D-1 | git push | T3 | none |\n"


def said(text):
    return {"type": "assistant", "message": {"content": [{"type": "text", "text": text}]}}


def called(name, data):
    return {"type": "assistant", "message": {"content": [{"type": "tool_use", "id": "t1", "name": name, "input": data}]}}


RESULT = {"type": "user", "message": {"content": [{"type": "tool_result", "tool_use_id": "t1", "content": "ok"}]}}


class AskDialog(Gov):
    def stop(self, *rows, reply="Done.", active=False):
        self.write_transcript(20_000, extra=list(rows))
        out = self.hook("audit_gate.py", self.payload("Stop", last_assistant_message=reply,
                                                      stop_hook_active=active))
        return json.loads(out) if out else {}

    def asks(self, *rows, **kw):
        return "harness ask" in self.stop(*rows, **kw).get("reason", "")

    def test_asking_leave_to_continue_is_refused(self):
        for reply in ("Half done. Shall I go on?", "Want me to fix the other one too?", "Tests pass. Proceed?",
                      "Should I merge it now?", "Shall I continue or stop?",
                      "May I read the containers and the check log, with no change anywhere?",
                      "Do I start with MeTube now?", "Do you confirm the read-only restatement?"):
            with self.subTest(reply=reply):
                self.assertIn("do not ask for leave", self.stop(reply=reply).get("reason", ""))

    def test_a_real_choice_is_not_a_leave_question(self):
        for reply in ("Which should I build first?", "Should I use SQLite or Postgres?",
                      "Shall I delete the old volume?"):
            with self.subTest(reply=reply):
                self.assertNotIn("do not ask for leave", self.stop(reply=reply).get("reason", ""))

    def test_stop_from_the_user_ends_the_work(self):
        order = {"type": "user", "message": {"content": "stop"}}
        self.assertEqual({}, self.stop(order, said("Stopped. Shall I go on later?"),
                                       reply="Stopped. Shall I go on later?"))

    def test_an_offer_after_an_interrupt_passes(self):
        cut = {"type": "user", "message": {"content": "[Request interrupted by user for tool use]"}}
        offer = "Stopped. Shall I go on?"
        self.assertEqual({}, self.stop(cut, said(offer), reply=offer))
        self.assertIsNone(self.decision(self.gate("mcp__ccd_turn__wrap_up", {"ask": "Should I go on?"})))

    def test_the_gate_refuses_a_leave_dialog(self):
        leave = {"questions": [{"question": "Shall I go on?", "options": [{"label": "Yes"}, {"label": "No"}]}]}
        choice = {"questions": [{"question": "Which service?", "options": [{"label": "Small"}, {"label": "Big"}]}]}
        self.assertEqual("deny", self.decision(self.gate("AskUserQuestion", leave)))
        self.assertIsNone(self.decision(self.gate("AskUserQuestion", choice)))
        self.assertEqual("deny", self.decision(self.gate("mcp__ccd_turn__wrap_up", {"ask": "Should I deploy it?"})))

    def test_an_option_table_needs_the_dialog(self):
        self.assertTrue(self.asks(said("Two ways.\n\n" + TABLE)))

    def test_a_question_in_the_next_step_box_needs_the_dialog(self):
        box = called("mcp__ccd_turn__wrap_up", {"ask": "Which sign-in service?", "recap": "facts saved"})
        self.assertTrue(self.asks(box, RESULT))

    def test_a_direct_question_needs_the_dialog(self):
        self.assertTrue(self.asks(reply="The plan is ready. Do you want the small service?"))

    def test_a_shown_dialog_settles_it(self):
        dialog = called("AskUserQuestion", {"questions": []})
        self.assertFalse(self.asks(said(TABLE), dialog, RESULT))

    def test_reports_do_not_ask(self):
        for text in (STATUS, AUDIT, "Installed. Nothing waits on you.", "I asked the builder why it failed."):
            with self.subTest(text=text[:30]):
                self.assertFalse(self.asks(reply=text))

    def test_an_earlier_turn_does_not_count(self):
        earlier = said(TABLE)
        answer = {"type": "user", "message": {"content": "the small one"}}
        self.assertFalse(self.asks(earlier, answer, said("Starting it.")))

    def test_an_old_question_is_not_raised_again_after_a_stop_or_an_event(self):
        old = called("mcp__ccd_turn__wrap_up", {"ask": "May I move the old images?"})
        ended = {"type": "system", "subtype": "stop_hook_summary"}
        event = {"type": "user", "isMeta": True, "message": {"content": "<task-notification>done</task-notification>"}}
        for boundary in (ended, event):
            with self.subTest(boundary=boundary["type"]):
                self.assertEqual({}, self.stop(old, RESULT, boundary, said("The build is done."), reply="Done."))

    def test_it_asks_once(self):
        self.assertFalse(self.asks(said(TABLE), active=True))

    def test_afk_never_asks(self):
        self.prompt("harness afk: on")
        self.assertFalse(self.asks(said(TABLE)))

    def test_the_user_can_switch_it_off(self):
        config = h.config_dir() / "harness.toml"
        config.parent.mkdir(parents=True, exist_ok=True)
        config.write_text("[ask]\nenabled = false\n")
        self.assertFalse(self.asks(said(TABLE)))


if __name__ == "__main__":
    unittest.main()
