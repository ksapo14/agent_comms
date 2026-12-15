import json
from contextlib import asynccontextmanager

import httpx
from mcp import ClientSession
from mcp.client.streamable_http import streamable_http_client


DEFAULT_LOCAL_URL = "http://127.0.0.1:8000/mcp"


class ToolCallError(RuntimeError):
    pass


class Client:
    def __init__(self, session):
        self.session = session

    async def call(self, name, /, **arguments):
        result = await self.session.call_tool(name, arguments)
        chunks = [item.text for item in result.content if item.type == "text"]
        if result.isError:
            raise ToolCallError("\n".join(chunks) or f"{name} failed.")
        if result.structuredContent is not None:
            data = result.structuredContent
            return data["result"] if set(data) == {"result"} else data
        return json.loads(chunks[0]) if len(chunks) == 1 else chunks


@asynccontextmanager
async def connect(url, token):
    if not token:
        raise ValueError("Set AGENT_COMMS_TOKEN to a provisioned credential.")
    async with httpx.AsyncClient(headers={"Authorization": f"Bearer {token}"},
                                 timeout=10, follow_redirects=False,
                                 trust_env=url != DEFAULT_LOCAL_URL) as http:
        async with streamable_http_client(url, http_client=http) as (read, write, _):
            async with ClientSession(read, write) as session:
                await session.initialize()
                yield Client(session)
