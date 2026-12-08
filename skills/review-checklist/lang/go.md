# Go

Go idioms behind the general checklist. The repo's linters already catch
some of these; spend time on what they miss.

## Errors

- `_ = f()` on a write, close-after-write, `os.WriteFile` or
  `r.ParseForm()`. A full disk or bad request disappears silently.
- `err == io.EOF` or `==` on any wrapped error: use `errors.Is` / `errors.As`.
- Branching on a string field (`rep.Stop == "cancelled"`) next to cases that
  use sentinels: return a wrapped sentinel and match it with `errors.Is`.
- Storage errors (`sql.ErrNoRows`, `qrm.ErrNoRows`, `pgx.ErrNoRows`) leaking
  past the repository instead of a domain not-found error.
- `errors.Join` returning partial results: check what the caller does with a
  zero ID next to a non-nil error.

## Goroutines and context

- `go worker.Run(ctx)` without `defer recover` (or the repo's recovery
  helper): one panic kills the process.
- `errors.Is(ctx.Err(), context.Canceled)` without also checking the call
  failed: a run that succeeded at grace expiry gets marked cancelled.
- Writes after cancellation need `context.WithoutCancel(ctx)` plus their own
  timeout.
- `context.Background()` in tests where `t.Context()` cancels with the test.

## Input and resources

- `bufio.Reader.ReadString` / `ReadBytes` / `ReadLine` loops with no size
  limit: one long line is an OOM. `bufio.Scanner` has a limit but fails
  silently past it unless `Err()` is checked.
- `strings.Fields` when only the separator should go: it drops all
  whitespace, including inside values.
- `defer f.Close()` on a written file hides the flush error.

## Design patterns

- Required dependencies go through `NewX(...)`, validated with
  `errors.Join`. Setter injection (`WithX`) for a dependency some paths
  require, guarded by `if u.x == nil { return errors.New(...) }`, fails only
  at runtime: make it a constructor argument and wire a null object when the
  feature is off.
- Interfaces defined beside the producer instead of at the consumer, or wide
  interfaces where the consumer uses one method. Accept interfaces, return
  structs.
- Constructors taking concrete stores, so use cases become passthroughs to
  the repository with no domain logic: anemic setters
  (`SetAnalysisState(x)`) instead of behaviour (`StartAnalysis()`).
- Bare `int64` / `string` IDs next to typed ones (`type JobID int64`); two
  `int64` arguments swap and still compile.
- Type-switching or sniffing a dependency's concrete type (`if p, ok :=
  x.(ParentPoster)`) instead of asking for the capability in the interface.
- Unit of work: transaction carried on the context so inner repository
  calls join it, not a `*sql.Tx` threaded through every signature.
- `//nolint` without the linter name and reason.

## Metrics (Prometheus client)

- Registration errors ignored (`MustRegister` in library code, or
  `Register` without wrapping the error).
- Recorders that panic on a nil receiver, so metrics can't be turned off.
- Outcome series not pre-seeded with `WithLabelValues`, so absent-series
  alerts can't tell "zero" from "never ran".
- No `ProcessCollector` / `GoCollector` on a custom registry.

## Tests

- `t.Skip` when a committed fixture is missing: use `require.NoError`.
- Field-by-field `if got != want { t.Errorf }` instead of a table and one
  `require.Equal` on the whole value.
- `time.Sleep` or a real timeout in a unit test; inject a clock or a short
  configurable timeout.
- Run `go test -race` on anything with goroutines, and `-count=1` when
  probing a mutation.
- In CI, `go run ./cmd/x` per case recompiles each time: `go build` once.
