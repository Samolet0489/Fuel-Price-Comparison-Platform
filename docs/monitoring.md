# Worker metrics and the placement lab

For a provisioned local Prometheus/Grafana deployment with simulated regional
conditions and observed worker placement, use the [regional placement lab](simulation.md).
The existing single-node setup does not automatically install monitoring.

Scrape `/metrics` using `deploy/prometheus.scrape.example.yml` when integrating
with an existing Prometheus instance. Grafana uses Prometheus as a data source.
Compose starts the application services without a monitoring stack.
In Kubernetes, give the scraper permission to discover worker pods.
Scrape each pod separately rather than the load-balanced Service.

```promql
# 95th percentile whole-plan latency, seconds
histogram_quantile(0.95, sum by (le) (rate(fuel_plan_seconds_bucket[5m])))

# Plan outcomes, including routing/station/boundary unavailability
sum by (status) (rate(fuel_plans_total[5m]))

# Upstream transport/response failures (routing is now local OSRM)
sum by (provider) (rate(fuel_provider_failures_total[5m]))

# Mean upstream request duration
sum by (provider) (rate(fuel_provider_seconds_sum[5m]))
/
sum by (provider) (rate(fuel_provider_seconds_count[5m]))

# Discovered worker scrape targets
up{job="fuel-stop-workers"}
```

Boundary rejection and genuine no-route outcomes are business outcomes. Stale or
missing individual quotes affect plan outcomes and ranking completeness. Rates
need multiple scrapes. Label series appear after their first observation.

## Trip job lifecycle

The public API writes each submission to PostgreSQL as `QUEUED`. The job
controller claims a job for a ready worker, sets `RUNNING`, and increments
`attempts`. A retryable reply or expired attempt can return the job to
`QUEUED`. The retry claim selects a different worker and preserves the first
`started_at`. A final reply or deadline expiry sets `finished_at` and records
`SUCCEEDED` or `FAILED`.

The placement lab scrapes the public API's `/metrics` once through the
`fuel-stop-api` Service as the `fuel-stop-jobs` target. Each scrape reads a
single committed PostgreSQL snapshot. Worker and API restarts preserve the
counts. Replacing the database or removing historical jobs can reset or lower
the cumulative series. Keep a single scrape target per shared job database.

| Metric | How it is measured |
| --- | --- |
| `fuel_job_queue_depth` | Gauge counting rows currently in `QUEUED`, including requeued jobs waiting for a worker. Deadline expiry changes the count when the job lifecycle records that transition. |
| `fuel_job_first_attempt_seconds` | Histogram of `started_at - created_at` in seconds for each job that has been claimed. The first claim is recorded before the controller sends the worker request. Jobs that expire before a claim have no observation. |
| `fuel_job_retries_total` | Counter summing `max(attempts - 1, 0)` across jobs. It increments when another claim is committed, including a retry that is still running or later fails. |
| `fuel_job_completion_seconds` | Histogram of `finished_at - created_at` in seconds for all terminal jobs, including failures and deadline expiry. It includes queue time, requeues, and all attempts. |
| `fuel_job_outcomes_total{worker_node,status}` | Counter recording one terminal result per job under its last assigned Kubernetes node and terminal status. `unassigned` covers jobs with no recorded node, including jobs that expire before a claim. |

The dashboard graphs the queue gauge and cumulative retry and outcome counters.
Its latency panels show p50 and p95 from five-minute histogram rates. They have
no percentile when there are no observations in the window. The worker's
`fuel_plans_total` continues to measure individual planner requests and their
business outcomes. A retried job contributes one terminal job outcome even if
multiple workers received planner requests.

For the two-laptop demo, compare **Job outcomes by worker node** with **Actual
ready worker location over time**. Submit a trip after a worker becomes ready on
each laptop and check which `worker_node` series increases. If a trip retries,
its final outcome belongs to the last assigned node. Use the recovery check's
log to identify the first node and the standby for that job.
