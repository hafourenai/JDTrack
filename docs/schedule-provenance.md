# Schedule provenance and rollout

| Route value | Evidence | Passenger display |
| --- | --- | --- |
| `synthetic_estimate` | Generated timetable, absent or unknown origin | Hide schedule times, ETA and service number |
| `headway_only` | Operator publishes intervals or service hours | Hide individual departures |
| `gtfs_unverified` | Publisher identified, feed validity or frequencies pending review | Hide individual departures and credit the source |
| `verified_official` | Imported operator timetable with source label, URL, retrieval date and lowercase raw-file SHA-256 | Allow scheduled times and service numbers inside the inclusive effective window |

Use route-level ISO dates. An omitted end date leaves the schedule effective from its start, using the Jakarta calendar day. Simulated positions require opt-in even with a verified timetable. GPS and crowd observations retain distinct telemetry statuses. Keep the existing trip service mask. Verify holiday exceptions against the source before the Bogor pilot.

All eight rail CSVs are generated estimates. The first pilot requires a locally supplied GAPEKA 2025 PDF outside the repository and verification of the Citayam branch through Pondok Rajeg, Cibinong and Nambo. The current TransJakarta archive has SHA-256 `6f0c4f9161f3e930efe72d0cefc205dcbcb5fd74d9b8f013a3343d23131fc297`. Credit PT Transportasi Jakarta (CC BY 4.0).

## Future EC2 change window

1. Take a custom-format `pg_dump -Fc` of the staging database, store it outside the checkout and verify it with `pg_restore --list`. Record route, stop and pattern-corridor counts and simulator RSS.
2. Apply `psql -v ON_ERROR_STOP=1 -f db/migrations/005_schedule_provenance.sql` to the backed-up database using the existing deployment credentials. The transaction adds route columns with `ADD COLUMN IF NOT EXISTS` and labels legacy TJ routes. Check the route counts grouped by provenance.
3. Rebuild and recreate the API and simulator together with `docker compose -f compose.staging.yml up -d --build api transit_simulator`. Coordinate any other VehicleState readers/writers on the same schema. Allow the short-lived vehicle cache to refresh. Release the matching frontend through its normal process.
4. Check `/health`, `/api/meta` and a live socket snapshot. Inspect `docker stats --no-stream jdtrack-transit_simulator-1` after warm-up and at peak against 498.4 / 640 MiB with `SIM_USE_SNAPSHOTS=0`. Verify GPS, crowd and schedule counts separately.
5. Preserve the existing static bundles and `transit_stops`. A previous offline rebuild reduced the 1,706 corridor links to 1,547. The known stop-count discrepancy is 3,264 versus 3,275. S2a requires no dataset rebuild or rewrite of stop times. For rollback, redeploy the previous containers together and let vehicle cache entries expire. The additive columns can remain in place.
