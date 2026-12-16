# ADR 0001 — Enterprise package layout and naming

- Status: accepted (Phase 0)
- Date: 2026-12-16

## Decision
Use the fresh-build layout from the execution plan:

- `alan_platform/` (never top-level `platform/`, which shadows Python's stdlib)
- `agent_core/`, `gate/`, `domain_engines/{knowledge,investigation,proactive,skills,memory}`
- `data/{csdm,pipeline,migrations}`
- `connectors/{sdk,registry,certified,universal,bridge,pilot_file}` added inside the existing `connectors` package; legacy files are untouched
- `evals/{synthetic,phase0}`
- `web/src/enterprise/{api,canvas,today,ask-work,skills}`
- `infra/`

## Rules
- No new production module imports legacy modules. The only package-level touch is that
  `connectors.*` subpackages live under the existing `connectors` namespace and therefore
  initialize the unchanged legacy `connectors/__init__.py`; the new modules themselves
  import only `connectors.sdk.*` / their own package.
- Legacy paths (`main.py`, `agent/`, `alan/`, legacy connectors, existing `web/src` pages)
  stay read-only for Phase 0.
- No `rpa/` package and no production file-drop path. Pilot file drop lives only in
  `connectors/pilot_file` with explicit `pilot_only=True, production=False` isolation and
  the production registry rejects it.
