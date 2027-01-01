---
name: code-review
description: Conduct authoritative code review on python-roborock changes against repository architectural hierarchy, typing standards, and maintainer conventions.
---

# Code Review Skill

Use this skill when reviewing pull requests, inspecting code changes, or verifying new device traits in `python-roborock`.

All reviews are evaluated against the engineering conventions defined in [AGENTS.md](../../../AGENTS.md).

---

## Review Workflow

1. **Fetch PR Context & Classify Scope**:
   - **Fetch Metadata & Prior Thread History**: Fetch PR metadata, diff, and all prior reviews and inline threads (`gh pr view <N> -R Python-roborock/python-roborock --json ...` and `gh api repos/Python-roborock/python-roborock/pulls/<N>/comments --paginate`). Note that `gh pr checks <N>` exits non-zero when a first-time contributor's workflow awaits approval—treat that as pending CI approval rather than a failure. When cleaning up or re-reviewing an existing PR, also inspect GraphQL `reviewThreads` to verify and resolve addressed threads (including Copilot comments).
   - **Classify Changed Files**: Group changed files according to the 3-tier architectural hierarchy and evaluate PR scoping:
     - **Priority 1: Public Trait APIs & Consumer Contracts** (`roborock/devices/traits/`, `roborock/data/containers.py`)
     - **Priority 2: Data Lifecycle & State Management** (trait state, callbacks, `RoborockDevice.close()`, map/render pipelines)
     - **Priority 3: Wire Protocols, Codecs & Cryptography** (`roborock/protocols/`, `roborock/devices/transport/`, `roborock/devices/rpc/`)
   - **PR Scoping**: Flag PRs that mix unrelated subsystems or combine large protocol/parser additions with trait consumption when they should be split into focused PRs.
   - **Automated Conformance**: Structural invariants (`RoborockBase` inheritance, `RoborockEnum` fallback members, `RoborockException` rooting, and trait boundary types) are enforced in `tests/conformance/`. Flag any unjustified allowlist exemptions added to `tests/conformance/` and focus deeper review energy on semantic, lifecycle, and design issues.

2. **Evaluate Layer 1: Public Trait APIs & Consumer Contracts**:
   - Are trait models subclassing `RoborockBase` with `@dataclass`?
   - Is `TypedDict` completely avoided for domain data models?
   - Is `Any` strictly prohibited on public trait boundaries?
   - Are forward references (`"ClassName"`) and `typing.TYPE_CHECKING` guards avoided? (Needing them usually indicates circular dependencies or coupling that should be refactored).
   - Are non-universal traits gated by device feature flags (`device.features`) and supported categories?
   - Are trait abstractions consumer-agnostic (not hardcoded exclusively to Home Assistant entities)?
   - Are transport details (keys, tokens, sockets) cleanly isolated from traits?

3. **Evaluate Layer 2: Lifecycle, State & Concurrency**:
   - **Value-Returning Helpers**: Do helper functions return values instead of modifying `self` via hidden side effects?
   - **Direct Flow**: Is the execution path straightforward and direct, avoiding unnecessary indirection or ping-ponging between methods?
   - **Render & Cache Immutability**: Are cached telemetry state and raw packets kept immutable during presentation/rendering? When caching derived state (e.g., parsed maps or calibration), is cache invalidation handled accurately across out-of-order or concurrent updates?
   - **Event Loop Safety**: Are CPU-intensive operations (e.g., heavy map decompression or PIL image rendering) kept off the `asyncio` event loop (such as via `asyncio.to_thread`) with proper concurrency/staleness guards?
   - **Concurrency**: Does 1:1 async command-response matching use `asyncio.Future` correlated by protocol request/sequence ID (`request_id` or `msg_id`)?
   - **Teardown**: Are all tasks, event listeners, and channels cleanly unhooked in `RoborockDevice.close()`?
   - **Capability Gating vs. Telemetry Decoding**: Are non-universal traits, commands, and selectable options gated by protocol version, category, and `device.features`? Conversely, avoid over-gating read-only telemetry/status decoding (`from_code_optional()`) on feature flags when wire codes are unambiguous—feature flags in status resolvers are only appropriate to disambiguate genuinely overloaded wire codes or synthetic range interpolation, otherwise unmapped feature bits on new firmware unnecessarily degrade status to `None`/`unknown`.

