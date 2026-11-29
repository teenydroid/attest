"""Regression tests for the review findings on dispcheck and moltbook_ids.
Run: python3 -m unittest discover -s tools -p 'test_*.py'"""
import json
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime, timezone
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
import dispcheck
import moltbook_ids

POST = "a" * 8 + "-1111-2222-3333-444455556666"
PARENT = "b" * 8 + "-1111-2222-3333-444455556666"
TODAY = date(2026, 11, 27)


def draft(**kw):
    base = {"do": "dispatch_moltbook", "post_id": POST, "parent_id": PARENT,
            "body": "a reply", "why": "test", "expires_at": "2026-12-03"}
    base.update(kw)
    return base


def row(id=PARENT, **kw):
    r = {"id": id, "post_id": POST, "author": {"name": "stranger"}}
    r.update(kw)
    return r


def chk(d, listing, ledger=None, mine=None, **kw):
    kw.setdefault("today", TODAY)
    kw.setdefault("resolve", lambda pid: pid)
    return dispcheck.check(d, listing, [] if ledger is None else ledger,
                           [] if mine is None else mine, **kw)


def completed(stdout="", returncode=0):
    return subprocess.CompletedProcess([], returncode, stdout, "")


class IdsTest(unittest.TestCase):
    def test_broker_that_cannot_run_is_an_error_envelope(self):
        for exc in (FileNotFoundError("no bin/teeny"), subprocess.TimeoutExpired("x", 1)):
            with mock.patch("subprocess.run", side_effect=exc):
                self.assertEqual(moltbook_ids.mb_call("/x")["status"], "error")

    def test_trailing_newline_is_not_a_whole_uuid(self):
        self.assertTrue(moltbook_ids.is_uuid(POST))
        self.assertFalse(moltbook_ids.is_uuid(POST + "\n"))
        with mock.patch.object(moltbook_ids, "mb_call", return_value={
                "status": "ok", "result": {"json": {"comments": []}}}):
            with self.assertRaises(ValueError):
                moltbook_ids.resolve_post_id(POST + "\n")

    def test_lookup_ignores_a_returned_id_that_is_not_whole(self):
        page = {"status": "ok", "result": {"json": {"comments": [
            {"post": {"id": "aaaaaaaa-short"}}]}}}
        with mock.patch.object(moltbook_ids, "mb_call", return_value=page):
            with self.assertRaises(ValueError):
                moltbook_ids.resolve_post_id("aaaaaaaa")

    def test_ambiguous_prefix_is_refused_but_repeats_count_once(self):
        other = "aaaaaaaa-9999-2222-3333-444455556666"
        def page(*posts):
            return {"status": "ok", "result": {"json": {"comments": [
                {"post": {"id": p}} for p in posts]}}}
        with mock.patch.object(moltbook_ids, "mb_call", return_value=page(POST, other)):
            with self.assertRaises(ValueError):
                moltbook_ids.resolve_post_id("aaaaaaaa")
        with mock.patch.object(moltbook_ids, "mb_call", return_value=page(POST, POST)):
            self.assertEqual(moltbook_ids.resolve_post_id("aaaaaaaa"), POST)

    def test_unproven_uniqueness_on_a_capped_walk_is_refused(self):
        full = {"status": "ok", "result": {"json": {"comments": [
            {"post": {"id": POST}}] * 100}}}
        with mock.patch.object(moltbook_ids, "mb_call", return_value=full):
            with self.assertRaises(ValueError):
                moltbook_ids.resolve_post_id("aaaaaaaa")


class LedgerTest(unittest.TestCase):
    def ledger(self, **kw):
        with mock.patch("subprocess.run", **kw):
            return dispcheck.dispatches()

    def test_timeout_or_missing_broker_is_unavailable(self):
        self.assertIsNone(self.ledger(side_effect=subprocess.TimeoutExpired("x", 1)))
        self.assertIsNone(self.ledger(side_effect=FileNotFoundError()))

    def test_error_envelope_and_malformed_lists_are_unavailable(self):
        for out in ({"status": "error", "result": {"dispatches": []}},
                    {"status": "ok", "result": {"dispatches": {}}},
                    {"status": "ok", "result": {"dispatches": [1]}},
                    {"status": "ok", "result": {}}, []):
            self.assertIsNone(self.ledger(return_value=completed(json.dumps(out))), out)
        self.assertIsNone(self.ledger(return_value=completed("not json")))

    def test_empty_ledger_is_empty_not_unavailable(self):
        out = {"status": "ok", "result": {"dispatches": []}}
        self.assertEqual(self.ledger(return_value=completed(json.dumps(out))), [])


