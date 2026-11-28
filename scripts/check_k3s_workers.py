"""Verify that the public API completes a trip on each K3s worker Deployment."""

import argparse

import httpx

from scripts.check_trip_jobs import check_trip_job


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--api-url", default="http://127.0.0.1:18001")
    parser.add_argument("--node-a", required=True)
    parser.add_argument("--node-b", required=True)
    args = parser.parse_args()
    if args.node_a == args.node_b:
        parser.error("Provide two distinct Kubernetes node names")

    expected = {args.node_a: "fuel-stop-worker-a-", args.node_b: "fuel-stop-worker-b-"}
    evidence = {}
    with httpx.Client(base_url=args.api_url, timeout=5, trust_env=False) as client:
        for _ in range(4):
            job = check_trip_job(client, "direct-trip.json", "direct")
            node = job["worker_node"]
            worker = job["worker_id"]
            if node not in expected or not worker or not worker.startswith(expected[node]):
                raise RuntimeError(f"Unexpected completed job placement: {worker} on {node}")
            evidence[node] = job["id"]
            print(f"Completed job {job['id']} on {worker} ({node})")
            if evidence.keys() == expected.keys():
                print("PASS: completed a public API trip on each expected worker and node")
                return
    raise RuntimeError(f"No completed job on: {', '.join(sorted(expected.keys() - evidence.keys()))}")


if __name__ == "__main__":
    main()
