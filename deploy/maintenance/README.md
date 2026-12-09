# Cluster maintenance

The journal drop-in caps persistent journals at 500 MiB and 14 days. The separate rsyslog rule rotates only the syslog file. Remove its duplicate entry from the original distribution stanza when installing this rule. Other log classes retain their existing retention.

Install the two VM settings on PostgreSQL and Redis hosts. Existing swap remains available. Hostname resolution uses each machine's actual hostname in its loopback hosts entry.

Run images.py with --role A1, A2 or C followed by check for inventory. The periodic timer considers Maimi image registrations older than 14 days. It checks running and stopped containers, workload specifications, retained ReplicaSets, configuration and additional site pins in ops-maintenance/image-pins/*.sha256. It rechecks candidates just before deleting a registration and keeps every alias of a protected manifest. Containerd retains layers referenced by other images. Keep separate copies of required offline recovery packages.

The host monitoring extension reads Redis INFO memory with the pre-existing local service identity. It emits a warning at 70% and a critical alert at 90% of the configured limit. The secondary-search TLS check uses a five-minute per-host cache. The two checks feed the existing host and cluster collectors. Credentials and employee records are outside the published artifacts.
