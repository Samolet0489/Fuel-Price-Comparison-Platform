# ADR 0002: Run OSRM locally and validate the Austrian border

- Date: 21 November 2026
- Status: Implemented. Full Austria routing data prepared and Vienna to Graz verified.
- Supersedes: The hosted routing choice in [ADR 0001](0001-first-worker.md).

## Context

The planner needs road distance, duration, and geometry for a direct trip and
for candidate station detours. Comparing many candidates makes routing quotas
and service availability significant. FuelRoute also limits accepted routes
to Austria.

## Decision

Prepare a dated Geofabrik Austria road extract and serve it with local OSRM
using the same pinned container image for graph preparation and routing.
Verify the source checksum and record hashes. Keep the downloaded data and
generated graph outside Git. The worker consumes OSRM over HTTP through its
routing adapter.

Build a separate Austrian boundary polygon from OpenStreetMap relation 16239.
Validate trip endpoints, candidate and snapped waypoints, and the full route
LineString against that polygon. Check the entire line because a road segment
can leave Austria between two in-country vertices. Limit snapping to 100 m.
Missing or invalid boundary data makes worker readiness fail.

## Alternatives and trade-offs

- A hosted provider reduces local setup at the cost of a key, quotas, and an
  external runtime dependency.
- A country extract or endpoint-only validation is simpler. Complete road ways
  can cross the border even when both endpoints are inside Austria.
- Clipping the graph to the boundary could let the router search for domestic
  alternatives directly. This would require extra graph preparation and
  validation around border roads.

Local routing takes disk space, memory, and a graph preparation step. The
current OSRM configuration finds its normal fastest car route. If its direct
route leaves Austria, the API returns `border_restricted_route`. A different
domestic route may still exist. A cross-border route through a candidate
station excludes that candidate. Station lookup and pricing remain separate
dependencies. The default station catalogue comes from the local extract, and
the default fuel prices are generated. See [station retrieval](../station-retrieval.md)
and [price sources](../price-source.md).

## Verification

The full Austria graph was prepared and a real route from **Vienna to Graz
measured 192.4779 km**. The public trip API returned that distance for the
direct example in local Kubernetes and in the placement lab. A small real
Vienna extract also verified via-waypoint routing. Automated tests cover
malformed routing responses, missing boundary data, and border crossings
between vertices. Comprehensive routing checks near the border remain open. See the
[verification record](../verification.md) and [routing check](../../scripts/check_local_route.py).
