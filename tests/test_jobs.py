import asyncio
import os
from concurrent.futures import ThreadPoolExecutor
from uuid import uuid4

import httpx
import pytest
from fastapi.testclient import TestClient
from prometheus_client.parser import text_string_to_metric_families

psycopg = pytest.importorskip("psycopg", exc_type=ImportError)
from psycopg import sql
from psycopg.conninfo import make_conninfo

from fuel_stop.controller import carbon_by_node, complete_job, dispatch, next_worker_order, probe
from fuel_stop.jobs import JobError, JobStore
from fuel_stop.models import Plan, Trip
from fuel_stop.public_api import app
from tests.test_providers import TRIP


@pytest.fixture
def store(monkeypatch):
    dsn = os.getenv("FUEL_STOP_TEST_DATABASE_URL")
    if not dsn:
        pytest.skip("Set FUEL_STOP_TEST_DATABASE_URL to run PostgreSQL integration tests")
    schema = f"test_jobs_{uuid4().hex}"
    with psycopg.connect(dsn, autocommit=True) as db:
        db.execute(sql.SQL("CREATE SCHEMA {}").format(sql.Identifier(schema)))
        try:
            monkeypatch.setenv("DATABASE_URL", make_conninfo(dsn, options=f"-c search_path={schema}"))
            store = JobStore()
            store.initialize()
            yield store
        finally:
            db.execute(sql.SQL("DROP SCHEMA {} CASCADE").format(sql.Identifier(schema)))


def test_retry_selects_another_ready_worker_and_ignores_late_reply(store):
    plan = Plan(status="direct", mode="live", message="Route found")
    receipt = store.submit(Trip.model_validate(TRIP))
    dispatched = []

    def worker(request):
        worker_id = request.url.host
        if request.url.path == "/health/ready":
            ready = worker_id != "worker-c"
            return httpx.Response(200 if ready else 503, json={
                "status": "ok" if ready else "not_ready", "worker_id": worker_id, "node": f"node-{worker_id}",
            })
        dispatched.append(worker_id)
        if worker_id == "worker-a":
            return httpx.Response(503, json={"detail": {"status": "routing_unavailable"}})
        return httpx.Response(200, json=plan.model_dump(mode="json"))

    async def verify():
        async with httpx.AsyncClient(transport=httpx.MockTransport(worker)) as client:
            urls = ["http://worker-a", "http://worker-b", "http://worker-c"]
            observations = await asyncio.gather(*(probe(client, url) for url in urls))
            workers = {worker_id: (node, url) for worker_id, node, url in filter(None, observations)}
            ready_nodes = {worker_id: node for worker_id, (node, _) in workers.items()}
            assert list(ready_nodes) == ["worker-a", "worker-b"]
            first = store.claim(ready_nodes)
            assert first["id"] == receipt.id
            failure = await dispatch(client, workers[first["worker_id"]][1], first["trip"], first["attempt_seconds"])
            assert store.finish(receipt.id, first["attempt_id"], failure) == "QUEUED"
            assert store.claim({"worker-a": "node-a"}) is None

            second = store.claim(ready_nodes)
            assert second["id"] == receipt.id
            assert second["attempt_id"] != first["attempt_id"]
            assert store.finish(receipt.id, first["attempt_id"], plan) is None
            success = await dispatch(client, workers[second["worker_id"]][1], second["trip"], second["attempt_seconds"])
            assert store.finish(receipt.id, second["attempt_id"], success) == "SUCCEEDED"
            assert store.finish(receipt.id, first["attempt_id"], failure) is None

    asyncio.run(verify())
    job = store.get(receipt.id)
    assert dispatched == ["worker-a", "worker-b"]
    assert job.status == "SUCCEEDED" and job.result.status == "direct"
    assert (job.attempts, job.worker_id, job.worker_node) == (2, "worker-b", "node-worker-b")
    assert [(attempt.number, attempt.worker_id, attempt.status) for attempt in job.attempt_history] == [
        (1, "worker-a", "FAILED"), (2, "worker-b", "SUCCEEDED"),
    ]
    assert job.attempt_history[0].error.status == "routing_unavailable"
    assert all(attempt.finished_at >= attempt.started_at for attempt in job.attempt_history)


