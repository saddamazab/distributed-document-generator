"""End-to-end RabbitMQ checks using unique, disposable queues and a real PDF."""

from contextlib import closing
from pathlib import Path
import tempfile
import time
import uuid

from broker import Queues, connect
from cli import example
from estimate import Estimate, render
from storage import Archive


def get(channel, name, timeout=20):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        method, properties, body = channel.basic_get(name, auto_ack=False)
        if method is not None:
            return method, properties, body
        time.sleep(0.1)
    raise TimeoutError(f"No delivery from {name}")


def run():
    if not __debug__:
        raise RuntimeError("Run this integration check without Python optimization flags.")
    with tempfile.TemporaryDirectory() as directory, closing(connect()) as connection:
        prefix = "estimates.test." + uuid.uuid4().hex
        attempt = 0

        def fail_once(job):
            nonlocal attempt
            attempt += 1
            if attempt == 1:
                raise OSError("simulated transient failure")
            return render(job)

        archive = Archive(Path(directory), fail_once)
        channel = connection.channel()
        queues = Queues(channel, prefix, delay_ms=400)
        try:
            queues.publish("work", example())
            first = queues.process(*get(channel, queues.work), archive)
            assert first.action == "retry"
            method, properties, body = get(channel, queues.work)
            assert properties.headers["attempt"] == 2
            assert properties.headers["x-death"][0]["reason"] == "expired"
            assert queues.process(method, properties, body, archive).reason == "created"

            # Simulate a lost ACK. Closing the channel causes RabbitMQ to requeue.
            queues.publish("work", example(revision=2))
            method, properties, body = get(channel, queues.work)
            assert archive.save(Estimate.parse(body)) == "created"
            channel.close()
            channel = connection.channel()
            queues = Queues(channel, prefix, delay_ms=400)
            method, properties, body = get(channel, queues.work)
            assert method.redelivered
            assert queues.process(method, properties, body, archive).reason == "duplicate"

            queues.publish("work", b"{")
            assert queues.process(*get(channel, queues.work), archive).action == "park"
            method, properties, body = get(channel, queues.park)
            assert properties.headers["reason"] == "bad-json" and body == b"{"
            channel.basic_ack(method.delivery_tag)
            assert len(list(Path(directory).glob("*/estimate.pdf"))) == 2
            print("PASS  RabbitMQ expiry, redelivery, deduplication and parking")
        finally:
            if connection.is_open:
                cleanup = connection.channel()
                for name in [queues.retry, queues.work, queues.park]:
                    cleanup.queue_delete(queue=name)


if __name__ == "__main__":
    run()
