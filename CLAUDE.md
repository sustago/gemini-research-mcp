# CLAUDE.md

MCP server that hands web research to Gemini (tools `research`, `research_url`). Public repository meant to be
shared: no personal data in plain files, user-facing docs in `README.md`.

## Layout

- `server.py`: tools, stdio mode (default) and HTTP mode (`MCP_TRANSPORT=http`) behind FastMCP's
  `GitHubProvider` plus an allowlist middleware (`ALLOWED_GITHUB_USERS`). HTTP mode fails closed when a
  login setting is missing.
- `Dockerfile`: multi-stage, runs as uid 10001, `FASTMCP_HOME=/data` holds the encrypted login store.
- `k8s/helm/`: generic chart (`values.yaml`), Sustago production values (`values_prod.yaml`) and secrets
  (`secrets_prod.enc.yaml`, SOPS/age).

## Commands

```bash
poetry install && poetry run pytest -q
docker build -t gemini-research-mcp .
helm lint k8s/helm -f k8s/helm/values_prod.yaml
sops k8s/helm/secrets_prod.enc.yaml          # edit production secrets
```

## Sustago deployment

- Cluster namespace `mcp-servers`, release `gemini-research-mcp`, host `gemini-research.sustago.io`.
- `ci-deploy.yml`: tests, Helm lint and image build on every push and PR. A `v*` tag (cut with
  `sus-release`) pushes `ghcr.io/sustago/gemini-research-mcp:<X.Y.Z>` and `:latest`, deploys and then pins
  the tag in `values_prod.yaml` on `main`.
- `helm-sync.yml`: a push to `main` touching `k8s/**` redeploys from the committed values; skipped while
  `values_prod.yaml` pins `0.0.0` (nothing released yet).
- Deploy jobs only run in `sustago/gemini-research-mcp`, so forks build and test but never deploy.
- Secrets: `GEMINI_API_KEY`, `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET`, `JWT_SIGNING_KEY`,
  `ALLOWED_GITHUB_USERS`. Changing `JWT_SIGNING_KEY` logs every client out. CI decrypts with the repo secret
  `SOPS_AGE_KEY_PROD` and needs the org secret `KUBECONFIG_RAW`.
- GitHub OAuth App callback: `https://gemini-research.sustago.io/auth/callback`.

## Offene TODOs

Beim nächsten passenden Anlass mit erledigen, danach Eintrag entfernen.

- GitHub OAuth App anlegen und `GITHUB_CLIENT_ID`/`GITHUB_CLIENT_SECRET` in `secrets_prod.enc.yaml` eintragen
  (stehen auf `CHANGE_ME`).
- age-Key `~/.config/sops/age/gemini-research-mcp-prod.age` in 1Password sichern
  („SOPS age – gemini-research-mcp prod") und als Repo-Secret `SOPS_AGE_KEY_PROD` setzen.
- Org-Secret `KUBECONFIG_RAW` für dieses Repo freigeben, falls noch nicht geschehen.
- DNS `gemini-research.sustago.io` auf den Cluster zeigen lassen.
- Nach dem ersten Release das GHCR-Paket `gemini-research-mcp` auf öffentlich stellen (sonst kein Pull ohne
  Secret im Namespace `mcp-servers`).
