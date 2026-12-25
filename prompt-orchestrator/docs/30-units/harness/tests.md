---
id: units.harness.tests
type: test
status: draft
owner: Do Dang Khoa
summary: "Harness self-tests and live checks."
---

# Tests

## Unit
`python3 -B -m unittest discover -s harness/tests -v` covers mode bands and boundaries,
stale data, Fable command detection with negation, the status line cache, the mode tag on change
only, the fallback and session profiles, the frontier gate (unauthorized, authorized, Pro without
credits), the verify gate (block, 3-block cap, pass, unchanged tree), rendering for every tool and
profile, Codex effort clamping, Claude install and uninstall round trip on a temporary HOME, Codex
install and uninstall, usage-tool parsing, and installer flags.

The governance tests live in `test_rotation.py`, `test_risk.py`, `test_intent.py`, `test_review.py`, `test_housekeeping.py`, `test_focus.py`, `test_desktop_rotation.py` and `test_policy.py`, with the shared
fixture in `gov.py`. The tests cover the sensor and thresholds, the 75 percent clamp, the rotation path at
the block, handover rejection, takeover and verify, the blast radius table, grants, the decision table,
the intent contract, AFK and replay, the clarifier limits, fail-open cases, grace, kill switches, the
install round trip and the bounded transcript read.

## Integration
`skills/validate_skills.py` checks agents (fields, tiers, efforts, description overlap), profiles
and the overlay length. `bash -n` checks every installer script. The native bash installer was run
end to end on a temporary HOME (install and uninstall).

## System
Live on the build machine: Codex app-server quota and model list read, harness installed for Claude
Code and Codex, status line cache, session-start tag, frontier gate block and verify gate block
checked by hand. PowerShell scripts were reviewed by reading only (no PowerShell on the build machine).

On 2026-12-25 the gates ran headless on CLI 2.1.354 with haiku from the source folder. The push was
refused, the commit came back as a decision table, a lowered block drove snapshot, handover, check and
the takeover line, a second session took over and passed `rotate verify`, and a role session recorded
a contract before the first write. The desktop session start tool was not exercised.
