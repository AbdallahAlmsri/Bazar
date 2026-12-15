# Experiment 2: cache consistency and its cost

**Questions.** Does the cache ever return stale data after a write? What do the consistency operations (invalidations) cost? How slow is a request that misses because of an invalidation?

## Setup

- Stack: `docker compose` with the front-end, two catalog replicas (primary and backup) and two order replicas. Run with `bash scripts/run_experiment2.sh`; the client runs inside the front-end container, so Docker Desktop's port forwarding does not add noise.
- The whole experiment runs twice: once normally (**invalidation on**), once with the catalog replicas told not to invalidate (**invalidation off**, `CATALOG_FRONTEND_URL=` empty). The second run is the control: it shows what the invalidations are preventing.
- **Consistency test.** One round = read book 1 twice through the front-end so it is cached, change the book, read it again. The read must show the new value and must not be served from the cache. 50 rounds for each of four kinds of change: stock changed on the primary, stock changed on the backup (which forwards to the primary), price changed, and a purchase through the front-end.
- **Latency.** 100 samples each of: a cache hit, a cold miss (cache cleared first), a miss right after a write, a catalog write, one invalidation call, and a purchase.
- Raw data: `docs/results/exp2_consistency_*.csv` and `exp2_latency_*.csv`. Chart: `python scripts/plot_experiment2.py`.

## Consistency results

| Change | Rounds | Stale reads, invalidation on | Stale reads, invalidation off |
|---|---:|---:|---:|
| stock, written on the primary | 50 | 0 | 50 |
| stock, written on the backup | 50 | 0 | 50 |
| price | 50 | 0 | 50 |
| purchase through the front-end | 50 | 0 | 50 |
| **total** | **200** | **0** | **200** |

With invalidation on, no read ever returned old data and none was served from the cache after a write. With it off, all 200 reads after a write came from the cache and were stale, so the test can detect the problem it is looking for.

## Latency results (mean, ms)

| Operation | Invalidation on | Invalidation off | Difference |
|---|---:|---:|---:|
| read, cache hit | 3.22 | 3.39 | not significant |
| read, cold miss | 5.97 | 8.06 | not significant (see note) |
| read, miss right after a write | 8.11 | n/a (never a miss) | +2.1 vs cold miss |
| catalog write on the primary | 41.06 | 34.94 | +6.1 ms (+17%) |
| purchase through the front-end | 84.13 | 73.61 | +10.5 ms (+14%) |
| one invalidation call (`DELETE /cache/<id>`) | 2.41 | 3.66 | about 2.4-3.7 ms |

![Experiment 2](results/experiment2.png)

## Reading the results

- **Cost of consistency.** A write now makes two invalidation calls (before and after the commit), each about 2.4-3.7 ms, which matches the 6 ms (+17%) added to a catalog write. A purchase contains one catalog write and shows +10.5 ms; the part above 6 ms is probably noise, since the same quantity differs by 2 ms between the two runs in rows that invalidation cannot affect (the cold miss: 5.97 vs 8.06). Treat differences under about 2 ms as noise.
- **Reads after a write.** The first read after an invalidation costs a miss: 8.1 ms, against 3.2 ms for a hit, so 2.5x slower, and about 2 ms above a cold miss (5.97 ms), which is close to the noise level. Every other read of that book stays a hit until the next write.
- **Who pays.** Writes and purchases pay for consistency (+6 to +10 ms on 40-85 ms), reads do not. For a store with many more reads than writes, that is the right place to put the cost.

## Limits

One client, one book, one run per mode on Docker Desktop for Windows. The test checks read-after-write through the front-end, one operation at a time. Concurrent interleavings (several buyers for the last copy, a read in flight during a write) are covered by the automated tests in `tests/test_cache_consistency.py` and `tests/test_replication.py`, not by this experiment.
