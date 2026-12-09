# December 9 runtime verification

| Measured operation | Before | After |
|---|---:|---:|
| Storage controller idle CPU | 82m snapshot | 3.45m over two consecutive windows totaling 85 seconds |
| Time for a new workspace claim to bind | 1.391 s | 0.267 s and 0.243 s |
| Completion of two independent three-page scanned PDFs | 18.168 s with one engine | 9.250 s, 9.662 s and 9.501 s with two engines |
| Native process startup to authenticated readiness in the isolated packaging trial | 3.399 s median | 3.416 s median with the candidate |

The storage controller watches claims in two authorized namespaces and keeps a periodic full scan. Each bind test verified the claim UID. Two short CPU samples exceeded 5m. The two Office workers returned the expected text on all pages. Cross-user result access returned HTTP 404. The highest individual engine memory measurements were 891 and 909 MiB. The coordinator and its spool still depend on a single host.

The startup prototype used the same image, CPU limit and compile-cache preparation across five interleaved launches per variant. Its 17 ms median regression did not warrant a worker-image rollout. This timing covers the worker process only.

The PostgreSQL tuning was verified on the primary and the synchronous standby. Encrypted logical backup recovery on an independent host succeeded twice. The exercise verified objects and data, with separate work needed for application-level credentials and grants. Recurring off-host delivery requires a configured transfer service.

The release manifest records the live OCI digests; the source map identifies files verified byte-for-byte and the storage file requiring site-specific configuration.

The two application gateways were updated after the morning counters were collected. First-load idle-state checks fell from two to one in the browser event test. The public idle script used 2,075 bytes over HTTPS with gzip, compared with 4,690 bytes before. Revalidation with the new ETag returned HTTP 304 with an empty body. Both gateways retained live authentication checks and the two-hour idle policy.

Both gateway counters remained continuous from approximately 09:02 to 10:00 local time. Neither the IAM entry nor the ordinary workspace entry received a timing report during that interval. An independent full-hour count recorded no new web sessions or project jobs. Employee latency percentiles and natural workload improvement cannot be calculated from this observation.

The two entry hosts now support graceful reload. Each completed a live HTTPS request across a reload. A controlled fast-failure test on the deployed HAProxy binary took 3.632 seconds to disable the failing backend. In the same test the proposed five-second steady interval took 6.997 seconds.
