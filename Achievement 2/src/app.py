import asyncio
import os
import random

import psycopg
from dotenv import load_dotenv
from psycopg_pool import AsyncConnectionPool, PoolTimeout
from quart import Quart, jsonify, request

load_dotenv()

app = Quart(__name__)
MIN_INTEGER = -(2**31)
MAX_INTEGER = 2**31 - 1
LOCK_RETRY_SECONDS = 10

SCHEMA = """
CREATE TABLE IF NOT EXISTS public.numbers (vals INTEGER PRIMARY KEY);

CREATE OR REPLACE FUNCTION public.ach2_try_increment(input_number integer)
RETURNS text
LANGUAGE plpgsql
VOLATILE
AS $$
BEGIN
    IF NOT pg_try_advisory_xact_lock(4611686018427387904 + input_number) THEN
        RETURN 'busy';
    END IF;
    IF NOT pg_try_advisory_xact_lock(4611686018427387905 + input_number) THEN
        RETURN 'busy';
    END IF;

    IF EXISTS (SELECT 1 FROM public.numbers WHERE vals = input_number) THEN
        RETURN 'duplicate';
    END IF;
    IF EXISTS (SELECT 1 FROM public.numbers WHERE vals = input_number + 1::bigint) THEN
        RETURN 'successor';
    END IF;

    INSERT INTO public.numbers (vals) VALUES (input_number)
    ON CONFLICT (vals) DO NOTHING;
    IF NOT FOUND THEN
        RETURN 'duplicate';
    END IF;
    RETURN 'inserted';
END;
$$;
"""


@app.while_serving
async def database_lifespan():
    async with AsyncConnectionPool(
        os.environ["DB_URL"],
        open=False,
        min_size=1,
        max_size=8,
        timeout=10,
        kwargs={"autocommit": True, "connect_timeout": 5},
    ) as pool:
        async with pool.connection() as conn:
            async with conn.transaction():
                await conn.execute("SELECT pg_advisory_xact_lock(-1)")
                await conn.execute(SCHEMA)

        app.extensions["db_pool"] = pool
        yield


async def submit_number(number):
    pool = app.extensions["db_pool"]
    loop = asyncio.get_running_loop()
    deadline = loop.time() + LOCK_RETRY_SECONDS

    while True:
        remaining = deadline - loop.time()
        if remaining <= 0:
            return "busy"

        async with pool.connection(timeout=remaining) as conn:
            cursor = await conn.execute("SELECT public.ach2_try_increment(%s::integer)", (number,))
            outcome, = await cursor.fetchone()
        if outcome != "busy":
            return outcome
        await asyncio.sleep(random.uniform(0.001, 0.008))


@app.post("/increment")
async def process_number():
    data = await request.get_json(silent=True)
    number = data.get("number") if isinstance(data, dict) else None
    if type(number) is not int or not MIN_INTEGER <= number <= MAX_INTEGER:
        return jsonify(error="number must be a PostgreSQL integer"), 400

    try:
        outcome = await submit_number(number)
    except PoolTimeout:
        app.logger.warning("Timed out waiting for a PostgreSQL connection")
        return jsonify(error="Database busy"), 503
    except psycopg.Error:
        app.logger.exception("PostgreSQL operation failed")
        return jsonify(error="Server side error"), 500

    if outcome == "duplicate":
        return jsonify(error=f"Number {number} already in db"), 400
    if outcome == "successor":
        return jsonify(error=f"Number {number} already processed or out of sequence"), 400
    if outcome == "busy":
        app.logger.warning("Timed out coordinating PostgreSQL writes for %s", number)
        return jsonify(error="Database busy"), 503
    return jsonify(result=number + 1), 200


if __name__ == "__main__":
    app.run(host="0.0.0.0", port=9999)
