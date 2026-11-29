import json
import tempfile
import unittest
from pathlib import Path

from pipeline.common import sha256_file
from pipeline.corpus import Corpus, CorpusError
from pipeline.demo import CORPUS, build_job, main as demo_main
from pipeline.registry import GENESIS, Registry, RegistryError
from pipeline.review import ReviewError, annotate, decide, open_queue, publish
from pipeline.runner import Budget, recover, run


class Counting:
    """Wrap a backend and count real invocations."""
    def __init__(self, fn):
        self.fn, self.calls = fn, 0

    def __call__(self, ctx):
        self.calls += 1
        return self.fn(ctx)


class CorpusTest(unittest.TestCase):
    def setUp(self):
        self.corpus = Corpus(CORPUS, sha256_file(CORPUS))

    def test_paging_reports_completeness(self):
        first = self.corpus.search("the", page_size=5)
        self.assertFalse(first["query_complete"])
        self.assertEqual(first["next_offset"], 5)
        seen, offset = list(first["refs"]), first["next_offset"]
        while offset is not None:
            page = self.corpus.search("the", offset=offset, page_size=5)
            seen += page["refs"]
            offset = page["next_offset"]
        self.assertEqual(len(seen), first["total_matches"])

    def test_page_size_is_bounded(self):
        with self.assertRaises(CorpusError):
            self.corpus.search("the", page_size=21)

    def test_modified_corpus_is_refused(self):
        with self.assertRaises(CorpusError):
            Corpus(CORPUS, "0" * 64).search("backup")

    def test_lookup_rejects_oversize_request(self):
        with self.assertRaises(CorpusError):
            self.corpus.lookup([f"X-{i}" for i in range(9)])


class RegistryTest(unittest.TestCase):
    def test_chain_and_stale_head(self):
        with tempfile.TemporaryDirectory() as d:
            reg = Registry(Path(d) / "r.jsonl")
            h1 = reg.append("candidate", "OPS-1:2", {"x": 1}, expected_head=GENESIS)
            reg.append("candidate", "OPS-1:2", {"x": 2}, expected_head=h1)
            self.assertEqual(reg.latest("candidate")["OPS-1:2"], {"x": 2})
            with self.assertRaises(RegistryError):
                reg.append("query", "a", {}, expected_head=h1)  # stale head

    def test_tampering_is_detected(self):
        with tempfile.TemporaryDirectory() as d:
            path = Path(d) / "r.jsonl"
            reg = Registry(path)
            reg.append("candidate", "a", {"keep": True}, expected_head=GENESIS)
            path.write_text(path.read_text().replace("true", "false"))
            with self.assertRaises(RegistryError):
                reg.verify()


class RunnerTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.run_dir = Path(self.tmp.name)

    def tearDown(self):
        self.tmp.cleanup()

    def test_happy_path_stops_at_human_review(self):
        state = run(build_job(self.run_dir))
        self.assertEqual(state["status"], "REVIEW_REQUIRED")
        self.assertEqual(state["calls"], 3)

    def test_resume_skips_completed_stages(self):
        job = build_job(self.run_dir)
        job.backends["C"] = lambda ctx: (_ for _ in ()).throw(TimeoutError("lost connection"))
        self.assertEqual(run(job)["status"], "HOLD")

        job2 = build_job(self.run_dir)
        counters = {k: Counting(v) for k, v in job2.backends.items()}
        job2.backends = counters
        recover(job2, "C", operator="ops-1", known_failed_without_side_effects=True)
        state = run(job2)
        self.assertEqual(state["status"], "REVIEW_REQUIRED")
        self.assertEqual((counters["A"].calls, counters["B"].calls, counters["C"].calls), (0, 0, 1))

    def test_crash_after_intent_holds_instead_of_retrying(self):
        job = build_job(self.run_dir)
        # Simulate a crash right after the durable intent was written for stage A.
        from pipeline.runner import load_state
        from pipeline.common import atomic_write_json
        state = load_state(job)
        state["attempts"]["A"] = 1
        atomic_write_json(job.manifest, state)

        counted = build_job(self.run_dir)
        counted.backends = {k: Counting(v) for k, v in counted.backends.items()}
        state = run(counted)
        self.assertEqual(state["status"], "HOLD")
        self.assertIn("unknown outcome", state["reason"])
        self.assertEqual(counted.backends["A"].calls, 0)

    def test_uncertain_recovery_is_refused(self):
        job = build_job(self.run_dir)
        job.backends["A"] = lambda ctx: (_ for _ in ()).throw(OSError("socket closed"))
        run(job)
        with self.assertRaises(ValueError):
            recover(job, "A", operator="ops-1", known_failed_without_side_effects=False)

    def test_budget_cap_holds_before_next_paid_stage(self):
        job = build_job(self.run_dir, budget=Budget(max_total_tokens=1))
        job.backends = {k: Counting(v) for k, v in job.backends.items()}
        state = run(job)
        self.assertEqual(state["status"], "HOLD")
        self.assertEqual((job.backends["A"].calls, job.backends["B"].calls), (1, 0))

    def test_tampered_checkpoint_holds(self):
        state = run(build_job(self.run_dir))
        a_result = Path(state["completed"]["A"]["result_path"])
        a_result.write_text(a_result.read_text().replace("REL", "XXX"))
        # Re-open a finished job: tamper check happens when a non-terminal job resumes.
        job = build_job(self.run_dir)
        from pipeline.runner import load_state
        from pipeline.common import atomic_write_json
        s = load_state(job); s["status"] = "RUNNING"; atomic_write_json(job.manifest, s)
        self.assertEqual(run(job)["status"], "HOLD")

    def test_changed_inputs_refuse_old_run_dir(self):
        run(build_job(self.run_dir))
        job = build_job(self.run_dir)
        job.assets = dict(job.assets, pipeline="demo-v2")
        with self.assertRaises(ValueError):
            run(job)


class ReviewTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        state = run(build_job(Path(self.tmp.name)))
        self.queue = Path(self.tmp.name) / "q.json"
        open_queue(Path(state["completed"]["C"]["result_path"]), self.queue)
        self.ref = next(iter(json.loads(self.queue.read_text())["items"]))

    def tearDown(self):
        self.tmp.cleanup()

    def test_editor_cannot_approve_or_publish(self):
        editor = {"id": "ed-1", "role": "editor"}
        annotate(self.queue, self.ref, editor, "looks related")
        with self.assertRaises(ReviewError):
            decide(self.queue, self.ref, "approved", editor)
        with self.assertRaises(ReviewError):
            publish(self.queue, Path(self.tmp.name) / "p.json", editor)

    def test_anonymous_decision_is_invalid(self):
        with self.assertRaises(ReviewError):
            decide(self.queue, self.ref, "approved", {"role": "reviewer"})

    def test_only_approved_items_are_published(self):
        reviewer = {"id": "rv-1", "role": "reviewer"}
        decide(self.queue, self.ref, "approved", reviewer)
        out = publish(self.queue, Path(self.tmp.name) / "p.json", reviewer)
        self.assertEqual([o["ref"] for o in out], [self.ref])
        with self.assertRaises(ReviewError):
            decide(self.queue, self.ref, "rejected", reviewer)  # published is final


class DemoTest(unittest.TestCase):
    def test_demo_runs_end_to_end(self):
        with tempfile.TemporaryDirectory() as d:
            self.assertEqual(demo_main(["--run-dir", d]), 0)


if __name__ == "__main__":
    unittest.main()
