"""RabbitMQ 4 adapter with persistent messages and publisher confirms."""

from contextlib import closing
import os

import pika

from delivery import handle


def connect():
    params = pika.ConnectionParameters(
        host=os.getenv("RABBIT_HOST", "127.0.0.1"),
        port=int(os.getenv("RABBIT_PORT", "5672")),
        credentials=pika.PlainCredentials(
            os.getenv("RABBIT_USER", "guest"), os.getenv("RABBIT_PASSWORD", "guest")
        ),
        heartbeat=60,
        blocked_connection_timeout=20,
        connection_attempts=8,
        retry_delay=2,
    )
    return pika.BlockingConnection(params)


class Queues:
    def __init__(self, channel, prefix="estimates.v1", delay_ms=3000):
        self.channel = channel
        self.work = prefix + ".work"
        self.retry = prefix + ".retry"
        self.park = prefix + ".park"
        channel.confirm_delivery()
        channel.basic_qos(prefetch_count=1)
        quorum = {"x-queue-type": "quorum"}
        dead_letter = {
            **quorum,
            "x-overflow": "reject-publish",
            "x-dead-letter-strategy": "at-least-once",
            "x-dead-letter-exchange": "",
        }
        channel.queue_declare(queue=self.park, durable=True, arguments=quorum)
        channel.queue_declare(
            queue=self.work,
            durable=True,
            arguments={
                **dead_letter,
                "x-delivery-limit": 5,
                "x-dead-letter-routing-key": self.park,
            },
        )
        channel.queue_declare(
            queue=self.retry,
            durable=True,
            arguments={
                **dead_letter,
                "x-message-ttl": delay_ms,
                "x-dead-letter-routing-key": self.work,
            },
        )

    def publish(self, destination, raw, attempt=1, reason="submitted"):
        queue = {"work": self.work, "retry": self.retry, "park": self.park}[destination]
        self.channel.basic_publish(
            exchange="",
            routing_key=queue,
            body=raw,
            mandatory=True,
            properties=pika.BasicProperties(
                content_type="application/json",
                delivery_mode=2,
                headers={"attempt": attempt, "reason": reason},
            ),
        )

    def process(self, method, properties, body, archive):
        attempt = (properties.headers or {}).get("attempt", 1)
        return handle(
            body,
            attempt,
            archive,
            self.publish,
            lambda: self.channel.basic_ack(delivery_tag=method.delivery_tag),
        )


def consume(archive):
    with closing(connect()) as connection:
        channel = connection.channel()
        queues = Queues(channel)
        channel.basic_consume(
            queue=queues.work,
            auto_ack=False,
            on_message_callback=lambda ch, method, props, raw: queues.process(
                method, props, raw, archive
            ),
        )
        print(f"Listening on {queues.work}", flush=True)
        try:
            channel.start_consuming()
        except KeyboardInterrupt:
            channel.stop_consuming()
