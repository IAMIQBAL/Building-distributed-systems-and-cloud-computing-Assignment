import asyncio
import os
import logging
import random
import secrets
from collections import OrderedDict

import aiohttp
import psycopg
from dotenv import load_dotenv
from psycopg.errors import DuplicateTable, SerializationFailure, UniqueViolation
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from aiohttp import web

load_dotenv()

logger = logging.getLogger(__name__)
MIN_INTEGER = -(2**31)
MAX_INTEGER = 2**31 - 1
SUBMIT_TIMEOUT = 10
CACHE_SIZE = 16_384
MAX_PENDING = 512
BATCH_SIZE = 32
BATCH_DELAY = 0.002
FORWARD_BATCH_SIZE = 64
FORWARD_BATCH_DELAY = 0.001
SHARD_WIDTH = 64

SUBMIT = """
WITH checked AS MATERIALIZED (
    SELECT n,
           EXISTS (SELECT 1 FROM public.numbers WHERE vals = n) AS duplicate,
           EXISTS (SELECT 1 FROM public.numbers WHERE vals = n::bigint + 1) AS successor
    FROM unnest(%s::integer[]) AS input(n)
),
inserted AS (
    INSERT INTO public.numbers (vals)
    SELECT n FROM checked WHERE NOT duplicate AND NOT successor ORDER BY n
    ON CONFLICT (vals) DO NOTHING
    RETURNING vals
)
SELECT checked.n, CASE
    WHEN inserted.vals IS NOT NULL THEN 'inserted'
    WHEN checked.duplicate THEN 'duplicate'
    WHEN checked.successor THEN 'successor'
    ELSE 'duplicate'
END
FROM checked LEFT JOIN inserted ON inserted.vals = checked.n
"""


async def configure_connection(conn):
    await conn.execute("SET SESSION CHARACTERISTICS AS TRANSACTION ISOLATION LEVEL SERIALIZABLE")


class NumberRequests:
    def __init__(self, pool, http, peers, index, token):
        self.pool = pool
        self.http = http
        self.peers = peers
        self.index = index
        self.token = token
        self.completed = OrderedDict()
        self.inflight = {}
        self.writes = asyncio.Queue(maxsize=MAX_PENDING)
        self.forward_queues = {i: asyncio.Queue(maxsize=MAX_PENDING)
                               for i in range(len(peers)) if i != index}
        self.pending = 0
        self.database_attempts = 0
        self.forwarded = 0
        self.peer_batches = 0
        self.cache_hits = 0
        self.joined = 0

    def owner(self, number):
        return number // SHARD_WIDTH % len(self.peers)

    async def submit(self, number, internal=False):
        cached = self.completed.get(number)
        if cached is not None:
            self.cache_hits += 1
            self.completed.move_to_end(number)
            return cached

        if self.pending >= MAX_PENDING:
            return "busy"

        self.pending += 1
        try:
            task = self.inflight.get(number)
            leader = task is None
            if leader:
                task = asyncio.create_task(self.complete(number, internal))
                self.inflight[number] = task
            else:
                self.joined += 1

            outcome = await asyncio.shield(task)
            if outcome == "inserted" and not leader:
                return "duplicate"
            return outcome
        finally:
            self.pending -= 1

    async def complete(self, number, internal):
        try:
            if self.peers and not internal and self.owner(number) != self.index:
                result = await self.forward(number)
            else:
                result = await self.store(number)

            if result in ("inserted", "duplicate", "successor"):
                self.completed[number] = "duplicate" if result == "inserted" else result
                if len(self.completed) > CACHE_SIZE:
                    self.completed.popitem(last=False)
            return result
        finally:
            self.inflight.pop(number)

    async def forward(self, number):
        reply = asyncio.get_running_loop().create_future()
        queue = self.forward_queues[self.owner(number)]
        try:
            queue.put_nowait((number, reply))
        except asyncio.QueueFull:
            return "busy"
        self.forwarded += 1
        return await reply

    async def forward_batches(self, index):
        queue = self.forward_queues[index]
        while True:
            batch = [await queue.get()]
            try:
                if queue.qsize() < FORWARD_BATCH_SIZE - 1:
                    await asyncio.sleep(FORWARD_BATCH_DELAY)
                while len(batch) < FORWARD_BATCH_SIZE and not queue.empty():
                    batch.append(queue.get_nowait())
                outcomes = await self.send_batch(index, [number for number, _ in batch])
                for (_, reply), outcome in zip(batch, outcomes):
                    if not reply.done():
                        reply.set_result(outcome)
            finally:
                for _, reply in batch:
                    if not reply.done():
                        reply.cancel()

    async def send_batch(self, index, numbers):
        self.peer_batches += 1
        try:
            async with self.http.post(
                f"{self.peers[index]}/internal/increment-batch",
                json={"numbers": numbers},
                headers={"X-Ach2-Peer": self.token},
            ) as response:
                if response.status != 200:
                    return ["error"] * len(numbers)
                outcomes = (await response.json())["outcomes"]
                if len(outcomes) == len(numbers):
                    return outcomes
                return ["error"] * len(numbers)
        except (aiohttp.ClientError, TimeoutError):
            return ["busy"] * len(numbers)
        except (ValueError, KeyError, TypeError):
            return ["error"] * len(numbers)

    async def store(self, number):
        reply = asyncio.get_running_loop().create_future()
        try:
            self.writes.put_nowait((number, reply))
        except asyncio.QueueFull:
            return "busy"
        return await reply

    async def write_batches(self):
        while True:
            batch = [await self.writes.get()]
            try:
                if self.writes.qsize() < BATCH_SIZE - 1:
                    await asyncio.sleep(BATCH_DELAY)
                while len(batch) < BATCH_SIZE and not self.writes.empty():
                    batch.append(self.writes.get_nowait())
                outcomes = await self.write_batch([number for number, _ in batch])
                for number, reply in batch:
                    if not reply.done():
                        reply.set_result(outcomes[number])
            finally:
                for _, reply in batch:
                    if not reply.done():
                        reply.cancel()

    async def write_batch(self, numbers):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + SUBMIT_TIMEOUT
        while (remaining := deadline - loop.time()) > 0:
            try:
                async with self.pool.connection(timeout=remaining) as conn:
                    self.database_attempts += 1
                    cursor = await conn.execute(SUBMIT, (numbers,))
                    return dict(await cursor.fetchall())
            except SerializationFailure:
                await asyncio.sleep(random.uniform(0.001, 0.008))
            except PoolTimeout:
                break
            except psycopg.Error:
                logger.exception("PostgreSQL operation failed")
                return dict.fromkeys(numbers, "error")
        return dict.fromkeys(numbers, "busy")


