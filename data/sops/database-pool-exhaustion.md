# Database connection pool exhaustion

## Symptoms

Checkout or API requests fail while connection pool active connections equal the configured maximum and pending threads increase.

## Read-only investigation

1. Check database availability, connection count, and recent database latency using approved monitoring dashboards.
2. Compare application pool active, idle, and pending counts across replicas.
3. Review recent deploys and query latency before changing pool settings.
4. Escalate to the database and application on-call teams if saturation persists.

## Change control

Do not restart production services, terminate database sessions, or change pool limits without the service owner approval and an existing change record. Validate recovery with error rate and latency dashboards.
