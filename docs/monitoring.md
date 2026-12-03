# Prometheus and Grafana

Prometheus scrapes each planner pod for request counts and latency, the public API for PostgreSQL job metrics, and the placement service for regional readings and pod locations. Grafana displays these series in the Fuel Placement dashboard.

| Metric | What it measures |
| --- | --- |
| `fuel_plans_total` | Worker calculations by planning outcome. A retried job can produce more than one calculation. |
| `fuel_job_queue_depth` | Jobs waiting for a worker, including requeued jobs. |
| `fuel_job_first_attempt_seconds` | Time from submission to the first claim. |
| `fuel_job_retries_total` | Additional worker claims after the first attempt. |
| `fuel_job_completion_seconds` | Time from submission to a terminal outcome, including retries. |
| `fuel_job_outcomes_total` | One terminal result per job, attributed to its last assigned node. |

## Use the dashboard

Start a [placement cluster](simulation.md), submit a trip and open Grafana for [manual placement](http://127.0.0.1:13000/d/fuel-placement) or [automatic placement](http://127.0.0.1:23000/d/fuel-placement). Compare job outcomes by node with the ready worker locations. Scrape the public API once per shared database to avoid counting the same jobs twice. [Scrape configuration](../deploy/kubernetes/simulation/prometheus.yml) · [Dashboard panels](../deploy/kubernetes/simulation/dashboard.json)
