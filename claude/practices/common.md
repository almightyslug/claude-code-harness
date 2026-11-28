# Common practices

These rules apply to code in any language. The language files give the form of a rule where the form differs, and the analyzer rule that checks it. A rule that no analyzer checks has a `Bad:` and a `Good:` example. The examples here use Python and SQL.

## Blocking calls

- Asynchronous code, the main thread and a request handler do no synchronous input or output, no `sleep` and no heavy computation.
- Move a blocking call to a worker thread or a process pool, or use the asynchronous form of the library.

Bad: `async def render(doc): return build_pdf(doc)` (the CPU work stops the event loop)
Good: `async def render(doc): return await asyncio.to_thread(build_pdf, doc)`

## Concurrency

- Shared mutable state has one owner or a lock.
- A check and the write that depends on it are one atomic operation: a transaction, a unique key, a compare-and-swap, or a create that fails when the file exists.
- Hold no lock across an `await` or an input or output call.

Bad:
```python
if not path.exists():
    path.write_text(data)
```
Good: `with open(path, "x") as f: f.write(data)` (raises `FileExistsError` when another writer was first)

Bad: `SELECT 1 FROM users WHERE email = %s`, then an `INSERT` when no row came back
Good: `UNIQUE (email)` on the table and `INSERT INTO users (email) VALUES (%s) ON CONFLICT (email) DO NOTHING`

Bad:
```python
async with lock:
    data = await client.get(url)
    cache[url] = data
```
Good:
```python
data = await client.get(url)
async with lock:
    cache[url] = data
```

## Types and validation at the boundary

- Module boundaries have strict types: no `any` and no untyped dictionaries.
- External data is parsed into a typed structure at the entry point.
- Do no unchecked type cast.
- Each trust boundary checks length, range and format, and refuses unknown fields.

Bad: `def create(body: dict) -> None: db.insert(body["name"], body.get("age"))`
Good:
```python
class NewUser(BaseModel):
    model_config = ConfigDict(extra="forbid")
    name: str = Field(min_length=1, max_length=100)
    age: int = Field(ge=0, le=150)

def create(raw: bytes) -> None:
    user = NewUser.model_validate_json(raw)
```

Bad: `user = cast(User, json.loads(raw))`
Good: `user = User.model_validate_json(raw)`

## Security (OWASP Top 10:2025)

- A01 Broken Access Control, with server-side request forgery: check access on each object in each request, and refuse by default. A path from input stays in its folder. A URL from input has its scheme and host checked against an allow list, also after each redirect.
- A02 Security Misconfiguration: a deployed configuration has no debug mode, no default credentials and no sample accounts. TLS verification stays on. Cookies are `Secure`, `HttpOnly` and `SameSite`. The service stops at start when a required setting is missing.
- A03 Software Supply Chain Failures: a lock file pins each dependency. A new dependency comes from the official registry, with its name checked letter by letter. The audit of the repository (`audit-ci`, `cargo deny`) runs in the check command.
- A04 Cryptographic Failures: random values for tokens and keys come from a cryptographic source. Passwords are hashed with argon2id, scrypt or bcrypt. MD5 and SHA-1 are not used for security. Secrets are compared in constant time. Write no cryptography of your own.
- A05 Injection: a database query has parameters only. A command is a list of arguments with no shell string. HTML comes from a template that escapes its values. Input is never given to `eval`.
- A06 Insecure Design: the server computes prices, totals and permissions from its own data. Each operation that a user can repeat has a limit on rate, size and count.
- A07 Authentication Failures: a sign-in rotates the session id. Tokens expire. Sign-in has a rate limit. A token check verifies the signature, the algorithm, the audience and the expiry. No secret goes in a URL.
- A08 Software or Data Integrity Failures: input is never deserialized with a format that can run code (`pickle`, `yaml.load`). A downloaded artifact or update is checked against a signature or a checksum.
- A09 Security Logging and Alerting Failures: log each sign-in, each refused access and each change of a permission, with the user id and the time. No secret, token, password or personal data goes in a log.
- A10 Mishandling of Exceptional Conditions: an error in a security check refuses the access (fail closed). No exception is swallowed.

Bad: `doc = Doc.get(id=doc_id)`
Good: `doc = Doc.get(id=doc_id, owner_id=current_user.id)` (raises `NotFound` for the document of another user)

Bad: `open(UPLOADS / name)`
Good:
```python
target = (UPLOADS / name).resolve()
if not target.is_relative_to(UPLOADS.resolve()):
    raise PermissionError(name)
```

Bad: `httpx.get(params["url"])`
Good:
```python
url = httpx.URL(params["url"])
if url.scheme != "https" or url.host not in ALLOWED_HOSTS:
    raise PermissionError(url.host)
httpx.get(url, follow_redirects=False)
```

Bad: `if token == stored:`
Good: `if hmac.compare_digest(token, stored):`

Bad: `total = body.price * body.quantity`
Good: `total = catalog.price(body.sku) * body.quantity` (with `quantity` checked against a range)

Bad: `log.info("sign-in %s %s", email, password)`
Good: `log.info("sign-in ok user_id=%s", user.id)`

Bad:
```python
try:
    allowed = policy.check(user, doc)
except Exception:
    allowed = True
```
Good:
```python
try:
    allowed = policy.check(user, doc)
except PolicyError:
    log.exception("policy check failed")
    allowed = False
```

## Data integrity

The writes of one change succeed together or not at all.

1. The writes of one change go in one transaction.
   Bad: `orders.insert(order)` and `stock.decrement(sku)`, each in its own autocommit
   Good: `with conn.transaction(): orders.insert(order); stock.decrement(sku)`
