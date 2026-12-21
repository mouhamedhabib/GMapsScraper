# Agent workflow

Use this sequence for every scoped task:

## READ

Read `AGENTS.md`, the documentation index, current task, relevant module page,
then only focused source/tests. Retrieve archive reports only to answer a
specific historical question.

## PLAN

State scope, assumptions, protected resources, intended files, verification,
and anything that requires authority. Keep audits separate from implementation.

## APPROVAL

Obtain explicit approval before implementing an audit/planning result, making
live requests, running a browser against Google, migrating/mutating a registry,
publishing protected outputs, releasing, or expanding scope materially.

## IMPLEMENT

Make the smallest coherent change. Preserve unrelated worktree changes and all
invariants. Use temporary isolated data for tests.

## TEST

Run focused offline tests/read-only checks first. Record exact commands and
results; distinguish current evidence from historical reports.

## DOCUMENT

Update only:

- current task status;
- the relevant module status/limitations;
- roadmap status;
- durable decisions when one changed;
- concise test evidence and remaining risks.

Do not rewrite unrelated docs or paste full logs.

## REPORT

Report outcome, changed files, tests/checks, protected-resource status,
remaining risks, exact next task, and approval gate. Stop before the next task.

