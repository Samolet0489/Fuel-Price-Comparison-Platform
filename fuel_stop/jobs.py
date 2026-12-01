"""PostgreSQL storage shared by the public API and the job controller."""
import json
import os
from datetime import datetime
from hashlib import sha256
from typing import Literal
from uuid import UUID, uuid4

import psycopg
from pydantic import Field
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .models import Model, Plan, PlanningInputs, Trip

JobStatus = Literal["QUEUED", "RUNNING", "SUCCEEDED", "FAILED"]
JOB_SECONDS = 90
ATTEMPT_SECONDS = 30
MAX_ATTEMPTS = 2
DISPATCH_LOCK = "fuel_stop_dispatch_and_drain"


class JobError(Model):
    status: str
    upstream_http_status: int | None = None

    @property
    def retryable(self) -> bool:
        code = self.upstream_http_status
        return (self.status in {"worker_timeout", "worker_unavailable"}
                or code in (200, 429) or (code is not None and 500 <= code < 600))


class JobReceipt(Model):
    id: UUID
    status: Literal["QUEUED"] = "QUEUED"


class JobAttempt(Model):
    attempt_id: UUID
    number: int
    worker_id: str
    worker_node: str
    started_at: datetime
    deadline_at: datetime
    finished_at: datetime | None
    status: Literal["RUNNING", "SUCCEEDED", "FAILED", "EXPIRED"]
    error: JobError | None


class JobView(Model):
    id: UUID
    status: JobStatus
    created_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    deadline_at: datetime
    attempts: int
    attempt_id: UUID | None
    attempt_history: list[JobAttempt] = Field(default_factory=list)
    worker_id: str | None
    worker_node: str | None
    catalogue_version: str | None = None
    price_revision: int | None = None
    input_sampled_at: datetime | None = None
    result: Plan | None
    error: JobError | None


