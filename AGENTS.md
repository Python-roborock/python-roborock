# Repository Engineering Guidelines: python-roborock

## Overview & Scope
`python-roborock` is an asynchronous (`asyncio`) device integration library supporting multi-protocol Roborock vacuum and home appliances (V1 JSON-RPC over AES, B01 Tuya DPS for Q7/Q10, and A01 Tuya DPS for Dyad/Zeo). While Home Assistant Core is a primary downstream consumer, `python-roborock` is an independent client library whose public abstractions must remain general-purpose and consumer-agnostic.

This document serves as the authoritative, single source of truth for engineering conventions, architectural standards, and automated code reviews across all contributors and coding agents.

---

## Environment & Tooling Standards
- **Target**: Python 3.11+, Hatchling build backend, `uv` package manager.
- **Linters & Formatters**: Ruff (line length 120), Mypy (`check_untyped_defs = true`), Codespell.
- **Testing**: pytest (`pytest-asyncio`).

### Key Developer Commands
```bash
# Environment setup
uv venv && uv sync

# Run tests (benchmarks are disabled by default; pass --benchmark-enable to run them)
uv run pytest
uv run pytest tests/devices/traits/v1/test_status.py
uv run pytest tests/protocols/test_v1_protocol.py
uv run pytest tests/map/test_benchmarks.py --benchmark-enable

# Lint and typecheck
uv run pre-commit run --all-files
# or directly:
uv run ruff check roborock tests
uv run mypy roborock tests
```

