# Logos v10 Cell

Logos v10 is an HTTP service that runs bounded search tasks for a host application. It has a Boolean synthesis and evaluation profile and a radio siting profile for urban coverage scenarios. A host discovers capabilities, submits a task, and retrieves its candidate and evaluation as JSON. It can pass Boolean candidates to another instance using the same contract.

The service runs the [`mutate` function in v7](../v7/engine/engine.lisp) inside a separate SBCL process for each task. Its search archives the smallest candidate seen for each truth table and selects the best candidate by Hamming distance, with AST size as a tie-breaker. The task sends each candidate over a private pipe to SWI-Prolog, which runs the [`eval_bool/4` predicate in v7](../v7/engine/logic.pl) on all four input rows. This task-specific adapter uses a caller-supplied truth table. The historical CLI supplies its own target and produces human-readable logs.

## Run from the repository root

Install `uv`, Python 3.11 or later with SQLite 3.35 or later, SBCL, and SWI-Prolog. The server resolves `sbcl` and `swipl` on `PATH`. `LOGOS_SBCL` and `LOGOS_SWIPL` can point to explicit executables.

```powershell
uv run --project v10 --locked python -m v10.logos_cell
```

The default address is `http://127.0.0.1:8710`. `/openapi.json` describes the API and `/docs` provides the interactive docs. `--host` and `--port` select the listen address. Hypercorn serves HTTP/1.1 and HTTP/2 cleartext (`h2c`) on the default loopback listener. The default database is `v10/.state/tasks.sqlite3`.

Start a second instance with its own database to run tasks independently:

```powershell
uv run --project v10 --locked python -m v10.logos_cell --port 8711 --database v10/.state/second.sqlite3
```

## HTTP contract

| Request | Behavior |
| --- | --- |
| `GET /healthz` | Available after the startup probe against the real SBCL and SWI-Prolog workers. |
| `GET /v1/capabilities` | Returns the supported operations, AST grammar, truth-table order, and service limits. |
| `POST /v1/tasks` | Accepts `boolean.synthesize`, `boolean.evaluate` or `radio.plan`. Returns `202` and a `Location` header while the task is pending. |
| `GET /v1/tasks/{task_id}` | Returns `queued`, `running`, `succeeded`, or `failed` with the result or an error. |

## Radio coverage in Helsinki

Open `http://127.0.0.1:8710/radio` after launching the service. Inspect the case and its source metadata at `GET /v1/radio/case`. Submit an optimization through the dashboard or send this body to `POST /v1/tasks`:

```json
{
  "operation": "radio.plan",
  "input": { "case_revision": "helsinki-450c330460eebb87", "towers": 4, "install_budget": 84 },
  "max_evaluations": 1200,
  "seed": 42
}
```

The case uses 294 active building footprints with one equally weighted point per building in Jätkäsaari, Helsinki. The snapshot includes 60 hypothetical rooftop candidates selected by footprint area, recorded floor count, estimated roof height and spatial separation. Its sources are the City of Helsinki building registry (WFS), 2021 bare-earth elevation model (WCS, resampled to a 10 m grid), and regional guide map (WMS). All three URLs and SHA-256 hashes are recorded in `case.json`. Coordinates are projected in EPSG:3879, with elevations in the city's N2000 system. [City of Helsinki open geographic data](https://www.hel.fi/en/decision-making/information-on-helsinki/maps-and-geospatial-data/make-better-use-of-geospatial-data/open-geographic-data) · [Elevation WCS resource](https://avoindata.suomi.fi/data/en_GB/dataset/0cecd391-1461-4246-b119-02069ca18177/resource/ff0231c8-9281-4405-8e5a-addf5b2151f5)

