import os
import time
import logging
from fastapi import FastAPI, Request, BackgroundTasks
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import HTMLResponse
from pydantic import BaseModel
from typing import List

from .mcp_client import MCPClientManager
from .agent import SlackAIAgent
from .slack_handler import slack_handler, init_slack_agent

# Configure logging
logging.basicConfig(level=logging.INFO)
logger = logging.getLogger("fastapi_app")

app = FastAPI(title="Slack MCP AI Agent Backend", version="1.0.0")

# CORS middleware for Admin Dashboard
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"], # In production, restrict to dashboard origin
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

# Shared memory log storage for dashboard
request_logs = []
usage_metrics = {
    "total_queries": 0,
    "successful_tool_calls": 0,
    "active_conversations": 0,
    "start_time": time.time()
}

# Initialize Managers
mcp_manager = MCPClientManager()
mcp_manager.on_tool_call_callback = log_tool_execution
agent = SlackAIAgent(mcp_manager)

# Request Models
class MCPServerConnectRequest(BaseModel):
    name: str
    command: List[str]

@app.on_event("startup")
async def startup_event():
    # Inject Agent into Slack handler
    init_slack_agent(agent)
    
    # Check if there are pre-configured MCP servers to load on startup
    # Example: MCP_SERVER_CONFIG = "github:npx -y @modelcontextprotocol/server-github,filesystem:npx -y @modelcontextprotocol/server-filesystem"
    config_env = os.environ.get("MCP_SERVERS_STARTUP", "")
    if config_env:
        try:
            # Parse configurations
            # E.g. github:npx;-y;@modelcontextprotocol/server-github
            server_definitions = config_env.split(",")
            for definition in server_definitions:
                parts = definition.split(":")
                if len(parts) >= 2:
                    name = parts[0]
                    cmd = parts[1].split(";")
                    # Run in background to not block startup
                    logger.info(f"Scheduling startup connection to MCP Server '{name}'")
                    await mcp_manager.add_server(name, cmd)
        except Exception as e:
            logger.error(f"Failed to parse startup MCP config: {e}")

@app.on_event("shutdown")
async def shutdown_event():
    logger.info("Stopping all MCP server subprocesses...")
    await mcp_manager.close_all()

@app.post("/slack/events")
async def slack_events_endpoint(request: Request):
    """Bridge endpoint routing requests directly to Slack Bolt Handler."""
    # Capture event logs for dashboard
    body_bytes = await request.body()
    body_str = body_bytes.decode("utf-8")
    
    try:
        import json
        event_data = json.loads(body_str)
        # Check if it's a Slack URL verification challenge
        if event_data.get("type") == "url_verification":
            return {"challenge": event_data.get("challenge")}
            
        # Log Slack activities
        if "event" in event_data:
            evt = event_data["event"]
            log_entry = {
                "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
                "type": f"slack_{evt.get('type')}",
                "detail": f"User {evt.get('user')} sent: '{evt.get('text')[:40]}...'" if evt.get('text') else "Event triggered",
                "status": "received"
            }
            request_logs.append(log_entry)
            usage_metrics["total_queries"] += 1
    except Exception:
        pass

    # Pass request to Bolt handler
    return await slack_handler.handle(request)

@app.get("/", response_class=HTMLResponse)
async def serve_dashboard():
    """Serves the Admin Dashboard HTML page."""
    paths = [
        "dashboard/index.html",
        "backend/../dashboard/index.html",
        "../dashboard/index.html",
        "slack-ai-agent/dashboard/index.html"
    ]
    for p in paths:
        if os.path.exists(p):
            try:
                with open(p, "r", encoding="utf-8") as f:
                    return f.read()
            except Exception:
                pass
    return "<h1>Admin Control Center Dashboard</h1><p>Dashboard file index.html not found.</p>"

@app.get("/health")
def health_check():
    return {
        "status": "healthy",
        "uptime_seconds": int(time.time() - usage_metrics["start_time"])
    }

# --- ADMIN API ENDPOINTS ---

@app.get("/api/mcp/status")
async def get_mcp_status():
    """Retrieve all connected MCP servers and their available tools."""
    servers_status = []
    for name, proc in mcp_manager.servers.items():
        servers_status.append({
            "name": name,
            "command": proc.command,
            "initialized": proc.initialized,
            "tool_count": len(proc.tools)
        })
        
    all_tools = await mcp_manager.get_all_tools()
    
    return {
        "connected_servers": servers_status,
        "total_tools": len(all_tools),
        "tools": all_tools,
        "mock_mode": len(mcp_manager.servers) == 0
    }

@app.post("/api/mcp/connect")
async def connect_mcp_server(payload: MCPServerConnectRequest):
    """Dynamically connect a new MCP server process."""
    success = await mcp_manager.add_server(payload.name, payload.command)
    
    log_entry = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "type": "mcp_connect",
        "detail": f"Server '{payload.name}' connection request",
        "status": "success" if success else "failed"
    }
    request_logs.append(log_entry)
    
    if success:
        return {"status": "success", "message": f"Server '{payload.name}' connected successfully."}
    else:
        return {"status": "failed", "message": f"Server '{payload.name}' failed to initialize."}

@app.get("/api/mcp/logs")
def get_logs():
    """Return recent logs of activities and tool executions."""
    # Keep last 50 logs
    return request_logs[-50:]

@app.get("/api/agent/usage")
def get_usage():
    """Get AI Agent performance and usage metrics."""
    # Count conversations
    usage_metrics["active_conversations"] = len(agent.conversations)
    return {
        **usage_metrics,
        "uptime": int(time.time() - usage_metrics["start_time"]),
        "model": agent.model
    }

# Helper to log tool execution from client
def log_tool_execution(tool_name: str, args: dict, is_error: bool):
    log_entry = {
        "timestamp": time.strftime("%Y-%m-%d %H:%M:%S"),
        "type": "tool_execution",
        "detail": f"Tool '{tool_name}' called with args: {str(args)[:60]}...",
        "status": "failed" if is_error else "success"
    }
    request_logs.append(log_entry)
    if not is_error:
        usage_metrics["successful_tool_calls"] += 1
