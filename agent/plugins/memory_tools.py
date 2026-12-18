"""Long-term memory tools (backed by ~/.local/share/local-agent/memory.md)."""
from . import tool


@tool(
    description="Save a durable fact to long-term memory (owner preferences, project paths, what worked). One line, no secrets.",
    params={"fact": {"type": "string"},
            "category": {"type": "string", "description": "optional tag, e.g. preference, project, howto"}},
    permission="auto",
)
def remember(ctx, fact: str, category: str = "") -> str:
    return ctx.memory.add(fact, category)


@tool(
    description="Search long-term memory by keywords.",
    params={"query": {"type": "string"}},
    permission="auto",
)
def recall(ctx, query: str) -> str:
    hits = ctx.memory.search(query)
    return "\n".join(f"- {h}" for h in hits) or "Nothing in memory matches."


@tool(
    description="Delete memories containing the given text (for wrong or outdated facts).",
    params={"text": {"type": "string"}},
    permission="ask",
)
def forget(ctx, text: str) -> str:
    n = ctx.memory.remove(text)
    return f"Removed {n} memory line(s)."
