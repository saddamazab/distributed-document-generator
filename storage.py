"""Publish the PDF and its receipt in a single atomic directory rename."""

from hashlib import sha256
import json
import os
from pathlib import Path
import shutil
import tempfile

from estimate import Estimate, render


class Conflict(Exception):
    """An existing revision must never be overwritten automatically."""


class Archive:
    def __init__(self, root: Path, renderer=render):
        self.root = root
        self.renderer = renderer

    def save(self, job: Estimate) -> str:
        self.root.mkdir(exist_ok=True, parents=True)
        destination = self.root / job.key
        if destination.exists():
            return self._verify(destination, job)

        stage = Path(tempfile.mkdtemp(prefix=".render-", dir=self.root))
        try:
            data = self.renderer(job)
            receipt = {
                "document": job.key,
                "input_sha256": job.fingerprint,
                "pdf_sha256": sha256(data).hexdigest(),
            }
            (stage / "estimate.pdf").write_bytes(data)
            (stage / "receipt.json").write_text(
                json.dumps(receipt, indent=2) + "\n", encoding="utf-8"
            )
            try:
                os.rename(stage, destination)
            except OSError:
                if destination.exists():
                    # Another worker may have committed after our first check.
                    return self._verify(destination, job)
                raise
            return "created"
        finally:
            shutil.rmtree(stage, ignore_errors=True)

    @staticmethod
    def _verify(folder, job):
        try:
            receipt = json.loads((folder / "receipt.json").read_text(encoding="utf-8"))
            if not isinstance(receipt, dict) or receipt.get("document") != job.key:
                raise Conflict("damaged-receipt")
            if receipt.get("input_sha256") != job.fingerprint:
                raise Conflict("revision-conflict")
            data = (folder / "estimate.pdf").read_bytes()
            if receipt.get("pdf_sha256") != sha256(data).hexdigest():
                raise Conflict("damaged-pdf")
        except (FileNotFoundError, NotADirectoryError, ValueError) as exc:
            raise Conflict("incomplete-artifact") from exc
        return "duplicate"
