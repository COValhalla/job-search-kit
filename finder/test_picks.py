"""Tests for replies, job folders and drafts (finder/picks.py) and the scorer's use of verdicts.

Intent: a reply such as "1 yes, 3 no too senior" is read; the yes job becomes
jobs/<company>_<role>/<company>_<role>.md; the no reason is fed to later scoring; each yes gets a
draft cv.yaml and PDF built only from context/ and timeline/, with no em dash (AGENTS.md rule 5).
The Claude call and the render are stubbed; postings are real fixtures.

Run: python3 finder/test_picks.py
"""

import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import finder as F  # noqa: E402
import test_support  # noqa: E402,F401  (points the finder at the sample people, Pat and Sam)
import picks as P  # noqa: E402
from test_support import fixture, real_postings, sandbox, shown_item  # noqa: E402

DIGEST_ID = "<digest-1@test.invalid>"


def first_posting():
    return F.parse_ashby(fixture("ashby_linear"), {"slug": "linear", "name": "Linear"})[0]


def digest_state(items, day="2026-11-01"):
    state = {"picks": {}, "digests": {}, "replies": {"last_uid": 0}, "verdicts": []}
    P.remember_digest(state, DIGEST_ID, day, items)
    return state


def reply(text, in_reply_to=DIGEST_ID, uid=7):
    return {"uid": uid, "from": "pat@example.test", "subject": "Re: Job digest",
            "message_id": f"<r{uid}@example.test>", "in_reply_to": in_reply_to, "references": in_reply_to,
            "text": text}


class ParseReplies(unittest.TestCase):
    def test_numbered_yes_and_no_with_a_reason(self):
        self.assertEqual(P.parse_verdicts("1 yes, 3 no too senior"), [
            {"n": 1, "verdict": "yes", "reason": ""},
            {"n": 3, "verdict": "no", "reason": "too senior"},
        ])

    def test_one_per_line_and_a_comma_inside_a_reason_is_kept(self):
        got = P.parse_verdicts("1 yes\n3 no too senior, Series A company\n4 skip")
        self.assertEqual([(v["n"], v["verdict"]) for v in got], [(1, "yes"), (3, "no"), (4, "skip")])
        self.assertEqual(got[1]["reason"], "too senior, Series A company")

    def test_word_first_form(self):
        self.assertEqual(P.parse_verdicts("yes 2"), [{"n": 2, "verdict": "yes", "reason": ""}])

    def test_years_of_experience_is_not_a_verdict(self):
        got = P.parse_verdicts("1 yes, 2 years of experience asked")
        self.assertEqual([v["n"] for v in got], [1])

    def test_quoted_digest_below_the_reply_is_dropped(self):
        text = "1 yes\n\nOn Sun, Nov 1, 2026 at 6:31 AM, Jobs wrote:\n> 2 no too senior\n> 3 yes\n"
        self.assertEqual([(v["n"], v["verdict"]) for v in P.parse_verdicts(P.reply_part(text))], [(1, "yes")])

    def test_slug_drops_accents_and_punctuation(self):
        self.assertEqual(P.slug("Zoë Co., Inc.", 30), "zoe_co_inc")


class ApplyReplies(unittest.TestCase):
    def test_yes_saves_the_posting_and_no_is_kept_with_its_reason(self):
        posting = first_posting()
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp) as jobs:
            state = digest_state([shown_item(posting, 1), shown_item(real_postings()[1], 2)])
            lines = P.apply_reply(reply("1 yes, 2 no too senior"), state, "2026-11-02")
            folder = state["picks"][posting["key"]]["folder"]
            self.assertTrue(os.path.isdir(os.path.join(jobs, folder)))
            posting_file = os.path.join(jobs, folder, f"{folder}.md")
            with open(posting_file, encoding="utf-8") as f:
                self.assertIn(posting["text"].strip()[:60], f.read())
            self.assertTrue(os.path.exists(os.path.join(jobs, folder, "evaluation.md")))
            self.assertEqual(state["picks"][posting["key"]]["draft"], "pending")
            self.assertEqual([(v["verdict"], v["reason"]) for v in state["verdicts"]],
                             [("yes", ""), ("no", "too senior")])
            self.assertTrue(any("saved as jobs/" in ln for ln in lines))

    def test_second_yes_for_the_same_job_does_not_save_twice(self):
        posting = first_posting()
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp):
            state = digest_state([shown_item(posting, 1)])
            P.apply_reply(reply("1 yes"), state, "2026-11-02")
            lines = P.apply_reply(reply("1 yes", uid=8), state, "2026-11-03")
            self.assertTrue(any("already saved" in ln for ln in lines))

    def test_reply_to_an_unknown_digest_changes_nothing(self):
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp):
            state = digest_state([shown_item(first_posting(), 1)])
            lines = P.apply_reply(reply("1 yes", in_reply_to="<failure@test.invalid>"), state, "2026-11-02")
            self.assertEqual(state["picks"], {})
            self.assertIn("ignored", lines[0])


