# Achievement 2

Test 2 sent 100,000 inputs through four load workers in every run.

- [Pod screenshot](test2_raw/20261209T165236Z/fixed-four-pods-running.png) shows four Ready replicas of the fixed app.
- [Unfixed, four replicas](test2_raw/20261209T165236Z/baseline_four/) contains the original load logs. The [race probe](test2_raw/20261209T165236Z/baseline_four/race-probe.json) triggered 15 HTTP 500s from [duplicate-key violations](test2_raw/20261209T165236Z/baseline_four/server/postgres.log).
- [Fixed, four replicas](test2_raw/20261209T165236Z/fixed_four/) contains the rerun logs. All 20 [race-probe rounds](test2_raw/20261209T165236Z/fixed_four/race-probe.json) returned one HTTP 200 and three expected HTTP 400s each.
- [Fixed, one replica](test2_raw/20261209T165236Z/fixed_one/) contains the scaling comparison. One replica handled 144 valid replies per second and four handled 216. Both load runs still had client timeouts.
- The [current app](src/app.py) uses aiohttp, asynchronous PostgreSQL connections, batched writes, serializable transactions and peer routing. The [December 19 test evidence](SS/) includes a four-pod overlapping-range test with 100,000 replies in 45.734 seconds, zero incorrect or duplicate successful results and a database row count matching the 22,915 successful inserts.
