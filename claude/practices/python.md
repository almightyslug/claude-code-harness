# Python practices

Read with `common.md`. This file gives the Python form of its rules where the form differs.

- Style standard: PEP 8.
- Formatter: `ruff format`.
- Linter: `ruff check` with the rules `E`, `W`, `B`, `S` and `ASYNC`.
- Type checker: `mypy` with `strict = true`.

## Blocking calls

- `ruff` `ASYNC251` finds `time.sleep`, `ASYNC210` a blocking HTTP call, `ASYNC220` to `ASYNC222` a subprocess, and `ASYNC230` an `open` in an `async def`.
- Any other blocking call or CPU work in an `async def` goes to `await asyncio.to_thread(fn, *args)`. Long CPU work goes to `loop.run_in_executor(process_pool, fn, arg)`.

Bad: `async def thumbnail(data: bytes) -> bytes: return resize(data)`
Good: `async def thumbnail(data: bytes) -> bytes: return await asyncio.to_thread(resize, data)`

## Concurrency

- Threads share state only through a `threading.Lock`, a `queue.Queue` or one owner thread. Tasks share state through an `asyncio.Lock` or one owner task.
- An atomic create: `open(path, "x")`, or `os.open(path, os.O_CREAT | os.O_EXCL | os.O_WRONLY)`.

Bad: `counts[key] = counts.get(key, 0) + 1` in many threads
Good: `with counts_lock: counts[key] = counts.get(key, 0) + 1`

## Types and validation at the boundary

- `mypy` strict finds a function with no types and a bare generic type.
- A public function takes and returns typed structures (`dataclass`, `TypedDict`, a `pydantic` model), never `dict[str, Any]`.
- External data is parsed with a `pydantic` model with `extra="forbid"` and `Field` limits. The model of the answer of an outside service has `extra="ignore"`.
- `typing.cast` is an unchecked cast. Use it only where the code has already checked the type.

Bad: `def handle(event: dict[str, Any]) -> None:`
Good: `def handle(event: OrderCreated) -> None:` with `event = OrderCreated.model_validate_json(raw)` at the entry point

## Security

- `ruff` finds these, under the `S` rules: SQL built from strings (`S608`), a shell command (`S602`, `S604`, `S605`), `pickle` (`S301`), `yaml.load` (`S506`), `eval` (`S307`), `random` for security (`S311`), MD5 and SHA-1 (`S324`), `verify=False` (`S501`), a password in the code (`S105`, `S106`), a `requests` call with no timeout (`S113`), XML parsed with the standard library (`S314`), and a Jinja2 environment with no escaping (`S701`).
- Random tokens come from `secrets.token_urlsafe(32)`. Secrets are compared with `hmac.compare_digest`.
- A path from input: `target.resolve().is_relative_to(base.resolve())`.
- A command: `subprocess.run(["git", "log", "--", path], check=True, timeout=30)`.
- A query: `cur.execute("SELECT * FROM users WHERE name = %s", (name,))`.

## Data integrity

- A transaction: `with conn.transaction():` (psycopg 3), or `with conn:` (sqlite3, which commits or rolls back and does not close the connection).
- An atomic file replace: `tempfile.NamedTemporaryFile(dir=path.parent, delete=False)`, `flush`, `os.fsync`, then `os.replace(tmp, path)`.

## Resources and errors

- `ruff` finds a bare `except:` (`E722`), `try`, `except`, `pass` (`S110`), `try`, `except`, `continue` (`S112`), and a `raise` in an `except` block with no `from` (`B904`).
- Files, locks and connections are opened in a `with` block. Several of them use `contextlib.ExitStack`.
- An `httpx` client has a timeout of 5 seconds by default; set it for each client to the value that the call needs.

Bad:
```python
conn = pool.getconn()
rows = conn.execute(query).fetchall()
pool.putconn(conn)
```
Good:
```python
with pool.connection() as conn:
    rows = conn.execute(query).fetchall()
```

## Memory

- Code that uses `ctypes` or `cffi` gives the reason for each raw pointer in a comment, and checks each length before a copy.
