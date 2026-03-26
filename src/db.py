import asyncpg
import os
from dotenv import load_dotenv

load_dotenv()

_conjure_pool = None
_callcenter_pool = None


async def get_conjure_pool() -> asyncpg.Pool:
    global _conjure_pool
    if _conjure_pool is None:
        _conjure_pool = await asyncpg.create_pool(os.getenv("DATABASE_URL"))
    return _conjure_pool


async def get_callcenter_pool() -> asyncpg.Pool:
    global _callcenter_pool
    if _callcenter_pool is None:
        _callcenter_pool = await asyncpg.create_pool(os.getenv("CALLCENTER_DATABASE_URL"))
    return _callcenter_pool


async def close_pools():
    global _conjure_pool, _callcenter_pool
    if _conjure_pool:
        await _conjure_pool.close()
    if _callcenter_pool:
        await _callcenter_pool.close()
