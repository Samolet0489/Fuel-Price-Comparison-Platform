"""Dispatch queued trip jobs to the planner worker."""
import asyncio
import logging
import os
import socket
from time import time

import httpx
import psycopg

from .carbon_demo import CarbonReading
from .jobs import JobError, JobStore
from .models import Plan, PlanningInputs

logger = logging.getLogger(__name__)


def worker_error(response: httpx.Response) -> JobError:
    if response.status_code == 404:
        return JobError(status="worker_unavailable", upstream_http_status=404)
    try:
        payload = response.json()
        if isinstance(payload, dict) and isinstance(payload.get("detail"), dict):
            status = payload["detail"].get("status")
            if isinstance(status, str) and status.isidentifier() and len(status) <= 80:
                return JobError(status=status, upstream_http_status=response.status_code)
    except ValueError:
        pass
    return JobError(status="invalid_worker_response", upstream_http_status=response.status_code)


async def dispatch(client: httpx.AsyncClient, worker_url: str, trip: dict, seconds: float,
                   *, inputs: PlanningInputs | None = None, price_revision: int = 0) -> Plan | JobError:
    path = "/plan" if inputs is None else "/plan/pinned"
    payload = trip if inputs is None else {
        "trip": trip, "inputs": inputs.model_dump(mode="json"), "price_revision": price_revision,
    }
    try:
        response = await asyncio.wait_for(client.post(worker_url + path, json=payload), timeout=seconds)
    except (TimeoutError, httpx.TimeoutException):
        return JobError(status="worker_timeout")
    except httpx.RequestError:
        return JobError(status="worker_unavailable")

    if response.status_code != 200:
        return worker_error(response)
    try:
        return Plan.model_validate(response.json())
    except ValueError:
        return JobError(status="invalid_worker_response", upstream_http_status=200)


async def plan_job(client, store, worker_url, job):
    async with asyncio.timeout(job["attempt_seconds"]):
        inputs = store.planning_inputs(job["id"])
        if inputs is None:
            response = await client.post(f"{worker_url}/planning-inputs", json=job["trip"])
            if response.status_code != 200:
                return worker_error(response)
            try:
                captured = PlanningInputs.model_validate(response.json())
            except ValueError:
                return JobError(status="invalid_worker_response", upstream_http_status=200)
            if not store.pin_inputs(job["id"], job["attempt_id"], captured):
                return JobError(status="worker_timeout")
            inputs = store.planning_inputs(job["id"])
            if inputs is None:
                return JobError(status="planning_inputs_unavailable", upstream_http_status=503)
        return await dispatch(client, worker_url, job["trip"], job["attempt_seconds"],
                              inputs=inputs, price_revision=job["price_revision"])


async def worker_urls() -> list[str]:
    host = os.getenv("WORKER_DISCOVERY_HOST")
    if not host:
        urls = os.getenv("WORKER_URLS") or os.environ["WORKER_URL"]
        return [url.strip().rstrip("/") for url in urls.split(",") if url.strip()]
    # A headless Service returns the addresses of individual ready pods.
    # Sending both tries to the load-balanced Service could hit the same pod.
    try:
        addresses = await asyncio.wait_for(
            asyncio.get_running_loop().getaddrinfo(host, 8000, type=socket.SOCK_STREAM), timeout=2
        )
    except (socket.gaierror, TimeoutError):
        return []
    hosts = {address[4][0] for address in addresses}
    return [f"http://[{host}]:8000" if ":" in host else f"http://{host}:8000" for host in sorted(hosts)]


async def probe(client: httpx.AsyncClient, url: str) -> tuple[str, str, str] | None:
    try:
        response = await asyncio.wait_for(client.get(f"{url}/health/ready"), timeout=2)
        response.raise_for_status()
        data = response.json()
    except (TimeoutError, httpx.HTTPError, ValueError):
        return None
    if isinstance(data, dict) and data.get("status") == "ok":
        worker_id, node = data.get("worker_id"), data.get("node")
        if isinstance(worker_id, str) and worker_id and isinstance(node, str):
            return worker_id, node, url
    return None


