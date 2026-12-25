"""An MCP client that has never heard of Rushes: it knows the protocol, what the server says when it connects, and what
every answer gives as ``next``. No tool of Rushes is named here, and no order of steps.

It plays an agent program at its simplest: take the recommended step, fill in what is asked with what the person wants,
and hand over to the person where the server says so. ``person`` answers: a wish in plain words, or None when all is well."""

from __future__ import annotations

import json
import os
import re
import sys
from collections.abc import Callable
from pathlib import Path
from typing import Any

import jsonschema

KEEP = os.environ.get("RUSHES_TEST_TRANSCRIPT")  # a file: write down every call and answer


class Lost(AssertionError):
    """The server left the client without a way on."""


class Stranger:
    def __init__(self, session: Any, person: Callable[[str], str | None], *, likes: str = "", most: int = 160) -> None:
        self.session, self.person, self.likes, self.most = session, person, likes, most
        self.log: list[dict] = []
        self.wish: str | None = None
        self.tools: dict[str, dict] = {}

    async def meet(self) -> str:
        """Connect; the tool the server says to start with."""
        hello = await self.session.initialize()
        self.tools = {t.name: t.input_schema for t in (await self.session.list_tools()).tools}
        start = re.search(r"Start with (\w+)", hello.instructions)
        assert start and start.group(1) in self.tools
        return start.group(1)

    async def call(self, tool: str, args: dict) -> dict:
        assert tool in self.tools, f"the server names a tool it does not have: {tool}"
        jsonschema.validate(args, self.tools[tool])
        r = await self.session.call_tool(tool, args)
        env = r.structured_content
        assert json.loads(r.content[0].text) == env and r.is_error == (not env["ok"])
        self.log.append({"tool": tool, "args": args, "env": env, "pictures": sum(c.type == "image" for c in r.content)})
        if KEEP:
            with open(KEEP, "a", encoding="utf-8") as f:
                f.write(json.dumps(self.log[-1]) + "\n")
        if not env.get("next"):
            raise Lost(f"{tool} {args}: no next step in {env}")
        return env

    def choose(self, steps: list[dict]) -> tuple[str, dict] | None:
        """The first step it can take; what the person likes goes before. None: the person was asked and is content."""
        if self.likes:
            steps = sorted(steps, key=lambda s: self.likes not in s.get("why", ""))
        for s in steps:
            if "ask_person" in s:
                if self.wish is None:
                    self.wish = self.person(s["ask_person"])
                    if self.wish is None:
                        return None
                continue
            args = dict(s["args"])
            for name in s.get("fill", []):
                if name == "text" and self.wish:
                    args["text"], self.wish = self.wish, None
                elif name == "note":
                    unseen = "not seen a picture" in s["why"]
                    args["note"] = "I read its decisions and saw no picture of it." if unseen else "I looked at it."
            if set(s.get("fill", [])) <= set(args):
                return s["tool"], args
        raise Lost(f"nothing it can do among {steps}")

    async def go(self, tool: str, args: dict | None = None) -> None:
        """Follow the server until the person is content."""
        then: tuple[str, dict] | None = (tool, args or {})
        while then is not None:
            if len(self.log) >= self.most:
                raise Lost(f"it goes round in a circle: {[(r['tool'], r['args']) for r in self.log[-6:]]}")
            env = await self.call(*then)
            then = self.choose(env["next"])


def connect(root: Path, home: Path, talk: Callable[[Any], Any], *options: str) -> None:
    """Start ``rushes mcp`` on ``root`` with a home of its own and hand the client's session to ``talk``."""
    import anyio
    from mcp import ClientSession
    from mcp.client.stdio import StdioServerParameters, stdio_client

    async def session() -> None:
        env = {**os.environ, "HOME": str(home), "USERPROFILE": str(home)}
        params = StdioServerParameters(
            command=sys.executable, args=["-m", "rushes", "mcp", "--root", str(root), *options], env=env
        )
        async with stdio_client(params) as (read, write), ClientSession(read, write) as s:
            await talk(s)

    anyio.run(session)
