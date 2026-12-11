
---
name: tdd-django
description: Enforce strict test-driven development for Django feature implementation, bug fixes, and refactoring. Write independent tests first, verify RED, implement minimal production code, verify GREEN, refactor, and run the full regression suite. Includes mandatory learning reports and human approval gates.
---

# Django Test-Driven Development

## Purpose

Apply strict Test-Driven Development (TDD) when implementing features, fixing bugs, or refactoring existing behavior.

Follow the RED → GREEN → REFACTOR cycle.

The objective is to produce reliable, maintainable, well-tested code while helping the developer understand and explain every implementation decision.

## 1. Understand the requirement

Before writing code:

- Identify expected behavior and acceptance criteria.
- Inspect relevant production code and existing tests.
- Follow the project's architecture and established conventions.
- Identify positive, negative, boundary, and security scenarios.
- Identify relevant dependencies and potential side effects.
- Review existing factories and fixtures before creating new ones.

Do not invent requirements or architectural decisions.

Ask for clarification when requirements are ambiguous.

Tests must verify expected behavior, not reproduce implementation details.

## 2. Write tests first (RED)

Before modifying production code:

- Write tests that describe the expected behavior.
- Follow existing pytest and Django testing conventions.
- Reuse factories and fixtures where appropriate.
- Cover relevant permissions, validation, error handling, and organization isolation.
- Prefer testing observable behavior over internal implementation details.

### Test independence

Every test must be independently executable.

- Never depend on another test executing first.
- Never rely on data created or modified by another test.
- Prepare required data using factories, fixtures, or appropriate setup mechanisms.
- Avoid shared mutable state between tests.
- Use fixture scopes carefully to prevent state leakage.
- Tests must work independently and in the complete test suite.

### Verify RED

Run the newly written tests before implementing production code.

Verify that they fail for the expected reason.

A successful RED phase means the test detects missing or incorrect behavior.

Failures caused by syntax errors, missing dependencies, database configuration, or unrelated infrastructure problems do not count as successful RED verification.

Do not proceed until RED is verified.

## 3. Implement (GREEN)

Only after successful RED verification:

- Implement the minimum production code necessary to satisfy the tests.
- Preserve existing architectural boundaries and conventions.
- Avoid unrelated changes and premature abstractions.
- Do not introduce unnecessary dependencies.
- Do not weaken, delete, or modify valid tests simply to make them pass.

Run the targeted tests and verify GREEN.

If tests fail, investigate and correct the implementation.

## 4. Refactor

Only after GREEN:

- Improve readability and maintainability.
- Remove unnecessary duplication.
- Keep responsibilities in appropriate modules.
- Preserve existing behavior.
- Avoid unnecessary architectural changes.

Run the relevant tests again after refactoring.

All tests must remain green.

## 5. Full regression verification

Before declaring the task complete:

- Run the complete project test suite.
- Investigate all unexpected failures.
- Distinguish regressions introduced by the changes from pre-existing failures and infrastructure problems.
- Report any tests that could not execute.
- Never claim successful verification without actually running the commands.

The complete test suite is a required final quality gate.

## 6. Exceptions

Do not silently skip the TDD workflow.

Potential exceptions include:

- Documentation-only changes.
- Formatting or comment changes that do not affect behavior.
- Exploratory technical investigations (spikes).
- Situations where writing a test first is technically impossible.

For any exception:

1. Explain why standard TDD is not applicable.
2. Describe the risks.
3. Propose an alternative verification strategy.
4. Wait for explicit developer approval before proceeding without TDD.

For refactoring without existing test coverage, first write characterization tests to capture current behavior.

## 7. Quality gates

Never skip a quality gate:

- RED: Tests written and expected failure verified.
- GREEN: Minimal implementation and targeted tests passing.
- REFACTOR: Code reviewed and relevant tests passing again.
- FINAL: Complete test suite executed and results reported.

Do not move to the next stage if the current stage has not been verified.

## 8. Git and deployment safety

The developer retains control over repository and deployment operations.

Without explicit approval:

- Do not create commits.
- Do not push to remote repositories.
- Do not create or merge pull requests.
- Do not deploy to any environment.
- Do not execute destructive Git operations.
- Do not discard, overwrite, or reset pre-existing developer changes.

Inspect Git status and existing changes before modifying files.

Local implementation and test execution are permitted within the scope of the requested task.

## 9. Mandatory learning report

After each implementation, provide an educational report.

Explain:

1. **Behavior:** What functionality or bug was addressed?
2. **Testing strategy:** Why were these particular tests chosen?
3. **Test coverage:** What scenarios does each test verify?
4. **RED:** What failed and why?
5. **GREEN:** What implementation made the tests pass?
6. **REFACTOR:** What improvements were made?
7. **Architecture:** Which modules and responsibilities were involved?
8. **Trade-offs:** What technical decisions were made and what alternatives existed?
9. **Learning:** What concepts should the developer understand and be able to explain in a technical interview?
10. **Limitations:** What remains unverified or could be improved?

Use concrete examples from the actual implementation.

Do not merely list modified files. Explain why the changes were necessary.

## 10. Final delivery

Summarize:

- Expected behavior implemented.
- Production files modified.
- Tests created or modified.
- RED, GREEN, and REFACTOR results.
- Full test suite results.
- Architectural decisions and trade-offs.
- Remaining limitations.
- Confirmation that no commit, push, PR, merge, or deployment was performed without approval.

Never claim work was completed if any required quality gate remains unverified.
