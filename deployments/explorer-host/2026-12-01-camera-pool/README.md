# Exact passive preview runtime overlay

`lab_observation.py` preserves the activated host module. It differs from the
canonical module because the installed application does not have the canonical
pending preview-start POST route. That route was not deployed with this fix.
`local_work.py` and every robot-side source/service remain outside this change.

The manifest identifies the exact before/after hashes. `pool-only.patch` applied
to `lab_observation.before.py` reproduces the activated module. Do not copy the
whole canonical module over an installed overlay or apply this patch to an
unknown base. No camera, controller or firmware deployment is part of review.

The same 26 passive preview tests passed on the canonical module and this exact
runtime module under independent review. The pool retains only existing HTTP
clients, not images; source metadata and freshness thresholds stay authoritative.
See the [incident report](../../../docs/incidents/TANK_NATIVE_FACTORY_2026-12-01.md)
for observed failures, verification scope and remaining work.
