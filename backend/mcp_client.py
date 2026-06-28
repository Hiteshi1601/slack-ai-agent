import asyncio
import json
import logging
import sys

logger = logging.getLogger("mcp_client")
logging.basicConfig(level=logging.INFO)

class MCPServerProcess:
    """Manages connection to an MCP server via stdio subprocess."""
    def __init__(self, name: str, command: list[str]):
        self.name = name
        self.command = command
        self.process: asyncio.subprocess.Process | None = None
        self.read_task: asyncio.Task | None = None
        self.pending_requests: dict[int, asyncio.Future] = {}
        self.next_id = 1
        self.tools = []
        self.initialized = False

    async def start(self):
        try:
            logger.info(f"Starting MCP server '{self.name}' with command: {self.command}")
            # Under Windows, create_subprocess_exec needs special care or shell=True if executing npm/npx
            cmd_str = " ".join(self.command) if sys.platform == "win32" else self.command
            
            if sys.platform == "win32":
                self.process = await asyncio.create_subprocess_shell(
                    cmd_str,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
            else:
                self.process = await asyncio.create_subprocess_exec(
                    *self.command,
                    stdin=asyncio.subprocess.PIPE,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE
                )
                
            self.read_task = asyncio.create_task(self._read_loop())
            self.read_stderr_task = asyncio.create_task(self._read_stderr_loop())
            
            # Perform MCP Handshake
            await self._initialize()
            logger.info(f"MCP server '{self.name}' initialized successfully.")
            return True
        except Exception as e:
            logger.error(f"Failed to start MCP server '{self.name}': {e}")
            return False

    async def _send_request(self, method: str, params: dict) -> dict:
        if not self.process or not self.process.stdin:
            raise RuntimeError(f"Server '{self.name}' is not running.")
        
        req_id = self.next_id
        self.next_id += 1
        
        request = {
            "jsonrpc": "2.0",
            "id": req_id,
            "method": method,
            "params": params
        }
        
        future = asyncio.get_running_loop().create_future()
        self.pending_requests[req_id] = future
        
        req_bytes = (json.dumps(request) + "\n").encode("utf-8")
        self.process.stdin.write(req_bytes)
        await self.process.stdin.drain()
        
        try:
            return await asyncio.wait_for(future, timeout=10.0)
        except asyncio.TimeoutError:
            self.pending_requests.pop(req_id, None)
            raise TimeoutError(f"Request {req_id} to '{self.name}' timed out.")

    async def _send_notification(self, method: str, params: dict = None):
        if not self.process or not self.process.stdin:
            return
        
        notification = {
            "jsonrpc": "2.0",
            "method": method
        }
        if params is not None:
            notification["params"] = params
            
        req_bytes = (json.dumps(notification) + "\n").encode("utf-8")
        self.process.stdin.write(req_bytes)
        await self.process.stdin.drain()

    async def _initialize(self):
        init_params = {
            "protocolVersion": "2024-11-05",
            "capabilities": {},
            "clientInfo": {
                "name": "slack-ai-agent",
                "version": "1.0.0"
            }
        }
        response = await self._send_request("initialize", init_params)
        await self._send_notification("notifications/initialized")
        self.initialized = True
        await self.refresh_tools()

    async def refresh_tools(self):
        try:
            response = await self._send_request("tools/list", {})
            self.tools = response.get("result", {}).get("tools", [])
            logger.info(f"Loaded {len(self.tools)} tools from server '{self.name}'.")
        except Exception as e:
            logger.error(f"Failed to load tools from '{self.name}': {e}")
            self.tools = []

    async def call_tool(self, name: str, arguments: dict) -> dict:
        try:
            response = await self._send_request("tools/call", {
                "name": name,
                "arguments": arguments
            })
            return response.get("result", {
                "content": [{"type": "text", "text": "No response returned from tool."}],
                "isError": True
            })
        except Exception as e:
            logger.error(f"Error calling tool '{name}' on '{self.name}': {e}")
            return {
                "content": [{"type": "text", "text": f"Error: {str(e)}"}],
                "isError": True
            }

    async def _read_loop(self):
        try:
            while self.process and self.process.stdout:
                line = await self.process.stdout.readline()
                if not line:
                    break
                try:
                    message = json.loads(line.decode("utf-8").strip())
                    msg_id = message.get("id")
                    if msg_id is not None and msg_id in self.pending_requests:
                        future = self.pending_requests.pop(msg_id)
                        if "error" in message:
                            future.set_exception(RuntimeError(message["error"]))
                        else:
                            future.set_result(message)
                except Exception as e:
                    logger.error(f"Failed to parse stdout line from '{self.name}': {e}")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"Error in read loop for '{self.name}': {e}")

    async def _read_stderr_loop(self):
        try:
            while self.process and self.process.stderr:
                line = await self.process.stderr.readline()
                if not line:
                    break
                logger.warning(f"[{self.name} stderr] {line.decode('utf-8').strip()}")
        except asyncio.CancelledError:
            pass
        except Exception as e:
            logger.error(f"Error in stderr loop for '{self.name}': {e}")

    async def stop(self):
        if self.read_task:
            self.read_task.cancel()
        if self.process:
            try:
                self.process.terminate()
                await self.process.wait()
            except Exception as e:
                logger.error(f"Error terminating process for '{self.name}': {e}")
            self.process = None
        logger.info(f"MCP server '{self.name}' stopped.")


