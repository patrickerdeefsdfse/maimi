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
