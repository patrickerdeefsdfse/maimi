# Offline maintenance over the trusted company runtime.
ARG BASE_IMAGE=docker.io/library/maimi-r116-manager@sha256:eeb096b2cd7e3bf79c02372ac57d86a6095831ea609003bb3f343f8d3b8b8309
ARG CHAT_RUNTIME_IMAGE=docker.io/library/maimi-secured-personal-cloud-manager@sha256:148bf201e4149dc881b0c629a1a537433f0e76e4e9220d36f0d57f0952240565
ARG EXECUTION_RUNTIME_IMAGE=docker.io/library/maimi-secured-personal-cloud-manager@sha256:148bf201e4149dc881b0c629a1a537433f0e76e4e9220d36f0d57f0952240565
FROM ${BASE_IMAGE} AS source-build
COPY --chown=0:0 personal-cloud/ /opt/personal-cloud/

FROM ${EXECUTION_RUNTIME_IMAGE} AS execution
COPY wheels/psycopg_pool-3.3.3-py3-none-any.whl /tmp/
RUN python -m pip install --no-index --no-deps /tmp/psycopg_pool-3.3.3-py3-none-any.whl && python -c "import psycopg_pool" && rm /tmp/psycopg_pool-3.3.3-py3-none-any.whl
COPY --chown=0:0 personal-cloud/manager_db_pool.py personal-cloud/sandbox_lifecycle.py /opt/personal-cloud/
COPY --chown=0:0 ["execution-overrides/k8s_worker_provider.py", "execution-overrides/manager_kubernetes.py", "execution-overrides/source_retention_kubernetes.py", "execution-overrides/terminal_execution.py", "execution-overrides/worker_reservations.py", "personal-cloud/attachment_cache_retention.py", "personal-cloud/card_retention_kubernetes.py", "personal-cloud/card_retention_manager.py", "personal-cloud/execution_pool.py", "personal-cloud/k8s_bootstrap.py", "personal-cloud/k8s_worker_proofs.py", "personal-cloud/local_files_contract.py", "personal-cloud/local_files_provisioner.py", "personal-cloud/manager.py", "personal-cloud/manager_entry.py", "personal-cloud/node_execution_observer.py", "personal-cloud/owner_transfer.py", "personal-cloud/runtime_admission.py", "personal-cloud/runtime_release.py", "personal-cloud/runtime_snapshot.py", "personal-cloud/sandbox_lifecycle.py", "personal-cloud/shared_storage_fence.py", "personal-cloud/source_retention_contract.py", "personal-cloud/state_placement.py", "personal-cloud/transfer_owner_once.py", "/opt/personal-cloud/"]

FROM ${CHAT_RUNTIME_IMAGE} AS chat
COPY --chown=0:0 personal-cloud/chat_retention.py /opt/personal-cloud/chat_retention.py
COPY wheels/psycopg_pool-3.3.3-py3-none-any.whl /tmp/
RUN python -m pip install --no-index --no-deps /tmp/psycopg_pool-3.3.3-py3-none-any.whl && python -c "import psycopg_pool" && rm /tmp/psycopg_pool-3.3.3-py3-none-any.whl
COPY --chown=0:0 personal-cloud/manager_db_pool.py personal-cloud/sandbox_lifecycle.py /opt/personal-cloud/
COPY --chown=0:0 ["personal-cloud/attachment_cache_retention.py", "personal-cloud/card_retention_kubernetes.py", "personal-cloud/card_retention_manager.py", "personal-cloud/execution_pool.py", "personal-cloud/k8s_bootstrap.py", "personal-cloud/k8s_worker_proofs.py", "personal-cloud/k8s_worker_provider.py", "personal-cloud/local_files_contract.py", "personal-cloud/local_files_provisioner.py", "personal-cloud/manager.py", "personal-cloud/manager_entry.py", "personal-cloud/manager_kubernetes.py", "personal-cloud/node_execution_observer.py", "personal-cloud/owner_transfer.py", "personal-cloud/runtime_admission.py", "personal-cloud/runtime_release.py", "personal-cloud/runtime_snapshot.py", "personal-cloud/sandbox_lifecycle.py", "personal-cloud/shared_storage_fence.py", "personal-cloud/source_retention_contract.py", "personal-cloud/source_retention_kubernetes.py", "personal-cloud/state_placement.py", "personal-cloud/transfer_owner_once.py", "personal-cloud/worker_reservations.py", "/opt/personal-cloud/"]
