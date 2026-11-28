"""Prometheus metrics derived from committed PostgreSQL trip jobs."""

from prometheus_client.core import CounterMetricFamily, GaugeMetricFamily, HistogramMetricFamily
from psycopg import sql


LATENCY_BUCKETS = (0.05, 0.1, 0.25, 0.5, 1, 2.5, 5, 10, 20, 30, 45, 60, 90, 120)


def latency_histogram(db, name, description, timestamp):
    counts = sql.SQL(", ").join(
        sql.SQL("count(*) FILTER (WHERE seconds <= %s) AS {}").format(sql.Identifier(f"bucket_{i}"))
        for i in range(len(LATENCY_BUCKETS))
    )
    row = db.execute(sql.SQL("""
        SELECT count(*) AS observations, coalesce(sum(seconds), 0) AS total, {}
        FROM (
            SELECT extract(epoch FROM {} - created_at) AS seconds
            FROM trip_jobs WHERE {} IS NOT NULL
        ) AS durations
        """).format(counts, sql.Identifier(timestamp), sql.Identifier(timestamp)), LATENCY_BUCKETS).fetchone()
    buckets = [(str(bound), row[f"bucket_{i}"]) for i, bound in enumerate(LATENCY_BUCKETS)]
    buckets.append(("+Inf", row["observations"]))
    return HistogramMetricFamily(name, description, buckets=buckets, sum_value=row["total"])


class JobMetrics:
    def __init__(self, store):
        self.store = store

    def collect(self):
        with self.store.connect() as db:
            db.execute("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY")
            counts = db.execute("""
                SELECT count(*) FILTER (WHERE status = 'QUEUED') AS queue_depth,
                    coalesce(sum(greatest(attempts - 1, 0)), 0) AS retries
                FROM trip_jobs
                """).fetchone()
            outcomes = db.execute("""
                SELECT coalesce(nullif(worker_node, ''), 'unassigned') AS node, status, count(*) AS jobs
                FROM trip_jobs WHERE status IN ('SUCCEEDED', 'FAILED')
                GROUP BY 1, 2
                """).fetchall()
            first_attempt = latency_histogram(
                db, "fuel_job_first_attempt_seconds", "Time from submission to first worker claim.", "started_at"
            )
            completion = latency_histogram(
                db, "fuel_job_completion_seconds", "Time from submission to a terminal job state.", "finished_at"
            )

        yield GaugeMetricFamily("fuel_job_queue_depth", "Jobs currently queued in PostgreSQL.", counts["queue_depth"])
        yield CounterMetricFamily("fuel_job_retries", "Additional worker claims after the first attempt.", counts["retries"])
        yield first_attempt
        yield completion
        terminal = CounterMetricFamily(
            "fuel_job_outcomes", "Terminal jobs attributed to the last assigned worker node.",
            labels=["worker_node", "status"],
        )
        for row in outcomes:
            terminal.add_metric([row["node"], row["status"]], row["jobs"])
        yield terminal
