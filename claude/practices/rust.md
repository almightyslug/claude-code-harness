# Rust practices

Read with `common.md`. This file gives the Rust form of its rules where the form differs.

- Style standard: the Rust Style Guide.
- Formatter: `rustfmt` (`cargo fmt --check`).
- Linter: `clippy` (`cargo clippy -- -D warnings`), with `clippy::unwrap_used` at the level `deny` and `unsafe_code` at the level `forbid`.
- Dependency audit: `cargo deny check` with a `deny.toml`.

## Blocking calls

- Blocking input or output and CPU work in an `async fn` go to `tokio::task::spawn_blocking`.
- Use `tokio::fs` and `tokio::time::sleep` in async code, never `std::fs` or `std::thread::sleep`.

Bad: `async fn load(path: PathBuf) -> io::Result<Vec<u8>> { std::fs::read(path) }`
Good: `async fn load(path: PathBuf) -> io::Result<Vec<u8>> { tokio::fs::read(path).await }`

Bad: `let hash = argon2.hash_password(pw.as_bytes(), &salt)?;` in an `async fn`
Good: `let hash = tokio::task::spawn_blocking(move || hash_password(&pw, &salt)).await??;`

## Concurrency

- `clippy` finds a `std::sync::Mutex` guard held across an `.await` (`await_holding_lock`).
- A `tokio::sync::Mutex` guard is dropped before an input or output call. Shared state has one owner task that gets messages through an `mpsc` channel, or sits in an `Arc<Mutex<T>>`.
- An atomic create: `OpenOptions::new().write(true).create_new(true).open(path)`.

Bad:
```rust
let mut cache = state.cache.lock().await;
cache.insert(key, client.get(url).send().await?);
```
Good:
```rust
let value = client.get(url).send().await?;
state.cache.lock().await.insert(key, value);
```

## Types and validation at the boundary

- External data is parsed with `serde` into a struct with `#[serde(deny_unknown_fields)]`, and checked in a `TryFrom` into a type that can only hold valid values. The struct of the answer of an outside service has no `deny_unknown_fields`.
- An `as` cast between number types can cut the value; use `try_from`.

Bad: `let n = len as u32;`
Good: `let n = u32::try_from(len)?;`

Bad: `#[derive(Deserialize)] struct NewUser { name: String }`
Good: `#[derive(Deserialize)] #[serde(deny_unknown_fields)] struct NewUser { name: String }`, then `UserName::try_from(new.name)?` checks the length

## Security

- A query: `sqlx::query!("SELECT * FROM users WHERE id = $1", id)`.
- Random tokens come from `rand::rngs::OsRng` or `getrandom`. Secrets are compared with `subtle::ConstantTimeEq`.
- A path from input: `base.join(name).canonicalize()?`, then `starts_with(&base)`.

Bad: `Command::new("sh").arg("-c").arg(format!("git log {path}"))`
Good: `Command::new("git").args(["log", "--"]).arg(&path)`

## Data integrity

- A transaction: `let mut tx = pool.begin().await?;`, the writes, then `tx.commit().await?`. A dropped transaction rolls back.
- An atomic file replace: `tempfile::NamedTempFile::new_in(dir)?`, write, `sync_all`, then `persist(path)?`.

## Resources and errors

- `clippy` finds `unwrap` (`unwrap_used`). Use `?` with context; `expect` only for an invariant, with a message that names it.
- Drop releases files, connections and locks. Keep a guard in the smallest scope.

Bad: `let body = client.get(url).send().await?.text().await?;` with `Client::new()`
Good: `let client = Client::builder().timeout(Duration::from_secs(10)).build()?;`

## Memory

- `unsafe_code` is `forbid`. A crate that cannot forbid it sets `deny`, and each existing `unsafe` block has `#[allow(unsafe_code)]` and a `// SAFETY:` comment that gives the reason.
- An access by index can panic; use `get`.

Bad: `let first = items[0];`
Good: `let Some(first) = items.first() else { return Err(Error::Empty) };`
