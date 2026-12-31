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

## Unknown input

An unknown input is an input of a form that the author of the check did not name. An allowlist permits the named forms and refuses each other form. A denylist refuses the named forms and passes each other form.

1. For each check, parser and filter, decide what happens with a form that nobody named. The answer is one of these four:
   - `refused`, with what the person sees;
   - `limited`, with the other place that limits the consequences and what it still permits;
   - `passes`, with what this costs;
   - `not applicable`, with the reason why the change reads and checks no input.

   A form that passes in silence, with no such answer, is a defect.
2. Use an allowlist when the normal forms can be listed: the project defines them, or a few cover the real data. Examples of such places: the keys of an own configuration file, the states of an order, the permitted hosts, the fields of a request.
3. When the normal forms cannot be listed (shell commands, code of a user, free text), limit the consequences: what the code can write, reach or spend. A denylist can stand in front of this limit to give an early and clear message. It is never the only protection.
4. A program that reads a format which another tool also reads accepts only the forms that both understand in the same way, and refuses the others. The places to compare are the end and the continuation of a line, comments, quotes, directives that change how the rest is read, and fields that the program does not read.
5. A refusal says which part did not match and how to permit it.
6. Before an allowlist is switched on, run it on the real data of the project. Each correct input that it refuses is a missing entry or a sign that the list stands in the wrong place.
7. When the list needs a new entry all the time, move the control to the consequences.
8. The answer stands in the spec, in the line `- Unknown input:` of the change. The plan copies this line into the task that builds the check, so that the implementer and the task reviewer see it. For a change with no spec, the answer stands in the description of the change that the reviewer gets.
9. These three are Important findings of a review: a form that passes in silence and that no answer of the spec, the task or the description covers; a form that the program understands in another way than the other tool that reads the same format, when the program gives a wrong result with no message and no such answer covers it; and an allowlist where the normal forms cannot be listed, with the normal input that it refuses. The finding names an input that a person, a tool or an outside party can really give, the place, and what the code does with it. A file that people or tools change in the repository is a real input. A file that only our own build writes, and that nobody edits, is no source of a finding. A false answer in a spec, and code that does something else than the answer promises, are Important findings too. An input that passes as an answer `passes` or `limited` says is no finding. A result that this section calls a finding is always a finding and never only a note: with no named attacker its kind is `spec` and its severity is `important`, also for a way around a guard; with a named attacker the rules for security findings give its kind and severity.

Bad: `timeout = config.get("timeout", 30)` (the key `timeuot` passes in silence, and the program uses 30)
Good:
```python
for key in config:
    if key not in KEYS:
        raise ConfigError(f"unknown key {key}; the permitted keys are {', '.join(KEYS)}")
```

Bad: `if "rm -rf" not in command: subprocess.run(command, shell=True)` (`rm -r -f` and `find . -delete` pass)
Good:
```python
name = f"run-{uuid.uuid4()}"
limits = ["--network", "none", "--read-only", "--log-driver", "none", "--memory", "512m", "--cpus", "1", "--pids-limit", "100"]
try:
    subprocess.run(["docker", "run", "--rm", "--name", name, *limits, image, "sh", "-c", command], timeout=limit)
except subprocess.TimeoutExpired:
    subprocess.run(["docker", "rm", "--force", "--volumes", name], check=True, timeout=30)
    raise
```
(each command runs; the container has no network, a read-only root file system, no log file on the host, and a limit on memory, processor and processes; `docker rm --force --volumes` stops it at the time limit and deletes what it wrote, because the timeout of `subprocess.run` stops only the `docker` client; the time limit holds while the Python process lives)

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

## Database schema

For a change of a table, a key, a view or a right of a database:

1. Each thing with its own owner, state or life has its own table, and other tables point to it by its key.
   Bad: the text column `builds.app_name` as the only record of an app
   Good: a table `apps (id, owner_id, name)` and the column `builds.app_id`
