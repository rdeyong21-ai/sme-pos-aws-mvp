import asyncio
import app.models
from app.core.database import Base, engine


async def main() -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
    await engine.dispose()
    print("TABLES_CREATED")


asyncio.run(main())
