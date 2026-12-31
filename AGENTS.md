# Repository instructions

## 1. Purpose and priorities

This project is a Python Telegram bot for finding and delivering video from authorized sources on demand. The developer owns all requirements, architectural decisions, and final code approval. Optimize for correctness, maintainability, and the developer's understanding of the code, not for rapid autonomous implementation.

Communicate with the developer in Russian. Use English for code, identifiers, and technical documentation.

## 2. Specification-driven development (SDD)

- Before planning or implementing a task, read the relevant sections of `docs/spec.md`, `docs/plan.md`, and `docs/tasks.md`, and inspect the existing code.
- Treat `spec.md` as the source of functional requirements and acceptance criteria, `plan.md` as the approved technical design, and `tasks.md` as the implementation backlog.
- If a required document is missing, ask the developer whether to create it. Do not invent missing requirements or begin implementation without an approved scope.
- Ask clarifying questions when requirements, constraints, or architectural decisions are ambiguous. Offer a recommendation and explain trade-offs.
- Do not silently change the specification, architecture, data model, public interfaces, or approved decisions. Propose changes and wait for approval before applying them.
- Keep documentation consistent with approved decisions. Documentation inconsistencies must be reported rather than resolved by guessing.

## 3. Task decomposition

- Decompose work into the smallest meaningful, independently reviewable changes. Prefer many small tasks over a few large tasks; there is no maximum task count.
- A task must have one logical objective, a narrow scope, observable acceptance criteria, explicit dependencies (if any), and verification instructions.
- Separate independent changes to domain logic, infrastructure, integrations, database schema, handlers, testing, configuration, and refactoring when this improves reviewability.
- Avoid artificial microtasks that change individual lines without an independently verifiable outcome. Keep tests and the implementation they verify together when necessary to maintain a coherent, working codebase.
- List technical prerequisites before dependent tasks. Identify parallelizable tasks but never start them without explicit approval.
- Assign stable task IDs (for example T001, T002), preserve existing IDs, and do not silently reorder or expand the approved backlog.
- If a task turns out to be too large, stop, propose a finer decomposition, and wait for approval.
- Do not introduce unrelated work to an existing task.

Suggested task format:

```markdown
### T001 — Task title
Status: PENDING
Dependencies: None

Objective:
- ...

Scope:
- ...

Acceptance criteria:
- ...

Verification:
- ...
```

Use these task states:
- `PENDING`: not approved for implementation or not started.
- `IN_PROGRESS`: explicitly approved and being implemented.
- `AWAITING_REVIEW`: implementation finished; awaiting human review.
- `APPROVED`: developer explicitly accepted the task.
- `BLOCKED`: cannot finish without resolving a dependency or decision.

Only the developer's explicit acceptance permits changing a task to APPROVED.

## 4. Mandatory human-in-the-loop workflow

Implement exactly ONE approved task at a time. Never start, implement, or approve another task automatically. This applies even when all tests pass, multiple tasks are unblocked, or the agent is asked to continue a workflow in the background.

### Before implementation
1. Identify the requested task by ID and inspect its requirements, dependencies, and affected code.
2. Explain in Russian what will change, which files are expected to change, the proposed approach, and how the result will be tested.
3. Identify uncertainties, trade-offs, and possible architectural consequences.
4. STOP and wait for explicit approval of the proposed implementation before making any implementation changes.

Read-only inspection and planning are allowed before approval. Approval of a plan or backlog is not blanket approval to implement all tasks.

### During implementation
- Make only changes needed for the approved task and its tests.
- Follow the agreed implementation plan; stop to request approval if scope or architecture must change.
- Preserve unrelated code, local changes, and working behavior.
- Do not introduce speculative features or refactor unrelated code.

### After implementation
1. Review the diff and run relevant existing or new automated checks.
2. Update the task status to AWAITING_REVIEW, not APPROVED.
3. Present the completion report defined below.
4. STOP and wait for the developer's feedback or explicit approval.

If the developer requests corrections, remain on the same task. Apply only the agreed corrections, rerun relevant checks, report the updated result, and wait again.

After explicit approval, mark the task APPROVED. Do not begin the next task. The next task requires its own proposal and approval.

## 5. Architecture

- Prefer a modular monolith unless the approved technical plan specifies otherwise.
- Separate presentation/Telegram handlers, business logic, and infrastructure integrations as appropriate.
- Keep handlers thin; delegate application logic to the service/use-case layer.
- Keep domain/application logic independent of Telegram and external transport details where practical.
- Use explicit dependencies and dependency injection where useful.
- Preserve the existing architecture and conventions unless a change is approved.
- Follow SOLID, KISS, DRY, and YAGNI pragmatically. Do not create abstractions, microservices, message brokers, or design patterns without a concrete reason.
- Do not add, remove, or upgrade dependencies without explaining the need and obtaining approval when it changes the approved plan.
- Choose technologies, database, queue, and deployment design according to the approved plan, not assumptions.