class Drafts(unittest.TestCase):
    def test_draft_is_yaml_from_the_model_with_no_em_dash_and_a_pdf_is_rendered(self):
        posting = first_posting()
        drafted = "```yaml\ncv:\n  name: Pat Example\n  experience: Built things \u2014 with care\n```"
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp) as jobs:
            state = digest_state([shown_item(posting, 1)])
            P.apply_reply(reply("1 yes"), state, "2026-11-02")
            folder = state["picks"][posting["key"]]["folder"]
            with mock.patch.object(F, "claude_call", return_value={"result": drafted}), \
                    mock.patch.object(P, "render_pdf", side_effect=lambda f: open(
                        os.path.join(jobs, f, "Pat_Example_CV.pdf"), "wb").close()):
                lines = P.draft_pending(state, 3, "2026-11-02")
            with open(os.path.join(jobs, folder, "cv.yaml"), encoding="utf-8") as f:
                text = f.read()
            self.assertTrue(text.startswith("cv:\n"))
            self.assertNotIn("—", text)
            self.assertIn("with care", text)
            self.assertTrue(os.path.exists(os.path.join(jobs, folder, "Pat_Example_CV.pdf")))
            self.assertEqual(state["picks"][posting["key"]]["draft"], "drafted")
            self.assertTrue(any("not committed" in ln for ln in lines))

    def test_the_prompt_carries_the_posting_and_the_context_files(self):
        posting = first_posting()
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp) as jobs:
            state = digest_state([shown_item(posting, 1)])
            P.apply_reply(reply("1 yes"), state, "2026-11-02")
            folder = state["picks"][posting["key"]]["folder"]
            prompt = P.build_draft_prompt(folder)
        with open(os.path.join(F.PERSON_DIR, "context", "career_context.md"), encoding="utf-8") as f:
            context_line = next(ln for ln in f.read().splitlines() if ln.strip())
        self.assertIn(posting["url"], prompt)
        self.assertIn(context_line, prompt)
        self.assertIn("=== ", prompt)  # each timeline file is labelled in the prompt

    def test_output_that_is_not_a_resume_fails_and_the_pick_stays_saved(self):
        posting = first_posting()
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp):
            state = digest_state([shown_item(posting, 1)])
            P.apply_reply(reply("1 yes"), state, "2026-11-02")
            with mock.patch.object(F, "claude_call", return_value={"result": "Sorry, I cannot help."}), \
                    mock.patch.object(P, "render_pdf"):
                lines = P.draft_pending(state, 3, "2026-11-02")
            pick = state["picks"][posting["key"]]
            self.assertEqual(pick["draft"], "failed")
            self.assertIn("not a RenderCV document", pick["note"])
            self.assertTrue(any("draft failed" in ln for ln in lines))

    def test_at_most_the_cap_is_drafted_in_one_run(self):
        postings = real_postings()[:3]
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp):
            state = digest_state([shown_item(p, i + 1) for i, p in enumerate(postings)])
            P.apply_reply(reply("1 yes, 2 yes, 3 yes"), state, "2026-11-02")
            with mock.patch.object(P, "draft_cv"), mock.patch.object(P, "render_pdf"):
                lines = P.draft_pending(state, 2, "2026-11-02")
            status = sorted(p["draft"] for p in state["picks"].values())
            self.assertEqual(status, ["drafted", "drafted", "pending"])
            self.assertTrue(any("1 more picks wait" in ln for ln in lines))


class ScorerLearnsFromVerdicts(unittest.TestCase):
    def test_a_no_reason_reaches_the_scoring_prompt(self):
        posting = first_posting()
        settings = F.load_json(F.SETTINGS_PATH)
        verdicts = [{"verdict": "no", "key": "x", "company": "Acme", "title": "Product Engineer",
                     "reason": "too senior", "date": "2026-11-02"}]
        captured = {}

        def fake_call(prompt, timeout=1800):
            captured["prompt"] = prompt
            return {"result": "[]", "usage": {}}

        with mock.patch.object(F, "claude_call", side_effect=fake_call):
            F.score_batch("PROFILE", F.verdict_text(verdicts), [posting], settings)
        self.assertIn("no: Acme | Product Engineer, because too senior", captured["prompt"])


if __name__ == "__main__":
    unittest.main(verbosity=2)
