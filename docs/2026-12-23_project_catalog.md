"""Project directory is separate from circuit revisions and SPICE IDs."""

`projects/workspace.json` is an optional sidecar. Circuit folders remain
`projects/proj_*/`; their IDs continue to scope circuit editing, worktrees,
simulations, revisions and results. Existing folders without a membership entry
are shown under `unfiled` and are never migrated or renamed.

- `GET /api/workspace/tree?include_archived=false`
- `POST /api/workspace/projects` — `{ "name": "..." }`
- `PATCH /api/workspace/projects/{group_id}` — optional `name`, `archived`
- `DELETE /api/workspace/projects/{group_id}` — remove the container; retain its
  circuits under `unfiled`
- `PATCH /api/workspace/circuits/{circuit_id}` — optional `group_id` and/or
  `archived`; use `group_id: "unfiled"` to remove membership
- `POST /api/projects` — create a circuit with `{ "name": "...",
  "group_id": "group_..." }`; `group_id` is optional

Archiving a project hides its children from the normal tree. Restoring it does
not clear an individual circuit's archive flag. Folder membership and archive
changes only update `workspace.json`; they do not advance circuit versions or
change an electrical hash. `POST /api/projects`, `/api/projects/{id}/open`, and
existing `project_id` query parameters still address circuit sheets.

The desktop Project Manager (`Ctrl+O`), Browser Project Catalog, and HTTP API use
the same backend `ProjectCatalog`. The encapsulation tree remains separate.
