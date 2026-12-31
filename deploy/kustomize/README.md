# Production workloads

The base lists the Deployments, Services, NetworkPolicies, PodDisruptionBudgets and application ConfigMaps for both application namespaces. `controllers.json` lists objects or fields owned by Kubernetes or a telemetry writer. Secret resources and their contents stay in the cluster. The example values in the base support validation with synthetic site data.

Run `kubectl kustomize deploy/kustomize/overlays/fixture` on the build worker. The production overlay uses a private JSON values file with the resource names and JSON Pointer keys listed in `bindings.json`. These values include addresses, configuration payloads, environment settings and site-specific arguments. Constrain access to the file and rendered output to the deployment identity.

## Gateway and cloud worker deployment

Keep the captured rollback values with their matching prior base. When the cluster still holds unreferenced RC.4 ConfigMaps, copy only the bindings listed for the new base into a separate private file. Check the diff first. Leave the rollback ConfigMaps in the cluster. The renderer rejects additional keys and verifies active admissions before creating output.

The gateway template tracks generation 195. In the gateway container, set `MAIMI_GATEWAY_BUILD` (environment index 77) to the image digest prefix and keep `MAIMI_DSH_BASELINE` (index 78) at the compatibility baseline `0.3.0-rc.5`. Both active worker admissions require `0.4.0-rc.2`.

| Manager | Generation | Mounted ConfigMap | Prior ConfigMap for rollback |
| --- | --- | --- | --- |
| Chat | 104 | `maimi-native-chat-8087e654889bcc63` | `maimi-native-chat-124f63bd556a6eb7` |
| Execution | 94 | `maimi-task-execution-006bbbea6a2974bc` | `maimi-task-execution-9913ac63bb451add` |

Supply the private `/data` bindings for each immutable ConfigMap, retaining the prior values intact. Match each manager's `PERSONAL_CLOUD_K8S_IMAGE_ADMISSION_SHA256` to the exact UTF-8 bytes of its mounted `image-admission.json`, including any final newline. Before rollout, verify the full worker image digest against the release receipt. Use the prior release's renderer, base and matching private values for a rollback.

The gateway uses cluster DNS for the model service. Remove both legacy host alias pointers from private values and verify the DNS results from each gateway Pod. Supply the approved IPv4 /32 for the dedicated TCP 443 rule at `/spec/egress/12/to/0/ipBlock/cidr` in `maimi-production/NetworkPolicy/gateway`. During an address transition, capture the two-peer policy before rendering and keep both bindings until the replacement has been tested. Verify the rendered diff against the live policy so a routine rollout cannot silently drop the temporary peer. The resolver and the egress policy must be checked separately at each address change.

To bootstrap private values, run the following under a trusted production read identity in a private directory. For a different Kubernetes CLI entry point set `MAIMI_KUBECTL_JSON` to its JSON argument list. Capture uses fresh output paths and exports public templates separately from the private values.

```sh
umask 077
python3 site.py capture ./proposed-base --private-values ./values-prod.json
```

Keep the approved values in the site configuration store. Review changes to the generated base before committing and review the private values separately. Use the approved Git base and site values to render desired state. Recapturing live settings for each release would accept configuration drift.

```sh
python3 site.py render --base ./deploy/kustomize --values ./values-prod.json --output ./rendered
kubectl kustomize ./rendered/overlays/production > desired.yaml
kubectl apply --dry-run=server --server-side --field-manager=maimi-deployment -f desired.yaml -o name
kubectl diff --server-side --field-manager=maimi-deployment -f desired.yaml
```

Review diffs on the deployment host. They contain the private configuration values. For an approved rollout, apply the same manifest with the release identity, wait for each Deployment's observed generation and check ready Service endpoints. A field ownership conflict needs review before applying. Preserve the previous image digests and site overlay for rollback.

## Gateway application files and site settings

Build Python modules and current migrations into the gateway image. Pass the rendered gateway Deployment JSON to `python3 deploy/kubernetes/gateway_program_mounts.py` before creating its canary. The check permits a read-only brand image from the site asset volume and a single-key projection for the historical `004_tokenkey_default_model.sql`. The database stores that migration's original site-specific checksum. Check the installed SQL against `platform.schema_migrations` on both gateway replicas during an upgrade.

Configure the identity-query and access-verification URLs, model provider URLs, monitor service CIDR, CA fingerprint, and both monitor ConfigMap names and UIDs through site-managed settings. Configure employee groups through the site's role-settings Secret. Retain the previous digest, saved Deployment and referenced Secrets together until the corresponding rollback versions retire.

## Material selection and knowledge search

The `gateway-to-ew-readonly` egress policy grants the already-isolated production gateway two TCP ports on a single host. When upgrading site values, set `maimi-production/NetworkPolicy/gateway-to-ew-readonly` → `/spec/egress/0/to/0/ipBlock/cidr` to the approved upstream IPv4 address with prefix `/32`. Check that the existing gateway egress policy still selects all gateway Pods before applying. The fixture uses a reserved documentation address.

Provision the following Secrets in `maimi-production` through the company's secret-management process. The gateway mounts only the API key as a read-only file for each service. Other containers and employee workspaces receive neither Secret. Both Secrets and their keys are optional so an unconfigured integration can report its own status while the gateway starts normally.

| Secret | Keys | Approved scope |
| --- | --- | --- |
| `maimi-ew-material-readonly` | `origin`, `api-key` | Material lookup, on the approved host at port 8001 |
| `maimi-ew-kb-readonly` | `origin`, `api-key`, `public-codes` | Read-only published repositories on port 8002. Supply comma-separated repository codes approved for employee searches. An empty list enables none. |

