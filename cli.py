"""Run a local delivery simulation or submit and consume actual RabbitMQ jobs."""

import argparse
from collections import deque
from contextlib import closing
import json
import os
from pathlib import Path
import tempfile

from delivery import handle
from estimate import Estimate, SAMPLE, render
from storage import Archive


def example(**changes):
    return json.dumps({**SAMPLE, **changes}).encode()


def demo(root):
    # Fresh directory for each replay. Retry delays advance immediately in this simulator.
    root.mkdir(exist_ok=True, parents=True)
    folder = Path(tempfile.mkdtemp(prefix="demo-", dir=root))
    pending = deque([
        (example(), 1),
        (example(), 1),
        (example(revision=2), 1),
        (example(plus_count=99), 1),
        (b"{", 1),
    ])
    parked = []
    fail_once = True

    def renderer(job):
        nonlocal fail_once
        if job.revision == 2 and fail_once:
            fail_once = False
            raise OSError("simulated disk error")
        return render(job)

    def publish(destination, raw, attempt, reason):
        if destination == "retry":
            pending.append((raw, attempt))
        else:
            parked.append(reason)

    archive = Archive(folder, renderer)
    while pending:
        body, attempt = pending.popleft()
        handle(body, attempt, archive, publish, lambda: None)

    count = len(list(folder.glob("*/estimate.pdf")))
    if count != 2 or parked != ["revision-conflict", "bad-json"]:
        raise RuntimeError("unexpected simulation result")
    print(f"Saved {count} PDFs in {folder}. Parked {len(parked)} messages.")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("action", choices=["demo", "submit", "worker", "broker-check"])
    parser.add_argument("--input", type=Path, help="JSON file for submit, defaults to the example")
    parser.add_argument("--out", type=Path, default=Path(os.getenv("DOC_OUT", "out")))
    args = parser.parse_args()
    if args.action == "demo":
        demo(args.out)
    elif args.action == "submit":
        from broker import Queues, connect
        body = args.input.read_bytes() if args.input else example()
        job = Estimate.parse(body)
        with closing(connect()) as connection:
            Queues(connection.channel()).publish("work", body)
        print(f"Broker confirmed {job.key}")
    elif args.action == "worker":
        from broker import consume
        consume(Archive(args.out))
    else:
        from broker_check import run
        run()


if __name__ == "__main__":
    main()