class MCPClientManager:
    """Manages connections to multiple MCP servers and aggregates their tools."""
    def __init__(self):
        self.servers: dict[str, MCPServerProcess] = {}
        self.on_tool_call_callback = None
        self.mock_tools = [
            {
                "name": "github_list_pull_requests",
                "description": "List open GitHub pull requests for the repository.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "repository": {"type": "string", "description": "Owner/Repo name (e.g. 'openai/openai-python')"},
                        "state": {"type": "string", "enum": ["open", "closed", "all"], "default": "open"}
                    },
                    "required": ["repository"]
                }
            },
            {
                "name": "notion_search_documents",
                "description": "Search Notion documents and onboarding guides for key terms.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "Search keyword or title"}
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "jira_create_ticket",
                "description": "Create a new Jira issue ticket.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "project": {"type": "string", "description": "Jira project key (e.g., 'PROJ')"},
                        "summary": {"type": "string", "description": "Summary of the issue"},
                        "description": {"type": "string", "description": "Detailed description of the ticket"},
                        "issue_type": {"type": "string", "enum": ["Bug", "Task", "Story", "Epic"], "default": "Task"}
                    },
                    "required": ["project", "summary"]
                }
            },
            {
                "name": "postgres_run_query",
                "description": "Run a read-only SQL query on the PostgreSQL database to retrieve metrics.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "query": {"type": "string", "description": "SQL SELECT query to execute"}
                    },
                    "required": ["query"]
                }
            },
            {
                "name": "filesystem_read_file",
                "description": "Read file contents from the local filesystem.",
                "inputSchema": {
                    "type": "object",
                    "properties": {
                        "path": {"type": "string", "description": "Path to the file"}
                    },
                    "required": ["path"]
                }
            }
        ]

    async def add_server(self, name: str, command: list[str]) -> bool:
        server = MCPServerProcess(name, command)
        success = await server.start()
        if success:
            self.servers[name] = server
            return True
        return False

    async def get_all_tools(self) -> list[dict]:
        tools = []
        for server in self.servers.values():
            for tool in server.tools:
                tool_copy = tool.copy()
                tool_copy["name"] = f"{server.name}_{tool['name']}"
                tools.append(tool_copy)
                
        if not tools:
            return self.mock_tools
            
        return tools

    async def call_tool(self, tool_name: str, arguments: dict) -> dict:
        result = None
        for server_name, server in self.servers.items():
            prefix = f"{server_name}_"
            if tool_name.startswith(prefix):
                actual_name = tool_name[len(prefix):]
                result = await server.call_tool(actual_name, arguments)
                break
                
        if result is None:
            result = await self._call_mock_tool(tool_name, arguments)
            
        if self.on_tool_call_callback:
            self.on_tool_call_callback(tool_name, arguments, result.get("isError", False))
            
        return result

    async def _call_mock_tool(self, tool_name: str, arguments: dict) -> dict:
        logger.info(f"Running mock tool '{tool_name}' with arguments: {arguments}")
        await asyncio.sleep(0.5)
        
        if tool_name == "github_list_pull_requests":
            repo = arguments.get("repository", "owner/repo")
            return {
                "content": [{
                    "type": "text",
                    "text": json.dumps([
                        {"number": 101, "title": "feat: Add gesture smoothing to webcam controls", "author": "dev-user", "state": "open", "created_at": "2026-06-20"},
                        {"number": 102, "title": "fix: Solve audio routing issue on Safari", "author": "sound-eng", "state": "open", "created_at": "2026-06-21"}
                    ], indent=2)
                }],
                "isError": False
            }
            
        elif tool_name == "notion_search_documents":
            query = arguments.get("query", "")
            return {
                "content": [{
                    "type": "text",
                    "text": json.dumps({
                        "results": [
                            {"title": "Onboarding Guide 2026", "url": "https://notion.so/onboarding-2026", "relevance": "high", "snippet": "...to set up Gesture Arena developer credentials, refer to our webcam config guidelines..."},
                            {"title": "Slack Integration Schema", "url": "https://notion.so/slack-schema", "relevance": "medium"}
                        ]
                    }, indent=2)
                }],
                "isError": False
            }
            
        elif tool_name == "jira_create_ticket":
            proj = arguments.get("project")
            summary = arguments.get("summary")
            issue_type = arguments.get("issue_type", "Task")
            return {
                "content": [{
                    "type": "text",
                    "text": f"Successfully created Jira ticket {proj}-452: [{issue_type}] {summary}. Link: https://jira.company.com/browse/{proj}-452"
                }],
                "isError": False
            }
            
        elif tool_name == "postgres_run_query":
            q = arguments.get("query", "").lower()
            if "count" in q or "metric" in q or "activity" in q:
                data = [{"metric_name": "daily_active_users", "value": 2450}, {"metric_name": "active_connections", "value": 34}]
            else:
                data = [{"id": 1, "username": "admin", "role": "superuser"}, {"id": 2, "username": "slack_agent", "role": "bot"}]
            return {
                "content": [{
                    "type": "text",
                    "text": json.dumps(data, indent=2)
                }],
                "isError": False
            }
            
        elif tool_name == "filesystem_read_file":
            path = arguments.get("path")
            return {
                "content": [{
                    "type": "text",
                    "text": f"=== Content of file {path} ===\nDEBUG=True\nPORT=8000\nSLACK_SIGNING_SECRET=mock_secret\n"
                }],
                "isError": False
            }
            
        return {
            "content": [{"type": "text", "text": f"Error: Tool '{tool_name}' not found."}],
            "isError": True
        }

    async def close_all(self):
        for server in list(self.servers.values()):
            await server.stop()
        self.servers.clear()
