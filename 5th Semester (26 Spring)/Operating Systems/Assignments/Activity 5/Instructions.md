# Activity 5 — Instructions

Implement using Java/python (OOP) a Counting Semaphore for managing multiple identical resources.

The class must:
- Allow initialization with resource count n
- `wait()` / `acquire()`
- `signal()` / `release()`

Example scenario:
- 5 process/threads
- 3 identical printers/resources
Only 3 threads may access the resource simultaneously.
Threads beyond the limit must wait until a resource becomes available.
