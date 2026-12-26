"""Checks the agent's own logic with a scripted model and a scripted compiler: python3 -m unittest"""
import unittest
from types import SimpleNamespace
from unittest import mock

import agent

GOOD = "```rattle\nif a > 255 - b { 255 } else { a + b }\n```\n```antt\nproof\n```"


class ScriptedModel:
    """Stands in for the OpenAI client and records what it was sent."""

    def __init__(self, *answers):
        self.answers, self.sent = list(answers), []
        self.chat = SimpleNamespace(completions=SimpleNamespace(create=self.create))

    def create(self, messages, **_):
        self.sent.append(list(messages))
        return SimpleNamespace(
            usage=SimpleNamespace(prompt_tokens=1_000_000, completion_tokens=1_000_000),
            choices=[SimpleNamespace(message=SimpleNamespace(content=self.answers.pop(0)))])


class Parse(unittest.TestCase):
    def refused(self, answer):
        with self.assertRaises(agent.Rejected):
            agent.parse(answer, agent.banned_words("sat_add"))

    def test_takes_both_blocks(self):
        body, proof = agent.parse(GOOD, agent.banned_words("sat_add"))
        self.assertEqual(body, "if a > 255 - b { 255 } else { a + b }")
        self.assertEqual(proof, "proof\n")

    def test_body_cannot_leave_its_function(self):
        self.refused("```rattle\na }\npub fn other() { 0\n```")
        self.refused("```rattle\n// {\n0 } fn other() {\n```")
        self.refused("```rattle\n{ a\n```")

    def test_refuses_what_it_should(self):
        self.refused("The answer is a + b.")
        self.refused("```rattle\na.saturating_add(b)\n```")
        self.refused("```rattle\na\n```\n```antt\nmod proofs where\n```")


class Loop(unittest.TestCase):
    def run_with(self, model, verdicts, attempts=5):
        with mock.patch.object(agent, "prove", side_effect=verdicts) as prove, mock.patch("builtins.print"):
            return agent.run_once(model, "sat_add", ["MANUAL"], attempts), prove

    def test_sends_the_refusal_back(self):
        model = ScriptedModel(GOOD, GOOD)
        run, _ = self.run_with(model, [(False, "open goal: returns"), (True, "")])
        self.assertTrue(run["proven"])
        self.assertEqual(len(run["attempts"]), 2)
        self.assertIn("open goal: returns", model.sent[1][-1]["content"])
        self.assertAlmostEqual(run["cost_usd"], 2.4)

    def test_a_rejected_answer_never_reaches_the_compiler(self):
        run, prove = self.run_with(ScriptedModel("no code", GOOD), [(True, "")])
        self.assertEqual(prove.call_count, 1)
        self.assertEqual([attempt["proven"] for attempt in run["attempts"]], [False, True])

    def test_gives_up(self):
        run, _ = self.run_with(ScriptedModel(GOOD, GOOD), [(False, "x"), (False, "x")], attempts=2)
        self.assertFalse(run["proven"])

    def test_the_prompt_has_what_the_model_needs(self):
        text = "".join(message["content"] for message in agent.first_messages("sat_add", ["MANUAL"]))
        for part in ("MANUAL", "specs.saturated a b", "min (a + b) 255", "saturating_"):
            self.assertIn(part, text)


if __name__ == "__main__":
    unittest.main()
