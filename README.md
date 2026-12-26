# Distributed Document Generator

[![Build and test](https://github.com/saddamazab/distributed-document-generator/actions/workflows/ci.yml/badge.svg)](https://github.com/saddamazab/distributed-document-generator/actions/workflows/ci.yml)

**The PDF is on disk. The worker crashes before it can acknowledge the message. What should the next worker do?**

This RabbitMQ lab verifies the original request and the stored PDF, then acknowledges a matching replay. If the same revision arrives with a new price, the worker parks the message and leaves the first document intact.

[Open the sample PDF](sample.pdf) · [Inspect its input](sample.json) · [Read the failure tests](test_documents.py)

<a href="sample.pdf"><img src="preview.png" alt="A fictional team estimate for 60 members with an annual total of SAR 86,160" width="365"></a>

All figures are synthetic. The example follows a one-page benefit estimate from an immutable input snapshot to a finished document. It uses Python, ReportLab, Pika and RabbitMQ 4.

## Try it without a broker

Use Python 3.12 and a virtual environment. These commands use a POSIX shell.

```sh
python3 -m venv .venv
. .venv/bin/activate
python -m pip install -r requirements.txt
python cli.py demo
python -m unittest -v
```

The demo creates a fresh folder under `out/`. It simulates delivery in memory and advances retries immediately. Follow the JSON lines in the terminal.

| Event | Worker response |
| --- | --- |
| First submission | Publish revision 1 and its receipt |
| Same submission | Verify the existing files and skip rendering |
| First render of revision 2 fails | Retry, then publish revision 2 |
| Same revision with a different member count | Park the conflict |
| Malformed JSON | Park the invalid request |

Expect **two PDFs, two receipts and two parked messages**. The simulator keeps parked reasons in memory. The live transport stores the original messages in a parking queue.

## Run with RabbitMQ

Docker Compose starts a single broker and worker on a private network. Pick a temporary lab password, keep it local and reuse it while the broker volume exists. Compose reads it from the shell environment or a local ignored `.env` file.

```sh
export RABBIT_PASSWORD="$(openssl rand -hex 18)"
docker compose up --build -d
docker compose run --rm worker submit --input sample.json
docker compose run --rm worker submit --input sample.json
docker compose logs worker
docker compose cp worker:/output/. ./out
docker compose run --rm worker broker-check
docker compose down
```

The second submission should log `duplicate`. The worker writes `EX-4712-v1/estimate.pdf` and `receipt.json` to the shared output volume. The copy command exports them to your machine. If you reuse a prior volume, both submissions may already be duplicates.

For an existing disposable RabbitMQ 4 instance, configure `RABBIT_HOST`, `RABBIT_PORT`, `RABBIT_USER` and `RABBIT_PASSWORD`. The defaults use the loopback guest account on port 5672. Run `python broker_check.py` for an isolated integration test, or use `python cli.py worker` and `python cli.py submit` in separate terminals.

## Delivery and recovery

```mermaid
flowchart TD
    S[Submit snapshot] --> Q[Work queue]
    Q --> W[Validate and render]
    W -->|New revision| D[Publish PDF and receipt]
    W -->|Replay| V[Verify both fingerprints]
    W -->|Transient failure| R[Retry queue]
    R -->|TTL expires| Q
    W -->|Invalid or exhausted| P[Parking queue]
    V -->|Conflict| P
    V -->|Match| A[Acknowledge]
    D --> A
    P -->|Confirmed publish| A
    R -->|Confirmed publish| A
```

- [estimate.py](estimate.py) accepts a strict schema, bounds counts and prices, and calculates totals in integer minor units. The PDF uses the submitted values throughout. Changing a plan later cannot change a queued estimate.
- [storage.py](storage.py) writes both files into a temporary directory under the output root. A single directory rename makes them visible together. Concurrent workers may both render, but only one publishes. The losing worker verifies the winner's receipt.
- [delivery.py](delivery.py) separates the decision from the acknowledgement. Validation failures and conflicting or damaged artifacts go directly to review. Storage and renderer failures receive up to three attempts in a normal retry chain.
- [broker.py](broker.py) declares durable quorum queues, sets prefetch to one and uses persistent messages with publisher confirms and mandatory routing. Retry messages return to work through dead-letter routing after a three-second TTL. A failed republish leaves the original delivery unacknowledged. A separate broker delivery limit guards against repeated consumer crashes.

## Evidence and limits

The 13 local tests cover PDF extraction and totals, six concurrent renderers, failed publication, damaged files, malformed inputs, lost acknowledgements and bounded retries. [The broker check](broker_check.py) uses unique temporary queues. It exercises real expiry and redelivery by closing a channel after a write, and verifies that a malformed request reaches the parking queue.

A fingerprint catches accidental corruption. It does not authenticate a sender. The model assumes trusted workers sharing one filesystem with atomic directory renames. Process crashes may leave hidden staging directories. A machine losing power can require additional durability measures. Across multiple hosts, consider immutable object storage with a conditional creation step and a durable result index.

A confirmed republish followed by a lost original acknowledgement can duplicate a retry or parked message. Downstream review tooling must handle duplicates. Production deployments also need access controls, transport encryption, retention rules and monitoring for queue age and parked jobs. The Compose setup intentionally uses a local single-node broker.
