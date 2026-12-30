# Cluster maintenance

The journal drop-in caps persistent journals at 500 MiB and 14 days. The separate rsyslog rule rotates only the syslog file. Remove its duplicate entry from the original distribution stanza when installing this rule. Other log classes retain their existing retention.

Install the two VM settings on PostgreSQL and Redis hosts. Existing swap remains available. Hostname resolution uses each machine's actual hostname in its loopback hosts entry.

Run images.py with --role A1, A2 or C followed by check for inventory. The periodic timer considers Maimi image registrations older than 14 days. It checks running and stopped containers, workload specifications, retained ReplicaSets, configuration and additional site pins in ops-maintenance/image-pins/*.sha256. It rechecks candidates just before deleting a registration and keeps every alias of a protected manifest. Containerd retains layers referenced by other images. Keep separate copies of required offline recovery packages.

The host monitoring extension reads Redis INFO memory with the pre-existing local service identity. It emits a warning at 70% and a critical alert at 90% of the configured limit. The secondary-search TLS check uses a five-minute per-host cache. The two checks feed the existing host and cluster collectors. Credentials and employee records are outside the published artifacts.

## Object storage checks

Run the following commands from this directory with Python 3.10 or later. They only print aggregate results. They do not install timers, perform backups, send notifications or clear existing alerts.

### Capacity

Use the trusted expected export identifier from site configuration as MAIMI_EXPECTED_NAS_SOURCE. Run against the existing local v1 nas.json sample for each NAS collector, choosing its own role.

~~~sh
python3 -IB maimi_object_protection.py capacity "$SAMPLE" --role A1
~~~

The check reads collector metadata alone, so a blocked network filesystem cannot block a direct mount query here. Samples must be at most 120 seconds old. Exit 1 means warning and exit 2 means critical or unverified. Byte and inode use trigger warnings at 80% and critical alerts at 90%. The byte reserve is at least 10 GiB. Export usage compared with the managed budget is a conservative estimate if other applications share the volume. Verify any hard quota with the storage provider. Plan delivery and acknowledgement tests separately through the approved alert channel.

### Isolated recovery drill

1. On an isolated recovery host, mount an immutable snapshot of the complete object volume read-only. Include hidden directories. Obtain the provider's recovery point, capture time, independent storage location, encryption and retention evidence separately.
2. Produce the inventory below. Store the successful receipt outside both trees in controlled storage with its recovery point. Confirm a zero exit status before accepting the receipt.
3. Restore that point from the independent backup to a separate location. Mount the restored copy read-only, then run the comparison using the previously trusted receipt.

~~~sh
python3 -IB maimi_object_protection.py inventory "$SNAPSHOT" > "$NEW_RECEIPT"
python3 -IB maimi_object_protection.py verify "$RESTORED" --expected "$TRUSTED_RECEIPT"
~~~

Use distinct isolated trees, never an active service export or an alias of one. Both commands traverse all files, including hidden data and extra applications. Allow for a full sequential read. Symlinks, special files, unexpected filesystems, detected concurrent changes and missing required application areas fail the check. A successful comparison covers relative names, directory structure and file bytes. Check service ownership, modes, application consistency, restore time and acceptable data loss separately before accepting the recovery drill.
