# Offline object tree experiment

This is a read-only inventory prototype for synthetic fixtures on an isolated local disk. It is excluded from the gateway, the desktop runtime and the backup job. The reference implementation remains `deploy/maintenance/maimi_object_protection.py`.

Build with Rust 1.90.0 and the checked-in lockfile. In an approved build environment, obtain dependencies with `cargo fetch --locked`. To build offline, use the prepared cache or the source configuration printed by `cargo vendor --locked` and keep vendor files outside this repository.

```sh
cargo test --release --frozen
cargo build --release --frozen
python -IB check_fixture.py target/release/maimi-offline-tree
```

On Windows use the executable ending in `.exe`. For a custom synthetic tree use `maimi-offline-tree --offline ABSOLUTE_DIRECTORY`. Each required application directory must contain a nonempty regular file. Success prints aggregate JSON. Rejection exits with status 2. The Python verifier remains authoritative for restore comparisons.

Names must be UTF-8, traversal is limited to 128 levels, the input must be stable, and all components must reside on the local root device. Windows requires fixed drives. Known live prefixes, symlinks, reparse points and changes in device are rejected. Directory traversal is path-based. It cannot guarantee a point-in-time snapshot, detect every same-device bind mount or provide isolation against concurrent path substitution. Never point this prototype at production storage, mutable data or untrusted paths. It does not copy data or establish that a backup exists.
