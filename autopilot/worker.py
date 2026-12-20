import asyncio
import logging
import sqlite3
import time
from uuid import uuid4

from autopilot.db import DB
from autopilot.provider import create_provider
from autopilot.service import Service
from autopilot.settings import Settings


async def run():
    settings = Settings.from_env()
    db = DB(settings.db)
    db.initialize(settings.seed())
    provider = create_provider(settings)
    service = Service(settings, db, provider)
    owner = uuid4().hex
    next_purge = 0.0
    try:
        while True:
            try:
                now = asyncio.get_running_loop().time()
                if now >= next_purge:
                    with db.conn(True) as conn:
                        db.purge(conn, time.time())
                    next_purge = now + 60.0
                worked = await service.work_once(owner)
            except sqlite3.Error:
                logging.exception("Database temporarily unavailable")
                worked = False
            if not worked:
                await asyncio.sleep(0.5)
    finally:
        await provider.close()


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    try:
        asyncio.run(run())
    except KeyboardInterrupt:
        pass