def test_expired_attempt_is_requeued_and_attempt_count_is_bounded(store):
    receipt = store.submit(Trip.model_validate(TRIP))
    workers = {"first": "a", "second": "b"}
    first = store.claim(workers)
    with store.connect() as db:
        db.execute("UPDATE trip_jobs SET attempt_deadline = now() WHERE id = %s", (receipt.id,))
    assert store.get(receipt.id).status == "QUEUED"
    expired, = store.get(receipt.id).attempt_history
    assert expired.status == "EXPIRED" and expired.error.status == "attempt_expired"
    second = store.claim(workers)
    assert second["worker_id"] == "second" and second["attempt_id"] != first["attempt_id"]
    assert store.finish(receipt.id, second["attempt_id"], JobError(status="worker_unavailable")) == "FAILED"
    assert [attempt.status for attempt in store.get(receipt.id).attempt_history] == ["EXPIRED", "FAILED"]
    assert store.claim({"third": "c"}) is None


def test_retry_reuses_pinned_inputs_when_catalogue_and_prices_change(store):
    import json

    snapshot = {
        "catalogue": {"source": "Test", "data_timestamp": "2026-11-01T00:00:00Z", "stations": []},
        "sampled_at": "2026-11-01T12:00:00Z", "supports_multi_stop": True, "price_source": "Generated",
        "observed_quotes": None,
    }
    submitted = store.submit(Trip.model_validate(TRIP))
    assert store.regenerate_prices() == 1
    requested = []

    def handler(request):
        if request.url.path == "/planning-inputs":
            assert request.url.host == "first"
            return httpx.Response(200, json=snapshot)
        assert request.url.path == "/plan/pinned"
        requested.append(json.loads(request.content))
        if request.url.host == "first":
            return httpx.Response(503, json={"detail": {"status": "routing_unavailable"}})
        return httpx.Response(200, json={"status": "direct", "mode": "live", "message": "done"})

    async def verify():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            first = store.claim({"first": "a"})
            await complete_job(client, store, "http://first", first)
            job = store.get(submitted.id)
            version = job.catalogue_version
            assert version and job.price_revision == 0 and job.status == "QUEUED"
            snapshot["catalogue"]["source"] = "Changed catalogue"
            assert store.regenerate_prices() == 2
            second = store.claim({"second": "b"})
            await complete_job(client, store, "http://second", second)
            done = store.get(submitted.id)
            assert done.status == "SUCCEEDED" and done.catalogue_version == version
            assert done.price_revision == 0

    asyncio.run(verify())
    assert len(requested) == 2 and requested[0] == requested[1]
    assert requested[1]["inputs"]["catalogue"]["source"] == "Test"
    assert requested[1]["price_revision"] == 0


def test_fresh_carbon_orders_workers_and_round_robin_breaks_ties():
    workers = {"first": "a", "second": "b", "third": "a"}
    assert list(next_worker_order(workers, "third", {"a": 400, "b": 100})) == ["second", "first", "third"]
    assert list(next_worker_order(workers, "first", {"a": 90, "b": 100})) == ["third", "first", "second"]
    assert list(next_worker_order(workers, "first", {"a": 100, "b": 100})) == ["second", "third", "first"]
    assert list(next_worker_order(workers, "first", {"a": 100})) == ["second", "third", "first"]


@pytest.mark.parametrize(("observed_at", "healthy", "status", "expected"), [
    (95, True, 200, {"a": 100, "b": 400}),
    (87, True, 200, {}),
    (101, True, 200, {}),
    (95, False, 200, {}),
    (95, True, 503, {}),
    (None, True, 200, {}),
])
def test_carbon_feed_keeps_only_usable_readings(monkeypatch, observed_at, healthy, status, expected):
    monkeypatch.setattr("fuel_stop.controller.time", lambda: 100)

    def handler(request):
        assert request.url.path == "/api/state"
        return httpx.Response(status, json={
            "healthy": healthy,
            "carbon": {"observed_at": observed_at, "at": 100, "de": 400},
            "nodes": [{"node": "a", "region": "at"}, {"node": "b", "region": "de"},
                      {"node": "unknown", "region": "other"}],
        })

    async def verify():
        async with httpx.AsyncClient(transport=httpx.MockTransport(handler)) as client:
            assert await carbon_by_node(client, "http://simulator/api/state") == expected

    asyncio.run(verify())