Origins are complete service URLs. Use read-only upstream identities. After changing a Secret, roll the gateway using the usual availability checks so environment settings are reloaded. Check both gateway Pods against each service's `/api/health`, then use a granted pilot identity to verify at least one actual read for each service.

## Optional employee login for material reads

The gateway can check an existing employee's EW identity on each authorized material lookup. Explicit personal bindings take precedence. This setting does not register employees, grant skills, change knowledge access or authorize writes. Keep account setup and permission reviews in EW.

Use a private copy of the site values. The committed `site-value` entry and documentation networks are fixtures. Never put employee credentials in the overlay. Check the environment names against the selected base when updating positional pointers.

| Resource | JSON Pointer | Private value |
| --- | --- | --- |
| `maimi-production/Deployment/gateway` | `/spec/template/spec/containers/0/env/3/value` | Existing `IAM_IDENTITY_MODE` must be `sso_tokenkey` for this feature |
| Same deployment | `/spec/template/spec/containers/0/env/77/value` | Keep `MAIMI_GATEWAY_BUILD` aligned with the deployed image digest, using `sha256:` and its first 12 hex characters |
| Same deployment | `/spec/template/spec/containers/0/env/95/value` | Optional `MAIMI_EW_MATERIAL_TOKENKEY_ORIGIN` with an approved HTTPS hostname on port 443, such as `https://material.example.invalid`. No credentials, path, query or fragment |
| Same deployment | `/spec/template/spec/containers/0/env/96/value` | Required `MAIMI_ENTRY_PEERS` from the reviewed private proxy configuration |
| `maimi-production/NetworkPolicy/gateway-to-ew-material-https-145` | `/spec/egress/0/to/0/ipBlock/cidr` | Only when additional egress is needed, supply the approved single IPv4 destination with explicit `/32` |
| Same policy | `/metadata/annotations` | Keep the captured creation receipt private. Omit this pointer for a new site |

Omit the entire optional policy entry when existing egress already permits the approved route. The separate policy selects only the production gateway and adds TCP 443. Preserve the original two-port EW policy. Verify that gateway Pods already have egress isolation before introducing this additional rule. Check DNS, certificate trust, destination, health and anonymous denial on both gateway replicas before an employee pilot.

Sites without the material integration omit the optional origin and policy. The entry proxy binding remains mandatory. In that case the renderer removes the new environment variable and excludes the optional policy. To disable an enabled site, remove the origin pointer and the optional policy entry together. Review the rendered diff and verify the variable is absent after rollout. Applying an overlay alone does not delete a previous policy. Withdraw only the matching policy after checking its recorded identity and confirming no replica needs it.

Run `python3 -IB deploy/kustomize/test_material_render.py` for offline checks of old and new values, policy scope, capture redaction and rejected settings.

### Gateway entry addresses and portal artwork

The gateway requires the private `MAIMI_ENTRY_PEERS` binding before rendering. Existing installations must add `/spec/template/spec/containers/0/env/96/value` to the gateway Deployment's site values even when the optional material integration is off. This pointer refers to the base. The renderer sets the proxy addresses before removing the optional setting at index 95. Use the prior base with its matching prior values for rollback.

Supply one or two comma-separated, distinct proxy IP addresses as observed by the gateway's transport. Verify the immediate source on both replicas and confirm the entry proxies overwrite both client-address headers. Exclude hostnames, ports, ranges, example networks, loopback, link-local and multicast addresses. Keep the reviewed values and the rendered overlay private. The offline tests use synthetic network benchmark addresses. Never copy them to the production settings.

Without an explicit peer list, the application still counts the transport peer. It ignores forwarded addresses and loses the additional per-client rate limit. A recognized proxy must supply matching, single-valued client headers for that additional limit to apply. These addresses do not grant login access or replace IAM. Rendering can verify syntax and uniqueness. The operator must verify the actual proxy addresses after a topology change.

Build the web client with render_client.py and --portal-assets pointing to the gateway portal_theme directory. The gateway build uses digest-addressed, same-origin artwork. Standalone worker builds keep embedded images. Publish immutable image and script URLs on both replicas before changing the HTML, and keep the preceding resources reachable during rollout.

## Performance board provisioning

The performance board has separate access rules from HR BI. Provision its reviewed template, access policy and initial release privately on the shared volume. Keep these materials, employee lists and all exports outside the source tree. Test with synthetic data before admitting any real users. Check a scoped reader, a denied request and a publisher independently. To roll back, retain the previous data version and restore the matching gateway image and site bindings.

## HR BI multiple view scopes

Roll out the new gateway with multi-scope writes disabled and keep at least two replicas available. Before enabling writes, verify that **both gateway nodes and every serving replica** can read both legacy single-scope strings and multi-scope records. Exercise the reader and MCP view selection with synthetic records in isolation. Check the active deployment and confirm that no old replica serves traffic.

Only after these checks, atomically place the regular file `multi-v1.enabled` in the private HR BI access directory. Its complete contents must be one ASCII byte `1` (hex `31`), without whitespace, a byte order mark or a newline. Verify the switch through both replicas. The switch grants no access by itself. Keep the file, employee directory, grants, data and private snapshots outside the repository.

Removing the switch stops new multi-scope writes. It does not convert existing records. **Do not force a downgrade to a reader that cannot handle multi-scope grants.** If any such records exist, keep a compatible reader, preserve the current grants and prefer a forward fix. Reverting to the prior gateway requires verified compatibility with every current grant, a checked recovery point and a separately approved migration if the format must change.
