# CLAUDE.md

This file provides guidance to Claude Code (claude.ai/code) when working with code in this repository.

Project conventions are in `AGENTS.md`. Two that are easy to miss: access checks go through `lms/lms/permissions.py` helpers rather than inline role checks, and user-visible text is wrapped in `__()` (Vue) or `_()` (Python) for translation. Fixing a bug also means checking its siblings (see `AGENTS.md`). This file covers how to run things and how the pieces fit together.

## This fork

This repository is a fork of `frappe/lms` run as Gradex (mygradex.com), a CBSE coaching site. Feature branches go to `develop` by PR. Production is built only from `main`, so work that has not reached `main` is not deployed. See "Fork features" and "Deploy" below.

## Commands

This is a Frappe app. Nothing runs standalone: the backend needs a bench, and the frontend dev server talks to it.

**Docker dev stack.** Where there is no local bench, it runs in Docker (compose project `lms`, site `lms.localhost`, http://lms.localhost:8000/lms), with a local override kept outside the repo in `~/frappe-lms-dev/`. The checkout is bind-mounted into the bench, so edits are live.
```bash
# from docker/
docker compose -f docker-compose.yml -f ~/frappe-lms-dev/docker-compose.dev.yml -p lms up -d
# bench and yarn commands run inside the container
docker exec lms-frappe-1 bash -lc 'cd frappe-bench && bench --site lms.localhost migrate'
docker exec lms-frappe-1 bash -lc 'cd frappe-bench/apps/lms/frontend && yarn vitest run src/tests/Exams.test.ts'
```
Use the container for frontend commands too: it has Node 24 and the `@framework/ui` link. A build there can rewrite the tracked `frontend/components.d.ts` and `frontend/yarn.lock`; do not commit that noise.

**Backend (run from the bench directory, `frappe-bench/`; the site is `lms.localhost` in the Docker stack)**
```bash
bench start                                              # web, workers, scheduler, socketio
bench --site learning.test migrate                       # after changing doctypes or patches
bench --site learning.test run-tests --app lms           # full Python suite
bench --site learning.test run-tests --app lms --module lms.lms.test_schedule_utils   # one module
bench --site learning.test run-tests --app lms --module lms.tests.api.test_api       # one module
```
Frappe's `run-tests` also takes `--test <name>` for a single test method; check `bench run-tests --help` on the installed version. Python tests must create the users they act as (see `lms/lms/test_helpers.py`).

**Frontend (from `frontend/`)**
```bash
yarn dev                                    # Vite dev server; proxies API calls to the bench
yarn build                                  # writes lms/public/frontend/ and copies index.html to lms/www/_lms.html
yarn test                                   # Vitest, single run
yarn vitest run src/tests/Quiz.test.ts      # one Vitest file
yarn test:watch
```
`lms/public/frontend/` and `lms/www/_lms.html` are build output and are not committed. The `build` script also builds a second entry, `vite.signup-select.config.js`.

**End-to-end (from the repo root)**
```bash
yarn test-local                             # Playwright with its UI
npx playwright test e2e/quiz.spec.ts        # one spec; needs a running bench
PLAYWRIGHT_BASE_URL=http://lms.localhost:8000 npx playwright test e2e/quiz.spec.ts   # default is lms.test:8000
```
`e2e/global.setup.ts` creates the authenticated state that the `e2e` project depends on.

**Other directories**: `.guard/` holds the pull request review rules (`rules.md`), which apply on top of `AGENTS.md`. `docs/superpowers/` holds design specs and implementation plans for features. `skills/frappe-learning/` is a product-explainer skill for AI assistants.

**Lint and format**: pre-commit runs ruff (lint and format, tab indent, line length 110), prettier and eslint on staged files. Run `pre-commit run --all-files` to check everything. A hook that rewrites a file fails the commit, so stage the rewritten file and commit again. The hooks run only where `pre-commit` is installed; the Docker container does not ship it or ruff.

**Environment**: Python 3.14 (`pyproject.toml`), Node 24 or later (root `package.json`). `frontend/node_modules/@framework/ui` must be a symlink to `apps/frappe/ui`. `package.json`'s `link:../../frappe/ui` only resolves from a bench, and `vite.config.js` throws with the fix command when it does not. Git worktrees hit this, so re-link by hand there.

## Architecture

**Two halves, one app.** The Frappe backend in `lms/` owns data, permissions and business rules. A Vue 3 SPA in `frontend/` (built with frappe-ui) is served at `/lms` through `lms/www/_lms.html`. The SPA calls the backend by dotted method path (`call('lms.lms.utils.get_lesson')`, `createResource({ url: 'lms.lms.api.get_badges' })`), so the method name is the contract between the two halves. A grep for a method name finds both ends.

**Backend layers**
- `lms/lms/doctype/`: controllers hold validation and state changes. The lesson controller is `lms/lms/doctype/course_lesson/course_lesson.py`, with its tests beside it.
- `lms/lms/api.py`: whitelisted entry points for writes and most actions.
- `lms/lms/utils.py`: read paths for lists and pages (course outlines, lessons, quizzes, progress). The frontend reads most pages through these.
- `lms/lms/permissions.py`: the single access-control layer for courses, batches, lessons, assessments and lesson media. Permission hooks in `lms/hooks.py` (`permission_query_conditions`, `has_permission`, `has_website_permission`) route to it, so a check written inline in one place drifts from the rest.
- `lms/hooks.py` wires the rest: `doc_events`, `scheduler_events`, `override_doctype_class`, `override_whitelisted_methods`, website routes, and `after_migrate`. A behavior change that looks like it belongs in one controller may be wired elsewhere; grep `hooks.py` first.
- `lms/patches.txt` plus `lms/patches/`: data migrations for existing sites. A schema change that affects live data needs a patch entry.

**Lesson content is EditorJS blocks.** A lesson's `content` is a JSON block list. Quizzes, assignments and programming exercises are embedded as blocks, and the content is the source of truth. `lms/lms/lesson_assessments.py` reads the blocks into `Course Lesson.assessments`, which is a queryable index derived from them. The lesson save and the backfill patch both use that one reader, so changes to the block shape must go through it. Legacy `body` macros (`lms/lms/md.py`) are still honored.

**Frontend layers**
- `frontend/src/routes.js` is the route table, separate from `router.js` so tests can load the real table. `router.js` adds the navigation guard: it checks setup state through `lms.lms.onboarding.get_setup_state` and the user's persona before a page loads.
- Forms such as course, chapter, batch and enrollment open as child routes, handled by `composables/useFormRoute.ts`. Closing a form pops history only if the form itself pushed the entry, so a deep link is not broken.
- `frontend/src/pages/` holds one component per route. Shared pieces live in `components/`, shared logic in `composables/`, and session, user and settings state in `stores/` (Pinia).
- Real-time updates go through `socket.io-client` (`src/socket.js`); the app provides `$socket`, `$user` and `$allUsers` to components.
- `frontend/src/tests/` holds about 270 Vitest suites, many of them mount tests and a11y checks; `setupFiles` registers the `v-safe-html` directive the way `main.js` does.

**Concurrency.** Enrollment, lesson locking and other counts that must not race use `lms/lms/locking.py` (`locked_count`, `locked_get_all`). They take row locks, so call them after the transaction's own insert and filter on indexed columns, or they can deadlock.

### Fork features

These do not exist upstream. Designs and plans are in `docs/superpowers/`.

- **Paper tests** (`lms/lms/exams.py`, `exam_split.py`, `LMS Exam*` DocTypes, `frontend/src/pages/Exams/`): staff create tests and enter marks, an admin approves, students read. The DocTypes grant nothing to LMS roles, so the whitelisted methods are the only way in and each must check the caller (`can_work_exam`, `can_approve_exam`). The class and stream are parsed from the batch title (`class_from_title`).
- **Online registration** (`lms/lms/registration.py`, `whatsapp.py`, `Student Registration`): `router.js` sends a new student to `/registration` before any other page, and the state call fails open. Mobile OTP goes through the WhatsApp Cloud API, with credentials in site config. The class list in `registration.py` must match the DocType's Select options.
- **Guest pages**: the site root renders the SPA in place, so guests get the landing page (`frontend/src/pages/Landing/`) at `/`. `/programmes` is server-rendered from `lms/www/programme*.py`, not by the SPA, and shows only published records.
- **Raven chat** (`lms/lms/raven_chat.py`, `raven_retention.py`, `lms/raven_provider.py`): restricts what students can see and share, and gives chat staff their access, through `doc_events` on Raven's DocTypes. `raven` and `raven_integration` are optional apps, so importing `lms` must not require either.
- **Disha** (`gradex_agent`): the assistant is a separate app in the private `gradex-disha` repository, not in this one.

## Deploy

`scripts/deploy/deploy.sh` (subcommands and options are documented at the top of the script; settings come from `deploy.env`, see `deploy.env.example`) builds the image from `docker/prod/` using the tip of `origin/main` plus `gradex-disha`'s `main`, whatever is checked out locally. It backs up before every deploy. Migrations run only with `deploy --migrate`, so pass it for schema changes or patches. `docker/prod/Containerfile` also installs Raven and `raven_integration`.

**Tests map to the layers.** `lms/tests/` and the colocated `lms/lms/test_*.py` hold server tests, with `lms/tests/security/` covering access rules and `lms/tests/api/` covering whitelisted methods. `e2e/` holds Playwright flows for course creation, batches and quizzes.