class JobStore:
    def __init__(self):
        self.dsn = os.getenv("DATABASE_URL", "")

    def connect(self):
        return psycopg.connect(self.dsn, connect_timeout=5, row_factory=dict_row)

    def initialize(self):
        with self.connect() as db:
            # Serialize startup migrations when two API instances overlap.
            db.execute("SELECT pg_advisory_xact_lock(hashtext('fuel_stop_trip_jobs_schema'))")
            db.execute("""
                CREATE TABLE IF NOT EXISTS fuel_price_state (
                    singleton boolean PRIMARY KEY DEFAULT true CHECK (singleton),
                    revision bigint NOT NULL DEFAULT 0 CHECK (revision >= 0)
                )
                """)
            db.execute("INSERT INTO fuel_price_state DEFAULT VALUES ON CONFLICT DO NOTHING")
            db.execute("""
                CREATE TABLE IF NOT EXISTS station_catalogue_versions (
                    version text PRIMARY KEY,
                    catalogue jsonb NOT NULL
                )
                """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS worker_drains (
                    prefix text PRIMARY KEY,
                    started_at timestamptz NOT NULL DEFAULT clock_timestamp()
                )
                """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS placement_events (
                    id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
                    event_key uuid NOT NULL UNIQUE,
                    occurred_at timestamptz NOT NULL,
                    target text NOT NULL,
                    outcome text NOT NULL,
                    reason text NOT NULL
                )
                """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS trip_jobs (
                    id uuid PRIMARY KEY,
                    status text NOT NULL DEFAULT 'QUEUED'
                        CHECK (status IN ('QUEUED', 'RUNNING', 'SUCCEEDED', 'FAILED')),
                    trip jsonb NOT NULL,
                    result jsonb,
                    error jsonb,
                    created_at timestamptz NOT NULL DEFAULT now(),
                    started_at timestamptz,
                    attempt_deadline timestamptz,
                    finished_at timestamptz
                )
                """)
            db.execute("""
                CREATE INDEX IF NOT EXISTS trip_jobs_pending
                ON trip_jobs (created_at, id) WHERE status = 'QUEUED'
                """)
            db.execute("""
                ALTER TABLE trip_jobs
                    ADD COLUMN IF NOT EXISTS deadline_at timestamptz,
                    ADD COLUMN IF NOT EXISTS attempts integer NOT NULL DEFAULT 0,
                    ADD COLUMN IF NOT EXISTS attempt_id uuid,
                    ADD COLUMN IF NOT EXISTS worker_id text,
                    ADD COLUMN IF NOT EXISTS worker_node text,
                    ADD COLUMN IF NOT EXISTS price_revision bigint,
                    ADD COLUMN IF NOT EXISTS catalogue_version text REFERENCES station_catalogue_versions(version),
                    ADD COLUMN IF NOT EXISTS input_snapshot jsonb
                """)
            db.execute("""
                UPDATE trip_jobs SET deadline_at = created_at + %s * interval '1 second',
                    attempts = CASE WHEN started_at IS NULL THEN 0 ELSE 1 END
                WHERE deadline_at IS NULL
                """, (JOB_SECONDS,))
            db.execute("ALTER TABLE trip_jobs ALTER COLUMN deadline_at SET NOT NULL")
            db.execute("""
                CREATE INDEX IF NOT EXISTS trip_jobs_active_deadline ON trip_jobs (deadline_at)
                WHERE status IN ('QUEUED', 'RUNNING')
                """)
            db.execute("""
                CREATE TABLE IF NOT EXISTS trip_job_attempts (
                    attempt_id uuid PRIMARY KEY,
                    job_id uuid NOT NULL REFERENCES trip_jobs(id) ON DELETE CASCADE,
                    number integer NOT NULL,
                    worker_id text NOT NULL,
                    worker_node text NOT NULL,
                    started_at timestamptz NOT NULL,
                    deadline_at timestamptz NOT NULL,
                    finished_at timestamptz,
                    status text NOT NULL DEFAULT 'RUNNING'
                        CHECK (status IN ('RUNNING', 'SUCCEEDED', 'FAILED', 'EXPIRED')),
                    error jsonb,
                    UNIQUE (job_id, number)
                )
                """)

    def price_revision(self) -> int:
        with self.connect() as db:
            return db.execute("SELECT revision FROM fuel_price_state WHERE singleton").fetchone()["revision"]

    def regenerate_prices(self) -> int:
        with self.connect() as db:
            return db.execute("""
                UPDATE fuel_price_state SET revision = revision + 1
                WHERE singleton RETURNING revision
                """).fetchone()["revision"]

    def submit(self, trip: Trip) -> JobReceipt:
        receipt = JobReceipt(id=uuid4())
        with self.connect() as db:
            db.execute("""
                INSERT INTO trip_jobs (id, trip, deadline_at, price_revision)
                SELECT %s, %s, now() + %s * interval '1 second', revision FROM fuel_price_state WHERE singleton
                """, (receipt.id, Jsonb(trip.model_dump(mode="json")), JOB_SECONDS))
        return receipt

    def get(self, job_id: UUID) -> JobView | None:
        with self.connect() as db:
            self.expire(db, job_id)
            row = db.execute("""
                SELECT id, status, created_at, started_at, finished_at, deadline_at,
                    attempts, attempt_id, worker_id, worker_node, result, error, catalogue_version,
                    CASE WHEN input_snapshot->'observed_quotes' IS DISTINCT FROM 'null'::jsonb
                        AND input_snapshot IS NOT NULL THEN NULL ELSE price_revision END AS price_revision,
                    input_snapshot->>'sampled_at' AS input_sampled_at,
                    coalesce((SELECT jsonb_agg(to_jsonb(attempt) - 'job_id' ORDER BY number)
                              FROM trip_job_attempts AS attempt WHERE attempt.job_id = trip_jobs.id),
                             '[]'::jsonb) AS attempt_history
                FROM trip_jobs WHERE id = %s
                """, (job_id,)).fetchone()
        return JobView.model_validate(row) if row is not None else None

    def expire(self, db, job_id: UUID | None = None):
        db.execute("""
            WITH expired AS (
                SELECT id, CASE WHEN deadline_at <= now() THEN 'job_deadline_exceeded'
                               ELSE 'attempt_expired' END AS reason,
                    deadline_at > now() AND attempt_id IS NOT NULL AND attempts < %s AS can_retry
                FROM trip_jobs
                WHERE (%s::uuid IS NULL OR id = %s)
                    AND status IN ('QUEUED', 'RUNNING')
                    AND (deadline_at <= now() OR (status = 'RUNNING' AND attempt_deadline <= now()))
                FOR UPDATE SKIP LOCKED
            ), transitioned AS (
                UPDATE trip_jobs AS job
                SET status = CASE WHEN expired.can_retry THEN 'QUEUED' ELSE 'FAILED' END,
                    finished_at = CASE WHEN expired.can_retry THEN NULL ELSE now() END,
                    error = CASE WHEN expired.can_retry THEN NULL ELSE jsonb_build_object('status', expired.reason) END
                FROM expired WHERE job.id = expired.id
                RETURNING job.attempt_id, expired.reason
            )
            UPDATE trip_job_attempts AS attempt
            SET status = 'EXPIRED', finished_at = clock_timestamp(),
                error = jsonb_build_object('status', transitioned.reason)
            FROM transitioned WHERE attempt.attempt_id = transitioned.attempt_id AND attempt.status = 'RUNNING'
            """, (MAX_ATTEMPTS, job_id, job_id))

    def has_queued_jobs(self) -> bool:
        with self.connect() as db:
            self.expire(db)
            return db.execute("""
                SELECT EXISTS (SELECT 1 FROM trip_jobs WHERE status = 'QUEUED') AS queued
                """).fetchone()["queued"]

    def drain(self, prefix: str) -> tuple[float, int]:
        with self.connect() as db:
            db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (DISPATCH_LOCK,))
            db.execute("INSERT INTO worker_drains (prefix) VALUES (%s) ON CONFLICT DO NOTHING", (prefix,))
            self.expire(db)
            row = db.execute("""
                SELECT extract(epoch FROM clock_timestamp() - started_at)::float AS seconds,
                    (SELECT count(*) FROM trip_jobs WHERE status = 'RUNNING'
                        AND starts_with(worker_id, prefix)) AS active
                FROM worker_drains WHERE prefix = %s
                """, (prefix,)).fetchone()
            return row["seconds"], row["active"]

    def resume(self, prefix: str):
        with self.connect() as db:
            return bool(db.execute("DELETE FROM worker_drains WHERE prefix = %s", (prefix,)).rowcount)

    def save_placement_event(self, event: dict) -> int | None:
        with self.connect() as db:
            row = db.execute("""
                INSERT INTO placement_events (event_key, occurred_at, target, outcome, reason)
                VALUES (%(key)s, to_timestamp(%(time)s), %(target)s, %(outcome)s, %(reason)s)
                ON CONFLICT (event_key) DO NOTHING RETURNING id
                """, event).fetchone()
            return row["id"] if row else None

    def placement_events(self, limit: int, before: int | None = None):
        with self.connect() as db:
            return db.execute("""
                SELECT id, extract(epoch FROM occurred_at)::float AS time, target, outcome, reason
                FROM placement_events WHERE %s::bigint IS NULL OR id < %s
                ORDER BY id DESC LIMIT %s
                """, (before, before, limit)).fetchall()

    def planning_inputs(self, job_id: UUID) -> PlanningInputs | None:
        with self.connect() as db:
            row = db.execute("""
                SELECT versions.catalogue, job.input_snapshot
                FROM trip_jobs AS job
                JOIN station_catalogue_versions AS versions ON versions.version = job.catalogue_version
                WHERE job.id = %s
                """, (job_id,)).fetchone()
        return PlanningInputs.model_validate({"catalogue": row["catalogue"], **row["input_snapshot"]}) if row else None

    def pin_inputs(self, job_id: UUID, attempt_id: UUID, inputs: PlanningInputs) -> bool:
        snapshot = inputs.model_dump(mode="json")
        catalogue = snapshot.pop("catalogue")
        version = sha256(json.dumps(catalogue, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        with self.connect() as db:
            job = db.execute("""
                SELECT catalogue_version FROM trip_jobs
                WHERE id = %s AND attempt_id = %s AND status = 'RUNNING' AND attempt_deadline > clock_timestamp()
                FOR UPDATE
                """, (job_id, attempt_id)).fetchone()
            if job is None:
                return False
            if job["catalogue_version"] is None:
                db.execute("""
                    INSERT INTO station_catalogue_versions (version, catalogue)
                    VALUES (%s, %s) ON CONFLICT DO NOTHING
                    """, (version, Jsonb(catalogue)))
                db.execute("""
                    UPDATE trip_jobs SET catalogue_version = %s, input_snapshot = %s WHERE id = %s
                    """, (version, Jsonb(snapshot), job_id))
            return True

    def claim(self, workers: dict[str, str]):
        with self.connect() as db:
            if not workers:
                return None
            db.execute("SELECT pg_advisory_xact_lock(hashtext(%s))", (DISPATCH_LOCK,))
            self.expire(db)
            claimed = db.execute("""
                WITH next_job AS (
                    SELECT queued.id, picked.worker_id, picked.node
                    FROM trip_jobs AS queued
                    CROSS JOIN LATERAL (
                        SELECT worker_id, node FROM unnest(%s::text[], %s::text[])
                            WITH ORDINALITY AS ready(worker_id, node, priority)
                        WHERE ready.worker_id IS DISTINCT FROM queued.worker_id
                            AND NOT EXISTS (SELECT 1 FROM worker_drains
                                WHERE starts_with(ready.worker_id, prefix))
                            AND NOT EXISTS (SELECT 1 FROM trip_jobs AS running
                                WHERE running.status = 'RUNNING' AND running.worker_id = ready.worker_id)
                        ORDER BY priority LIMIT 1
                    ) AS picked
                    WHERE queued.status = 'QUEUED' AND queued.attempts < %s
                        AND queued.deadline_at > now()
                    ORDER BY queued.created_at, queued.id LIMIT 1 FOR UPDATE OF queued SKIP LOCKED
                )
                UPDATE trip_jobs AS job SET status = 'RUNNING', started_at = COALESCE(job.started_at, now()),
                    attempts = job.attempts + 1, attempt_id = %s,
                    attempt_deadline = least(job.deadline_at, now() + %s * interval '1 second'),
                    worker_id = next_job.worker_id, worker_node = next_job.node,
                    price_revision = COALESCE(job.price_revision, (SELECT revision FROM fuel_price_state WHERE singleton))
                FROM next_job WHERE job.id = next_job.id
                RETURNING job.id, job.trip, job.attempt_id, job.worker_id, job.worker_node,
                    job.attempts, job.price_revision, job.attempt_deadline,
                    extract(epoch FROM job.attempt_deadline - clock_timestamp())::float AS attempt_seconds
                """, (list(workers), list(workers.values()), MAX_ATTEMPTS, uuid4(), ATTEMPT_SECONDS)).fetchone()
            if claimed:
                db.execute("""
                    INSERT INTO trip_job_attempts (attempt_id, job_id, number, worker_id, worker_node, started_at, deadline_at)
                    VALUES (%(attempt_id)s, %(id)s, %(attempts)s, %(worker_id)s, %(worker_node)s,
                            clock_timestamp(), %(attempt_deadline)s)
                    """, claimed)
            return claimed

    def finish(self, job_id: UUID, attempt_id: UUID, outcome: Plan | JobError) -> JobStatus | None:
        payload = Jsonb(outcome.model_dump(mode="json"))
        with self.connect() as db:
            success = isinstance(outcome, Plan)
            retryable = isinstance(outcome, JobError) and outcome.retryable
            completed = db.execute("""
                WITH active AS (
                    SELECT id, %s AND attempts < %s AS can_retry FROM trip_jobs
                    WHERE id = %s AND attempt_id = %s AND status = 'RUNNING'
                        AND attempt_deadline > clock_timestamp()
                    FOR UPDATE
                )
                UPDATE trip_jobs AS job SET
                    status = CASE WHEN active.can_retry THEN 'QUEUED' ELSE %s END,
                    result = %s::jsonb, error = CASE WHEN active.can_retry THEN NULL ELSE %s::jsonb END,
                    finished_at = CASE WHEN active.can_retry THEN NULL ELSE now() END
                FROM active WHERE job.id = active.id AND job.attempt_deadline > clock_timestamp()
                RETURNING job.status
                """, (retryable, MAX_ATTEMPTS, job_id, attempt_id, "SUCCEEDED" if success else "FAILED",
                      payload if success else None, None if success else payload)).fetchone()
            if completed:
                db.execute("""
                    UPDATE trip_job_attempts SET status = %s, error = %s, finished_at = clock_timestamp()
                    WHERE attempt_id = %s AND status = 'RUNNING'
                    """, ("SUCCEEDED" if success else "FAILED", None if success else payload, attempt_id))
                return completed["status"]
        return None
