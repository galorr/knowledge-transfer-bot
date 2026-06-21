# Kubernetes Manifests

This directory contains plain Kubernetes manifests for deploying the
knowledge-transfer-bot services. No Helm or operator is required.

## Files

| File | Description |
|------|-------------|
| `vector-agent-cronjob.yaml` | CronJob that re-vectorizes all whitelisted repos nightly at 2am UTC |
| `mcp-deployment.yaml` | Deployment + ClusterIP Service for the MCP server on port 8765 |

## Deploying

Apply everything at once:

```bash
kubectl apply -f k8s/
```

Or apply individual files:

```bash
kubectl apply -f k8s/vector-agent-cronjob.yaml
kubectl apply -f k8s/mcp-deployment.yaml
```

## Namespace

All resources target the `knowledge-transfer` namespace. Create it first if it
does not exist:

```bash
kubectl create namespace knowledge-transfer
```

## Secrets

Both workloads read credentials from a single Kubernetes Secret named
`knowledge-transfer-secrets`. Create it before deploying:

```bash
kubectl create secret generic knowledge-transfer-secrets \
  --namespace knowledge-transfer \
  --from-literal=MONGO_URI='mongodb+srv://...' \
  --from-literal=ANTHROPIC_API_KEY='sk-ant-...' \
  --from-literal=GIT_TOKEN='ghp_...' \
  --from-literal=KT_DIR='/path/to/repos'
```

| Key | Used by | Description |
|-----|---------|-------------|
| `MONGO_URI` | both | MongoDB connection string for the `knowledge_transfer_db` database |
| `ANTHROPIC_API_KEY` | both | Anthropic API key for Claude |
| `GIT_TOKEN` | vector-agent | GitHub personal access token for cloning private repos |
| `KT_DIR` | vector-agent | Path inside the container where repos are checked out |

## Changing the namespace

Replace `knowledge-transfer` in each manifest's `metadata.namespace` field, or
use `kubectl apply` with `--namespace`:

```bash
kubectl apply -f k8s/ --namespace my-other-namespace
```

## Changing the image

The image tags in both manifests default to `latest` from
`ghcr.io/your-org/knowledge-transfer-bot/`. Update the `image:` field in each
manifest to pin a specific digest or tag, for example:

```yaml
image: ghcr.io/your-org/knowledge-transfer-bot/vector-agent:v1.2.3
```

## Triggering the CronJob manually

To run the vector-agent outside of its schedule:

```bash
kubectl create job --from=cronjob/vector-agent-cronjob \
  vector-agent-manual-$(date +%s) \
  --namespace knowledge-transfer
```