- **Isolated Virtualenv in Shared / Worktree Containers**: If `VIRTUAL_ENV` or `UV_PROJECT_ENVIRONMENT` in your shell points to an external environment (such as a Home Assistant venv), override it (`UV_PROJECT_ENVIRONMENT=.venv VIRTUAL_ENV= uv run ...` or point `UV_PROJECT_ENVIRONMENT` at the main checkout's `.venv`) so `uv sync` and `pre-commit` never mutate external environments or load unrelated `pytest` plugins. Prefer `git grep` over assuming `rg` is installed, and pass `-R Python-roborock/python-roborock` to `gh` commands if no default repo is configured.

---

## Core Architectural Hierarchy & Review Priorities
Evaluate every change against the repository's three core layers in strict priority order:

1. **Priority 1: Public Trait APIs & Consumer Contracts** (Highest Priority)
   - Clean, stable user-facing abstractions decoupled from wire protocol details, Tuya DPS keys, encryption keys, or transport sockets.
   - Strongly typed with concrete models subclassing `RoborockBase`; never expose raw protocol dictionaries or `Any` on public boundaries.

2. **Priority 2: Data Lifecycle & State Management**
   - Simple, linear data flow. Keep side effects visible: helper functions MUST be pure transformations that compute and return values rather than mutating object state as a side effect.
   - Exhaustive lifecycle teardown: all listeners, background tasks, and channels cleanly unhooked in `RoborockDevice.close()`.
   - Concurrency: 1:1 request/response matching across async push channels uses `asyncio.Future` correlated by protocol request/sequence ID (`request_id` for V1 RPC, `msg_id` for B01/Tuya).
   - Transform data in render pipelines; never mutate cached telemetry state or raw packets for presentation effects.

3. **Priority 3: Wire Protocol Parsers, Codecs & Cryptography**
   - Encapsulate cryptography (AES, MD5), protocol framing, and raw sockets to `roborock.protocols` and `roborock.devices.transport` / `roborock.devices.rpc`.
   - Keep protocol families (V1 JSON-RPC, B01 Tuya DPS, A01 Tuya DPS) strictly isolated; never conflate schemas across families.
   - Enforce enum fallback resilience (`RoborockEnum` with lowercase `unknown = -1` or `RoborockModeEnum.from_code_optional()`); never crash on unexpected firmware codes.

---

## Detailed Engineering Conventions

### 1. Typing & Data Models
- **Subclass `RoborockBase`**: Define structured domain and wire data models as `@dataclass` subclassing `RoborockBase` (`from_dict`, `as_dict`). Avoid `TypedDict` or loose dicts. (Binary protocol packets, transport message envelopes, and map layers are exempt). The existing frozen `Q10RoborockPoint` coordinate value is also exempt: it must retain immutability and hashability, and Python disallows frozen dataclass inheritance from the non-frozen `RoborockBase`. This exception does not extend to other domain models.
- **Enum Fallback Resilience**: All enums representing device status, firmware modes, error codes, and wire protocol integer codes MUST inherit from `RoborockEnum` (defining a lowercase `unknown = -1` or `0` member) or `RoborockModeEnum` (using `from_code_optional()`). Internal enums not decoding unknown firmware codes remain standard `Enum`/`StrEnum`. `RoborockModeEnum.code` MUST always be the actual wire integer, never a synthetic ID: when firmware reuses one wire code for distinct meanings (e.g. `105` for `VacuumModes.GENTLE`/`OFF`, or `201`–`203` in `WaterModes`), disambiguate with `DeviceFeatures` in resolvers rather than inventing fake codes.
- **Keep Top-Level Exports Clean**: `roborock/__init__.py` wildcard-imports `roborock.data.*`, so keep internal helpers `_`-prefixed or inside trait/protocol modules rather than leaking one-off helpers from `roborock.data`.
- **Strongly Type What You Know; Contain `Any` to the Wire**: Public trait APIs, method signatures, properties, and domain models MUST declare concrete types. `Any` is accepted only where the underlying wire protocol is dynamic or polymorphic (Tuya DPS maps, low-level RPC dispatch, serialization helpers, evolving cloud schemas).
- **Avoid Forward References & `TYPE_CHECKING`**: Avoid stringified forward references (`"ClassName"`) and `if typing.TYPE_CHECKING:` guards wherever possible. They typically indicate circular dependencies or coupling that should be refactored by extracting shared models.
- **Explicit Parameters**: Do not mark arguments or dataclass fields as `Optional[...]` or default them to `None` if they are always required by the protocol or caller.
- **Trust Type Annotations**: Prohibit defensive runtime `isinstance` checks on statically typed parameters in business and trait logic. (Dynamic wire payload unpacking and type narrowing in `from_dict` or RPC deserializers is legitimate and expected).

### 2. Protocol & Device Communications
- **Channel Trait Boundary**: Traits receive only an abstract communication channel (e.g., `Channel`, `RpcChannel`). Never pass device local keys, security tokens, IP addresses, or transport sockets into `Trait` instances.
- **Version Isolation**: Keep V1, B01, and A01 parser pipelines strictly isolated. Do not bleed Tuya DPS decoding logic into V1 or vice versa.
- **Untrusted Wire Bounds & Framing**: Never trust an untrusted length or count field from a socket/packet stream without an explicit protocol-derived upper bound. Corrupt or oversized prefixes must never permanently stall a stream decoder or cause unbounded buffer growth.
- **Request-Scoped Reassembly**: Any stateful response decoder/reassembler subscribed to a shared transport or MQTT topic MUST scope its buffering and error handling by `request_id` (or session key) so concurrent requests cannot evict, amplify memory for, or abort one another.

### 3. Trait Design & Client Integration
- **Compound Capability & Feature Gating**: Capability and trait availability MUST be gated by protocol version (`device.pv == "1.0"` or `DeviceVersion.V1`), appropriate category (`RoborockCategory.VACUUM`, `WET_DRY_VAC`, or `WASHING_MACHINE`), and device feature flags (`device.features`).
- **Linear State & Write-Then-Refresh Flow**: Methods that parse responses or transform telemetry must return values to make state assignments explicit at the call site. Avoid multi-layered helper cascades. In trait setters, match sibling trait RPC conventions: lazily initialize cached state only when `None`, send the `SET` command, and `await self.refresh()` (or update optimistically where standard) **after** writing rather than issuing redundant pre- and post-write `GET` round-trips. Build wire payload dicts declaratively (e.g., filtering `None` values via dict comprehension) rather than long imperative `if x is not None:` chains.
- **Consumer Agnosticism**: Design traits around cohesive, general-purpose consumer concepts (`CleanHistoryTrait`, `DockTrait`, `ConsumableTrait`), not low-level firmware registers or raw Tuya DPS numbers.
- **Diagnostic Safety & Privacy**: Exclude sensitive user information (Wi-Fi SSIDs, passwords, cloud tokens, encryption keys) from device diagnostics and logs.
- **Async Cancellation & Teardown Safety**:
  - Do not let internal cancellation (e.g., triggered by `close()`) leak `asyncio.CancelledError` into an un-cancelled caller (`not current_task().cancelling()`); translate it to `RoborockException`.
  - Idempotent `close()` methods sharing a `_close_task` must survive **double cancellation** and **concurrent callers** without cancelling `_close_task` mid-flight or leaving unretrieved task exceptions.
  - Any trait that sends a network command during `device.close()` must be verified through `DeviceManager.close()` to ensure transport/MQTT teardown ordering does not race or hang.

### 4. Error Handling & Exceptions
- **Hierarchy Rooting**: All custom exceptions MUST inherit from `roborock.exceptions.RoborockException`.
- **Specific Exception Narrowing**: Catch only specific, expected exception classes (`RoborockTimeout`, `RoborockConnectionException`, `json.JSONDecodeError`). Catching broad `Exception` is permitted only in teardown/cleanup handlers (e.g. `device.py`) to guarantee resources are unsubscribed before re-raising or logging.
- **Context-Rich Parsing Exceptions**: Wrap deserialization, decoding, and schema mapping errors into `RoborockParsingException` with rich context (`trait_name`, `command`, `payload`, `inner_error`).
- **Guard Clauses**: Flatten nested conditional branches with early exit guard clauses (`if not condition: return`).

### 5. Test Patterns & Fixtures
- **Test Mirroring & Colocation**: Place and maintain unit tests in the matching mirror path under `tests/` (e.g. `tests/devices/traits/v1/test_status.py` for `roborock/devices/traits/v1/status.py`; `tests/map/test_b01_q10_map_parser.py` for `roborock/map/b01_q10_map_parser.py`).
- **Avoid One-Off Test Files**: Do not create fragmented, single-bug test files (such as `tests/test_battery_low_voltage_fix.py`). Integrate test cases into the module's corresponding test suite.
- **Reproduce-First Bugfixes**: When fixing a bug or addressing post-merge review findings, add a failing test reproducing the issue against the baseline behavior first before applying the implementation fix.
- **Simulators & Fixture Reuse**: Reuse shared module fixtures (`mock_rpc_channel` and `device_fixture` in `tests/devices/traits/v1/fixtures.py`; `fake_channel` and `message_builder` in B01/RPC suites), stateful firmware simulators in `roborock.testing` (`V1VacuumSimulator`, `Q10VacuumSimulator`, `DyadSimulator`, `ZeoSimulator`, `FakeChannel`, `FakeRoborockCloud`), and table-driven `@pytest.mark.parametrize` rather than ad-hoc inline command-dict fakes. When adding new RPC commands, consider extending the corresponding `roborock.testing` simulator.
- **Behavior-Driven Assertions**: Assert on public trait methods, return values, and emitted channel commands—never on private object attributes (`_state`).
- **Adversarial & Failure-Mode Coverage**: Do not test only happy paths with mocked channels. PRs touching framing/codecs, concurrency/reassembly, or async lifecycle/teardown MUST include failure-mode tests: corrupt/oversized wire prefixes, `limit + 1` concurrent requests with unrelated corrupt frames, external cancellation and double-cancellation, and end-to-end teardown via `DeviceManager` or simulators where applicable.

### 6. PR Hygiene & Sizing
- **Scoping & Sizing**: Keep pull requests focused on a single logical change or subsystem where possible (e.g. parser module with tests in one PR, traits consuming it in a follow-up PR). Large PRs (>500–1,000 LOC) take longer to review and block releases.
- **Minimal Diffs & Concise Comments**: Preserve existing method and class ordering when editing files to minimize diff noise. Keep docstrings and inline comments concise—distill non-obvious protocol quirks into 1–2 high-signal lines rather than essay-length comment blocks, without stripping useful domain context.
- **CI Requirements**: PRs must pass automated CI (`.github/workflows/ci.yml`):
  - **Commitlint**: Commit messages and PR titles MUST follow Conventional Commits (`feat:`, `fix:`, `refactor:`, `chore:`, `docs:`).
  - **Pre-commit**: Ruff, Mypy (`check_untyped_defs = true`), and Codespell must pass (`uv run pre-commit run --all-files`).
  - **Pytest**: All unit tests must pass (`uv run pytest`).
- **Logical Placement**: Place domain constants and enums in the module where they are consumed or in `roborock.data.code_mappings`. Do not duplicate definitions across files.

---

## Available Agent Skills

Portable agent skills following the [Agent Skills specification](https://agentskills.io/specification) are located under `.agents/skills/`:

- **Code Review Skill** (`.agents/skills/code-review/SKILL.md`):
  A structured, interactive review workflow for evaluating pull requests and diffs against the repository's architectural hierarchy, typing rules, and testing standards. To invoke during interactive sessions, refer to [.agents/skills/code-review/SKILL.md](.agents/skills/code-review/SKILL.md).
- **PR Triage Skill** (`.agents/skills/pr-triage/SKILL.md`):
  A repeatable workflow for syncing the workspace and classifying open pull requests into actionable review queues (initial reviews, re-reviews after author updates, ready-to-merge PRs, and waiting/draft items). Refer to [.agents/skills/pr-triage/SKILL.md](.agents/skills/pr-triage/SKILL.md).
