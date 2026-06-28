import os
import json
import logging
from openai import AsyncOpenAI
from .mcp_client import MCPClientManager

logger = logging.getLogger("agent")

class SlackAIAgent:
    """AI Agent that connects OpenAI chat completions with MCP tools and conversation memory."""
    def __init__(self, mcp_manager: MCPClientManager):
        self.mcp_manager = mcp_manager
        # Initialize AsyncOpenAI client. It reads OPENAI_API_KEY from environment.
        self.client = AsyncOpenAI(api_key=os.environ.get("OPENAI_API_KEY", "mock-key"))
        self.model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        
        # Thread memory dictionary: thread_ts -> list of messages
        self.conversations: dict[str, list[dict]] = {}

    def _get_system_prompt(self) -> str:
        return (
            "You are a helpful, enterprise-grade operations AI Assistant inside Slack.\n"
            "You can execute actions on external systems (GitHub, Notion, Jira, Postgres, etc.) using your MCP tools.\n"
            "Guidelines:\n"
            "- Explain your actions clearly but keep replies professional and readable in Slack.\n"
            "- Use Slack markdown: bold (*text*), italic (_text_), bullet lists, or code blocks (```code```) for JSON/data.\n"
            "- Always invoke the appropriate tool if the user asks you to perform a task. If a tool fails, report the error.\n"
            "- If you need clarification on a tool's parameters, ask the user in your response."
        )

    async def get_response(self, user_message: str, thread_id: str) -> str:
        # Load or initialize conversation history for the thread
        if thread_id not in self.conversations:
            self.conversations[thread_id] = [
                {"role": "system", "content": self._get_system_prompt()}
            ]
            
        history = self.conversations[thread_id]
        history.append({"role": "user", "content": user_message})

        # Fetch available MCP tools
        mcp_tools = await self.mcp_manager.get_all_tools()
        
        # Convert MCP tools to OpenAI function specifications
        openai_tools = []
        for tool in mcp_tools:
            openai_tools.append({
                "type": "function",
                "function": {
                    "name": tool["name"],
                    "description": tool.get("description", ""),
                    "parameters": tool.get("inputSchema", {
                        "type": "object",
                        "properties": {}
                    })
                }
            })

        # Limit conversation history length (e.g. keep last 20 messages + system prompt)
        if len(history) > 21:
            history = [history[0]] + history[-20:]
            self.conversations[thread_id] = history

        try:
            # First LLM call
            params = {
                "model": self.model,
                "messages": history,
            }
            if openai_tools:
                params["tools"] = openai_tools
                params["tool_choice"] = "auto"

            response = await self.client.chat.completions.create(**params)
            response_message = response.choices[0].message
            
            # If the LLM did not request a tool, return the text directly
            if not response_message.tool_calls:
                answer = response_message.content or "I'm not sure how to respond to that."
                history.append({"role": "assistant", "content": answer})
                return answer

            # If tool calls are requested, loop and execute them
            history.append(response_message)
            tool_calls = response_message.tool_calls
            
            for tool_call in tool_calls:
                func_name = tool_call.function.name
                func_args_str = tool_call.function.arguments
                
                try:
                    func_args = json.loads(func_args_str)
                except Exception as e:
                    logger.error(f"Failed to parse tool arguments: {func_args_str}. Error: {e}")
                    func_args = {}

                logger.info(f"Agent calling tool '{func_name}' with args: {func_args}")
                
                # Execute tool using MCP Client Manager
                tool_result = await self.mcp_manager.call_tool(func_name, func_args)
                
                # Format result text
                content_list = tool_result.get("content", [])
                result_text = ""
                for item in content_list:
                    if item.get("type") == "text":
                        result_text += item.get("text", "")
                
                if not result_text:
                    result_text = "Tool executed, but returned no text content."
                    
                # Append tool response to history
                history.append({
                    "role": "tool",
                    "tool_call_id": tool_call.id,
                    "name": func_name,
                    "content": result_text
                })

            # Call LLM again with tool execution results
            second_response = await self.client.chat.completions.create(
                model=self.model,
                messages=history
            )
            
            final_answer = second_response.choices[0].message.content or "Task completed, but I have no further details."
            history.append({"role": "assistant", "content": final_answer})
            return final_answer

        except Exception as e:
            logger.error(f"Error in agent processing: {e}")
            # If API key is mock/invalid, return a helpful fallback message using mock tool results directly
            if "mock-key" in str(e) or "api_key" in str(e) or "401" in str(e):
                return self._generate_fallback_mock_response(user_message)
            return f"Sorry, I encountered an error while processing your request: {str(e)}"

    def _generate_fallback_mock_response(self, query: str) -> str:
        """Fallback mock generator for testing the agent when no OpenAI API key is provided."""
        query_lower = query.lower()
        if "github" in query_lower or "pull request" in query_lower:
            return (
                "*Here are your open GitHub Pull Requests* (Mock Mode):\n"
                "- [#101] *feat: Add gesture smoothing to webcam controls* by `dev-user` (Open)\n"
                "- [#102] *fix: Solve audio routing issue on Safari* by `sound-eng` (Open)"
            )
        elif "notion" in query_lower or "onboarding" in query_lower:
            return (
                "*Notion Document Search Results* (Mock Mode):\n"
                "- *Onboarding Guide 2026* (<https://notion.so/onboarding-2026|Link>)\n"
                "  _\"...to set up Gesture Arena developer credentials, refer to our webcam config guidelines...\"_\n"
                "- *Slack Integration Schema* (<https://notion.so/slack-schema|Link>)"
            )
        elif "jira" in query_lower or "ticket" in query_lower:
            return (
                "Created Jira ticket *PROJ-452* (Mock Mode):\n"
                "*Summary*: Create WebGL benchmark tests\n"
                "Link: <https://jira.company.com/browse/PROJ-452>"
            )
        elif "postgres" in query_lower or "db" in query_lower or "query" in query_lower or "active users" in query_lower:
            return (
                "*Database Metrics Query Results* (Mock Mode):\n"
                "```\n"
                "[\n"
                "  {\"metric_name\": \"daily_active_users\", \"value\": 2450},\n"
                "  {\"metric_name\": \"active_connections\", \"value\": 34}\n"
                "]\n"
                "```"
            )
        elif "summarize" in query_lower or "activity" in query_lower:
            return (
                "*Team Activity Summary* (Mock Mode):\n"
                "1. *GitHub*: 2 open pull requests regarding gesture controls and audio fixes.\n"
                "2. *Notion*: Updated Onboarding Guide 2026.\n"
                "3. *Jira*: Ticket PROJ-452 created for WebGL benchmarking."
            )
        return (
            f"Hello! I received your query: \"{query}\".\n"
            "I'm currently running in *Mock/Testing Mode*. If you configure a valid `OPENAI_API_KEY` "
            "in the environment, I will call GPT and execute tools dynamically!"
        )