def test_successive_jobs_can_use_both_ready_workers(store):
    workers = {"worker-a": "node-a", "worker-b": "node-b"}
    plan = Plan(status="direct", mode="live", message="Route found")
    last_worker = None
    for worker, node in [*workers.items(), ("worker-a", "node-a")]:
        receipt = store.submit(Trip.model_validate(TRIP))
        claim = store.claim(next_worker_order(workers, last_worker))
        assert claim["id"] == receipt.id and claim["worker_id"] == worker
        assert store.finish(receipt.id, claim["attempt_id"], plan) == "SUCCEEDED"
        assert store.get(receipt.id).worker_node == node
        last_worker = worker


def test_drain_excludes_replacement_and_standby_can_take_work(store):
    trip = Trip.model_validate(TRIP)
    prefix = "fuel-stop-worker-"
    mobile = "fuel-stop-worker-old"
    replacement = "fuel-stop-worker-new"
    standby = "reserve-fuel-stop-worker-standby"
    plan = Plan(status="direct", mode="live", message="Route found")

    first = store.submit(trip)
    claimed = store.claim({mobile: "at", standby: "de"})
    assert claimed["id"] == first.id and claimed["worker_id"] == mobile
    assert store.drain(prefix)[1] == 1

    second = store.submit(trip)
    preferred = next_worker_order({replacement: "at", standby: "de"}, standby, {"at": 100, "de": 400})
    next_job = store.claim(preferred)
    assert next_job["id"] == second.id and next_job["worker_id"] == standby
    assert store.finish(first.id, claimed["attempt_id"], plan) == "SUCCEEDED"
    assert store.drain(prefix)[1] == 0

    third = store.submit(trip)
    assert store.claim({replacement: "de"}) is None
    store.resume(prefix)
    resumed = store.claim({replacement: "de"})
    assert resumed["id"] == third.id and resumed["worker_id"] == replacement


def test_job_metrics_count_claims_once_and_attribute_terminal_outcomes(store):
    trip = Trip.model_validate(TRIP)
    retry = store.submit(trip)
    never_claimed = store.submit(trip)

    def samples(client):
        response = client.get("/metrics")
        assert response.status_code == 200
        return {
            (sample.name, tuple(sorted(sample.labels.items()))): sample.value
            for family in text_string_to_metric_families(response.text)
            for sample in family.samples
        }

    with TestClient(app) as client:
        assert samples(client)["fuel_job_queue_depth", ()] == 2
        with store.connect() as db:
            db.execute("UPDATE trip_jobs SET deadline_at = now() WHERE id = %s", (never_claimed.id,))
        assert store.get(never_claimed.id).status == "FAILED"

        first = store.claim({"first": "node-a"})
        assert store.finish(retry.id, first["attempt_id"], JobError(status="worker_unavailable")) == "QUEUED"
        queued = samples(client)
        assert queued["fuel_job_queue_depth", ()] == 1
        assert queued["fuel_job_retries_total", ()] == 0
        assert queued["fuel_job_first_attempt_seconds_count", ()] == 1
        assert queued["fuel_job_completion_seconds_count", ()] == 1

        second = store.claim({"second": "node-b"})
        assert samples(client)["fuel_job_retries_total", ()] == 1
        plan = Plan(status="direct", mode="live", message="Route found")
        assert store.finish(retry.id, second["attempt_id"], plan) == "SUCCEEDED"
        final = samples(client)
        assert final["fuel_job_queue_depth", ()] == 0
        assert final["fuel_job_retries_total", ()] == 1
        assert final["fuel_job_first_attempt_seconds_count", ()] == 1
        assert final["fuel_job_first_attempt_seconds_sum", ()] == queued["fuel_job_first_attempt_seconds_sum", ()]
        assert final["fuel_job_completion_seconds_count", ()] == 2
        assert {labels: value for (name, labels), value in final.items() if name == "fuel_job_outcomes_total"} == {
            (("status", "FAILED"), ("worker_node", "unassigned")): 1,
            (("status", "SUCCEEDED"), ("worker_node", "node-b")): 1,
        }


