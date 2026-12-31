## Summary

<!-- Briefly describe what this PR changes and link any related issue (e.g. Fixes #123). -->

## Testing Performed

- [ ] Real device (model & firmware: `...`)
- [ ] Simulator / integration test (`roborock.testing` or `DeviceManager`)
- [ ] Unit tests only
- [ ] Mostly AI-assisted / haven't manually verified every detail (extra review appreciated)

## Failure Modes & Edge Cases Checked

<!-- Briefly note how you verified relevant failure modes (or mark N/A):
- Untrusted/corrupt/partial wire input & buffer bounds
- Concurrency (concurrent requests beyond internal limits, interleaving)
- Async cancellation, double-cancel, timeout, and `DeviceManager.close()` teardown
- Backwards compatibility for existing consumers & cached data -->

## Pre-Submit Checklist

- [ ] `uv run pre-commit run --all-files` passes
- [ ] `uv run pytest` passes (including `tests/conformance/`)
- [ ] Commit messages and PR title follow [Conventional Commits](https://www.conventionalcommits.org/) (e.g., `feat:`, `fix:`, `refactor:`, `chore:`, `docs:`; use `feat!:` for breaking changes — see [CONTRIBUTING.md](https://github.com/Python-roborock/python-roborock/blob/main/CONTRIBUTING.md))