2. Each reference to a row of another table is a foreign key.
   Bad: `build_id bigint NOT NULL`
   Good: `build_id bigint NOT NULL REFERENCES builds (id) ON DELETE CASCADE`
3. Each foreign key names its delete rule: `RESTRICT`, `CASCADE` or `SET NULL`. Decide it from what must stay after the delete.
   Bad: `CASCADE` from a build to its spend, so a delete of the build resets the monthly limit
   Good: `CASCADE` from a build to its log lines, and `RESTRICT` or a separate record for the spend
4. Each table has a primary key.
   Bad: `CREATE TABLE findings (build_id bigint, text text)`
   Good: `CREATE TABLE findings (id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY, build_id bigint, text text)`
5. Each rule "only one" has a unique index, also when the code takes a lock.
   Bad: a check in the code that a job has no open run
   Good: `CREATE UNIQUE INDEX one_open_run ON runs (job_id) WHERE ended_at IS NULL`
6. Columns that are right only together have a check.
   Bad: `approved_at timestamptz, approved_by bigint`
   Good: the same columns with `CHECK ((approved_at IS NULL) = (approved_by IS NULL))`
7. A closed list of values has a check or an enum type.
   Bad: `severity text NOT NULL`
   Good: `severity text NOT NULL CHECK (severity IN ('low', 'medium', 'high', 'critical'))`
8. A fact stands in one place. A copy that must stay has its reason in a comment of the migration.
   Bad: the name of a person in `people` and in `settings.changed_by_name`
   Good: `settings.changed_by` with a reference to `people`
9. Each table that grows has a named end of its rows, or the statement that they stay for ever.
   Bad: one audit row for each run of a job, with no word about their end
   Good: a scheduled delete of the rows older than the stated time
10. A point in time has a time zone.
    Bad: `created_at timestamp`
    Good: `created_at timestamptz`
11. The key of a table is `id`, and a reference to it is `<thing>_id`.
    Bad: the key `builds.number`, which people read as a count
    Good: `builds.id`, and `findings.build_id`
12. Each service has only the rights that its code uses, and reads the tables of another service only through a view.
    Bad: `GRANT ALL ON ALL TABLES IN SCHEMA public TO gateway`
    Good: `GRANT SELECT ON gateway_entries TO gateway`, where `gateway_entries` is a view with `security_barrier`
13. A migration runs on a database with rows of each state before the merge. The spec or the pull request names its locks and their time on a large table, and says whether the older version of the program still starts after it.
    Bad: a run of the migration on an empty database only
    Good: a run on rows of each state, with the counts before and after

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

## Numbers

A number is a value that the code, a configuration or a schema of the change holds as a named constant or a setting, and that sizes or limits a count, a time, memory, disk or money. Example values in prose, test fixture values and fixed codes that a protocol or a tool defines (an exit code of a command, an HTTP status) are outside this rule. A value that the change makes up to stand for a state, such as -1 for "unknown", is inside it, and rule 3 forbids that value.

Apply these rules before you choose a value or a range:

1. Exact answer first. Look for the answer in the library, the tool, the database, the type or the setting that owns it. Read its documentation or code. If it gives the answer, use it and add no number.
2. Name who or what can cause the state that the guard stops: a user, a model, an outside system, a hang, a full disk. Our own shipped file or an already checked value is no cause. With no cause, add no guard. A value counts as already checked only when the check is in the same trust zone. Data from a request, from a model or from a file of another party is checked at its own trust boundary, also when a caller checked it before.
3. Unknown is not a number. Use the optional type of the language. Never turn a missing value into 0, -1 or a success.
4. One source. Read or import a value that another place owns. Never copy it.
5. A correct input that the number refuses is a defect to fix or an owner decision. A note in a document does not close it.
6. A guard gets a test only when the test passes the authoring gate of the skill `test-audit`. The cause of rule 2 is the reason to keep a guard that has no test.

