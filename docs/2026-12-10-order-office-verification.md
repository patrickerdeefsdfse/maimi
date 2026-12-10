# Sales order and Office verification, December 10

## Sales order state

Both application nodes ran the same sales order image with two ready endpoints throughout the 12.18-second rollout. The minimum and maximum PostgreSQL application pool sizes are one and four per process. Twenty-four overlapping transactions on twelve threads used four distinct connections on each node. After an injected exception, the synthetic write was absent and the connection could be used again.

The table gives median elapsed time for sixteen sequential schema-version reads per node over the production database connection. It measures the cost of obtaining a connection and running the read. It does not measure recognition or employee login time.

| Application node | Before | After |
|---|---:|---:|
| First | 23.42 ms | 0.83 ms |
| Second | 25.22 ms | 1.26 ms |

After rollout the service recognized a new synthetic one-line order in XLSX, PDF and PNG and returned the review workbook in each case. The measured requests took 4.12, 6.68 and 7.31 seconds respectively. Order submission was excluded from this production probe.

The workload already delivered all Python modules from the image. Twenty unreferenced configuration objects from previous source mounts were backed up, checked by SHA-256 and removed. The application namespace went from 26 configuration objects to six at cleanup time.

## Office and plugin retirement

Both updated gateways had dropped their old Office service bindings. The dedicated Office queue had zero pending jobs before shutdown. Its Deployment, Service and two network policies were removed. The post-check counted zero matching Pods, ReplicaSets and service endpoints. Removal released a scheduler reservation of half a CPU and 768 MiB of memory.

Restore manifests are retained privately. Server-side dry runs validated all four manifests. The legacy Office image was available on the document worker and the previous gateway image on both application nodes. Two zero-replica gateway revisions still referenced the maintenance configuration. That configuration was backed up and retained for rollback. It can be removed when no retained revision or running workload references it and the recovery bundle is still usable.

Migration 040 ran on the database primary and its checksum was verified on the standby. The affected catalog, grant and release tables each retained one historical row. All three had zero active matches after the migration. The native PowerPoint-to-PDF-and-PNG path and generation of 32 synthetic meeting documents across six types succeeded. Infrastructure monitoring still needs the deployment's authorized read-only data source.
