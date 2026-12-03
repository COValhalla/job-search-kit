"""Tests for Adzuna as a job source (finder/finder.py) and its setup step (finder/setup_adzuna.py).

Intent: Adzuna is an
optional source searched in the US, led by Python; its app ID and key are read from the macOS
keychain, saved by a setup step the person runs themselves, and never appear in a command line, a
file in git, a log, an error or a card. A missing key or a refused call fails only Adzuna's source.

Fixtures: finder/fixtures/adzuna_us_python.json, shaped to Adzuna's documented response. The keys
used here are stand-ins; no network and no real keychain is touched.

Run: python3 finder/test_adzuna.py
"""

import contextlib
import io
import json
import os
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import finder as F  # noqa: E402
import test_support  # noqa: E402,F401  (points the finder at the sample people, Pat and Sam)
import mac_password  # noqa: E402
import setup_adzuna  # noqa: E402
from test_support import sandbox  # noqa: E402

RULES = F.load_json(F.SETTINGS_PATH)["rules"]
# Stand-ins typed into the keychain prompt. They are not real credentials and must never be printed.
APP_ID = "STANDIN-ID-1234"
APP_KEY = "standin-key-0123456789abcdef"


def fixture(name):
    with open(os.path.join(HERE, "fixtures", name + ".json"), encoding="utf-8") as f:
        return json.load(f)


def by_company(jobs, company):
    matches = [j for j in jobs if j["company"] == company]
    if len(matches) != 1:
        raise AssertionError(f"expected one Adzuna job at {company!r}, found {len(matches)}")
    return matches[0]


class FakeKeychain:
    """Stands in for `security find-generic-password` and `add-generic-password`: values by account."""

    def __init__(self, values=None):
        self.values = dict(values or {})
        self.argv_seen = []

    def find(self, args, **kwargs):
        self.argv_seen.append(list(args))
        account = args[args.index("-a") + 1]
        if account not in self.values:
            return subprocess.CompletedProcess(args, 44, stdout="", stderr="not found")
        return subprocess.CompletedProcess(args, 0, stdout=self.values[account] + "\n", stderr="")


def search_stub(app_id=APP_ID, app_key=APP_KEY, data=None):
    """A get_json stand-in that answers only the search with the right keys."""
    urls = []

    def get(url, timeout=60):
        urls.append(url)
        if f"app_id={app_id}" not in url or f"app_key={app_key}" not in url:
            raise urllib.error.HTTPError(url, 401, "Unauthorized", {}, None)
        return data if data is not None else fixture("adzuna_us_python")

    get.urls = urls
    return get


def fake_source_settings(**sources):
    base = {"boards": False, "remotive": False, "remoteok": False, "hn": False, "adzuna": True}
    base.update(sources)
    return {"sources": base, "hn_max_comments": 10, "adzuna": {
        "country": "us", "results_per_page": 50, "queries": ["python engineer"]}}


class ParseAdzuna(unittest.TestCase):
    """The parser on the saved-shape Adzuna response."""

    @classmethod
    def setUpClass(cls):
        cls.jobs = F.parse_adzuna(fixture("adzuna_us_python"))

    def test_title_loses_its_highlight_markup_and_the_employer_and_link_are_kept(self):
        ledger = by_company(self.jobs, "Ledgerline")
        self.assertEqual(ledger["title"], "Python Engineer (Remote)")
        self.assertEqual(ledger["key"], "adzuna:4801112233")
        self.assertEqual(ledger["url"], "https://www.adzuna.com/details/4801112233")
        self.assertEqual(ledger["posted"], "2026-10-30")

    def test_a_title_that_says_remote_is_marked_remote_and_its_city_is_not_kept_as_a_limit(self):
        ledger = by_company(self.jobs, "Ledgerline")
        self.assertEqual(ledger["workplace"], "remote")
        self.assertEqual(ledger["location"], "")

    def test_a_salary_the_employer_gave_is_shown_as_the_pay_range(self):
        ledger = by_company(self.jobs, "Ledgerline")
        self.assertEqual(F.pay_values(ledger["pay_hint"]), [130000.0, 155000.0])

    def test_a_salary_adzuna_estimated_is_not_shown_as_the_employers_pay(self):
        keystone = by_company(self.jobs, "Keystone Robotics")
        self.assertEqual(keystone["pay_hint"], "")
        self.assertEqual(keystone["location"], "Denver, Colorado")
        self.assertEqual(keystone["workplace"], "")

    def test_a_result_without_a_title_is_skipped(self):
        data = {"results": [{"id": "1", "title": "", "company": {"display_name": "X"}}, {"id": "2"}]}
        self.assertEqual(F.parse_adzuna(data), [])