async def carbon_by_node(client: httpx.AsyncClient, state_url: str) -> dict[str, float]:
    try:
        response = await asyncio.wait_for(client.get(state_url), timeout=1)
        state = response.raise_for_status().json()
        if not isinstance(state, dict) or state.get("healthy") is not True:
            return {}
        reading = CarbonReading.model_validate(state.get("carbon"))
    except (TimeoutError, httpx.HTTPError, ValueError):
        return {}
    if not reading.fresh(time()) or not isinstance(state.get("nodes"), list):
        return {}
    regions = {"at": reading.at, "de": reading.de}
    return {
        node["node"]: regions[node["region"]]
        for node in state["nodes"]
        if isinstance(node, dict) and isinstance(node.get("node"), str)
        and isinstance(node.get("region"), str) and node["region"] in regions
    }


def next_worker_order(workers: dict[str, str], last_worker: str | None,
                      carbon: dict[str, float] | None = None) -> dict[str, str]:
    identities = list(workers)
    if last_worker in workers:
        next_index = identities.index(last_worker) + 1
        identities = identities[next_index:] + identities[:next_index]
    if carbon and all(node in carbon for node in workers.values()):
        identities.sort(key=lambda identity: carbon[workers[identity]])
    return {identity: workers[identity] for identity in identities}


async def complete_job(client, store, worker_url, job):
    try:
        try:
            outcome = await plan_job(client, store, worker_url, job)
        except (TimeoutError, httpx.TimeoutException):
            outcome = JobError(status="worker_timeout")
        except httpx.RequestError:
            outcome = JobError(status="worker_unavailable")
        status = store.finish(job["id"], job["attempt_id"], outcome)
    except psycopg.Error as exc:
        logger.error("Trip database operation failed (%s)", type(exc).__name__)
        return
    if status:
        logger.info("Trip %s attempt %s on worker %s: %s (%s)",
                    job["id"], job["attempt_id"], job["worker_id"], status, outcome.status)
    else:
        logger.warning("Discarded expired attempt %s for trip %s", job["attempt_id"], job["id"])


async def run():
    logging.basicConfig(level=logging.INFO)
    logging.getLogger("httpx").setLevel(logging.WARNING)
    store = JobStore()
    last_worker = None
    parallel = os.getenv("WORKER_PARALLEL") == "true"
    carbon_state_url = os.getenv("WORKER_CARBON_STATE_URL")
    active = {}
    async with httpx.AsyncClient(timeout=httpx.Timeout(30, connect=5), trust_env=False) as client:
        while True:
            try:
                if not store.has_queued_jobs():
                    await asyncio.sleep(1)
                    continue
                active = {worker: task for worker, task in active.items() if not task.done()}
                observations = await asyncio.gather(*(probe(client, url) for url in await worker_urls()))
                workers = {worker_id: (node, url) for worker_id, node, url in filter(None, observations)}
                worker_nodes = {worker_id: node for worker_id, (node, _) in workers.items() if worker_id not in active}
                carbon = None
                if carbon_state_url and len(set(worker_nodes.values())) > 1:
                    carbon = await carbon_by_node(client, carbon_state_url)
                job = store.claim(next_worker_order(worker_nodes, last_worker, carbon))
                if job is None:
                    await asyncio.sleep(1)
                    continue
                last_worker = job["worker_id"]
                _, worker_url = workers[last_worker]
                attempt = complete_job(client, store, worker_url, job)
                if parallel:
                    active[last_worker] = asyncio.create_task(attempt)
                else:
                    await attempt
            except psycopg.Error as exc:
                logger.error("Trip database operation failed (%s)", type(exc).__name__)
                await asyncio.sleep(2)


if __name__ == "__main__":
    asyncio.run(run())