A guard is a check that refuses an input or stops a state: a condition that raises, returns early, clamps a value or skips work. Rules 2 and 3 also apply to a guard with no number, for example a check that a file of the shipped image exists, or a branch for a state that an earlier check already excludes. For a guard that the plan task does not require as behavior, the implementer report names the guard and the cause of rule 2. A refusal that an `Unknown input` line of the spec promises is required behaviour and is no guard of this rule, also when it reads an own shipped file.

For each number that a change adds or changes, answer these questions:

1. Is it necessary, and what does it protect or control?
2. Who changes it: nobody (a named constant), or an administrator or a user (a setting)? A number is a named constant unless a real installation needs another value. A setting names that installation and the reason why it changes the value.
3. Default: why does this value fit a usual installation?
4. Minimum: what is the smallest value with which the feature still does useful work, and what breaks below it?
5. Maximum: what is the largest value that is sane for the largest expected installation, and what breaks above it? A type, database or protocol limit is only a ceiling for the maximum. It is never the reason for the maximum.
6. Combination: which other settings use the same resource (memory, disk, time, money), and what happens when all of them are at their maximum?
7. Source: does each value come from a measurement, a document or a judgement? The owner sees each `judgement` value marked as such.

When a number uses a resource of the platform that the project runs on (CPU, memory or disk of a machine or a container), the maximum and the combination come from the machine size that the project uses. Find the documentation of that platform and give its link in the `document` source. The largest size that the platform offers is only a ceiling. The project states its platform and its machine sizes in its own `CLAUDE.md` or `AGENTS.md`. When it does not state them, ask the owner, mark the values that depend on the answer `judgement`, and propose the line for that file.

- "No maximum" is permitted only as an explicit decision of the owner.
- The code refuses a value outside the range, and the message names the range.
- For a setting that a user or an administrator changes, one test shows that a value outside the range is refused, when that test passes the authoring gate of the skill `test-audit`.
- A text that proposes a larger value has a case for a setting that is at its maximum.

A spec has exactly one section `## Added or changed numbers`; the heading may carry a section number. Its body is the word `none`, or one `###` subsection per number, with the name of the number as the heading. Prose before the first subsection is permitted. `spec-check.py` checks this format:

```
- Was: <the values before the change> | new
- Exact answer: <what was examined, and why it does not give the answer>
- Caused by: <who or what can cause the state that the number stops> | none - <what the choice decides>
- Controls: <what it protects or controls>
- Changed by: nobody | administrator | user
- Value: <value> - <reason> (source: <source>)
- Default: <value> - <reason> (source: <source>)
- Minimum: <value> - <what breaks below it> (source: <source>)
- Maximum: <value> - <what breaks above it> (source: <source>)
- Shares: <the other settings that use the same resource, and what happens when all are at their maximum> | none
```

- A constant (`Changed by: nobody`) has the `Value:` line and no `Default:`, `Minimum:` or `Maximum:` line. A setting (`Changed by: administrator` or `user`) has `Default:`, `Minimum:` and `Maximum:` and no `Value:` line. All other lines are present in every subsection, each with text.
- `Was:` gives the values before the change, for example `Was: default 8, minimum 1, maximum 64`, or the word `new`. A change of one value of a setting gives all three values of the range, each with its reason and its source.
- The value ends at the first ` - ` (a hyphen with a space on each side). The reason follows it, and `(source: <source>)` ends the line. `<source>` is `measurement`, `judgement` or `document <URL>`, with an `http://` or `https://` URL.
- `Maximum: none (owner decision)` is the one form with no value, reason and source.
- A guard names its cause in `Caused by:`. A choice that stops no state (a page size, a default sort order) writes `Caused by: none - <what the choice decides>`. `Exact answer:` names what was examined for a choice too, because another place can own the value.

Examples of a guard, a choice and a named constant:

