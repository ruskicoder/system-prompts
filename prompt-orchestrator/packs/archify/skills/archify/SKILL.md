---
name: archify
description: 'Entry point for the archify package: validated, interactive standalone HTML diagrams (architecture, workflow, sequence, dataflow, lifecycle, ERD, class, tree, timeline, waterfall) with SVG export, Mermaid input, one-page explainers and Code Analysis of a repository. Use for an interactive diagram or a diagram type that draw.io does not cover. For a draw.io figure in a report or slide, use the core architecture-diagrams skill instead.'
origin: third-party
vetting: passed
vetted: '2026-12-06'
license: Apache-2.0
upstream: https://github.com/tt-a1i/archify/blob/0bca221f87be336615c56f1e93dcb16a038e5ec7/archify/SKILL.md
upstream-commit: 0bca221f87be336615c56f1e93dcb16a038e5ec7
---

# archify

This skill is a thin entry point. The full archify skill (v3.3.4) lives in a payload folder that the
prompt-orchestrator installer copies once. The payload holds the upstream `SKILL.md`, the CLI, the
renderers, the schemas, the examples, the references and the Code Analysis module.

## Payload location

The installer copies the payload to one of these folders:

- Linux and macOS with XDG_DATA_HOME set: `$XDG_DATA_HOME/prompt-orchestrator/packages/archify/`
- Linux and macOS without XDG_DATA_HOME: `~/.local/share/prompt-orchestrator/packages/archify/`
- Windows: `%LOCALAPPDATA%\prompt-orchestrator\packages\archify\`

The rest of this file calls that folder the package root. If the folder is missing, tell the user that
the archify pack is not installed and stop.

## When to use archify

| Need | Use |
|---|---|
| Interactive HTML diagram, dark and light themes, motion, drill-down between diagrams | archify |
| Workflow, sequence, dataflow, lifecycle, ERD, class, tree, timeline or waterfall diagram | archify |
| Diagram from Mermaid input, or a static SVG for a README | archify |
| Repository coupling, cycles, layer violations and hotspots as a workbench | archify Code Analysis |
| Architecture, deployment, context or integration figure in draw.io for a report or slide | core `architecture-diagrams` skill with the `diagram-check-loop` workflow |
| Figure that must follow a project's own diagram rules (for example PlantUML in graded reports) | the project rules, not archify |

## Start here

1. Read `SKILL.md` in the package root and follow it.
2. In each command of that file, replace `bin/archify.mjs` with the absolute path of
   `bin/archify.mjs` in the package root. Keep the layout of the package root unchanged, because the
   scripts find their files from their own path.
3. Read the files under `references/` in the package root only when the package `SKILL.md` names them.

## Requirements

- Node.js 18 or later. The package needs no `npm install`.
- Google Chrome or Chromium for `finalize`, `browser-check`, captures, SVG export and Story video.
  `ARCHIFY_CHROME` selects the browser. As root, archify starts the browser with `--no-sandbox`.
- For Code Analysis, the toolchain of the analysed language (`go`, `cargo` and `rustc`, `java`,
  Python). The first Rust analysis compiles a helper crate and may download its locked dependencies
  from crates.io, unless the Rust profile sets `offline`.

## Host rules take precedence

The prompt-orchestrator rules override the package rules wherever the two differ:

- The communication-tone reply contract governs each reply.
- Ask the user before writing a mode line into a global rules file (`~/.claude/CLAUDE.md`,
  `~/.codex/AGENTS.md` or `~/.config/devin/AGENTS.md`), and write one only when the user asks for it.
- Ask the user before Code Analysis runs a toolchain on a repository, before a Rust analysis that may
  download crates, and before capturing a pull request from the GitHub API.
- Look at the render before you show a figure (the `diagram-check-loop` rule).

## Updates

The pack pins upstream commit `0bca221f87be336615c56f1e93dcb16a038e5ec7` (tag `v3.3.4`). In this pack, the
update check makes no network request unless `ARCHIFY_UPDATE_CHECK_ENABLED=1` is set.
`ARCHIFY_UPDATE_CHECK_DISABLED=1` still turns the check off. Updates of this pack arrive only through
a new third-party vetting of a pinned upstream commit. Never install or update archify from another
source.

## Changes from upstream

The pack leaves out the upstream tests, build scripts, `archify-pr`, the maintainer skills and the
website. The Vue.js and Jenkins brand marks are removed for license reasons. Explainer offers default
to `on-demand`. `NOTICE` in the pack folder lists each file as verbatim, modified or not shipped.

## License

Apache-2.0, copyright 2026 tt-a1i (Archify) and 2025 Cocoon AI. The pack root holds the license
text, `LICENSE-MIT` for the historical MIT grant, and `NOTICE`. The Code Analysis module is MIT. The
name "archify" identifies the upstream project only.
