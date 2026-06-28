import os
import logging
from slack_bolt.async_app import AsyncApp
from slack_bolt.adapter.fastapi.async_handler import AsyncSlackRequestHandler
from .agent import SlackAIAgent

logger = logging.getLogger("slack_handler")

# Initialize the Slack AsyncApp.
# It reads SLACK_BOT_TOKEN and SLACK_SIGNING_SECRET from environment by default.
slack_app = AsyncApp(
    token=os.environ.get("SLACK_BOT_TOKEN", "xoxb-mock-token"),
    signing_secret=os.environ.get("SLACK_SIGNING_SECRET", "mock-signing-secret"),
    # If SLACK_BOT_TOKEN is not valid, disable token verification on start for testing
    raise_error_for_starting_without_token_or_secret=False
)

# Reference to the AI Agent. Will be injected on FastAPI app startup.
_agent: SlackAIAgent | None = None

def init_slack_agent(agent: SlackAIAgent):
    global _agent
    _agent = agent
    logger.info("Slack Bolt app connected to AI Agent.")

# Request handler for FastAPI
slack_handler = AsyncSlackRequestHandler(slack_app)

@slack_app.event("app_mention")
async def handle_app_mentions(event, say):
    """Handles messages where the bot is explicitly @mentioned."""
    user_id = event.get("user")
    text = event.get("text")
    channel = event.get("channel")
    # Use thread_ts if already in a thread, or fallback to the event ts to start a thread
    thread_ts = event.get("thread_ts") or event.get("ts")

    logger.info(f"Received app mention from {user_id} in channel {channel}: {text}")

    # Remove the mention token from text (e.g. <@U123456> show pull requests -> show pull requests)
    clean_text = text
    if f"<@" in text:
        # Simple clean: split and remove the first word if it starts with <@
        parts = text.split()
        if parts and parts[0].startswith("<@"):
            clean_text = " ".join(parts[1:])

    if not _agent:
        await say(
            text="AI Agent is initializing, please try again shortly.",
            thread_ts=thread_ts
        )
        return

    try:
        # Show typing indicator / temporary acknowledgment message if needed,
        # but here we reply directly.
        response = await _agent.get_response(clean_text, thread_ts)
        await say(text=response, thread_ts=thread_ts)
    except Exception as e:
        logger.error(f"Error handling app mention: {e}")
        await say(
            text=f"Sorry, I ran into an issue handling that: {str(e)}",
            thread_ts=thread_ts
        )

@slack_app.event("message")
async def handle_message_events(event, say):
    """Handles direct messages (DMs) to the bot."""
    channel_type = event.get("channel_type")
    user_id = event.get("user")
    text = event.get("text")
    channel = event.get("channel")
    thread_ts = event.get("thread_ts") or event.get("ts")

    # Only respond to DMs (direct messages), and ignore bot's own messages to avoid loops
    if channel_type != "im" or event.get("bot_id"):
        return

    logger.info(f"Received DM from {user_id}: {text}")

    if not _agent:
        await say(text="AI Agent is initializing, please try again shortly.", thread_ts=thread_ts)
        return

    try:
        response = await _agent.get_response(text, thread_ts)
        await say(text=response, thread_ts=thread_ts)
    except Exception as e:
        logger.error(f"Error handling DM message: {e}")
        await say(
            text=f"Sorry, I ran into an issue: {str(e)}",
            thread_ts=thread_ts
        )

@slack_app.command("/mcp-status")
async def handle_status_command(ack, respond, command):
    """Slash command to check health of MCP servers and connection status."""
    await ack()
    logger.info(f"Slash command /mcp-status triggered by {command.get('user_id')}")
    
    if not _agent or not _agent.mcp_manager:
        await respond("AI Agent is not initialized.")
        return

    servers = _agent.mcp_manager.servers
    tools = await _agent.mcp_manager.get_all_tools()
    
    status_text = "*MCP System Status Dashboard*\n"
    if not servers:
        status_text += "• Connected Servers: _None (Running in Mock Fallback Mode)_\n"
    else:
        status_text += f"• Connected Servers: *{len(servers)}*\n"
        for name, proc in servers.items():
            status_text += f"  - `{name}`: {'🟢 Connected' if proc.initialized else '🔴 Initializing/Failed'}\n"
            
    status_text += f"• Registered Tools: *{len(tools)}* available for agent use.\n"
    await respond(status_text)
