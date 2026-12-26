from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from io import BytesIO
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import threading
from unittest import TestCase
from unittest.mock import Mock

from pypdf import PdfReader

from cli import example
from delivery import decide, handle
from estimate import Estimate, InvalidJob, price, render
from storage import Archive


class DocumentTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name)
        self.archive = Archive(self.root)
        self.job = Estimate.parse(example())
        self.pdf = self.root / self.job.key / "estimate.pdf"

    def test_pdf_is_one_page_with_auditable_price(self):
        self.assertEqual(self.job.total, 8_616_000)
        self.assertEqual(price(1), "0.01")
        rendered = render(self.job)
        reader = PdfReader(BytesIO(rendered), strict=True)
        self.assertEqual(len(reader.pages), 1)
        page = reader.pages[0].extract_text()
        for value in ["EX-4712-v1", "SAR 86,160.00", "63,600.00", "22,560.00"]:
            self.assertIn(value, page)
        self.assertEqual(rendered, render(self.job))

    def test_invalid_data_never_reaches_the_renderer(self):
        renderer = Mock()
        for body in [
            b'{"revision":1,"revision":2}', b"{", b" " * 4097, b"\xff", b"[]",
            example(quote="../a"), example(quote="EX-12"), example(plus_count=True),
            example(base_minor=1.1), example(start="2027-02-29"), example(note="sensitive"),
            example(base_count=0, plus_count=0), example(revision=-1), example(base_count=5001),
        ]:
            with self.subTest(raw=body[:120]):
                with self.assertRaises(InvalidJob):
                    Estimate.parse(body)
                self.assertEqual(decide(body, 1, Archive(self.root, renderer)).action, "park")
        renderer.assert_not_called()

    def test_normalized_duplicate_skips_the_renderer(self):
        self.assertEqual(self.archive.save(self.job), "created")
        reordered = json.dumps(dict(reversed(list(json.loads(example()).items()))), indent=2)
        later = Archive(self.root, Mock(side_effect=AssertionError()))
        self.assertEqual(decide(reordered.encode(), 1, later).reason, "duplicate")
        later.renderer.assert_not_called()

    def test_reused_revision_with_changed_price_keeps_original(self):
        self.archive.save(self.job)
        original = self.pdf.read_bytes()
        decision = decide(example(base_minor=700), 1, self.archive)
        self.assertEqual((decision.action, decision.reason), ("park", "revision-conflict"))
        self.assertEqual(self.pdf.read_bytes(), original)
        self.assertEqual(self.archive.save(replace(self.job, revision=2)), "created")

    def test_corrupt_pdf_does_not_count_as_duplicate(self):
        self.archive.save(self.job)
        self.pdf.write_bytes(b"truncated")
        self.assertEqual(decide(example(), 2, self.archive).reason, "damaged-pdf")

    def test_partial_receipt_goes_to_review(self):
        self.pdf.parent.mkdir()
        self.assertEqual(decide(example(), 1, self.archive).reason, "incomplete-artifact")

    def test_concurrent_renders_publish_one_result(self):
        rendezvous = threading.Barrier(6, timeout=15)
        content = render(self.job)

        def simultaneous(job):
            rendezvous.wait()
            return content

        archive = Archive(self.root, simultaneous)
        with ThreadPoolExecutor(max_workers=6) as pool:
            outcomes = list(pool.map(archive.save, [self.job] * 6))
        self.assertEqual(outcomes.count("created"), 1)
        self.assertEqual(outcomes.count("duplicate"), 5)
        self.assertEqual(self.pdf.read_bytes(), content)
        self.assertEqual(list(self.root.iterdir()), [self.pdf.parent])

    def test_exhausted_attempts_park_and_remove_staging_files(self):
        unavailable = Archive(self.root, Mock(side_effect=OSError("disk unavailable")))
        for number, action in [(1, "retry"), (2, "retry"), (3, "park")]:
            self.assertEqual(decide(example(), number, unavailable).action, action)
        self.assertEqual(list(self.root.iterdir()), [])

    def test_invalid_attempt_is_parked(self):
        for attempt in [True, "2", 0, 4, None]:
            self.assertEqual(decide(example(), attempt, self.archive).action, "park")

    def test_non_numeric_broker_header_does_not_break_log_or_parking(self):
        publish, ack, log = Mock(), Mock(), Mock()
        handle(example(), b"invalid", self.archive, publish, ack, log)
        publish.assert_called_once_with("park", example(), 0, "invalid-attempt")
        self.assertEqual(json.loads(log.call_args.args[0])["attempt"], 0)
        ack.assert_called_once()

    def test_retry_is_confirmed_before_ack_and_logs_do_not_contain_input(self):
        sequence = []
        archive = Archive(self.root, Mock(side_effect=RuntimeError("sensitive content")))
        handle(
            example(), 1, archive,
            lambda route, body, n, reason: sequence.append((route, n, reason)),
            lambda: sequence.append("ack"),
            log=sequence.append,
        )
        self.assertEqual(sequence[:2], [("retry", 2, "renderer-error"), "ack"])
        self.assertNotIn("sensitive", sequence[-1])
        self.assertNotIn("base_minor", sequence[-1])

    def test_unconfirmed_publication_preserves_original_delivery(self):
        ack = Mock()
        with self.assertRaises(ConnectionError):
            handle(b"bad input", 1, self.archive, Mock(side_effect=ConnectionError()), ack)
        ack.assert_not_called()

    def test_lost_ack_replays_as_duplicate(self):
        with self.assertRaises(ConnectionError):
            handle(example(), 1, self.archive, Mock(), Mock(side_effect=ConnectionError()))
        self.assertEqual(decide(example(), 1, Archive(self.root)).reason, "duplicate")