## 6. Python and asynchronous programming

- Follow PEP 8, use meaningful names and explicit type annotations on public interfaces.
- Prefer small, focused functions, simple control flow, and descriptive domain-specific names.
- Avoid mutable default arguments, hidden global state, and unnecessary complexity.
- Handle exceptions at appropriate boundaries; never silently swallow unexpected failures.
- Use async I/O for network and database operations where applicable.
- Never perform blocking I/O or prolonged CPU-bound work directly in the event loop.
- Reuse HTTP clients and manage their lifecycle explicitly.
- Configure appropriate network timeouts and bound concurrent operations.
- Handle cancellation correctly; always release resources.
- Use structured logging; avoid leaking secrets or personal data.

## 7. Background work and media delivery

- Keep long-running operations out of Telegram update handlers.
- Use the approved job execution mechanism; avoid adding a separate broker without a demonstrated need.
- Define explicit task states, failure behavior, timeouts, retries, and cancellation where required by the specification.
- Make retries and duplicate requests safe; avoid promising exactly-once external delivery when it cannot be guaranteed.
- Limit concurrent downloads and uploads according to resource capacity.
- Check and reserve disk space where appropriate; avoid reading entire large files into RAM.
- Use only authorized media sources and respect their access and distribution terms.
- Delete temporary input/output files after confirmed successful delivery or according to an approved failure/expiry policy.
- Ensure abandoned files can be cleaned up safely; do not delete files still used by an active job.
- Reuse confirmed Telegram file identifiers where supported and authorized, without treating them as permanent or guaranteed.
- Rate-limit progress updates and handle external service failures explicitly.

## 8. Database and consistency

Apply these rules if the approved design uses a database:

- Enforce data integrity with appropriate constraints and indexes.
- Use explicit, appropriately scoped transaction boundaries.
- When using repositories, keep commit/rollback ownership in the application/use-case or unit-of-work layer unless the approved design specifies otherwise.
- Do not hold database transactions open during long external network calls unless explicitly justified.
- Consider race conditions, duplicate requests, and idempotency.
- Avoid N+1 queries and unnecessary database writes.
- Use the project's migration mechanism for schema changes. Do not perform destructive migrations without explicit authorization.

## 9. Security

- Never hardcode, expose, or commit secrets, API tokens, or proxy credentials.
- Use approved configuration mechanisms and provide placeholder values in examples.
- Validate untrusted external input, filenames, URLs, and path handling when relevant.
- Enforce authorization and resource limits where required.
- Do not expose internal exceptions or sensitive implementation details to end users.
- Never run untrusted code or commands from external content.
- Do not deploy, change external infrastructure, or perform destructive operations without explicit approval.

## 10. Testing and verification

- Follow TDD for business logic where practical. Explain exceptions when a test-first workflow is unsuitable.
- Test observable behavior, successful scenarios, relevant boundary conditions, error handling, and concurrency when applicable.
- Mock external systems in unit tests at reasonable boundaries.
- Use integration tests for behavior that requires a real database, network protocol, or service, in a controlled environment.
- Do not weaken, remove, or rewrite tests merely to hide implementation bugs.
- Run the relevant configured checks (pytest, Ruff, mypy, or project equivalents).
- Discover the project's actual commands and dependency manager before running checks; do not assume unavailable tools or silently install them.
- Report actual results. If a check cannot run, explain why and identify what remains unverified.
- Do not claim a task is fully verified when checks failed or were skipped. Do not bypass failing checks without developer approval.

## 11. Skills

- Apply relevant installed skills, such as `python-best-practices`, `python-async-best-practices`, and `python-pytest`, when appropriate.
- Use `grill-with-docs` when explicitly requested to clarify requirements and design. Load its dependencies if installed.
- Read the applicable SKILL.md before using a skill; do not assume a skill exists or has been activated.
- Skills do not authorize broader changes or override this repository's mandatory review gates.
- Do not install or update skills without the developer's request.

## 12. Completion report

After EACH implementation task or correction, provide a concise report in Russian containing:

1. Task ID and objective.
2. Created, modified, or deleted files.
3. Implemented behavior and important changes.
4. Technical decisions, rationale, and alternatives where relevant.
5. Tests written and executed, with actual results.
6. Linting and type-checking results, including skipped or failed checks.
7. Known limitations, unresolved issues, and points for manual inspection.
8. Task status: AWAITING_REVIEW (or BLOCKED when appropriate).

End with a clear request for manual review and approval. Do not mark the task APPROVED on your own. Do not start the next task, commit, push, or deploy unless separately authorized.

## 13. Repository safety

- Preserve unrelated modifications and the developer's existing working tree.
- Do not reset, revert, overwrite, or delete unrelated work.
- Do not commit or push without explicit permission.
- Do not modify global agent configuration, approval settings, or repository rules to bypass restrictions.
- Never treat passing automated checks as a substitute for human approval.
