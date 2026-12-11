# Production workloads

The base lists the Deployments, Services, NetworkPolicies, PodDisruptionBudgets and application ConfigMaps for both application namespaces. `controllers.json` lists objects or fields owned by Kubernetes or a telemetry writer. Secret resources and their contents stay in the cluster. The example values in the base support validation with synthetic site data.

Run `kubectl kustomize deploy/kustomize/overlays/fixture` on the build worker. The production overlay uses a private JSON values file with the resource names and JSON Pointer keys listed in `bindings.json`. These values include addresses, configuration payloads, environment settings and site-specific arguments. Constrain access to the file and rendered output to the deployment identity.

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
