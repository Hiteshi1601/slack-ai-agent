# MCP-Enabled Slack AI Agent Control Center

An enterprise-ready, production-grade Slack Bot AI Operations Assistant. This bot communicates with Slack users, dynamically discovers and executes Model Context Protocol (MCP) server tools (like GitHub, Notion, Jira, Postgres, and Filesystem), processes queries using OpenAI, and hosts a web-based Admin Dashboard to monitor metrics, logs, and tool health.

---

## Architecture Diagram

```
[ Slack User ] 
      │ (App Mention / DM)
      ▼
[ Slack API Gateway ]
      │ (FastAPI /slack/events)
      ▼
[ FastAPI Backend ] ◄─────────► [ Admin Dashboard (SPA) ]
      │
      ├── [ Slack Bolt App ]
      │
      └── [ OpenAI AI Agent ]
                │ (Tool Call requests)
                ▼
          [ MCP Client Manager ]
                │
                ├── [ GitHub Server ] (Subprocess / npx)
                ├── [ Notion Server ] (Subprocess)
                ├── [ Jira Server ] (Subprocess)
                ├── [ Postgres DB ] (Subprocess)
                └── [ Local Files ] (Subprocess)
```

---

## Features

1. **Slack Integration**: Full support for Direct Messages, `@Mentions`, Slash Commands, Event Subscriptions, and threaded responses.
2. **MCP Client Core**: A JSON-RPC 2.0 stdio client that handles subprocess lifecycles, parses schemas, manages tool calls, and fails gracefully.
3. **AI Agent**: Utilizes OpenAI chat completion APIs with robust conversation state memory, auto-selection of tools, and a local mock tool runner for key integrations.
4. **Admin Dashboard**: A stunning, modern dark-themed dashboard that shows connected MCP servers, tool schemas, request metrics, and real-time event logs. Can connect new servers dynamically.
5. **Security**: Integrated Slack signature verification middleware and strict parameter checking.
6. **Docker Ready**: Pre-configured Dockerfile for local containerization and easy deployment.

---

## Folder Structure

```
slack-ai-agent/
├── backend/
│   ├── Dockerfile
│   ├── app.py             # FastAPI Server & Dashboard APIs
│   ├── agent.py           # OpenAI Agent & Tool Orchestration
│   ├── slack_handler.py   # Slack Bolt Handlers & Events
│   ├── mcp_client.py      # MCP JSON-RPC 2.0 Stdio Subprocess Client
│   └── requirements.txt   # Python Dependencies
├── dashboard/
│   └── index.html         # Glassmorphic Admin Dashboard Frontend
├── .env.example           # Configurations Template
└── README.md              # Documentation
```

---

## Local Setup

### 1. Prerequisites
- Python 3.9+
- Node.js (for running standard NPM/NPX-based MCP servers)
- An OpenAI API Key
- A Slack Workspace (admin access to create apps)

### 2. Installation
Create and activate a Python virtual environment:
```bash
# Create venv
python -m venv venv

# Activate (Windows)
.\venv\Scripts\activate

# Activate (macOS/Linux)
source venv/bin/activate
```

Install backend dependencies:
```bash
pip install -r backend/requirements.txt
```

### 3. Setup Environment variables
Copy the template `.env.example` to `.env`:
```bash
cp .env.example .env
```
Fill out the variables inside `.env`:
- `SLACK_BOT_TOKEN`: Your Slack Bot token (`xoxb-...`).
- `SLACK_SIGNING_SECRET`: Your Slack Signing Secret.
- `OPENAI_API_KEY`: Your OpenAI API key.
- `OPENAI_MODEL`: Set to `gpt-4o-mini` or `gpt-4o`.

### 4. Running the Backend
From the root directory, run the FastAPI server using Uvicorn:
```bash
python -m uvicorn backend.app:app --reload --port 8000
```
- **FastAPI Base**: `http://localhost:8000`
- **Admin Control Center**: Open `http://localhost:8000/` in your browser.

---

## Slack App Configuration Guide

To route Slack events to your local server:

1. **Expose Local Server**: Use `ngrok` or similar to expose port 8000:
   ```bash
   ngrok http 8000
   ```
   Copy the HTTPS URL generated (e.g. `https://1234-abcd.ngrok-free.app`).

2. **Slack Developer Console**:
   - Go to [Slack API Dashboard](https://api.slack.com/apps).
   - Click **Create New App** -> Choose **From Scratch**.
   - Under **Basic Information** -> **App Credentials**, copy your **Signing Secret** to your `.env` file.

3. **OAuth & Permissions**:
   - Navigate to **OAuth & Permissions**.
   - Under **Scopes** -> **Bot Token Scopes**, add:
     - `app_mentions:read`
     - `chat:write`
     - `commands`
     - `im:history`
     - `im:write`
   - Scroll up and click **Install to Workspace**.
   - Copy the generated **Bot User OAuth Token** (`xoxb-...`) to your `.env` file.

4. **Event Subscriptions**:
   - Enable **Event Subscriptions**.
   - Set **Request URL** to `https://<your-ngrok-subdomain>.ngrok-free.app/slack/events`. Slack will send a verification challenge and your server will instantly auto-verify it!
   - Under **Subscribe to bot events**, add:
     - `app_mention`
     - `message.im`
   - Save Changes.

5. **Slash Commands** (Optional):
   - Navigate to **Slash Commands** -> **Create New Command**.
   - Set command to `/mcp-status`.
   - Set Request URL to `https://<your-ngrok-subdomain>.ngrok-free.app/slack/events`.
   - Save.

---

## Connecting External MCP Servers

Through the **Admin Control Center** (served at `http://localhost:8000/`), you can dynamically connect any standard MCP server running locally or globally via NPX or Node.

### Example Connections:

#### 1. GitHub MCP Server
- **Server Name**: `github`
- **Startup Command**: `["npx", "-y", "@modelcontextprotocol/server-github"]`
- *(Note: Ensure `GITHUB_PERSONAL_ACCESS_TOKEN` is set in your environment before running Uvicorn)*

#### 2. Filesystem MCP Server
- **Server Name**: `filesystem`
- **Startup Command**: `["npx", "-y", "@modelcontextprotocol/server-filesystem", "/absolute/path/to/directory"]`

Once connected, the new tools are instantly registered, discovered, and accessible to the OpenAI Agent. The agent will formulate answers based on live queries against those servers.

---

## Deployment Instructions

### Docker
1. Build the Docker image:
   ```bash
   docker build -t slack-mcp-agent ./backend
   ```
2. Run the Docker container:
   ```bash
   docker run -d -p 8000:8000 \
     -e SLACK_BOT_TOKEN="xoxb-..." \
     -e SLACK_SIGNING_SECRET="..." \
     -e OPENAI_API_KEY="sk-..." \
     slack-mcp-agent
   ```

### Render or Railway
This application is designed to be easily deployed to Render or Railway.
1. Connect your Github repository.
2. Select **Python** (or use the included `Dockerfile`).
3. Set the build command to `pip install -r backend/requirements.txt`.
4. Set the start command to `python -m uvicorn backend.app:app --host 0.0.0.0 --port $PORT`.
5. Set environment variables:
   - `SLACK_BOT_TOKEN`
   - `SLACK_SIGNING_SECRET`
   - `OPENAI_API_KEY`
   - `OPENAI_MODEL`