def test_placement_history_replays_a_failed_write_after_restart(store, monkeypatch):
    import json

    from fuel_stop.placement import REGION_LABEL
    from fuel_stop.placement_app import PLACEMENT_EVENT, Placement, app as placement_app
    from tests.test_placement import FakeKubernetes

    kube = FakeKubernetes()
    kube.configuration.objective = "price"
    original = Placement(kube, history=store)

    def failed_write(event):
        raise RuntimeError("event database temporarily unavailable")

    monkeypatch.setattr(store, "save_placement_event", failed_write)
    with pytest.raises(RuntimeError, match="temporarily unavailable"):
        original.reconcile()
    patch = kube.patches.pop()[1]
    audit = patch["metadata"]["annotations"]
    assert json.loads(audit[PLACEMENT_EVENT])["outcome"] == "move_requested"
    kube.deployment["metadata"].update(annotations=audit, generation=3)
    kube.deployment["spec"]["template"]["spec"]["nodeSelector"][REGION_LABEL] = "de"

    restored = Placement(kube, history=JobStore())
    restored.reconcile()
    Placement(kube, history=JobStore()).reconcile()
    events = store.placement_events(10)
    assert [(event["target"], event["outcome"]) for event in events] == [("de", "move_requested")]
    assert restored.events == [{**events[0], "time": pytest.approx(events[0]["time"], abs=1e-6, rel=0)}]

    restored.record(events[0]["time"] + 1, "de", "move_ready", "Replacement ready")
    monkeypatch.setattr(placement_app.state, "placement", restored, raising=False)
    api = TestClient(placement_app)
    newest = api.get("/api/events?limit=1").raise_for_status().json()
    assert newest["events"][0]["outcome"] == "move_ready"
    older = api.get("/api/events", params={"limit": 1, "before": newest["next_before"]}).raise_for_status().json()
    assert older == {"events": events, "next_before": None}


def test_overall_deadline_applies_without_a_worker(store):
    receipt = store.submit(Trip.model_validate(TRIP))
    with store.connect() as db:
        db.execute("UPDATE trip_jobs SET deadline_at = now() WHERE id = %s", (receipt.id,))
    assert store.claim({"worker": "node"}) is None
    job = store.get(receipt.id)
    assert job.attempts == 0
    assert job.status == "FAILED"
    assert job.error.status == "job_deadline_exceeded"


def test_concurrent_claim_and_non_retryable_worker_error(store):
    receipt = store.submit(Trip.model_validate(TRIP))
    with ThreadPoolExecutor(max_workers=2) as controllers:
        claims = list(controllers.map(store.claim, [{"one": "a"}, {"two": "b"}]))
    claimed, = [job for job in claims if job]
    error = JobError(status="outside_austria", upstream_http_status=422)
    assert store.finish(receipt.id, claimed["attempt_id"], error) == "FAILED"
    assert store.get(receipt.id).error == error
    assert store.claim({"other": "another-node"}) is None


def test_regeneration_updates_all_prices_and_persists_across_api_restart(store, monkeypatch):
    monkeypatch.delenv("PRICE_MODE", raising=False)
    catalogue = {
        "source": "test", "data_timestamp": "2026-11-01T00:00:00Z",
        "stations": [{"id": "node/42", "name": "Test", "point": {"lon": 16, "lat": 48},
                      "fuel_types": ["diesel", "petrol95"], "opening_hours": "24/7"}],
    }
    with httpx.Client(base_url="http://worker.test", transport=httpx.MockTransport(
            lambda _: httpx.Response(200, json=catalogue))) as worker:
        with TestClient(app) as client:
            app.state.worker = worker
            assert client.get("/fuel-prices/config").raise_for_status().json() == {"generated_prices_enabled": True}
            before = client.get("/stations").raise_for_status().json()["generated_prices"]["node/42"]
            assert client.post("/fuel-prices/regenerate").status_code == 415
            assert client.get("/fuel-prices/revision").json() == {"revision": 0}
            assert client.post("/fuel-prices/regenerate", json={}).raise_for_status().json() == {"revision": 1}
            after = client.get("/stations").raise_for_status().json()["generated_prices"]["node/42"]
            assert all(before[fuel] != after[fuel] for fuel in before)
        with TestClient(app) as restarted:
            app.state.worker = worker
            assert restarted.get("/stations").raise_for_status().json()["generated_prices"]["node/42"] == after
            monkeypatch.setenv("PRICE_MODE", "observed")
            assert restarted.get("/fuel-prices/config").raise_for_status().json() == {"generated_prices_enabled": False}
            assert restarted.post("/fuel-prices/regenerate", json={}).status_code == 409
            assert restarted.get("/fuel-prices/revision").json() == {"revision": 1}
    with ThreadPoolExecutor(max_workers=2) as users:
        revisions = list(users.map(lambda _: store.regenerate_prices(), range(2)))
    assert sorted(revisions) == [2, 3]
