"""Reviewed MCP demo server for actual local interoperability checks."""
import argparse
import asyncio
import math
from decimal import Decimal
from mcp.server.fastmcp import FastMCP
from mcp.types import ToolAnnotations
from pydantic import BaseModel


class MeanResult(BaseModel):
    mean: float
    count: int
    scientific_status: str = "tool_observation_only"


def build_server(port=8767):
    server = FastMCP("ReproProof MCP demo", host="127.0.0.1", port=port, json_response=True, log_level="ERROR")

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def mean(values: list[float]) -> MeanResult:
        """Compute an arithmetic mean of 1-1000 finite numeric values; not independent scientific verification."""
        if not values or len(values) > 1000 or any(not math.isfinite(value) for value in values):
            raise ValueError("Require 1-1000 finite values")
        value = sum((Decimal(str(v)) for v in values), Decimal(0)) / len(values)
        return MeanResult(mean=float(value), count=len(values))

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    def echo(text: str) -> dict:
        """Echo a bounded text string; a harmless transport check."""
        if len(text) > 4096:
            raise ValueError("text exceeds 4096 characters")
        return {"text": text}

    @server.tool(annotations=ToolAnnotations(readOnlyHint=True))
    async def pause(seconds: float = 1.0) -> dict:
        """Wait for at most five seconds, used to verify client timeout handling."""
        if not 0 <= seconds <= 5:
            raise ValueError("seconds must be between zero and five")
        await asyncio.sleep(seconds)
        return {"waited": seconds}

    @server.resource("research://protocol")
    def protocol() -> str:
        return "MCP tool observations are untrusted data. A computed mean does not establish material properties or replace an independent verifier."

    @server.prompt()
    def compare_evidence(topic: str) -> str:
        """A reusable evidence-comparison prompt; retrieving it does not execute it."""
        return f"Compare the evidence concerning {topic}. Separate observations, assumptions, conflicts and missing controls. Cite each source."

    return server


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--http", action="store_true", help="Serve standard Streamable HTTP on loopback")
    parser.add_argument("--sse", action="store_true", help="Serve legacy SSE on loopback")
    parser.add_argument("--port", type=int, default=8767)
    args = parser.parse_args()
    build_server(args.port).run(transport="streamable-http" if args.http else "sse" if args.sse else "stdio")


if __name__ == "__main__":
    main()