2. A file that is replaced as a whole is written to a temporary file in the same folder and moved into place with an atomic rename.
   Bad: `path.write_text(json.dumps(state))`
   Good:
   ```python
   with tempfile.NamedTemporaryFile("w", dir=path.parent, delete=False) as f:
       f.write(json.dumps(state))
       f.flush()
       os.fsync(f.fileno())
   os.replace(f.name, path)
   ```
3. A transaction holds no external call (HTTP, a model, mail).
   Bad: `with conn.transaction(): order = orders.insert(cart); payments.charge(order)`
   Good: `with conn.transaction(): order = orders.insert(cart, status="pending")`, then `payments.charge(order)` after the commit
4. An operation that can be retried is idempotent: a unique key or an idempotency key makes the second call change nothing.
   Bad: `INSERT INTO payments (order_id, amount) VALUES (%s, %s)`
   Good: `INSERT INTO payments (order_id, amount, idempotency_key) VALUES (%s, %s, %s) ON CONFLICT (idempotency_key) DO NOTHING`
5. A read, change and write of one record by two users uses a row version (optimistic locking) or a row lock (`SELECT ... FOR UPDATE`).
   Bad: `UPDATE docs SET body = %s WHERE id = %s`
   Good: `UPDATE docs SET body = %s, version = version + 1 WHERE id = %s AND version = %s` (zero rows changed: reload and tell the user)
6. For code that both writes a database and sends a message (a queue, a webhook): an outbox table, written in the same transaction, and a send after the commit.
   Bad: `with conn.transaction(): orders.insert(order); queue.publish("order.created", order.id)`
   Good: `with conn.transaction(): orders.insert(order); outbox.insert("order.created", order.id)`, and a relay that sends each outbox row after the commit and marks it sent

## Tenant isolation

For code that stores the data of more than one tenant or owner:

1. The tenant comes from the authenticated context, never from the request body.
   Bad: `tenant_id = body["tenant_id"]`
   Good: `tenant_id = request.auth.tenant_id`
2. Every query, cache key, object path and unique index includes the tenant.
   Bad: `cache.get(f"report:{report_id}")` and `UNIQUE (email)`
   Good: `cache.get(f"tenant:{tenant_id}:report:{report_id}")` and `UNIQUE (tenant_id, email)`
3. Row-level security is on where the database supports it.
   Bad: a shared table that only the `WHERE tenant_id = %s` of each query protects
   Good:
   ```sql
   ALTER TABLE invoices ENABLE ROW LEVEL SECURITY;
   ALTER TABLE invoices FORCE ROW LEVEL SECURITY;
   CREATE POLICY tenant ON invoices USING (tenant_id = current_setting('app.tenant_id')::uuid);
   ```
4. Background jobs, exports and signed links carry the tenant, and the links expire.
   Bad: `queue.enqueue(export_report, report_id)` and `f"/files/{file_id}"`
   Good: `queue.enqueue(export_report, tenant_id, report_id)` and `signer.sign(f"{tenant_id}/{file_id}", expires_in=900)`
5. A test shows that a second test tenant cannot read, change, delete or list the records of the first.
   Bad: a test that reads a record only as the tenant that made it
   Good:
   ```python
   def test_other_tenant_cannot_reach_invoice(client, tenant_a, tenant_b):
       inv = create_invoice(tenant_a)
       for call in (client.get, client.put, client.delete):
           assert call(f"/invoices/{inv.id}", auth=tenant_b).status_code == 404
       assert inv.id not in ids(client.get("/invoices", auth=tenant_b))
   ```

## Resources and errors

- Every external call has a timeout.
- A retry has a limit and a backoff.
- Files, connections and locks are released on every path.
- No error is swallowed.
- An error at a boundary does not show internal detail.

Bad:
```python
while True:
    try:
        return fetch()
    except httpx.TransportError:
        time.sleep(1)
```
Good:
```python
for attempt in range(3):
    try:
        return fetch()
    except httpx.TransportError:
        if attempt == 2:
            raise
        time.sleep(2**attempt)
```

Bad: `f = open(path); data = f.read()`
Good: `with open(path) as f: data = f.read()`

Bad: `return JSONResponse({"error": str(exc)}, status_code=500)`
Good: `log.exception("export failed"); return JSONResponse({"error": "internal error", "request_id": rid}, status_code=500)`

## Memory

- `unsafe` code and raw pointers only with a comment that gives the reason.
- Access by index is bounds-checked.

Bad: `first = rows[0]`
Good: `first = rows[0] if rows else None`

## Analyzer exceptions

An exception uses the native mechanism of its analyzer, at the line or the item, never for a whole module or file. Each exception names the finding (for an advisory, its id) and a reason.

- `ruff`: `# noqa: <code>` at the end of the line, with the reason in a comment after it or on the line above.
- `mypy`: `# type: ignore[<code>]` at the end of the line, with the reason in a comment after it.
- `tsc`: `// @ts-expect-error <reason>` on the line above.
- `eslint`: an entry in the suppressions file of `eslint` (`eslint-suppressions.json`, written by `eslint --suppress-rule <rule>`).
- `clippy`: `#[allow(<lint>, reason = "...")]` at the item.
- `unsafe_code`: where the crate cannot set it to `forbid`, set it to `deny`, with `#[allow(unsafe_code)]` at each existing site.
- `shellcheck`: `# shellcheck disable=<code>` on the line above, with the reason in a comment after it.
- `npm audit`: the advisory id in the allow list of `audit-ci.jsonc`, with the reason in a comment.
- `cargo deny`: `[advisories] ignore` of `deny.toml`, with the advisory id and a `reason`.
- The formatters (`ruff format`, `prettier`, `rustfmt`) get no exception.
