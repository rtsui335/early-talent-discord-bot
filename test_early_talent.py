import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from bs4 import BeautifulSoup
import programs
import scraper


def html(text):
    return BeautifulSoup(f"<main>{text}</main>", "html.parser")


def job(n):
    return {"company":"Example", "role":"Sophomore Engineering Program",
            "location":"US", "link":f"https://example.com/{n}"}


class WatchTests(unittest.TestCase):
    def test_ey_rejects_stale_cycle_and_unofficial_form(self):
        page = html('<a href="https://globaleysurvey.ey.com/form">Expedition EY 2026</a>'
                    '<a href="https://other.example/apply">Expedition EY 2027</a>'
                    '<a href="https://career.cornell.edu/experiences/expedition-ey-2027/">Expedition EY 2027</a>')
        self.assertEqual(programs.candidates(page, "https://career.cornell.edu/", "Expedition EY", 2027, "ey-university"),
                         ["https://career.cornell.edu/experiences/expedition-ey-2027/"])

    def test_ey_closed_form_is_not_announced(self):
        watch = ("EY", "Expedition EY", "https://usearlycareers.ey.com/", "ey")
        index = html('<a href="https://globaleysurvey.ey.com/jfe/form/abc">Expedition EY 2027</a>')
        closed = html('<h1>Expedition EY 2027</h1>The survey is now closed.<form></form>')
        with patch.object(programs, "fetch", side_effect=[index, closed]):
            self.assertIsNone(programs.check_watch(watch, 2027))

    def test_ey_open_form_uses_one_stable_cycle_id(self):
        watch = ("EY", "Expedition EY", "https://usearlycareers.ey.com/", "ey")
        index = html('<a href="https://globaleysurvey.ey.com/jfe/form/abc">Expedition EY 2027</a>')
        ready = html('<h1>Expedition EY 2027</h1><form><input name="email"></form>')
        with patch.object(programs, "fetch", side_effect=[index, ready]):
            found = programs.check_watch(watch, 2027)
        self.assertEqual(found["program_key"], "ey:expedition ey:2027")
        self.assertEqual(scraper.classify_early_talent(found)[0], "official")

    def test_closed_and_foreign_programs_not_matched(self):
        closed = html('2027 Applications are now closed. <a href="https://higher.gs.com/apply">Apply</a>')
        self.assertEqual(programs.candidates(closed, "https://www.goldmansachs.com", "Possibilities Series", 2027, "goldman"), [])
        page = html('2027 <a href="/apply-see-ldn/">Apply now</a><a href="/apply-see-nyc/">Apply to NYC</a>')
        self.assertEqual(programs.candidates(page, "https://www.janestreet.com", "SEE", 2027, "jane"), ["https://www.janestreet.com/apply-see-nyc/"])

    def test_named_listing_matches_without_underclassman_words(self):
        self.assertEqual(scraper.classify_early_talent({"role":"Expedition EY 2027","company":"EY"})[1], "expedition ey")
        self.assertIsNone(scraper.classify_early_talent({"role":"Data Engineer","company":"EY"})[0])


class DeliveryTests(unittest.TestCase):
    def test_respects_retry_after(self):
        limited = Mock(status_code=429, headers={"Retry-After":"2"})
        posted = Mock(status_code=200); posted.json.return_value = {"id":"123"}
        with patch.dict(scraper.os.environ, {"DISCORD_WEBHOOK_URL":"https://example.com/webhook"}), patch.object(scraper.requests,"post",side_effect=[limited,posted]) as post, patch.object(scraper,"sleep") as sleep:
            scraper.send_discord(job(1),"official","Program")
            sleep.assert_called_once_with(2.0)
            self.assertEqual(post.call_count,2)

    def test_dry_run_and_partial_delivery(self):
        listings = [job(n) for n in range(1,51)]
        with tempfile.TemporaryDirectory() as d:
            state = Path(d)/"opportunities.json"
            state.write_text(json.dumps([scraper.job_id(job(0))]))
            with patch.object(scraper,"SEEN_FILE",state), patch.object(scraper,"collect_programs",return_value=[]), patch.object(scraper,"get_readme",return_value="fixture"), patch.object(scraper,"parse_jobs",return_value=listings), patch.object(scraper,"send_discord",side_effect=[None,RuntimeError("Discord failed")]) as send:
                original = state.read_bytes()
                scraper.main(dry_run=True)
                self.assertEqual(state.read_bytes(),original)
                send.assert_not_called()
                with self.assertRaisesRegex(RuntimeError,"Discord failed"):
                    scraper.main()
                self.assertEqual(scraper.load_seen(),{scraper.job_id(job(0)),scraper.job_id(job(1))})


    def test_queue_survives_rate_cap_and_disappearing_source(self):
        listings = [job(n) for n in range(1, 8)]
        with tempfile.TemporaryDirectory() as d:
            state = Path(d) / "opportunities.json"
            with patch.object(scraper, "SEEN_FILE", state), patch.object(
                scraper, "collect_programs", side_effect=[listings, []]
            ), patch.object(scraper, "get_readme", return_value=""), patch.object(
                scraper, "send_discord"
            ) as send:
                scraper.main()
                self.assertEqual(send.call_count, 5)
                self.assertEqual(len(scraper.load_state()[1]), 2)
                scraper.main()
                self.assertEqual([c.args[0]["link"] for c in send.call_args_list],
                                 [item["link"] for item in listings])
                self.assertFalse(scraper.load_state()[1])
