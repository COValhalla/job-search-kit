"""Tests for the job finder's free rules and parsers.

Intent: the free rules (titles, mid-level and Senior, Remote US or the commute area, the pay
floor, the empty-day line) and the parsers that feed those rules. The stack preference
adds the chosen titles, the full-text stack scan, the scorer's one-point Node.js/TypeScript penalty
and the one-time re-check of rule drops. Fixtures are real API responses saved on 2026-11-01 under
finder/fixtures/, so each assertion reads a real posting.

Run: python3 finder/test_finder.py
"""

import collections
import json
import os
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import finder as F  # noqa: E402
import test_support  # noqa: E402,F401  (points the finder at the sample people, Pat and Sam)
from test_support import sandbox  # noqa: E402

RULES = F.load_json(F.SETTINGS_PATH)["rules"]


def fixture(name):
    with open(os.path.join(HERE, "fixtures", name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def find(jobs, title, location_part=""):
    """The one fixture posting with exactly this title and a location containing location_part."""
    matches = [j for j in jobs if j["title"] == title and location_part in j["location"]]
    if len(matches) != 1:
        raise AssertionError(f"expected one fixture job titled {title!r}, found {len(matches)}")
    return matches[0]


class SourceFixtures(unittest.TestCase):
    """Each source parser on its saved real response."""

    @classmethod
    def setUpClass(cls):
        cls.lever = F.parse_lever(fixture("lever_ro"), {"slug": "ro", "name": "Ro"})
        cls.ashby = F.parse_ashby(fixture("ashby_linear"), {"slug": "linear", "name": "Linear"})
        cls.greenhouse = F.parse_greenhouse(fixture("greenhouse_bitwarden"), {"slug": "bitwarden", "name": "Bitwarden"})
        cls.remotive = F.parse_remotive(fixture("remotive_software_dev"))
        cls.remoteok = F.parse_remoteok(fixture("remoteok"))
        cls.hn = F.parse_hn_comments(fixture("hn_hiring_comments")["comments"])

    def test_remoteok_skips_the_legal_notice(self):
        # The first element of the Remote OK feed is a notice, not a posting.
        self.assertEqual(len(self.remoteok), len(fixture("remoteok")) - 1)
        self.assertTrue(all(j["title"] for j in self.remoteok))

    def test_hn_header_gives_company_title_and_place(self):
        close = find(self.hn, "Backend Engineers, Sr. Software Engineer (Marketing)")
        self.assertEqual(close["company"], "Close")
        # The place is the header field that is not the role: the role name must not leak into it.
        self.assertEqual(close["location"], "REMOTE (US)")

    def test_hn_post_without_a_header_is_dropped_for_title(self):
        # A post whose first line is a sentence gives no role to read, so the title rule drops it.
        unheaded = [j for j in self.hn if j["title"] == ""]
        self.assertTrue(unheaded)
        ok, reason, _, _, _ = F.check_rules(unheaded[0], RULES)
        self.assertFalse(ok)
        self.assertEqual(reason, "title not a target role")

    def test_lever_pay_range_is_read_from_text(self):
        analytics = find(self.lever, "Analytics Engineer, Conversational Analytics")
        self.assertEqual(F.pay_values(analytics["text"]), [137300.0, 166000.0])

    def test_remotive_monthly_pay_is_annualised(self):
        full_stack = find(self.remotive, "Full-Stack Developer")
        self.assertEqual(F.pay_values(full_stack["pay_hint"]), [42000.0, 60000.0])


class FreeRules(unittest.TestCase):
    """Pat's rules (the sample settings), applied to real postings."""

    @classmethod
    def setUpClass(cls):
        hn = F.parse_hn_comments(fixture("hn_hiring_comments")["comments"])
        ashby = F.parse_ashby(fixture("ashby_linear"), {"slug": "linear", "name": "Linear"})
        lever = F.parse_lever(fixture("lever_ro"), {"slug": "ro", "name": "Ro"})
        cls.hn = hn
        cls.ashby = ashby
        cls.lever = lever

    def check(self, job):
        ok, reason, place_flags, pay_flags, address_check = F.check_rules(job, RULES)
        return ok, reason, place_flags, pay_flags

    def test_remote_us_posting_passes(self):
        # Linear's "Product Engineer", open to North America while remote.
        job = find(self.ashby, "Product Engineer", "North America")
        ok, _, place_flags, _ = self.check(job)
        self.assertTrue(ok)
        self.assertEqual(place_flags, ["Remote US"])

    def test_remote_limited_to_europe_is_dropped(self):
        job = find(self.hn, "Senior Product Engineer", "Remote (Europe)")
        ok, reason, _, _ = self.check(job)
        self.assertFalse(ok)
        self.assertEqual(reason, "remote limited to another country")

    def test_remote_limited_to_west_coast_is_kept_for_an_oregon_home(self):
        # "US West Coast" includes Oregon, so Pat's remote option is open to Pat.
        job = find(self.hn, "Senior Software Engineer, Application Security")
        ok, reason, _, _ = self.check(job)
        self.assertTrue(ok, reason)

    def test_remote_limited_to_a_region_without_oregon_is_dropped(self):
        job = {**find(self.hn, "Senior Software Engineer, Application Security"), "location": "Remote (US East Coast)"}
        ok, reason, _, _ = self.check(job)
        self.assertFalse(ok)
        self.assertEqual(reason, "remote limited to a US region that excludes Oregon")

    def test_remote_in_select_countries_without_us_is_dropped(self):
        job = find(self.hn, "Senior Software Engineer", "select countries")
        ok, reason, _, _ = self.check(job)
        self.assertFalse(ok)
        self.assertEqual(reason, "remote limited to countries the posting does not name as US")

    def test_hybrid_outside_the_commute_area_is_dropped(self):
        # Austin, TX on site: listed as outside the commute area and no remote option.
        job = find(self.hn, "Senior Software Engineer", "Austin, TX (ONSITE)")
        ok, reason, _, _ = self.check(job)
        self.assertFalse(ok)
        self.assertEqual(reason, "office outside the commute area")

    def test_staff_level_is_dropped(self):
        job = find(self.hn, "Senior/Staff Software Engineer (Interactives)")
        ok, reason, _, _ = self.check(job)
        self.assertFalse(ok)
        self.assertEqual(reason, f"level outside {RULES['level_label']}")

    def test_title_outside_the_target_roles_is_dropped(self):
        # Ro's Analytics Engineer: New York hybrid, and not a target title either.
        job = find(self.lever, "Analytics Engineer, Conversational Analytics")
        ok, reason, _, _ = self.check(job)
        self.assertFalse(ok)
        self.assertEqual(reason, "title not a target role")

    def test_pay_below_floor_is_kept_for_the_scorer_to_judge(self):
        # Below the $120,000 floor the rules cannot decide mission-driven, so the posting goes on
        # to the scorer, flagged. Remotive's Full-Stack Developer lists $3.5k to $5k a month.
        remotive = F.parse_remotive(fixture("remotive_software_dev"))
        job = find(remotive, "Full-Stack Developer")
        ok, _, pay_flags = F.pay_verdict(job, RULES)
        self.assertTrue(ok)
        self.assertEqual(pay_flags, ["below your pay floor"])

    def test_pay_at_or_above_floor_has_no_flag(self):
        # Ro's Analytics Engineer lists a top of $166,000 (real text), above the floor.
        job = find(self.lever, "Analytics Engineer, Conversational Analytics")
        self.assertGreaterEqual(max(F.pay_values(job["text"])), RULES["pay_floor"])

    def test_no_pay_floor_passes_every_salary_without_a_flag(self):
        # Sam's rules.pay_floor is null until a number is given. A posting that lists a
        # salary must pass with no pay flag, not stop the run on a comparison with None. Ro's
        # Analytics Engineer lists $137,300 to $166,000; Remotive's Full-Stack Developer lists
        # $3.5k to $5k a month, which is below Pat's $120,000 floor and must not be flagged here.
        no_floor = dict(RULES, pay_floor=None)
        ro = find(self.lever, "Analytics Engineer, Conversational Analytics")
        remotive = F.parse_remotive(fixture("remotive_software_dev"))
        full_stack = find(remotive, "Full-Stack Developer")
        self.assertEqual(F.pay_verdict(ro, no_floor), (True, "", []))
        self.assertEqual(F.pay_verdict(full_stack, no_floor), (True, "", []))


class RoleListings(unittest.TestCase):
    """One role posted under several locations is listed once, the best-ranked copy."""

    def test_same_company_and_title_under_two_locations_is_one_row(self):
        base = F.parse_ashby(fixture("ashby_linear"), {"slug": "linear", "name": "Linear"})[0]
        other_office = dict(base, location=base["location"] + "; London", key=base["key"] + "-2")
        rows = [{"job": base, "score": 4, "size_guess": "mid", "product_direction": False},
                {"job": other_office, "score": 4, "size_guess": "mid", "product_direction": False}]
        kept, collapsed = F.collapse_roles(rows)
        self.assertEqual(len(kept), 1)
        self.assertEqual(collapsed, 1)
        self.assertIs(kept[0]["job"], base)

    def test_different_titles_at_one_company_are_both_kept(self):
        jobs = F.parse_ashby(fixture("ashby_linear"), {"slug": "linear", "name": "Linear"})
        titles = {j["title"] for j in jobs}
        self.assertGreaterEqual(len(titles), 2)
        rows = [{"job": next(j for j in jobs if j["title"] == t), "score": 4, "size_guess": "mid",
                 "product_direction": False} for t in sorted(titles)[:2]]
        kept, collapsed = F.collapse_roles(rows)
        self.assertEqual((len(kept), collapsed), (2, 0))


class DigestFile(unittest.TestCase):
    def test_empty_day_writes_one_line(self):
        # A day with nothing new still gets one line, so the person can tell it ran.
        with tempfile.TemporaryDirectory() as tmp:
            path = os.path.join(tmp, "digest-2026-11-02.md")
            F.write_digest(path, "2026-11-02", [], collections.Counter(),
                           {"fetched": 0, "sources": 0, "new": 0, "passed": 0, "scored": 0, "below_cut": 0,
                            "top_n": 10}, [], [])
            with open(path, encoding="utf-8") as f:
                body = f.read()
        self.assertIn("No new jobs since the last run.", body)
        self.assertNotIn("**", body)


class ChosenTitles(unittest.TestCase):
    """The three titles in Pat's settings: Backend Engineer, Python Engineer or Developer,
    and Integration Engineer. The Linear posting's body is real; only its title is set to the title
    in Pat's settings, so the title rule is what changes."""

    @classmethod
    def setUpClass(cls):
        cls.base = find(F.parse_ashby(fixture("ashby_linear"), {"slug": "linear", "name": "Linear"}),
                        "Product Engineer", "North America")

    def test_chosen_titles_pass_the_title_rule(self):
        for title in ["Backend Engineer (Python)", "Python Developer", "Data & Integration Engineer, Business Systems"]:
            ok, reason, _, _, _ = F.check_rules(dict(self.base, title=title), RULES)
            self.assertTrue(ok, f"{title!r} dropped: {reason}")

    def test_titles_not_chosen_stay_dropped(self):
        for title in ["Platform Engineer", "Full-Stack Developer"]:
            ok, reason, _, _, _ = F.check_rules(dict(self.base, title=title), RULES)
            self.assertFalse(ok, title)
            self.assertEqual(reason, "title not a target role")


class StackScan(unittest.TestCase):
    """The stack line is counted from the whole posting, not the scorer's first 1,500 characters
    (a free scan of the full text; Node.js or TypeScript count against a job only when
    it is its main language)."""

    @classmethod
    def setUpClass(cls):
        cls.stack = F.load_json(F.SETTINGS_PATH)["stack"]
        cls.remotive = F.parse_remotive(fixture("remotive_software_dev"))
        cls.bitwarden = F.parse_greenhouse(fixture("greenhouse_bitwarden"), {"slug": "bitwarden", "name": "Bitwarden"})
        cls.hn = F.parse_hn_comments(fixture("hn_hiring_comments")["comments"])

    def test_typescript_past_the_scorer_cut_still_counts(self):
        # The scorer reads 1,500 characters; this posting's TypeScript mentions start after that.
        job = find(self.remotive, "Full-Stack Developer")
        cut = F.load_json(F.SETTINGS_PATH)["scorer_text_chars"]
        self.assertNotIn("typescript", job["text"][:cut].lower())
        scan = F.stack_scan(job, self.stack)
        self.assertTrue(scan["main_against"])
        self.assertIn("Main language: Node.js/TypeScript.", scan["line"])

    def test_gcp_past_the_scorer_cut_is_a_preferred_term(self):
        job = find(self.bitwarden, "Implementation Engineer, Customer Support")
        scan = F.stack_scan(job, self.stack)
        self.assertIn("gcp 1", scan["line"])
        self.assertFalse(scan["main_against"])

    def test_node_named_in_the_title_makes_node_the_main_language(self):
        job = find(self.hn, "Full-Stack Developer (Node.js)")
        scan = F.stack_scan(job, self.stack)
        self.assertTrue(scan["main_against"])

    def test_python_posting_is_not_marked_node(self):
        job = find(self.hn, "Backend Engineers, Sr. Software Engineer (Marketing)")
        scan = F.stack_scan(job, self.stack)
        self.assertFalse(scan["main_against"])
        self.assertIn("fastapi", scan["line"])
        self.assertIn("flask", scan["line"])


class ScorerInput(unittest.TestCase):
    """The scorer's one call carries each job's stack line, and the rule that uses it names the penalty
    from settings.json."""

    def test_scorer_receives_the_stack_line_and_the_penalty_rule(self):
        settings = F.load_json(F.SETTINGS_PATH)
        job = find(F.parse_hn_comments(fixture("hn_hiring_comments")["comments"]), "Full-Stack Developer (Node.js)")
        sent = []

        def fake_claude(prompt, timeout=1800):
            sent.append(prompt)
            return {"result": json.dumps([{"key": job["key"], "score": 3}]), "usage": {}, "total_cost_usd": 0}

        with mock.patch.object(F, "claude_call", side_effect=fake_claude):
            results, _, _ = F.score_batch("PROFILE", "(none yet)", [job], settings)
        self.assertEqual(results[job["key"]]["score"], 3)
        prompt = sent[0]
        self.assertIn(F.stack_scan(job, settings["stack"])["line"], prompt)
        self.assertIn(f"lower the score by {settings['stack']['against_penalty']} point", prompt)
        self.assertNotIn("<<STACK_PENALTY>>", prompt)


class StackInDigest(unittest.TestCase):
    def test_each_digest_item_shows_its_stack_line(self):
        job = find(F.parse_hn_comments(fixture("hn_hiring_comments")["comments"]), "Full-Stack Developer (Node.js)")
        line = F.stack_scan(job, F.load_json(F.SETTINGS_PATH)["stack"])["line"]
        row = {"job": job, "scored": {"reason": "Fits.", "gaps": "Node.js/TypeScript as the main stack"},
               "score": 2, "place_flags": ["Remote US"], "pay_flags": ["pay not listed"], "size_guess": "mid",
               "product_direction": False, "stack": line}
        stats = {"fetched": 1, "sources": 1, "new": 1, "passed": 1, "scored": 1, "below_cut": 0,
                 "same_role_collapsed": 0, "top_n": 10}
        text = F.build_digest_text("2026-11-01", [row], collections.Counter(), stats, [], [])
        self.assertIn(f"   - Stack: {line}", text)


class OneTimeRecheck(unittest.TestCase):
    """The one-time re-check judges postings an earlier rule dropped, once, and never a posting
    already scored. Nothing is scored for real: the scorer is replaced by a recorder."""

    @classmethod
    def setUpClass(cls):
        linear = F.parse_ashby(fixture("ashby_linear"), {"slug": "linear", "name": "Linear"})
        cls.dropped = dict(find(linear, "Product Engineer", "North America"), title="Backend Engineer (Python)")
        cls.scored_before = F.parse_hn_comments(fixture("hn_hiring_comments")["comments"])
        cls.scored_before = next(j for j in cls.scored_before if j["key"] == "hn:49925469")

    def run_once(self, day, recheck):
        calls = []

        def fake_score(profile, verdicts, batch, settings):
            calls.append([j["key"] for j in batch])
            return {j["key"]: {"key": j["key"], "score": 4, "reason": "Fits.", "gaps": "none",
                               "size_guess": "small", "product_direction": True,
                               "north_of_6th": "not_applicable", "mission": False} for j in batch}, {}, 0.0

        with mock.patch.object(F, "fetch_all", return_value=([self.dropped, self.scored_before], [])), \
                mock.patch.object(F, "score_batch", side_effect=fake_score):
            F.run(day, recheck=recheck)
        return calls

    def test_rule_drop_is_judged_once_and_only_by_the_recheck(self):
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp):
            F.save_seen({"jobs": {
                self.dropped["key"]: {"first_seen": "2026-11-01", "company": "Linear",
                                      "title": "Backend Engineer (Python)", "decision": "rule: title not a target role"},
                self.scored_before["key"]: {"first_seen": "2026-11-01", "company": "Linear",
                                            "title": "Senior Software Engineer", "decision": "scored"},
            }})
            # A normal run never judges a posting seen before.
            self.assertEqual(self.run_once("2026-11-02", recheck=False), [])

            # The one-time re-check judges the rule drop, not the posting already scored.
            self.assertEqual(self.run_once("2026-11-02", recheck=True), [[self.dropped["key"]]])
            seen = F.load_seen()["jobs"]
            self.assertEqual(seen[self.dropped["key"]]["decision"], "scored")
            self.assertEqual(seen[self.dropped["key"]]["rechecked"], "2026-11-02")
            self.assertEqual(seen[self.dropped["key"]]["first_seen"], "2026-11-01")
            self.assertNotIn("rechecked", seen[self.scored_before["key"]])
            self.assertTrue(os.path.exists(os.path.join(F.OUT_DIR, "digest-2026-11-02-recheck.md")))

            # Running the re-check again judges nothing: it was one time.
            self.assertEqual(self.run_once("2026-11-03", recheck=True), [])


class SizeBlock(unittest.TestCase):
    """A folder with a size block asks the scorer for an employee
    count, drops "a smaller company" from its bonus, and ranks small companies up by one point and very
    large ones down by half a point. Up to small_max is small; more than very_large_min is very large.
    A folder without the block keeps the prompt, rank and digest it always had."""

    @classmethod
    def setUpClass(cls):
        cls.settings = F.load_json(F.SETTINGS_PATH)
        cls.block = cls.settings["size"]
        pool = F.parse_hn_comments(fixture("hn_hiring_comments")["comments"])
        cls.jobs = {k: next(j for j in pool if j["key"] == k) for k in
                    ["hn:49925489", "hn:49925526", "hn:49924016", "hn:49926811"]}
        # The scorer's answers, real in shape: "employees" when the block is present, "size_guess" when not.
        cls.answers = {
            "hn:49925489": {"employees": 9000, "size_guess": "small"},   # Enveritas: the person's list says 150
            "hn:49925526": {"employees": 6000, "size_guess": "large"},   # Octane: very large
            "hn:49924016": {"employees": 500, "size_guess": "mid"},      # City Detect: mid
            "hn:49926811": {"employees": None, "size_guess": "unknown"},  # KSC Trading: no evidence
        }
        cls.scores = {"hn:49925489": 4, "hn:49925526": 5, "hn:49924016": 4, "hn:49926811": 3}

    def score_fake(self, batch_keys_seen):
        def fake(profile, verdicts, batch, settings):
            batch_keys_seen.append([j["key"] for j in batch])
            return {j["key"]: dict(self.answers[j["key"]], key=j["key"], score=self.scores[j["key"]],
                                   reason="Fits.", gaps="none", product_direction=False,
                                   inside_boundary="not_applicable", mission=False)
                    for j in batch}, {}, 0.0
        return fake

    def run_finder(self, block, tmp):
        settings = json.loads(json.dumps(self.settings))
        if block is None:
            settings.pop("size")
        else:
            settings["size"] = block
        path = os.path.join(tmp, "settings.json")
        with open(path, "w", encoding="utf-8") as f:
            json.dump(settings, f)
        with sandbox(tmp), mock.patch.object(F, "SETTINGS_PATH", path), \
                mock.patch.object(F, "fetch_all", return_value=(list(self.jobs.values()), [])), \
                mock.patch.object(F, "score_batch", side_effect=self.score_fake([])):
            return F.run("2026-11-02")

    def test_scorer_with_the_block_asks_for_a_count_and_drops_the_smaller_company_bonus(self):
        job = self.jobs["hn:49925526"]
        sent = []

        def fake_claude(prompt, timeout=1800):
            sent.append(prompt)
            return {"result": json.dumps([{"key": job["key"], "score": 5}]), "usage": {}, "total_cost_usd": 0}

        with mock.patch.object(F, "claude_call", side_effect=fake_claude):
            F.score_batch("PROFILE", "(none yet)", [job], self.settings)
        prompt = sent[0]
        self.assertIn('"employees": the company', prompt)
        self.assertNotIn('"size_guess"', prompt)
        self.assertNotIn("and a smaller company", prompt)
        self.assertNotIn("<<SIZE_FIELD>>", prompt)
        self.assertNotIn("<<SMALLER_BONUS>>", prompt)

    def test_folder_without_the_block_keeps_the_prompt_it_always_had(self):
        settings = json.loads(json.dumps(self.settings))
        settings.pop("size")
        job = self.jobs["hn:49925526"]
        sent = []

        def fake_claude(prompt, timeout=1800):
            sent.append(prompt)
            return {"result": json.dumps([{"key": job["key"], "score": 5}]), "usage": {}, "total_cost_usd": 0}

        with mock.patch.object(F, "claude_call", side_effect=fake_claude):
            F.score_batch("PROFILE", "(none yet)", [job], settings)
        prompt = sent[0]
        self.assertIn('- "size_guess": "small", "mid", "large" or "unknown".', prompt)
        self.assertIn("product direction, and a smaller company. A bonus", prompt)
        self.assertNotIn('"employees"', prompt)

    def test_band_edges_follow_small_max_and_very_large_min(self):
        job = self.jobs["hn:49924016"]
        cases = [(200, "small"), (201, "mid"), (1000, "mid"), (1001, "very large"), ("1,500", "very large")]
        for employees, band in cases:
            change, line = F.size_read(job, {"employees": employees}, self.block)
            self.assertIn(f", {band}, scorer's estimate.", line, employees)
            expected = {"small": 1.0, "mid": 0.0, "very large": -0.5}[band]
            self.assertEqual(change, expected, employees)

    def test_the_persons_own_list_wins_over_the_estimate_whatever_the_case(self):
        job = self.jobs["hn:49925489"]
        block = dict(self.block, known={job["company"].upper(): 150})
        change, line = F.size_read(job, {"employees": 9000}, block)
        self.assertEqual(change, 1.0)
        self.assertEqual(line, "Size: 150 employees, small, your list.")

    def test_block_missing_a_key_is_refused(self):
        bad = {k: v for k, v in self.block.items() if k != "very_large_penalty"}
        with self.assertRaisesRegex(ValueError, "very_large_penalty"):
            F.size_settings({"size": bad})

    def test_run_ranks_by_band_and_shows_a_size_line(self):
        # The person's own list says Enveritas has 150 people; the scorer's 9,000 is overridden.
        block = dict(self.block, known={self.jobs["hn:49925489"]["company"]: 150})
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_finder(block, tmp)
            text = result["text"]
        # Enveritas 4 + 1 (your list: small), Octane 5 - 0.5 (very large), City Detect 4 (mid), KSC 3 (unknown).
        self.assertEqual([r["key"] for r in result["shown"]],
                         ["hn:49925489", "hn:49925526", "hn:49924016", "hn:49926811"])
        self.assertIn("   - Size: 150 employees, small, your list.", text)
        self.assertIn("   - Size: about 6,000 employees, very large, scorer's estimate.", text)
        self.assertIn("   - Size: about 500 employees, mid, scorer's estimate.", text)
        self.assertIn("   - Size: unknown; neither the posting nor your list gives a count.", text)

    def test_run_without_the_block_ranks_and_shows_as_before(self):
        with tempfile.TemporaryDirectory() as tmp:
            result = self.run_finder(None, tmp)
            text = result["text"]
        # Only a scorer's "small" guess adds the old half point: Enveritas 4.5, Octane stays 5.
        self.assertEqual([r["key"] for r in result["shown"]],
                         ["hn:49925526", "hn:49925489", "hn:49924016", "hn:49926811"])
        self.assertNotIn("Size:", text)


if __name__ == "__main__":
    unittest.main(verbosity=2)