```
### max_upload_size
- Was: new
- Exact answer: the web framework has no upload limit by default, and the storage service accepts objects up to 5 TB; neither gives a limit for this form
- Caused by: a user who uploads a file through the form
- Controls: the size of one uploaded file
- Changed by: administrator
- Default: 20 MB - the largest file of the usual use is a 12 MB scan (source: measurement)
- Minimum: 1 MB - below it a one-page scan is refused (source: judgement)
- Maximum: 200 MB - above it, max_parallel_uploads at its maximum of 4 leaves less than 200 MB of the 1 GB of memory of the upload worker for the worker itself (source: document https://platform.example/machine-sizes)
- Shares: memory of the upload worker with max_parallel_uploads; both at their maximum, 4 uploads at 200 MB use 800 MB of the 1 GB

### rows_per_page
- Was: new
- Exact answer: the table component has no default page size; no other setting of the project holds one
- Caused by: none - a choice: how many rows a person sees on one page of the list
- Controls: the number of rows on one page of the list
- Changed by: user
- Default: 50 - one page fits a usual screen at the usual row height (source: judgement)
- Minimum: 10 - below it a person pages too often to scan the list (source: judgement)
- Maximum: 500 - above it one page takes more than 1 second to render (source: measurement)
- Shares: none

### MAX_SEND_ATTEMPTS
- Was: new
- Exact answer: the mail client has no retry of its own; the queue retries a whole job, not one send
- Caused by: an outside mail server that refuses or does not answer
- Controls: how many times one message is sent before the job reports a failure
- Changed by: nobody
- Value: 3 - with waits of 1 and 2 seconds between the attempts a temporary refusal clears, and a person gets the failure within 10 seconds (source: judgement)
- Shares: time of the send worker with the other jobs of the queue; 3 attempts hold the worker for 3 seconds of waits plus 3 sends of at most 2 seconds each (the send timeout), 9 seconds per message
```

Each project keeps its numbers in the register `docs/LIMITS.md`. A change that adds or changes a number updates its entry there, and creates the file when the project has none. The plan task that adds or changes a number lists `docs/LIMITS.md` in its files.

- The first line of the file is: `This register lists the numbers that a change added or changed since <date of the first entry>. An older number appears only after a change touches it.`
- An entry is a subsection in the format of the spec, with its sources and `judgement` marks, and two more lines at its end, `Review:` in one of its two forms:

```
- Where: <file:line where the code holds the number>
- Review: <cycle name> - accepted - <reason in one sentence>
- Review: <cycle name> - finding fixed | owner decision - <the finding and its outcome in one sentence>
```

- Entries are in the alphabetical order of their headings. When two numbers in different files have the same name, the heading of each adds its file: `### timeout (server/jobs.py)`.
- The `Review:` line takes the decision of the spec logic review. For a number that first appears in the code, it takes the decision of the task review, or of the branch review when the task had no task review. The implementer writes `accepted` with the reason when the entry is made, and the fix round of a finding corrects the line.
- A `Review:` line is complete without other files: it gives the finding and its outcome in words, because the stage folder of a cycle is not in git.

Bad: `max_parallel_builds: int = Field(ge=1, le=2**63 - 1)` (the type limit is the reason; 1000 parallel builds use up the memory of the server)
Good: `max_parallel_builds: int = Field(default=4, ge=1, le=16)`, with the message `max_parallel_builds must be from 1 to 16, got 1000`, and a spec entry that gives the reason and the source of 4, 1 and 16

Bad:
```python
MAX_LOOKAHEAD_MONTHS = 60

next_run = cron.next_run(expression, now)
if next_run > now + months(MAX_LOOKAHEAD_MONTHS):
    raise ValueError("the schedule has no run in 60 months")
```
(the cron library already raises an error for a date that never occurs; the number refuses `0 0 29 2 *` near a century year that is not a leap year, a correct input)
Good:
```python
try:
    next_run = cron.next_run(expression, now)
except cron.NoRunError as error:
    raise ValueError(f"the schedule never runs: {expression}") from error
```
(the library that owns the answer gives it; the change adds no number)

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
