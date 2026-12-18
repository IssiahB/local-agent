"""Example user plugin. Copy to ~/.config/local-agent/plugins/ and restart the agent."""
import httpx

from agent.plugins import tool


@tool(
    description="Get the current weather and today's forecast for a city.",
    params={"city": {"type": "string", "description": "City name, e.g. 'Lusaka'"}},
    permission="auto",   # "auto" | "ask" | "deny"
)
def weather(ctx, city: str) -> str:
    r = httpx.get(f"https://wttr.in/{city}", params={"format": "%l: %C, %t (feels %f), wind %w, rain %p"}, timeout=20)
    return r.text.strip()
