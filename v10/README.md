# Logos v10 Cell

Logos v10 is an HTTP service that runs bounded symbolic tasks for a host application. The first profile synthesizes and evaluates Boolean expressions over two variables. A host discovers the profile, submits a task, and retrieves the candidate and its verification as JSON. It can pass the candidate to another instance using the same contract.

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
| `POST /v1/tasks` | Accepts `boolean.synthesize` or `boolean.evaluate`. Returns `202` and a `Location` header while the task is pending. |
| `GET /v1/tasks/{task_id}` | Returns `queued`, `running`, `succeeded`, or `failed` with the result or an error. |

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