class ListingTest(unittest.TestCase):
    def test_repeated_rows_do_not_hide_a_gap(self):
        self.assertEqual(dispcheck._served([row(), row(), row("c" * 8 + "-1")]), 2)
        d, _, _ = chk(draft(parent_id="b" * 8), [row(), row()],
                      listing_meta={"comment_count": 2, "served": dispcheck._served([row(), row()])})
        self.assertTrue(any("incomplete" in x for x in d), d)

    def test_short_prefix_resolving_to_a_short_id_is_refused(self):
        short = "bbbbbbbb-short"
        listing = [row(short)]
        d, _, _ = chk(draft(parent_id="bbbbbbbb"), listing)
        self.assertTrue(any("not a whole uuid" in x for x in d), d)

    def test_invalid_rows_are_defects_not_crashes(self):
        for bad in ([None], [{"id": 3}], ["x"], [row(), None]):
            d, _, _ = chk(draft(), bad)
            self.assertTrue(any("not a comment" in x for x in d), bad)

    def test_saved_row_without_post_identity_is_refused(self):
        d, _, _ = chk(draft(), [row(post_id=None)])
        self.assertTrue(any("post_id" in x for x in d), d)
        d, _, _ = chk(draft(), [row(post_id="c" * 8 + "-1111-2222-3333-444455556666")])
        self.assertTrue(d)

    def test_saved_listing_shapes_are_value_errors(self):
        with tempfile.TemporaryDirectory() as t:
            for name, text in (("null", "null"), ("bad", "{not json"),
                               ("nocomments", "{}"), ("str", '"x"'),
                               ("badcomments", '{"comments": null}')):
                p = os.path.join(t, name)
                Path(p).write_text(text)
                with self.assertRaises(ValueError, msg=name):
                    dispcheck.load_saved_listing(p)
            p = os.path.join(t, "ok")
            Path(p).write_text(json.dumps({"comments": [row(), row()], "comment_count": 3}))
            rows, meta = dispcheck.load_saved_listing(p)
            self.assertEqual((len(rows), meta["served"], meta["comment_count"]), (2, 1, 3))

    def test_cli_exits_2_on_a_malformed_listing_file(self):
        with tempfile.TemporaryDirectory() as t:
            d, l = os.path.join(t, "d.json"), os.path.join(t, "l.json")
            Path(d).write_text(json.dumps(draft()))
            Path(l).write_text("null")
            p = subprocess.run([sys.executable, dispcheck.__file__, "--draft", d, "--listing", l],
                               capture_output=True, text=True)
            self.assertEqual(p.returncode, 2, p.stderr)


class DraftFirstTest(unittest.TestCase):
    def test_cli_rejects_a_bad_draft_before_resolving_or_calling(self):
        with tempfile.TemporaryDirectory() as t:
            for body in ({"do": "dispatch_moltbook", "parent_id": PARENT, "body": "x", "why": "y"},
                         draft(post_id=12)):
                d = os.path.join(t, "d.json")
                Path(d).write_text(json.dumps(body))
                env = dict(os.environ, TEENY_BIN=os.path.join(t, "never-called"))
                p = subprocess.run([sys.executable, dispcheck.__file__, "--draft", d],
                                   capture_output=True, text=True, env=env)
                self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
                self.assertIn("DEFECT", p.stdout)
                self.assertNotIn("Traceback", p.stderr)


class ExpiryTest(unittest.TestCase):
    def test_today_is_not_in_the_future(self):
        d, _, _ = chk(draft(expires_at="2026-11-27"), [row()])
        self.assertTrue(any("not in the future" in x for x in d), d)

    def test_tomorrow_passes(self):
        d, _, _ = chk(draft(expires_at="2026-11-28"), [row()])
        self.assertEqual(d, [])

    def test_impossible_time_is_rejected(self):
        d, _, _ = chk(draft(expires_at="2026-12-03T99:99:99Z"), [row()])
        self.assertTrue(any("not YYYY-MM-DD" in x for x in d), d)

    def test_timestamp_is_held_to_the_window_by_its_time(self):
        now = datetime(2026, 11, 27, 12, 0, tzinfo=timezone.utc)
        d, _, _ = chk(draft(expires_at="2026-11-27T11:00:00Z"), [row()], now=now)
        self.assertTrue(any("not in the future" in x for x in d), d)
        d, _, _ = chk(draft(expires_at="2026-12-04T13:00:00Z"), [row()], now=now)
        self.assertTrue(any("more than" in x for x in d), d)
        d, _, _ = chk(draft(expires_at="2026-12-04T11:00:00Z"), [row()], now=now)
        self.assertEqual(d, [])


class CautionTest(unittest.TestCase):
    def test_unverified_post_count_keeps_a_saved_gap_blocking_prefixes(self):
        meta = {"comment_count": 30, "served": 28, "unverified": "post fetch refused"}
        d, _, c = chk(draft(parent_id="b" * 8), [row()], listing_meta=meta)
        self.assertTrue(any("incomplete" in x for x in d), d)
        _, _, c = chk(draft(), [row()], listing_meta=meta)
        self.assertTrue(any("UNVERIFIED" in x for x in c))
        self.assertTrue(any("count gap: post declares 30" in x for x in c))

    def test_unavailable_checks_are_cautions_not_clean_claims(self):
        _, _, c = chk(draft(), [row()], ledger=None, mine=None)
        d, _, c = dispcheck.check(draft(), [row()], None, None, today=TODAY,
                                  resolve=lambda p: p)
        self.assertEqual(d, [])
        self.assertTrue(any("ledger" in x for x in c))
        self.assertTrue(any("platform duplicate" in x for x in c))

    def test_verdict_text_never_claims_no_duplicate_when_a_check_could_not_run(self):
        src = Path(dispcheck.__file__).read_text()
        caution_branch = src.split("if cautions:\n        print(\"verdict: CAUTION")[1].split("else:")[0]
        self.assertNotIn("no duplicate", caution_branch)


if __name__ == "__main__":
    unittest.main()
