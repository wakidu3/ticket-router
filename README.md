# ticket-router

Receives Jira webhook events, classifies each ticket using a LangGraph agent backed by Claude Sonnet 4.6, routes it to the right team, and sends an HTML email notification.

## Architecture

```
Jira → POST /webhook/jira          python -m src.cli TR-1
            │                               │
            ▼                               ▼
    JiraWebhookPayload          JiraClient.get_ticket()
            │                               │
            └─────────────┬─────────────────┘
                          ▼
                 LangGraph classifier
              extract_signals (regex)
                     │
              classify (Claude) → { classification, confidence }
                     │
              explain (Claude)  → { reasoning, team }
                          │
                          ▼
                 route_ticket() → Team { name, email }
                          │
                          ▼
          EmailClient.send_routing_notification()
```

## Setup

```bash
cp .env.example .env
# Fill in JIRA_*, SMTP_*, and AWS Bedrock vars

python -m venv .venv
source .venv/bin/activate        # Windows: .venv\Scripts\activate

make install
# or: pip install -e ".[dev]"
```

## Running

### Webhook server (Jira integration)

```bash
make run
# or: uvicorn src.api.webhook:app --reload
```

The server listens at `POST http://localhost:8000/webhook/jira`.  
Use [ngrok](https://ngrok.com/) to expose it for Jira webhook delivery.

### One-shot CLI (Dispatch integration)

Fetch a ticket from Jira and run the full pipeline in one command:

```bash
python -m src.cli TR-1
# or via make:
make classify-ticket KEY=TR-1
```

Example output:

```
[1/4] Fetching TR-1 from Jira ...
      summary  : Login page crashes with special characters
      type     : Bug  |  priority: High
[2/4] Classifying ...
      class    : BUG  (95% confidence)
      reasoning: The crash on special characters is a clear defect.
[3/4] Routing ...
      team     : Engineering <engineering@example.com>
[4/4] Sending email notification ...
      done.

Done. TR-1 classified as BUG and routed to Engineering.
```

### Manual sub-command CLIs

```bash
# Test Jira connectivity
python -m src.integrations.jira_client get-ticket TR-1
python -m src.integrations.jira_client add-comment TR-1 "Routed by ticket-router"

# Test classifier only
python -m src.classifier.agent "Login crashes" "Password with @ symbol causes 500"

# Test email only
python -m src.integrations.email_client send-routing \
  --to you@example.com --ticket-key TR-1 \
  --ticket-title "Login crashes" --classification bug \
  --confidence 0.95 --reasoning "Clear defect." \
  --description "500 on special chars" \
  --jira-url https://your-org.atlassian.net/browse/TR-1 \
  --team-name Engineering
```

## Tests

```bash
make test
# or: pytest
```

## Environment variables

| Variable | Required | Default | Description |
|---|---|---|---|
| `JIRA_BASE_URL` | Yes | — | e.g. `https://your-org.atlassian.net` |
| `JIRA_EMAIL` | Yes | — | Atlassian account email |
| `JIRA_API_TOKEN` | Yes | — | API token from [id.atlassian.com](https://id.atlassian.com/manage-profile/security/api-tokens) |
| `JIRA_AC_FIELD` | No | `customfield_10006` | Custom field ID for Acceptance Criteria |
| `BEDROCK_VPC_ENDPOINT_URL` | No | — | AWS Bedrock VPC endpoint URL |
| `BOTO_REGION` | No | — | AWS region for Bedrock (e.g. `us-east-1`) |
| `SMTP_HOST` | Yes | — | e.g. `smtp.gmail.com` |
| `SMTP_PORT` | No | `465` | SMTP port |
| `SMTP_USER` | Yes | — | SMTP login username |
| `SMTP_PASSWORD` | Yes | — | SMTP password or Gmail App Password |
| `SMTP_FROM` | No | `SMTP_USER` | Sender address |
| `WEBHOOK_SECRET` | No | `""` | Validated via `x-webhook-secret` header |
| `LOG_LEVEL` | No | `INFO` | Python logging level |

## Makefile targets

| Target | Description |
|---|---|
| `make install` | `pip install -e ".[dev]"` |
| `make test` | Run the full test suite with pytest |
| `make run` | Start the webhook server with uvicorn (hot-reload) |
| `make classify-ticket KEY=TR-1` | Run the one-shot CLI pipeline on a Jira ticket |
