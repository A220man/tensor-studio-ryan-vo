# Changelog

## 1.14.0 — work-in-progress checkpoint

Partial code published for continued development. Known issues: STATUS.md.

## 1.13.0 — work-in-progress checkpoint

Partial code published for continued development. Known issues: STATUS.md.

## 1.12.0 — work-in-progress checkpoint

Partial code published for continued development. Known issues: STATUS.md.

## 1.11.0 — work-in-progress checkpoint

Partial code published for continued development. Known issues: STATUS.md.

## 1.10.0 — work-in-progress checkpoint

Partial code published for continued development. Known issues: STATUS.md.

## 1.9.0 — work-in-progress checkpoint

Partial code published for continued development. Known issues: STATUS.md.

## 1.8.0 — work-in-progress checkpoint

### Added
- `GET /api/v1/auth/login`: builds the Keycloak authorization-code request URL
  with PKCE S256 and issues HttpOnly, SameSite=Lax `ts_oidc_state` /
  `ts_oidc_verifier` cookies. Fails closed with 500 when OIDC settings are unset.
- `generate_state()` and `build_authorization_url()` helpers in
  `backend/app/api/auth.py`.
- `backend/tests/test_auth.py`: 2 tests for the login start (now 20 total).

### Known issues
- `/api/v1/auth/callback` is not implemented, so the state/verifier cookies are
  issued but never consumed; `redirect_uri` is omitted until that route exists.
- Login/logout completion, session cookies, and role-based access remain
  unimplemented. See STATUS.md.

## 1.7.0 — work-in-progress checkpoint

Partial code published for continued development. Known issues: STATUS.md.

## 1.6.0 — work-in-progress checkpoint

### Fixed
- `backend/app/main.py` was a one-line stub in the published checkpoint; the
  `create_app()` factory is restored (CORS, plugin router, `/healthz`, startup
  schema init and seeding). The backend could not be imported or served before.
- `app/__init__.py` imported the auth router, which failed at import time on
  `from app.models.auth import ... Role ...` (no such symbol). Fixed.
- Removed the committed scratch file `backend/app/main.pyn`.

### Added
- `backend/app/api/auth.py`: PKCE S256 verifier/challenge generation
  (`generate_pkce_verifier`, `generate_pkce_challenge`, `generate_pkce_pair`),
  constant-time `verify_pkce` (rejects `plain`), and RFC 6749 §4.1.2 callback
  validation (`validate_callback_params`) covering provider `error`, state CSRF
  match and mandatory PKCE verifier, plus `parse_callback_params`.
- `backend/tests/test_auth.py`: 18 targeted tests for the above.

### Notes
- OIDC login/logout is still **not** implemented; `auth-oidc` stays
  `in_progress` with the remaining steps listed in PLAN.md.
- 72 backend tests pass; no live Keycloak run this round.

Partial code published for continued development. Known issues: STATUS.md.

## 1.5.0 — work-in-progress checkpoint

Partial code published for continued development. Known issues: STATUS.md.

## 1.4.0 — work-in-progress checkpoint

### Added
- Copy-to-clipboard button for `.lsp.json` configuration on plugin detail page
  - Users can now easily copy the generated LSP configuration to fix issue #379
  - Button appears next to the ".lsp.json Configuration" heading
  - Copies formatted JSON to clipboard with a single click

Partial code published for continued development. Known issues: STATUS.md.

## 1.3.0 — work-in-progress checkpoint

### Added
- "Has LSP Config" filter checkbox in marketplace browse page
  - New checkbox filter alongside existing category dropdown
  - Persists filter state in URL query params (`has_lsp=true`)
  - Backend already supported `has_lsp` filter; now exposed in UI
  - 2 new frontend tests for checkbox rendering and filter behavior
  - Total: 54 backend tests, 18 frontend tests all passing

Partial code published for continued development. Known issues: STATUS.md.
Partial code published for continued development. Known issues: STATUS.md.

## 1.2.0 — work-in-progress checkpoint

Partial code published for continued development. Known issues: STATUS.md.

## 1.1.0 — work-in-progress checkpoint (2026-10-30)

### Verified
- All 54 backend tests pass (pytest)
- All 16 frontend tests pass (vitest)
- Frontend typecheck (tsc --noEmit) and production build (vite build) succeed
- API endpoints verified via test client:
  - GET /api/v1/plugins returns 15 seeded plugins with pagination, search, filtering
  - GET /api/v1/plugins/1/lsp-config returns valid .lsp.json with TypeScript LSP config

### Notes
- Docker compose not verified at runtime (no Docker daemon in this environment)
- Keycloak OIDC authentication (auth-oidc) remains planned

## [1.0.0] — 2026-10-22 (checkpoint)

### Added
- Plugin submission & review workflow (issue #984 reference)
  - `POST /api/v1/submissions` creates plugin submissions with validation (name, email, source URL, category, plugin.json config)
  - `GET /api/v1/submissions` lists all submissions with status filtering (pending/approved/rejected)
  - `PATCH /api/v1/submissions/{id}/review` approves or rejects submissions with reviewer notes
  - On approval, automatically creates a published plugin from the submission data
  - Duplicate detection: rejects submissions for existing source URLs or pending duplicates
- Frontend submission page (`/submit`) with form validation
  - Client-side validation for required fields, email format, URL format, JSON syntax
  - Accessible form with proper label associations
  - Success state with confirmation message
  - Error handling for API failures
- "Submit Plugin" link in marketplace header
- 12 new backend tests covering submission CRUD, validation, approval/rejection flow
- 7 new frontend tests covering form rendering, validation, submission, and error states
- Total: 54 backend tests, 16 frontend tests all passing

## [1.0.0] — 2026-10-15

### Added
- Plugin marketplace backend with FastAPI + SQLAlchemy + SQLite
- `GET /api/v1/plugins` with pagination, search, and category/author/tag/LSP filtering
- `GET /api/v1/plugins/{id}` and `GET /api/v1/plugins/by-slug/{slug}` detail endpoints
- `GET /api/v1/plugins/{id}/lsp-config` endpoint that generates `.lsp.json` from plugin LSP server definitions (fixes issue #379)
- LSP configuration engine (`app/services/lsp_config.py`) with deterministic generation, validation, and migration of marketplace-level configs to per-plugin files
- Seed data for 11 LSP plugins (issue #379) and Vue/Volar LSP plugin (issue #232)
- Health check endpoint (`GET /healthz`)
- React + TypeScript + Vite frontend with marketplace browse, plugin detail, and LSP config views
- Typed API client derived from backend routes
- Dockerfile and Compose configuration for backend, frontend, and Keycloak
- CI pipeline (GitHub Actions) with backend pytest, frontend build/test, Docker builds
- 42 backend tests covering API endpoints, LSP config engine, persistence, and boundary conditions
