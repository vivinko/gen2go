# Repository Guidelines

## Project Structure & Module Organization
- `src/` – TypeScript/React source. Entry at `src/index.tsx`; main UI in `src/app/`. Styles in `src/styles.scss`.
- `src/**/__tests__/` – Unit tests (also `*.test.tsx`).
- `public/` – Dev server static files (e.g., `index.html`).
- `dist/` – Build outputs (`js/gen2go-chat.js`, `css/gen2go-chat.css`).
- `lib/` – Type declarations and published artifacts.

## Build, Test, and Development Commands
- `npm start` – Run webpack dev server on `http://localhost:3000` serving `public/`.
- `npm run dev` – Development build to `dist/` (no server).
- `npm run build` – Production build to `dist/` (UMD library `gen2go-chat`).
- `npm test` / `npm run test:watch` / `npm run test:coverage` – Jest tests.
- `npx tsc --noEmit` – Type-check only.

## Coding Style & Naming Conventions
- Language: TypeScript with React; strict mode enabled.
- Indentation: prefer 2 spaces; match surrounding code and avoid unrelated reformatting.
- Naming: React components `PascalCase`; variables/functions `camelCase`; files `lowercase` (e.g., `app.tsx`, `utils.tsx`).
- Imports: use explicit extensions `.ts/.tsx`; alias `Plugins` maps to `src/plugins/`.

## Testing Guidelines
- Framework: Jest (`jsdom`) with Testing Library.
- Location/patterns: `src/**/__tests__/*` and `src/**/*.(spec|test).(ts|tsx)`.
- Aim to cover message flows, session handling, attachments, and utils.
- Run `npm run test:coverage` before PRs; snapshot tests only when necessary.

## Commit & Pull Request Guidelines
- Commits: imperative subject, concise summary; English or Japanese accepted. Reference issues (e.g., `Fix #123`).
- PRs: include description, rationale, and screenshots/GIFs for UI changes. List test coverage areas and manual test steps.
- Checks: ensure `npm test` and `npm run build` pass locally.

## Security & Configuration Tips
- Environment: `.env` loaded via `dotenv-webpack`. Key var: `ENDPOINT` (API base).
- Do not commit secrets; `.env` is git-ignored.
- Runtime options via `window.gen2goOptions` (e.g., `layoutMode`, `sidebar`, `userKey`, `enableAttachment`). Document any new options in code and tests.

## Agent-Specific Instructions
- Keep changes minimal and focused; avoid drive-by formatting.
- Update or add tests and brief docs when modifying behavior.