async def database_lifespan(app):
    peers = os.environ.get("ACH2_PEERS", "").split()
    index = int(os.environ.get("ACH2_REPLICA_INDEX", "0"))
    token = os.environ.get("ACH2_PEER_TOKEN", "")
    if peers and (not token or not 0 <= index < len(peers)):
        raise ValueError("Replica routing requires a valid replica index and peer token")

    async with AsyncConnectionPool(
        os.environ["DB_URL"],
        open=False,
        min_size=1,
        max_size=1,
        configure=configure_connection,
        kwargs={"autocommit": True, "connect_timeout": 5},
    ) as pool, aiohttp.ClientSession(
        timeout=aiohttp.ClientTimeout(total=SUBMIT_TIMEOUT + 2),
    ) as http:
        async with pool.connection() as conn:
            try:
                await conn.execute("CREATE TABLE IF NOT EXISTS public.numbers (vals INTEGER PRIMARY KEY)")
            except (DuplicateTable, UniqueViolation):
                await conn.execute("SELECT 1 FROM public.numbers LIMIT 1")

        requests = NumberRequests(pool, http, peers, index, token)
        app[NUMBER_REQUESTS] = requests
        workers = [asyncio.create_task(requests.write_batches())]
        workers.extend(asyncio.create_task(requests.forward_batches(i)) for i in requests.forward_queues)
        try:
            yield
        finally:
            for worker in workers:
                worker.cancel()
            await asyncio.gather(*workers, return_exceptions=True)


NUMBER_REQUESTS = web.AppKey("number_requests", NumberRequests)


async def request_number(request):
    content_type = request.content_type
    if not (content_type == "application/json" or content_type.startswith("application/") and content_type.endswith("+json")):
        return None
    try:
        data = await request.json()
    except (ValueError, UnicodeError):
        return None
    number = data.get("number") if isinstance(data, dict) else None
    if type(number) is int and MIN_INTEGER <= number <= MAX_INTEGER:
        return number
    return None


def authenticated_peer(request):
    numbers = request.app[NUMBER_REQUESTS]
    token = request.headers.get("X-Ach2-Peer", "").encode()
    if not numbers.peers or not secrets.compare_digest(token, numbers.token.encode()):
        raise web.HTTPNotFound()
    return numbers


async def metrics(request):
    numbers = authenticated_peer(request)
    return web.json_response(dict(database_attempts=numbers.database_attempts, forwarded=numbers.forwarded,
                                  cache_hits=numbers.cache_hits, joined=numbers.joined, peer_batches=numbers.peer_batches))


async def submit_from_peer(request):
    numbers = authenticated_peer(request)
    number = await request_number(request)
    if number is None or numbers.owner(number) != numbers.index:
        raise web.HTTPBadRequest()
    return web.json_response(dict(outcome=await numbers.submit(number, internal=True)))


async def submit_batch_from_peer(request):
    owner = authenticated_peer(request)
    try:
        data = await request.json()
        numbers = data.get("numbers") if isinstance(data, dict) else None
    except (ValueError, UnicodeError):
        raise web.HTTPBadRequest()
    if not isinstance(numbers, list) or not 1 <= len(numbers) <= FORWARD_BATCH_SIZE or any(
            type(n) is not int or not MIN_INTEGER <= n <= MAX_INTEGER or owner.owner(n) != owner.index
            for n in numbers):
        raise web.HTTPBadRequest()
    outcomes = await asyncio.gather(*(owner.submit(n, internal=True) for n in numbers))
    return web.json_response({"outcomes": outcomes})


async def process_number(request):
    number = await request_number(request)
    if number is None:
        return web.json_response(dict(error="number must be a PostgreSQL integer"), status=400)

    outcome = await request.app[NUMBER_REQUESTS].submit(number)
    if outcome == "duplicate":
        return web.json_response(dict(error=f"Number {number} already in db"), status=400)
    if outcome == "successor":
        return web.json_response(dict(error=f"Number {number} already processed or out of sequence"), status=400)
    if outcome == "busy":
        return web.json_response(dict(error="Database busy"), status=503, headers={"Retry-After": "1"})
    if outcome == "inserted":
        return web.json_response(dict(result=number + 1))
    return web.json_response(dict(error="Server side error"), status=500)


app = web.Application()
app.cleanup_ctx.append(database_lifespan)
app.add_routes([web.get("/internal/metrics", metrics), web.post("/internal/increment", submit_from_peer),
                web.post("/internal/increment-batch", submit_batch_from_peer),
                web.post("/increment", process_number)])

if __name__ == "__main__":
    web.run_app(app, host="0.0.0.0", port=9999, access_log=None)