Each configuration uses one to six distinct roofs. Each roof has a 3 m or 9 m mast and a choice of eight azimuths in 45° steps from grid north. A 65° horizontal half-power beamwidth and 30 dB maximum off-axis attenuation model one directional element. The link model uses free-space path loss, one dominant diffraction obstacle from the terrain and building raster, a scenario-dependent indoor loss, and a 1.5 m receive point. It treats all stations as co-channel with an assumed 50% interference load. It uses 3500 MHz, 43 dBm peak EIRP, a −94 dBm receiver noise floor, −100 dBm minimum RSSI and 4 dB minimum SINR. These are simulation parameters. [3GPP TR 38.901, Table 7.3-1](https://www.etsi.org/deliver/etsi_tr/138900_138999/138901/19.01.00_60/tr_138901v190100p.pdf) · [ITU-R P.525](https://www.itu.int/rec/R-REC-P.525) · [ITU-R P.526](https://www.itu.int/rec/R-REC-P.526) · [ITU-R P.2109](https://www.itu.int/rec/R-REC-P.2109)

| Scenario | Indoor loss | External interference | Floors when unrecorded |
| --- | ---: | ---: | ---: |
| Low loss | 12 dB | −108 dBm | 2 |
| Typical | 19 dB | −102 dBm | 3 |
| High loss | 26 dB | −96 dBm | 5 |

Installation costs are planning units. A roof costs 14 plus its recorded floor count capped at 12, plus three if its area is below 350 m². A 9 m mast adds five units. Each algorithm must stay at or below `install_budget` with the requested number of towers. The API returns `422` if the cap cannot cover that number. API calls that omit the cap use 84 units.

The mutation search starts with a seeded feasible layout and can move a roof, change the mast, or rotate the antenna. It retains the best layouts under the cap by minimum coverage across scenarios, then typical coverage, then lower cost. The greedy baseline adds one station at a time, reserving enough budget for the remaining roofs. It uses the same score at each step. The response gives both configurations, per-building margins, their measured search times, and the mutation trace. The worker queue stores Boolean and radio results with distinct payload schemas.

`GET /v1/radio/study` and the dashboard show the saved study on two nested roof pools. Both methods use the same four stations, cost cap and link matrix. The study takes five greedy timings and nine seeded mutation runs per comparison. It compares a 1,200-evaluation run and a run with the same evaluation count as greedy. It also reads the best result each mutation run had reached at the median greedy wall time, using timestamped improvements. The trace tuples record evaluation index, best worst-scenario count, and elapsed microseconds. Search timings exclude the shared model preparation, recorded separately. A greedy evaluation may have fewer than four stations while a mutation evaluation scores a complete layout. Roof availability, actual costs and interference require field inputs for an installation decision.

On the saved Windows CPU study, the 60-roof pool with an 84-unit cap yielded 78 covered buildings for greedy in a median 43.14 ms. The 1,200-evaluation mutation runs reached a median 86 by that cutoff and had already surpassed greedy in all nine seeds. Their full-run median was 94 buildings in 79.02 ms. With the 100-unit cap, the same mutation budget finished faster in median time and surpassed greedy at its cutoff in only two of nine seeds. These timings apply to this snapshot and runtime. Download the complete seed-level results from `/v1/radio/study`.

`GET /v1/radio/timed-study` compares greedy, randomly seeded mutation, sequential greedy-seeded mutation, and adaptive hybrid under 60, 100, and 200 ms wall-clock deadlines. The sequential hybrid starts with greedy and uses the remainder for mutations. The adaptive variant starts with mutations, then advances greedy by up to 48 evaluations per 24 mutation attempts on the same execution lane. A complete greedy plan joins the mutation elite only if its score beats the current best before the deadline. Its existing score is reused and the rest of the elite stays available. Every mutation scored by the deadline is eligible for the result. Each cell contains nine trials with rotated method order. Coverage medians use completed plans, with completion counts shown separately. Link matrix preparation is shared and timed separately.

An earlier three-method run with the 100-unit cap and a 200 ms limit produced medians of 106 buildings for greedy, 104 for mutation and 115 for the sequential hybrid. The four-method report uses fresh timings for all methods. At the same cap and time limit, its medians were 106, 104, 108 and 100 for greedy, mutation, sequential hybrid and adaptive hybrid. Greedy completed no adaptive run at that setting. The report records when greedy completed inside the adaptive schedule, whether its plan was adopted, and how many evaluations each branch performed.

Rebuild the dataset from the published services and reproduce the result in the repository root:

```powershell
uv run --project v10 --locked --group geo python -m v10.logos_cell.radio.ingest
uv run --project v10 --locked python -m v10.logos_cell.radio.search --output v10/logos_cell/radio/case/reference.json
uv run --project v10 --locked python -m v10.logos_cell.radio.study --output v10/logos_cell/radio/case/study.json
uv run --project v10 --locked python -m v10.logos_cell.radio.timed_study --output v10/logos_cell/radio/case/timed-study.json
```

The ingest CLI also takes a Helsinki bounding box in WGS84 (`--bbox W S E N`), a `--name`, a rooftop limit (`--candidates`), and an `--output` directory. `--radio-case` attaches that directory to the service. On a geodata refresh, use the new `case_revision` from the API. The search CLI supports optional exhaustive enumeration for reduced cases. Model evaluation runs independently of HTTP and the native Boolean worker.

Supply a `task_id` to make retries idempotent. Submitting the same ID with the same input returns the stored task, with HTTP `200` if the task has finished. Submitting different input under an existing ID returns HTTP `409`. An instance runs one task at a time and accepts up to 32 tasks in flight. If the queue is full, it returns `503` with `Retry-After`.

SQLite holds the request, status, and result. A worker claims a task for 20 seconds. If the process exits mid-task, a worker can rerun it once the claim expires. An expired worker's completion cannot replace a later claim's result. A graceful shutdown waits for the current task to finish.

Expressions use `"p"`, `"q"`, JSON `true` and `false`, and prefix arrays such as `["not", ["and", "p", "q"]]`. The four truth-table rows are `(true, true)`, `(true, false)`, `(false, true)`, and `(false, false)`. Synthesis uses v7's binary mutation operators `and`, `or`, `xor`, and `implies`. `not` is supported when evaluating an expression and can appear in a seed AST. The maximum AST depth is 6. A synthesis task evaluates up to 128 candidates by default, configurable up to 512. The outer native process budget is 10 seconds.

`outcome: "match"` means zero mismatches across the four input rows. `outcome: "best_effort"` includes the closest candidate and its mismatch count when the search finishes without an exact match. `outcome: "evaluated"` returns the table for an existing AST. The random seed makes the search repeatable within the tested runtime.

## Find XOR starting from OR

```powershell
$cell = 'http://127.0.0.1:8710'
$task = @{
    task_id = 'xor-demo'
    operation = 'boolean.synthesize'
    input = @{
        seed_ast = @('or', 'p', 'q')
        truth_table = @($false, $true, $true, $false)
    }
    max_evaluations = 128
    seed = 42
}
Invoke-RestMethod -Method Post -Uri "$cell/v1/tasks" -ContentType 'application/json' `
    -Body ($task | ConvertTo-Json -Depth 8)
Invoke-RestMethod -Uri "$cell/v1/tasks/xor-demo" | ConvertTo-Json -Depth 8
```

Poll the second URL until `status` is `succeeded` or `failed`. With the tested runtime, the example returns `["xor", "p", "q"]`, 27 candidate evaluations, and 0 mismatches. To compose two cells, submit `{"operation":"boolean.evaluate", "input":{"ast":["xor","p","q"]}}` to the second instance and compare its table with the original goal.

## HTTP and TCP

The API uses the same paths and JSON over HTTP/1.1 and HTTP/2. A cleartext HTTP/2 client can send the connection preface directly (`h2c` with prior knowledge). A curl build with HTTP/2 support can check it with `curl --http2-prior-knowledge http://127.0.0.1:8710/v1/capabilities`. [HTTP/2 specification](https://www.rfc-editor.org/rfc/rfc9113.html#section-3.3)

For HTTPS, pass the PEM certificate chain and matching private key. Clients can negotiate `h2` or `http/1.1` over TLS via ALPN. [Hypercorn HTTP/2 documentation](https://hypercorn.readthedocs.io/en/latest/discussion/http2.html)

```powershell
uv run --project v10 --locked python -m v10.logos_cell --ssl-certfile cert.pem --ssl-keyfile key.pem
```

HTTP/2 multiplexes requests on one TCP connection. Each Logos instance still runs one native task at a time. The task models, store, and native worker are callable independently of the HTTP routes.

In the initial HTTP/1.1-only prototype on 2026-11-24, the median of 25 loopback `GET /v1/capabilities` calls over one reused connection was 0.84 ms. The median native time of six small synthesis jobs was 532 ms, including SBCL and SWI-Prolog startup.

With seed 42 and the default budget of 128, four of those six targets matched exactly. NOR and XNOR each finished with one mismatch. With the budget raised to 512, they matched after 155 and 231 evaluations respectively.

## Verify

```powershell
uv run --project v10 --locked python -m unittest discover -s v10/tests -v
```

The tests use independent HTTP processes and real v7 native functions. They cover two simultaneous HTTP/2 streams on one socket, HTTP/1.1 interoperability, synthesis and evaluation across two instances, retry behavior, results after restart, recovery from an expired claim, validation, and a search that finishes within its budget with a partial match. The initial implementation was verified on Windows with Python 3.13.14, SBCL 2.6.4 and SWI-Prolog 10.0.2.

A TLS smoke test with a locally trusted test certificate negotiated `h2` and completed both streams over the same connection. A separate connection negotiated `http/1.1` and returned the health check.

A separate run terminated the service while a task was `running`. A newly started process recovered it against the same SQLite database and returned the correct result in 20.68 seconds, including the claim expiry period.
