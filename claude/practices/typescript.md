# TypeScript and JavaScript practices

Read with `common.md`. This file gives the TypeScript and JavaScript form of its rules where the form differs.

- Style standard and formatter: the default style of `prettier`, checked with `prettier --check`.
- Linter: `eslint` with the `strict-type-checked` configuration of `typescript-eslint`.
- Type checker: `tsc` with `strict` and `noUncheckedIndexedAccess`. A repository with JavaScript only also sets `allowJs` and `checkJs`.
- Dependency audit: `audit-ci`, which runs `npm audit` and reads its allow list from `audit-ci.jsonc`.

## Blocking calls

- `typescript-eslint` finds a promise with no `await` (`no-floating-promises`), a promise where a value is expected (`no-misused-promises`) and an `await` of a value that is not a promise (`await-thenable`).
- A request handler and the event loop use `fs/promises`, never `readFileSync`, `execSync`, `pbkdf2Sync` or a synchronous `zlib` call. Long CPU work goes to a `worker_threads` worker.

Bad: `app.get("/report", (req, res) => res.send(readFileSync(REPORT)))`
Good: `app.get("/report", async (req, res) => res.send(await readFile(REPORT)))`

## Concurrency

- Other code can run at each `await`. A check before an `await` and the write after it are a race.

Bad:
```ts
if (!(await db.user.findUnique({ where: { email } }))) {
  await db.user.create({ data: { email } });
}
```
Good: `await db.user.upsert({ where: { email }, create: { email }, update: {} })` with a unique index on `email`

## Types and validation at the boundary

- `typescript-eslint` finds `any` (`no-explicit-any`), the use of an `any` value (`no-unsafe-assignment`, `no-unsafe-member-access`, `no-unsafe-call`, `no-unsafe-return`, `no-unsafe-argument`) and the non-null assertion `!` (`no-non-null-assertion`).
- `tsc` with `noUncheckedIndexedAccess` makes an access by index return `T | undefined`.
- External data has the type `unknown` until a schema parses it. A type assertion with `as` is an unchecked cast.

Bad: `const order = (await req.json()) as Order;`
Good:
```ts
const Order = z.strictObject({ sku: z.string().max(40), quantity: z.number().int().min(1).max(100) });
const order = Order.parse(await req.json());
```

## Security

- `typescript-eslint` finds a string given to `setTimeout`, `setInterval` or `new Function` (`no-implied-eval`).
- Never call `eval`. Put text from input into the page with `textContent`, never `innerHTML`. React `dangerouslySetInnerHTML` takes only HTML that DOMPurify has cleaned.
- Input is never merged into a plain object with a computed key; use a `Map` or `Object.create(null)`.
- Random tokens come from `crypto.randomBytes` or `crypto.randomUUID`, never `Math.random`. Secrets are compared with `crypto.timingSafeEqual`.

Bad: `` db.query(`SELECT * FROM users WHERE id = ${id}`) ``
Good: `db.query("SELECT * FROM users WHERE id = $1", [id])`

Bad: `` exec(`git log ${path}`) ``
Good: `execFile("git", ["log", "--", path])`

## Data integrity

- A transaction: `await db.$transaction(async (tx) => { ... })` (Prisma), or the transaction function of the query library.
- An atomic file replace: `writeFile` to a temporary file in the same folder, then `rename(tmp, path)`.

## Resources and errors

- `typescript-eslint` finds a `throw` of a value that is not an `Error` (`only-throw-error`).
- Release resources in a `finally` block.

Bad: `const res = await fetch(url);`
Good: `const res = await fetch(url, { signal: AbortSignal.timeout(5000) });`

Bad: `sync().catch(() => {});`
Good: `sync().catch((err: unknown) => { log.error({ err }, "sync failed"); throw err; });`

## Analyzer exceptions

- `@typescript-eslint/ban-ts-comment` refuses `// @ts-ignore` and a `// @ts-expect-error` with no description.