class AdzunaRules(unittest.TestCase):
    """Pat's free rules, applied to the Adzuna postings."""

    @classmethod
    def setUpClass(cls):
        cls.jobs = F.parse_adzuna(fixture("adzuna_us_python"))

    def check(self, company):
        return F.check_rules(by_company(self.jobs, company), RULES)

    def test_a_remote_python_engineer_in_new_york_passes_as_remote_us(self):
        ok, reason, place_flags, _, _ = self.check("Ledgerline")
        self.assertTrue(ok, reason)
        self.assertEqual(place_flags, ["Remote US"])

    def test_a_denver_posting_is_dropped_as_outside_the_portland_commute_area(self):
        ok, reason, _, _, _ = self.check("Keystone Robotics")
        self.assertFalse(ok)
        self.assertEqual(reason, "office outside the commute area")

    def test_an_on_site_job_in_new_york_is_dropped_as_outside_the_commute_area(self):
        ok, reason, _, _, _ = self.check("Fieldnote Labs")
        self.assertFalse(ok)
        self.assertEqual(reason, "office outside the commute area")

    def test_a_boulder_job_is_dropped_as_outside_the_commute_area(self):
        ok, reason, _, _, _ = self.check("Northstar Water")
        self.assertFalse(ok)
        self.assertEqual(reason, "office outside the commute area")

    def test_a_staff_level_title_is_dropped_by_level(self):
        ok, reason, _, _, _ = self.check("Brightwell Health")
        self.assertFalse(ok)
        self.assertEqual(reason, f"level outside {RULES['level_label']}")


class AdzunaKeychain(unittest.TestCase):
    """The app ID and key come from the keychain and reach Adzuna only inside the request URL."""

    def test_keys_are_read_from_the_keychain_and_sent_in_the_request(self):
        keychain = FakeKeychain({F.ADZUNA_ID_ACCOUNT: APP_ID, F.ADZUNA_KEY_ACCOUNT: APP_KEY})
        get = search_stub()
        with mock.patch.object(F, "get_json", side_effect=get):
            jobs = F.fetch_adzuna({"country": "us", "results_per_page": 50, "queries": ["python engineer"]},
                                  runner=keychain.find)
        self.assertEqual(len(get.urls), 1)
        self.assertIn("/v1/api/jobs/us/search/1?", get.urls[0])
        self.assertIn("what=python+engineer", get.urls[0])
        self.assertTrue(jobs)
        # Each secret is read from its own keychain item, and never placed on a command line.
        for argv in keychain.argv_seen:
            self.assertEqual(argv[:2], [F.SECURITY, "find-generic-password"])
            self.assertNotIn(APP_ID, " ".join(argv))
            self.assertNotIn(APP_KEY, " ".join(argv))

    def test_a_missing_key_names_the_setup_step_and_no_secret(self):
        keychain = FakeKeychain({F.ADZUNA_ID_ACCOUNT: APP_ID})  # the key was never saved
        with self.assertRaises(F.AdzunaError) as ctx:
            F.fetch_adzuna({"country": "us", "results_per_page": 50, "queries": ["python engineer"]},
                           runner=keychain.find)
        message = str(ctx.exception)
        self.assertIn("app key", message)
        self.assertIn("setup_adzuna.py", message)
        self.assertNotIn(APP_ID, message)

    def test_a_refused_key_is_a_plain_message_with_no_url_and_no_key(self):
        keychain = FakeKeychain({F.ADZUNA_ID_ACCOUNT: APP_ID, F.ADZUNA_KEY_ACCOUNT: "wrong-key-value"})
        get = search_stub()  # refuses any key but APP_KEY, with a 401 that carries the URL
        with mock.patch.object(F, "get_json", side_effect=get):
            with self.assertRaises(F.AdzunaError) as ctx:
                F.fetch_adzuna({"country": "us", "results_per_page": 50, "queries": ["python engineer"]},
                               runner=keychain.find)
        message = str(ctx.exception)
        self.assertIn("status 401", message)
        self.assertIn("setup_adzuna.py", message)
        self.assertNotIn("wrong-key-value", message)
        self.assertNotIn("app_key", message)
        self.assertNotIn(APP_ID, message)
        self.assertTrue(ctx.exception.__suppress_context__, "the chained error (with the URL) must not be shown")

    def test_an_unreachable_adzuna_is_a_plain_message_with_no_url(self):
        keychain = FakeKeychain({F.ADZUNA_ID_ACCOUNT: APP_ID, F.ADZUNA_KEY_ACCOUNT: APP_KEY})
        with mock.patch.object(F, "get_json", side_effect=urllib.error.URLError("timed out")):
            with self.assertRaises(F.AdzunaError) as ctx:
                F.fetch_adzuna({"country": "us", "results_per_page": 50, "queries": ["python engineer"]},
                               runner=keychain.find)
        self.assertIn("did not answer", str(ctx.exception))
        self.assertNotIn(APP_KEY, str(ctx.exception))


