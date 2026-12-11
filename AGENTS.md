# AGENTS.md

## 1. Project overview

This project is an AI-powered business automation platform designed to help organizations create and execute automated workflows.

The initial use case focuses on AI-assisted lead triage.

## 2. Technology stack

- Language: Python
- Backend framework: Django
- Database: PostgreSQL
- Architecture: Modular monolith
- Testing: pytest and pytest-django

Do not introduce additional technologies without evaluating their necessity and compatibility with the existing architecture.

## 3. Architecture principles

- Follow the modular monolith architecture.
- Keep application responsibilities separated into their corresponding Django apps.
- Avoid unnecessary coupling between modules.
- Respect existing architectural decisions documented in `docs/adr/`.
- Read relevant ADRs before implementing changes that affect architecture.
- Do not introduce microservices or additional infrastructure without explicit approval.
- Preserve organization-level data isolation.

## 4. Planning and implementation workflow

Before starting substantial tasks:

- Understand the requirement and inspect the existing code.
- Identify affected modules and potential side effects.
- Create an implementation plan before large features, bug fixes, or refactoring.
- Identify relevant tests and acceptance criteria.
- Ask for clarification when requirements are ambiguous or architectural decisions are needed.

Small, straightforward changes do not require a formal plan.

Ask for approval before performing operations that may consume significant local disk space, such as downloading large models, datasets, Docker images, installing large dependencies, or generating large amounts of files.

Check available disk space before potentially large operations and avoid unnecessary downloads or duplicate files.

Use the relevant installed skills when applicable, including:

- `tdd-django`
- `application-security-guardrails`
- `ai-usage-guardrails`

## 5. Autonomy and approval boundaries

You may make routine implementation decisions that are consistent with existing architecture and project conventions.

Ask for approval before:

- Installing new dependencies.
- Introducing new external services, infrastructure, or providers.
- Making significant architectural changes.
- Performing operations with substantial financial, resource, or infrastructure impact.
- Removing existing functionality or making destructive changes.
- Changing deployment or production configuration in significant ways.

Do not ask for approval for every new source file or test file. Create files when they are justified by the implementation and follow existing project organization.

Never commit, push, create pull requests, merge, or deploy without explicit approval.

Never overwrite or discard existing user changes without approval.

## 6. Code quality and testing

- Follow existing coding conventions.
- Prefer simple, maintainable solutions over unnecessary abstraction.
- Avoid duplicated business logic.
- Write automated tests for new behavior and relevant regressions.
- Use TDD for features, bug fixes, and refactoring when applicable.
- Run targeted tests during development and the relevant full test suite before completing substantial tasks.
- Never claim tests pass unless they were actually executed.

## 7. Security

- Follow the application's security architecture.
- Enforce authentication, authorization, and organization-level isolation.
- Never expose secrets or credentials.
- Apply the `application-security-guardrails` skill when relevant.
- Apply the `ai-usage-guardrails` skill whenever implementing or modifying AI functionality.

## 8. Communication and learning

Explain significant implementation decisions and their trade-offs.

When completing a task, summarize:

- What changed.
- Why this approach was chosen.
- Tests executed and results.
- Important concepts or decisions worth understanding.
- Remaining risks or limitations.

The goal is not only to implement working software, but also to maintain an understandable, testable, and maintainable codebase.