# Testing workflow

## Selection

1. Start with tests nearest the changed symbol/contract.
2. Add integration tests for affected boundaries.
3. Run the full offline suite only when scope/risk justifies it.
4. Documentation-only changes require link/path/diff validation, not the Python
   suite, unless documentation assertions need executable confirmation.

Common offline invocation:

```bash
.venv/bin/python -m unittest discover -s tests -p 'test_*.py'
```

Run focused files with the same interpreter, for example:

```bash
.venv/bin/python -m unittest tests.test_google_search_discovery
```

Commands are examples, not authorization for network/browser tests.

## Isolation

- Use temporary new databases or verified disposable copies.
- Never point tests at production, shadow, local operational registries,
  historical datasets, or generated export directories.
- Inject/fake browser, network, time, and external results where practical.
- Do not install dependencies or alter credentials without approval.

## Evidence rules

Record the command, result count/status, environment constraints, and skipped or
blocked coverage. “Historically passed” is not “run in this task.” A test file's
presence is not proof that current behavior passes. Never infer zero from an
unavailable historical counter.

For documentation validation, check Markdown links, referenced repository
paths, duplicate current facts, secrets/sensitive data, `git diff --check`, and
the complete change list.

