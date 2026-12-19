# Achievement 2 - Test 2 and Fix

- Test 2 sent 100,000 requests through four replicas, including repeated numbers to expose race conditions.
- Concurrent requests could attempt the same database insert, causing duplicate-key errors and HTTP 500 responses.
- The fix assigns each number to one replica, combines repeated requests and batches writes asynchronously. The final race test took 45.734 seconds with zero duplicate successes or unexpected errors.