class AdzunaInTheRun(unittest.TestCase):
    """Adzuna is one source among the others: read only when its setting is on, and its failure is
    reported for Adzuna alone."""

    def test_adzuna_is_read_only_when_its_source_is_switched_on(self):
        watch = {"greenhouse": [], "lever": [], "ashby": []}
        jobs = F.parse_adzuna(fixture("adzuna_us_python"))
        with mock.patch.object(F, "fetch_adzuna", return_value=jobs) as fetch:
            found, errors = F.fetch_all(fake_source_settings(adzuna=False), watch)
            self.assertFalse(fetch.called)
            self.assertEqual(found, [])
            found, errors = F.fetch_all(fake_source_settings(adzuna=True), watch)
            fetch.assert_called_once()
        self.assertEqual(errors, [])
        self.assertEqual(len(found), len(jobs))

    def test_a_failed_adzuna_is_named_and_the_other_sources_still_answer(self):
        remotive = fixture("remotive_software_dev")
        watch = {"greenhouse": [], "lever": [], "ashby": []}
        failing = F.AdzunaError("no Adzuna app ID in the keychain; run python3 finder/setup_adzuna.py")
        with mock.patch.object(F, "fetch_adzuna", side_effect=failing), \
                mock.patch.object(F, "get_json", return_value=remotive):
            found, errors = F.fetch_all(fake_source_settings(remotive=True), watch)
        self.assertTrue(any(j["source"] == "remotive" for j in found))
        self.assertEqual(len(errors), 1)
        self.assertTrue(errors[0].startswith("adzuna: AdzunaError: no Adzuna app ID"), errors)


class AdzunaThroughTheRun(unittest.TestCase):
    """The Adzuna postings go through the run's own rules (rules-only: no scoring, nothing saved)."""

    def test_one_of_the_five_saved_postings_passes_the_rules(self):
        jobs = F.parse_adzuna(fixture("adzuna_us_python"))
        with tempfile.TemporaryDirectory() as tmp, sandbox(tmp), \
                mock.patch.object(F, "fetch_all", return_value=(jobs, [])), \
                contextlib.redirect_stdout(io.StringIO()):
            result = F.run("2026-11-02", rules_only=True)
            self.assertFalse(os.path.exists(F.SEEN_PATH), "a rules-only run saves no seen record")
        self.assertEqual(result["stats"]["passed"], 1)  # only the remote US posting; the others are outside Pat's area or level
        self.assertEqual(result["stats"]["fetched"], 5)


class SetupStep(unittest.TestCase):
    """finder/setup_adzuna.py: each value is typed into a native macOS dialog and saved to the keychain.
    The dialog and the keychain write are stood in here; the check search reads the values back."""

    def run_setup(self, typed, get, ask_cancel=False):
        keychain = FakeKeychain()
        saves_seen = []
        accounts_by_label = {"app ID": F.ADZUNA_ID_ACCOUNT, "app key": F.ADZUNA_KEY_ACCOUNT}

        def fake_ask(prompt):
            if ask_cancel:
                return None
            label = next(lbl for lbl in accounts_by_label if lbl in prompt)
            return typed[accounts_by_label[label]]

        def fake_save(service, account, password):
            keychain.values[account] = password  # the keychain takes the typed value, never an argument
            saves_seen.append((service, account))
            return True

        out = io.StringIO()
        with mock.patch.object(mac_password, "ask_password", side_effect=fake_ask), \
                mock.patch.object(mac_password, "save_password", side_effect=fake_save), \
                mock.patch("subprocess.run", side_effect=keychain.find), \
                mock.patch.object(F, "get_json", side_effect=get), \
                contextlib.redirect_stdout(out):
            rc = setup_adzuna.main()
        return rc, out.getvalue(), saves_seen

    def test_both_values_go_through_the_dialog_and_the_check_search_accepts_them(self):
        typed = {F.ADZUNA_ID_ACCOUNT: APP_ID, F.ADZUNA_KEY_ACCOUNT: APP_KEY}
        rc, out, saves = self.run_setup(typed, search_stub())
        self.assertEqual(rc, 0, out)
        self.assertIn("Adzuna answered the test search", out)
        self.assertIn("Nothing was sent", out)
        self.assertNotIn(APP_ID, out)
        self.assertNotIn(APP_KEY, out)
        self.assertEqual(saves, [(F.ADZUNA_SERVICE, F.ADZUNA_ID_ACCOUNT), (F.ADZUNA_SERVICE, F.ADZUNA_KEY_ACCOUNT)])

    def test_a_refused_key_is_explained_in_plain_words_with_no_secret(self):
        typed = {F.ADZUNA_ID_ACCOUNT: APP_ID, F.ADZUNA_KEY_ACCOUNT: "mistyped-key-value"}
        rc, out, _ = self.run_setup(typed, search_stub())
        self.assertEqual(rc, 1)
        self.assertIn("status 401", out)
        self.assertIn("run this again", out)
        self.assertNotIn("Traceback", out)
        self.assertNotIn("mistyped-key-value", out)
        self.assertNotIn(APP_ID, out)

    def test_a_cancelled_dialog_stops_before_any_search(self):
        get = mock.Mock(side_effect=AssertionError("no search without saved values"))
        rc, out, saves = self.run_setup({}, get, ask_cancel=True)
        self.assertEqual(rc, 1)
        self.assertFalse(get.called)
        self.assertEqual(saves, [])
        self.assertIn("nothing was saved", out)


if __name__ == "__main__":
    unittest.main(verbosity=2)
