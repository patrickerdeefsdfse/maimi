ARG CHAT_RUNTIME_IMAGE=docker.io/library/maimi-task-files@sha256:dde8c34e5244e164ba654af84b1a3d9f46edd28a978419b62088b17e82b87d75
ARG EXECUTION_RUNTIME_IMAGE=docker.io/library/maimi-task-files@sha256:1d4a6ab5397f1eed4d4f90af65ba5cba2650cf5fa866d416654a6944fe2c8bb5

# Upgrade the exact two published parents. The execution agent retains its own
# entry point, which is different from the chat host.
FROM ${CHAT_RUNTIME_IMAGE} AS alpha-native
USER 0
WORKDIR /tmp/alpha/runtime
COPY dsh/package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --no-audit --no-fund
WORKDIR /tmp/alpha/vendor
COPY alpha4/genui/package*.json ./
RUN --mount=type=cache,target=/root/.npm npm ci --ignore-scripts --legacy-peer-deps --no-audit --no-fund
RUN --mount=type=bind,source=.,target=/build-src,readonly python3 -IB /build-src/alpha4/stage.py

FROM ${EXECUTION_RUNTIME_IMAGE} AS alpha-reader
USER 0
RUN --network=none --mount=type=bind,source=alpha4/stage-legacy-reader.py,target=/tmp/stage-legacy-reader.py,readonly python3 -IB /tmp/stage-legacy-reader.py /opt/dsh /tmp/maimi-reader

FROM ${EXECUTION_RUNTIME_IMAGE} AS execution
USER 0
RUN rm -rf /opt/dsh/review-skills /opt/dsh/employee-badges /opt/dsh/office-adapter /opt/dsh/toolkit/badge-task.mjs /opt/dsh/toolkit/drawing-extraction.mjs /opt/personal-cloud/office-bridge.mjs /opt/dsh/node_modules /opt/dsh/plugins/managed/context /opt/dsh/plugins/managed/files /opt/dsh/plugins/managed/r73/context /opt/dsh/plugins/managed/r73/files
COPY --from=alpha-native --chown=0:0 /tmp/alpha/overlay/opt/ /opt/
COPY --from=alpha-reader --chown=0:0 /tmp/maimi-reader /opt/dsh/compat-document-reader
COPY --chown=0:0 personal-cloud/execution-agent.mjs execution-overrides/personal-cloud/worker.mjs /opt/personal-cloud/
COPY --chown=0:0 personal-cloud/outputs-bridge.mjs personal-cloud/task-files.mjs personal-cloud/execution-rpc-core.mjs personal-cloud/office-kit-executor.mjs /opt/personal-cloud/
COPY --chown=0:0 dsh/company-ppt-template/skills/company-ppt-template/scripts/company_ppt.py /opt/dsh/company-ppt-template/skills/company-ppt-template/scripts/company_ppt.py
COPY --chown=0:0 execution-overrides/dsh/toolkit/session-tools.mjs /opt/dsh/toolkit/session-tools.mjs
RUN --network=none --mount=type=bind,source=.,target=/build-src,readonly python3 -IB /build-src/alpha4/office_table_text.py /opt/dsh && \
    python3 -IB /build-src/alpha4/verify-role-files.py execution
RUN --network=none --mount=type=tmpfs,target=/tmp --mount=type=tmpfs,target=/workspace \
    --mount=type=bind,source=alpha4/execution-fixture.mjs,target=/execution-fixture.mjs,readonly \
    --mount=type=bind,source=alpha4/enterprise-discovery-check.mjs,target=/enterprise-discovery.mjs,readonly \
    chown 1000:1000 /workspace && chmod 1777 /tmp && \
    setpriv --reuid=1000 --regid=1000 --clear-groups node /enterprise-discovery.mjs && \
    setpriv --reuid=1000 --regid=1000 --clear-groups node /execution-fixture.mjs
USER 1000:1000

FROM ${CHAT_RUNTIME_IMAGE} AS alpha-chat-base
USER 0
RUN rm -rf /opt/dsh/review-skills /opt/dsh/employee-badges /opt/dsh/office-adapter /opt/dsh/toolkit/badge-task.mjs /opt/dsh/toolkit/drawing-extraction.mjs /opt/personal-cloud/office-bridge.mjs /opt/dsh/node_modules /opt/maimi-node-cache /opt/dsh/plugins/managed/context /opt/dsh/plugins/managed/files /opt/dsh/plugins/managed/r73/context /opt/dsh/plugins/managed/r73/files
COPY --from=alpha-native --chown=0:0 /tmp/alpha/overlay/opt/ /opt/
COPY --chown=0:0 personal-cloud/worker.mjs /opt/personal-cloud/worker.mjs
COPY --chown=0:0 personal-cloud/managed-outputs-plugin.mjs personal-cloud/company-system-prompt.mjs personal-cloud/native-attachment-plugin.mjs /opt/personal-cloud/
COPY --chown=0:0 personal-cloud/outputs-bridge.mjs /opt/personal-cloud/
COPY --chown=0:0 personal-cloud/startup-listener.mjs personal-cloud/startup-catalog.mjs personal-cloud/native-task-context.mjs personal-cloud/native-model-scope.mjs /opt/personal-cloud/
COPY --chown=0:0 dsh/toolkit/session-tools.mjs /opt/dsh/toolkit/session-tools.mjs
RUN --network=none --mount=type=bind,source=.,target=/build-src,readonly \
    python3 -IB /build-src/alpha4/attachment_leaf.py /opt/dsh && \
    python3 -IB /build-src/alpha4/verify-role-files.py chat && \
    node /build-src/alpha4/configure-web-presets.mjs /opt/dsh && \
    node /build-src/alpha4/web-preset-check.mjs /opt/dsh
USER 1000:1000

FROM alpha-chat-base AS alpha-warm
USER 0
RUN install -d -m 0755 -o 1000 -g 1000 /opt/maimi-node-cache
RUN --network=none --mount=type=tmpfs,target=/tmp --mount=type=tmpfs,target=/state --mount=type=tmpfs,target=/workspace \
    --mount=type=bind,source=alpha4/host-fixture.mjs,target=/build-fixture.mjs,readonly \
    --mount=type=bind,source=alpha4/enterprise-discovery-check.mjs,target=/enterprise-discovery.mjs,readonly \
    chown 1000:1000 /state /workspace && chmod 1777 /tmp && \
    setpriv --reuid=1000 --regid=1000 --clear-groups node /enterprise-discovery.mjs && \
    setpriv --reuid=1000 --regid=1000 --clear-groups node /build-fixture.mjs && \
    test -n "$(find /opt/maimi-node-cache -type f -print -quit)"
RUN chmod -R a+rX /opt/maimi-node-cache

FROM alpha-chat-base AS chat
COPY --from=alpha-warm --chown=0:0 /opt/maimi-node-cache /opt/maimi-node-cache
ENV NODE_OPTIONS=--max-old-space-size=128 NODE_COMPILE_CACHE=/opt/maimi-node-cache
