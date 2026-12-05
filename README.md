# gemini-research-mcp

An [MCP](https://modelcontextprotocol.io) server that hands web research to Gemini. Your assistant gets live search results and page summaries with source links, while the raw pages and search results stay out of its context.

| Tool | Arguments | What it does |
|------|-----------|--------------|
| `research` | `query`, `detail` | Runs a Google search via Gemini's search grounding and returns a summary plus a list of source URLs |
| `research_url` | `url`, `detail` | Fetches one page via Gemini's URL context tool and summarizes it. Returns an error if the page could not be retrieved, instead of a guessed summary |

`detail` sets the length of the summary: `low` (≈ 300 words, default), `normal` (≈ 800), `high` (≈ 2000).

It runs in one of two ways:

- **Local (stdio):** your MCP client starts the server on your machine. Simplest setup, works with Claude Code and Claude Desktop.
- **Remote (HTTP):** you host it once and connect from anywhere, including the Claude mobile app and claude.ai. Access requires a GitHub login, and only the GitHub accounts you list get in.

## Requirements

- A Gemini API key from [Google AI Studio](https://aistudio.google.com/apikey). **Search grounding needs a project with billing enabled**: on the free tier `research` fails with `429`. Costs are per request, see [Gemini pricing](https://ai.google.dev/gemini-api/docs/pricing). A [budget alert](https://cloud.google.com/billing/docs/how-to/budgets) on the project tells you early if usage runs away.
- Local: Python ≥ 3.11 and [Poetry](https://python-poetry.org/docs/#installation) 2.x.
- Remote: Docker or a Kubernetes cluster, a public HTTPS hostname, and a GitHub account to create an OAuth App.

## Local (stdio)

```bash
git clone https://github.com/sustago/gemini-research-mcp.git
cd gemini-research-mcp
poetry install --only main        # creates .venv/ in the project (see poetry.toml)
poetry run python configure.py    # prompts for the API key, writes .env with mode 600
```

Instead of running `configure.py` you can create `.env` yourself (`GEMINI_API_KEY=…`, optionally `GEMINI_MODEL=…`) or pass the variables through your MCP client's config. Variables set by the client take precedence over `.env`.

Point the client at the interpreter inside `.venv`, so no shell activation is needed:

- macOS/Linux: `<repo>/.venv/bin/python <repo>/server.py`
- Windows: `<repo>\.venv\Scripts\python.exe <repo>\server.py`

**Claude Code** (all projects):

```bash
claude mcp add --scope user gemini-research -- <repo>/.venv/bin/python <repo>/server.py
```

**Claude Desktop**: add to `mcpServers` in `claude_desktop_config.json` (macOS: `~/Library/Application Support/Claude/`, Windows: `%APPDATA%\Claude\`), then restart the app:

```json
{
  "mcpServers": {
    "gemini-research": {
      "command": "<repo>/.venv/bin/python",
      "args": ["<repo>/server.py"]
    }
  }
}
```

## Remote (HTTP)

The server speaks Streamable HTTP at `<PUBLIC_BASE_URL>/mcp`. Clients register themselves and send you through a GitHub login (OAuth 2.1 with Dynamic Client Registration, handled by [FastMCP](https://gofastmcp.com)). After the login a consent page asks you to confirm the client; only then does it get a token. GitHub accounts that are not on your allowlist can log in but see no tools and cannot call any.

### 1. Create a GitHub OAuth App

GitHub → Settings → Developer settings → OAuth Apps → **New OAuth App**:

- Homepage URL: your `PUBLIC_BASE_URL`, e.g. `https://research.example.com`
- Authorization callback URL: `<PUBLIC_BASE_URL>/auth/callback`, e.g. `https://research.example.com/auth/callback`

Note the client ID and generate a client secret.

### 2. Configure

| Variable | Default | |
|----------|---------|---|
| `GEMINI_API_KEY` | – | required |
| `GEMINI_MODEL` | `gemini-3.5-flash` | any Gemini model that supports search grounding and URL context |
| `MCP_TRANSPORT` | `stdio` | `http` for the remote mode (the container image sets it) |
| `PUBLIC_BASE_URL` | – | required, the public HTTPS address without a trailing slash |
| `GITHUB_CLIENT_ID`, `GITHUB_CLIENT_SECRET` | – | required, from the OAuth App |
| `ALLOWED_GITHUB_USERS` | – | required, comma-separated GitHub logins, e.g. `octocat,hubot` |
| `JWT_SIGNING_KEY` | – | required, at least 32 random characters: `openssl rand -base64 48` |
| `HOST`, `PORT` | `0.0.0.0`, `8000` | |
| `FASTMCP_HOME` | platform data dir | where the login store lives; `/data` in the container |

The server refuses to start in HTTP mode if any required variable is missing, so it never runs open.

`JWT_SIGNING_KEY` signs the tokens and encrypts the login store (registered clients and their tokens). Keep it stable: a new key logs every client out. Keep `/data` on a volume for the same reason.

### 3a. Run with Docker

```bash
docker run -d --name gemini-research -p 8000:8000 -v gemini-research-data:/data \
  --env-file gemini-research.env ghcr.io/sustago/gemini-research-mcp:latest
```

`gemini-research.env` holds the variables from the table above. Put a reverse proxy with TLS in front of port 8000 (Caddy, Traefik, nginx); the OAuth flow needs HTTPS. `GET /health` answers without a login, for health checks.

### 3b. Run on Kubernetes

The Helm chart in [`k8s/helm`](k8s/helm) deploys one replica with a 100 Mi volume for the login store, a Service and, if enabled, an Ingress. Create your own values file, for example `my-values.yaml`:

```yaml
image:
  tag: "1.0.0"            # a release from the GitHub releases page; "latest" is re-pulled on every pod start

ingress:
  enabled: true
  className: nginx
  host: research.example.com
  annotations:
    cert-manager.io/cluster-issuer: letsencrypt   # whatever issues TLS certificates in your cluster

persistence:
  storageClass: ""        # empty: the cluster default

secrets:
  GEMINI_API_KEY: "…"
  GITHUB_CLIENT_ID: "…"
  GITHUB_CLIENT_SECRET: "…"
  JWT_SIGNING_KEY: "…"
  ALLOWED_GITHUB_USERS: "octocat"
```

```bash
helm upgrade --install gemini-research k8s/helm -n mcp --create-namespace -f my-values.yaml
```

Keep the file with the secrets out of git, or encrypt it (e.g. with [SOPS](https://github.com/getsops/sops)). To manage the Secret yourself, set `existingSecret` to its name instead of `secrets`. All options are documented in [`values.yaml`](k8s/helm/values.yaml).

### 4. Connect your clients

- **claude.ai, Claude mobile app, Claude Desktop:** on claude.ai open Settings → Connectors → **Add custom connector** and enter `<PUBLIC_BASE_URL>/mcp`. Connect, log in with GitHub and confirm. The connector is then available in the mobile app and in Claude Desktop with the same account.
- **Claude Code:**

  ```bash
  claude mcp add --scope user --transport http gemini-research https://research.example.com/mcp
  ```

  Then run `/mcp` in Claude Code and log in.

### Security notes

- Only the login flow, the OAuth metadata and `GET /health` answer without a token. `/mcp` needs a token from a GitHub account on the allowlist; other accounts see no tools and cannot call any.
- The allowlist compares GitHub logins. A login that becomes free after a rename can be registered by someone else, so remove logins you no longer use.
- The GitHub login asks only for `read:user`. The consent page stays on, so a client never gets a token without your confirmation.
- Login redirects go only to claude.ai, claude.com and local loopback addresses (used by Claude Code and other local clients).
- Client registration needs no login, as the MCP spec requires. The server accepts at most 10 registrations per hour and forgets registrations that got no token within 7 days.

## Troubleshooting

| Error | Cause |
|-------|-------|
| `GEMINI_API_KEY is missing` on startup | No `.env` next to `server.py` and no variable from the client |
| `HTTP mode needs these environment variables: …` | A required remote setting is missing, see the table above |
| Connected, but no tools appear | The GitHub account you logged in with is not in `ALLOWED_GITHUB_USERS` |
| GitHub shows `redirect_uri is not associated with this application` | The OAuth App's callback URL does not match `<PUBLIC_BASE_URL>/auth/callback` |
| All clients have to log in again after a restart | `/data` is not on a volume, or `JWT_SIGNING_KEY` changed |
| `404 … no longer available to new users` | Google retired the model for new keys. Set `GEMINI_MODEL` to a current one |
| `429 … exceeded your current quota` | Billing is not enabled, or the rate limit was hit |
| `503 … high demand` | Model temporarily overloaded. Retry later or switch `GEMINI_MODEL` |
| `Could not retrieve <url>` | Gemini could not fetch the page (paywall, bot protection, unreachable host) |

The server logs to stderr. In Claude Code, `/mcp` shows the connection status.

## Development

```bash
poetry install
poetry run pytest                                    # no API key or network needed
poetry run ruff check . && poetry run ruff format --check .
```

The tests cover the stdio mode, the configuration checks, the HTTP login requirement and the allowlist end to end (GitHub and Gemini are stubbed). CI runs them on Python 3.11 to 3.15.

`server.py` holds the tools and both transports, `Dockerfile` builds the image, `k8s/helm` is the chart.

## License

[MIT](LICENSE)
