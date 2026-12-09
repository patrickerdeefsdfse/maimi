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

To mark the independent copy as verified, pass a base64-encoded JSON object with `envelope` and the returned `restore` receipt to `python3 -IB confirm_backup_retention.py --role <archive-role> <encoded-receipt>`. The archive utility checks the actual encrypted file digest and keeps up to seven copies with verified recovery receipts. Daily transfer and recovery-key escrow depend on a separately configured infrastructure service.
