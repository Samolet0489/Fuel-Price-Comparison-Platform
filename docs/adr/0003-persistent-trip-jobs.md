# ADR 0003: Use PostgreSQL for asynchronous trip planning

- Date: 28 November 2026
- Status: Implemented and verified locally.

## Context

An OSRM-backed trip can require many station comparisons. The map needs an
immediate acknowledgement and a stable way to retrieve a result after an HTTP
disconnect or a worker failure. The planner worker should remain reusable and
free of database credentials.

## Decision

FastAPI validates a trip and stores it in PostgreSQL. `POST /trip-plans`
returns HTTP 202 with a job ID and a `Location` header. The map polls
`GET /trip-plans/{id}` for `QUEUED`, `RUNNING`, `SUCCEEDED`, or `FAILED`.
The job controller probes workers and claims eligible jobs atomically using
row locks with `SKIP LOCKED`. It calls the worker's private `POST /plan` and
writes the outcome to the same job record.

The overall deadline is 90 seconds including queue time. Each attempt has
up to 30 seconds. A retryable failure can run once more on a different ready
worker. Completion requires an active, unexpired attempt ID so a late reply
cannot overwrite the retry result. A valid calculation with no feasible stop
or no usable price can still be a successful job.

## Alternatives and trade-offs

A synchronous browser-to-API request would simplify the client, but would
tie job execution and result delivery to an open connection. An in-memory
queue would be simple to run, but its jobs would be lost on process restart.
A dedicated broker could support more consumers and queue features, but would
add another service while still requiring persistent job status and results.

PostgreSQL gives the queue, results, and attempt history one transactional
store. It also puts the API and dispatch path behind the same database
dependency. Polling adds traffic. Each new job records the generated price
revision on submission. Before calculation, the controller archives the
station catalogue under a content hash and records the price inputs at the
same sampling time. Observed mode archives the returned quotes. Each retry
loads those same inputs from PostgreSQL, including when a different worker
handles it. Archiving adds a worker request before the first calculation.

## Verification

[PostgreSQL integration tests](../../tests/test_jobs.py) exercise competing
claims, deadlines, retries on another worker, and rejection of late results.
The [local Kubernetes check](../verification.md) verified that completed jobs
survived worker and PostgreSQL pod replacement. The [recovery check](../../scripts/check_recovery.py)
demonstrated the same job ID succeeding on attempt two after an interrupted
worker in the local lab.
