"""A transport-independent delivery decision followed by an explicit acknowledgement."""

from dataclasses import asdict, dataclass
import json

from estimate import Estimate, InvalidJob
from storage import Archive, Conflict

LIMIT = 3


@dataclass(frozen=True)
class Decision:
    action: str
    reason: str
    document: str | None = None


def decide(raw: bytes, attempt: int, archive: Archive) -> Decision:
    if type(attempt) is not int or not 1 <= attempt <= LIMIT:
        return Decision("park", "invalid-attempt")
    try:
        job = Estimate.parse(raw)
    except InvalidJob as error:
        return Decision("park", str(error))

    try:
        return Decision("ack", archive.save(job), job.key)
    except Conflict as error:
        return Decision("park", str(error), job.key)
    except OSError:
        reason = "storage-error"
    except Exception:
        # Keep raw messages and renderer exception text out of operational logs.
        reason = "renderer-error"
    return Decision("retry" if attempt < LIMIT else "park", reason, job.key)


def handle(raw, attempt, archive, publish, acknowledge, log=print):
    decision = decide(raw, attempt, archive)
    if decision.reason == "invalid-attempt":
        attempt = 0  # Never forward an untrusted header type to JSON or AMQP.
    if decision.action != "ack":
        next_attempt = attempt + 1 if decision.action == "retry" else attempt
        # A failed or unconfirmed publish must escape before the original is acknowledged.
        publish(decision.action, raw, next_attempt, decision.reason)
    acknowledge()
    log(json.dumps({**asdict(decision), "attempt": attempt}))
    return decision