4. **Evaluate Layer 3: Wire Protocols, Codecs & Resilient Enums**:
   - Do status and error code enums subclass `RoborockEnum` (with lowercase `unknown = -1` member) or `RoborockModeEnum` (with `from_code_optional()`)?
   - Are unexpected wire codes prevented from crashing via unhandled `ValueError`?
   - Is wire-contained `Any` properly scoped to genuine protocol polymorphism (e.g. Tuya DPS maps)?

5. **Evaluate Tests & Fixtures**:
   - **Test Mirroring & Colocation**: Are tests colocated in the matching mirror path under `tests/` for the module being tested (e.g., tests for `roborock/devices/traits/v1/status.py` in `tests/devices/traits/v1/test_status.py`; new modules have corresponding new test suites under the mirror directory)?
   - **No One-Off Bugfix Test Files**: Flag any fragmented single-bug or single-PR test files (e.g., `tests/test_battery_low_voltage_fix.py`). Tests must be integrated into the module's corresponding test suite.
   - Are tests reusing shared module fixtures (`mock_rpc_channel`, `fake_channel`, `device_fixture`), `roborock.testing` simulators (`V1VacuumSimulator`, `Q10VacuumSimulator`, `DyadSimulator`, `ZeoSimulator`), and `@pytest.mark.parametrize` rather than hand-rolled inline command-dict fakes or duplicate test methods?
   - Do assertions verify public behavior rather than private `_state` variables?

6. **Adversarial Self-Check on Candidate Findings**:
   Before presenting or posting any review comment, subject every candidate finding and suggested diff to hostile adversarial scrutiny and discard any that fail:
   - **Baseline & History Check**: Trace concrete inputs across `upstream/main`, the PR, and your proposed fix (inspecting `git log` / blame when existing test or helper intent is non-obvious). Discard suggestions that silently regress `main` behavior on valid inputs or introduce magic-number/boundary duplication.
   - **Verify Rationale Against Peer Cases**: Check sibling functions, traits, and enum codes in the same module to confirm your stated invariant actually holds across the codebase rather than inventing a stricter rule for the touched lines alone.
   - **Prior Review Continuity & Independent Check**: On re-reviews, verify candidate findings against earlier maintainer comments on the PR—never move the goalposts by flagging a pattern the maintainer previously asked the author to adopt (unless explicitly noting why we are reconsidering earlier guidance), and check whether prior maintainer questions were answered. Conversely, evaluate third-party or competing-PR claims with adversarial skepticism instead of carrying them forward uncritically.
   - **Drop Low-Value Nits & Allow Zero-Defect Approvals**: Drop trivial docstring or comment wording nits (especially in tests) unless factually harmful, and verify any suggested replacement text accurately reflects what the code/test asserts. If no findings survive adversarial scrutiny, report that the PR is clean and ready to approve rather than manufacturing filler comments.

7. **Format Review Output & Calibrate Delivery**:
   - **Lead with Verdict & Clickable Link**: Always open interactive and subagent review reports with a clickable PR link (`[#N](https://github.com/Python-roborock/python-roborock/pull/N)`) and an explicit 1-line bottom-line verdict (**Approve / LGTM — no changes needed**, **Comment with non-blocking question/simplification**, or **Request Changes**).
   - **Structure Actionable Findings**:
     - **Priority Level & File Reference**
     - **Issue / Anti-Pattern Identified**
     - **Grounded Rationale** (citing protocol resilience, consumer stability, or maintainability)
     - **Concrete Before / After Diff or Suggested Fix**
     Keep feedback high-signal: focus on architectural violations, state/concurrency bugs, protocol safety, and test gaps; avoid nitpicking formatting or style already enforced by Ruff and Mypy.
   - **Calibrate GitHub Comment Style**:
     - **Simplifications & Design Questions**: Frame actionable cleanups as **Recommended simplification** (collaborative question with a proposed `diff`, `COMMENT` review) rather than rigid blockers.
     - **Fundamental Design Pushback**: When a PR addresses a real problem with an over-complicated design, prefer **one high-level review comment** acknowledging the real problem, listing the core failure modes, and sketching a simpler alternative instead of leaving inline nits on code that shouldn't stay.
     - **Unanswered Prior Questions**: Restate unanswered questions from earlier reviews concisely in 2–3 sentences focused on the core consumer/design question rather than pasting long verbatim self-quotes.
