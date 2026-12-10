# PostgreSQL maintenance and recovery

Apply `tune_worker_maintenance.sql` on the elected primary. Normal vacuum permits concurrent application reads and writes. The SQL sets a short lock timeout and leaves the existing table files available for reuse.

The Patroni dynamic configuration for this change sets `idle_in_transaction_session_timeout` to `60s` and `compute_query_id` to `on`. Check for existing application sessions that are already idle inside transactions before applying a shorter limit. Verify the values on the primary and standby and compare postmaster start times. Cost settings and index removal need a workload-specific plan comparison.

## Slow query observation

Render `slow_query_observer.service.in` with the site's PostgreSQL socket, database, Python interpreter with psycopg2, and installed observer path. The service uses a local Unix socket, one persistent connection, a read-only transaction default and a 1.5 second statement timeout. The service account must be able to inspect active backends. Install the observer program and service definition as root-owned files.

The observer samples `pg_stat_activity` every 250 ms and records a query fingerprint and the longest observed duration for statements seen after 500 ms. A statement which finishes between samples can be missed. A query ID may be unavailable for some utility commands. The minute summaries contain counts and at most 20 fingerprints. SQL text, parameter values, session identifiers and business data are excluded from the output. For completion-based statistics, assess `pg_stat_statements` during an approved restart window.

## Encrypted database backup

The backup source supplies a PostgreSQL custom-format dump, a globals file without role passwords and an isolated restore receipt. The encryption utility checks the expected database system identifier, source role, receipt freshness, filesystem permissions and SHA-256 digest. The recovery custodian holds the RSA private key; the source needs only the matching public certificate. The encrypted archive uses CMS AES-256-GCM. Keep a recovery key under separate custody for as long as its archives are retained.

`MAIMI_BACKUP_CONFIG` selects a root-owned private JSON configuration, defaulting to `/etc/maimi-offhost-backup/site.json`. Set the following keys on the corresponding hosts.

| Role | Configuration |
|---|---|
| Source | `local_role`, `backup_root`, `source_status`, `source_system_identifier`, `recipient_certificate` |
| Recovery custodian | `local_role`, `backup_root`, `source_system_identifier`, `allowed_source_roles`, `archive_role`, `custody_dir` |
| Archive | `local_role`, `archive_dir` |

Run `python3 -IB encrypt_verified_backup.py <source-role>` to stage an encrypted file in `encrypted-outbox`. The recovery certificate and private key are named `recipient.crt` and `recipient.key` in the custodian's private directory. Stage only the ciphertext through the site's approved transfer mechanism. Verify the filename digest at the archive destination and read back that copy to `offhost-restore-input` under the recovery host's backup root.

Run `python3 -IB verify_offhost_restore.py --role <recovery-role> <envelope-name>` to verify authenticated decryption and perform a PostgreSQL 16 restore. The exercise creates a distinct temporary cluster in a private network namespace, listens on a private Unix socket, and compares the migration fingerprint and schema table count. The program stops the cluster and removes the temporary database. The exercise restores objects and data while omitting ownership, ACL and tablespace replay. A site-wide recovery must also restore privileges, application credentials and any files stored outside PostgreSQL.

### Daily transfer and receiver permissions

Both database nodes need an outbound SSH connection to the designated production archive host on TCP 22. Verify the SSH banner and the host key against the intended machine. A successful TCP connection alone cannot validate the service. Provide a dedicated sender identity per database node, restricted to submitting ciphertext to the designated receiving directory. Deny shell access, forwarding, root login and access to the decryption key for these identities. The recovery identity needs read access to the encrypted archive and write access to the recovery receipt. The archive host validates the digest, records the receipt, then applies the seven-copy retention policy.

Enable the transfer timer on both members only after the route and receiver are usable. Each execution should check the current primary and the completed restore-checked local backup, skip standby operation, and identify an existing delivery by digest. Before enabling rotation, exercise delivery, independent restore, repeat delivery, and promotion to the other member. Escrow the recovery private key with the approved custodian outside the archive host.

### Redis replication and the database maintenance window

Prefer a small independent production VM for the third Redis data copy. Use mutually authenticated TLS, a distinct replication identity and production disk for persistence. Confirm `master_link_status:up`, offsets converging under writes, recovery after a reconnect, available disk and a successful restore. Validate Sentinel quorum and failover separately. A third data copy does not itself supply Sentinel quorum.

As a temporary alternative, the production execution host can run a dedicated Redis systemd instance with a separate data directory and TLS port (candidate 6380). Set `MemoryMax=512M` and measure the full dataset, replication overhead and copy-on-write during persistence before choosing Redis `maxmemory`. A replica may ignore the eviction limit. Reject this placement if the dataset and a persistence cycle do not fit. Give the process an unprivileged identity, private keys readable only by that identity and firewall access limited to the production replication/failover peers.

After operations approves the maintenance window, confirm an independent recoverable backup, PostgreSQL synchronous streaming, healthy Redis replication and quorum. Stage the approved kernel on both database hosts; retain the prior boot entry. Merge `pg_stat_statements` with any existing `shared_preload_libraries` using Patroni's dynamic configuration. Reboot the current standby first. Verify its kernel, WAL replay, Redis and watchdog health. Execute a controlled switchover and repeat on the former primary. Create the extension on the elected primary, confirm the extension is preloaded and counts a synthetic query. Retire the interim 250 ms sampler after the primary and standby pass the checks.

To mark the independent copy as verified, pass a base64-encoded JSON object with `envelope` and the returned `restore` receipt to `python3 -IB confirm_backup_retention.py --role <archive-role> <encoded-receipt>`. The archive utility checks the actual encrypted file digest and keeps up to seven copies with verified recovery receipts. Daily transfer and recovery-key escrow depend on a separately configured infrastructure service.
