# Tests and CI

The test suite covers route constraints, fuel purchases, station extraction, price sources, job retries and placement policy. Run from the repository root.

| Check | How to run |
| --- | --- |
| Local regression suite | `uv run --frozen pytest -q` |
| All integration tests | On Linux with a disposable PostgreSQL database, set `FUEL_STOP_TEST_DATABASE_URL` to its connection string and run `uv run --frozen --group jobs --group data pytest -q`. |
| Public trip API | With [Compose](deployment.md) running, use `uv run --frozen python -m scripts.check_trip_jobs` for direct and low-fuel trips. Add `--check-ranking` for price coverage, tank, reserve and detour checks. |
| Cluster recovery | Run the [Kubernetes check](kubernetes.md) on an idle cluster. It replaces the worker and PostgreSQL pods and checks saved job results. |

The [CI workflow](../.github/workflows/worker.yml) runs the suite against PostgreSQL, renders the Kubernetes configurations and builds the images. Successful pushes to `main` publish commit-tagged images and deploy their digests to a temporary kind cluster for a trip through the public API.
