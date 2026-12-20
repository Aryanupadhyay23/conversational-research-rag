import asyncio
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from backend.config import get_llm
from backend.database import get_checkpointer
from backend.tools.tools import search_tavily_async


async def main():
    model = get_llm()
    response = await model.ainvoke("Reply with exactly LIVE_OK")
    print("llm=", getattr(response, "content", response))
    docs = await search_tavily_async("OpenAI official", max_results=1, fallback=False)
    print("web=", len(docs))
    checkpointer = get_checkpointer()
    print("redis=", type(checkpointer).__name__)


if __name__ == "__main__":
    asyncio.run(main())
