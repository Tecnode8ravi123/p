# quick_check.py
import asyncio
from database import engine

async def main():
    async with engine.begin() as conn:
        await conn.run_sync(lambda c: print("Connected OK to:", c.engine.url))

asyncio.run(main())
