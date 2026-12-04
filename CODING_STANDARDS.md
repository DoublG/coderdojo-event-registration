# Coding standards and code quality

How code is written, checked and measured here: the standards, the linting and formatting setup, the
tests and what they cover, and how complex the code is. For developers (and AI agents) changing the code.
Measured on **4 December 2026** (with the chat; the figures of 2 October 2026 where a change is shown); rerun the measurements ([Measuring again](#measuring-again)) every quarter.

The conventions themselves, with their reasons, live in [`CLAUDE.md`](CLAUDE.md): that file is the
authority, and this one gathers the standards, the tools that enforce them and the figures. The data model
is in [`DATA_MODEL.md`](DATA_MODEL.md), versions and audits in [`MAINTENANCE.md`](MAINTENANCE.md), load
and capacity in [`CAPACITY.md`](CAPACITY.md), memory per function in [`MEMORY_PROFILE.md`](MEMORY_PROFILE.md).

**In short:**

- **Lint, format and security rules are enforced** on every push and pull request by Ruff (`ruff check`,
  `ruff format --check`, `ruff check --extend-select S`), with `mypy`, `pip-audit`, `manage.py check --deploy`
  and CodeQL alongside. The editor in the devcontainer formats and sorts imports on save with the same Ruff.
- **1,704 tests** (19,900 lines of test code for 38,800 lines of code, 4 December 2026) run on every change, with a summary on
  each run's page and failures marked on the line where they failed. About twenty **guard tests** fail when
  new code forgets a project rule (privacy, audit log, admin, translations, security headers, ...).
- **Coverage: 93% of the site's code** (statements and branches); 88% counting the seeders and import
  commands that only run on a developer's machine. What isn't covered is mostly error paths of business
  rules, the ASGI routing glue and a few segment attributes.
- **Complexity is low and kept low:** an average cyclomatic complexity of 3.4, 83% of the 2,230 functions
  rank A, and **no function of the site is over 20**. Ten had grown past it with the chat (Ruff's `C901`
  counts fewer paths and let them through); they were split on 4 December 2026, and the Code audit now runs
  `quality/complexity_gate.py`, which fails any new one as radon counts it, seed code excepted.
- **The apps are layered:** `lint-imports` (import-linter) fails an app that imports a layer above its own,
  locally and in CI ([Layers between the apps](#layers-between-the-apps)).
- **Types are checked:** mypy checks every module that isn't a view, form, admin, model, template tag,
  migration, command or test (listed in `pyproject.toml`, fully annotated), on every push too; those
  others aren't type-checked (see "Type checking").
- **Not checked:** a minimum coverage. The coverage and complexity figures are a map, not a gate: measured
  every Monday by the **Code quality** workflow (its summary shows the change since the previous week),
  and by hand for the dated figures in this file.

---

## Contents

1. [Production code and development-only code](#production-code-and-development-only-code)
2. [Coding standards](#coding-standards)
3. [Linting and formatting](#linting-and-formatting)
4. [Tests](#tests)
5. [Test coverage](#test-coverage)
6. [Complexity and maintainability](#complexity-and-maintainability)
7. [Layers between the apps](#layers-between-the-apps)
8. [Type checking](#type-checking)
9. [Accessibility](#accessibility)
10. [Commits, reviews and keeping documents current](#commits-reviews-and-keeping-documents-current)
11. [Measuring again](#measuring-again)

---

## Production code and development-only code

`scripts/deploy.sh` ships the working tree minus its `EXCLUDES_RE`; everything else in this repository is
for developers. Where the line runs:

| What | Where | On production? |
|---|---|---|
| **The site** | the apps (`accounts/`, `api/`, `applications/`, `content/`, `core/`, `dojos/`, `events/`, `geo/`, `mailing/`, `monitoring/`, `notifications/`, `pathways/`, `privacy/`), `website/` (settings, URLs, ASGI, Celery), `locale/`, `main.py`, `manage.py` | **yes**: this is production code |
| Its dependencies | `requirements.txt` | **yes**, installed by every deploy |
| The web server's config | `gunicorn.conf.py` (the cap of requests per worker) | **yes**, read by gunicorn from `~/app` |
| Tests | `*/tests.py`, `*/testing.py` | shipped inside the apps, never run there |
| Seeders | `*/management/commands/seed_*.py`, `applications/seeding.py`, `accounts/seed_credentials.py`, `pages/seed_translations.py` | shipped inside the apps; demo data, run only in the devcontainer (`.devcontainer/start.sh`). The ones that matter in production are idempotent and safe: `load_mail_templates` (create-only, run by `deploy.sh`) |
| Import commands | `*/management/commands/import_*.py` | shipped, but their libraries (`geopandas`, `pandas`, ...) are only in `requirements-dev.txt`, so they only work in development |
| Development-only commands | `totp_code`, `simulate_bounce` | refuse to run without `DEBUG` |
| Development-only switches | django-debug-toolbar, django-silk | only while `DEBUG` (or `SILK`) is on; neither is installed on production |
| The development environment | `.devcontainer/` (Docker Compose, nginx, MySQL, Redis, Mailpit, phpMyAdmin, 2FAuth, `start.sh`, certificates) | **no** |
| Developer tooling | `requirements-dev.txt`, `pyproject.toml` (Ruff, coverage), `loadtest/`, `quality/`, `user-journeys/` | **no** |
| Deploying | `scripts/deploy.sh` | **no**: runs from a developer's machine, or on GitHub for a push to `demo` (`deploy-demo.yml`) |
| CI | `.github/` (workflows, `scripts/test_report.py`) | **no**: runs on GitHub |
| The help centre | `docs/` | **no**: published to GitHub Pages by its own workflow |
| Documents | `README.md`, `MAINTENANCE.md`, `SECURITY.md`; `CLAUDE.md`, `DATA_MODEL.md`, `CAPACITY.md`, `MEMORY_PROFILE.md`, this file | the first three ship (harmless); the others don't |

So **a change to production code** is anything in the apps (other than tests and seeders), `website/`,
`locale/`, `requirements.txt` or `gunicorn.conf.py`: it needs its tests, goes through CI,
and reaches the site at the next `deploy.sh`. A change to the devcontainer needs a container rebuild (or the
restart its file says), never a deploy.

## Coding standards

**Python.** Python 3.14 (`target-version` for Ruff is 3.12, the oldest syntax allowed), Django 6.1.

- **Style is Ruff's formatter**: 119 characters a line, double quotes, imports sorted by Ruff (`I`). Don't
  format by hand, and don't argue with it: `ruff format .` decides.
- **Write like the surrounding code**: its naming, its comment density, its idiom. Comments say *why*,
  in full sentences, where the code can't; docstrings on modules and on anything with a rule behind it.
- **Names** in the domain's words, with the nomenclature of `CLAUDE.md` (*Champion*, *Mentor*, *Ninja*,
  *Youth mentor*, *Badge*, *Belt*); in code and in the interface alike.
- **No f-strings in translatable text**, no `print` in the site, logging through `logging.getLogger(__name__)`.

**Django conventions** (each one in `CLAUDE.md` with its reason):

| Rule | Where |
|---|---|
| **Rules live in services; views only call them** and turn their error into a message | `dojos.team`, `events.registrations`, `events.awards`, `events.attendance`, `applications.services`, `accounts.child_accounts`, `accounts.two_step`, `accounts.login_links`, `mailing.services.send`, `privacy.erasure`, ... |
| **Access goes through one helper**, and a page you may not see is a 404, not a 403 | `dojos.access.require_dojo_access`, `accounts.organisation.require_area` |
| **Every form's texts are on the `Form`, translated**; a template renders `{{ form }}` | `core/forms.py`, `SiteFormTextsAreTranslatedTests` |
| **No inline JavaScript**: no `onclick=`, no `hx-on`, scripts only with the CSP nonce | `SecurityHeadersTests` scans every template |
| **A model's `__str__` never queries** (it breaks under ASGI) | `StrNeverQueriesTests` |
| **Distances in the database** with `geo.functions.DistanceSphere`, never `Distance()` or Python | `dojos/search.py` |
| **Uploads through `core.uploads`**: `UploadedImageField`, document validators | `UploadGuardrailTests` |
| **`QuerySet.update()` skips signals and the audit log**: use `save()` where either matters | the audit log, upload cleanup, cache clearing |
| **A new model or field** gets its privacy classification and its audit-log decision in the same change | `EveryFieldIsClassifiedTests`, `AuditLogCoverageTests` |
| **The Django admin stays fully usable** for every model | `AdminStaysFullyUsableTests` |
| **Every migration is committed** with the model change | `makemigrations --check` in CI |
| **Settings come from the environment** (`env(...)` with a default); secrets never in the code | `website/settings.py` |

**Templates and front end.** Server-rendered templates with htmx; plain HTML and CSS for what needs no
server; JavaScript only in `core/static/core/js/bundle.js`. Third-party browser code is vendored, never from
a CDN (`VendoredHtmxTests`). Every text in a template is translated (`{% translate %}`).

**Languages.** Everything a person sees is in English, Dutch (informal *je*) and French (*vous*):
`makemessages`, translate, `compilemessages`, commit the `.po` and `.mo` (`CLAUDE.md`, "i18n"). The help
centre has its own catalogs (`docs/README.md`).

## Linting and formatting

Everything is **Ruff**, pinned in `requirements-dev.txt` (the same version locally and in CI), configured
in `pyproject.toml`:

| Rules | What they catch |
|---|---|
| `E`, `W` (pycodestyle) | style errors and warnings; line length is left to the formatter (`E501` off) |
| `F` (pyflakes) | unused imports and variables, undefined names |
| `I` (isort) | import order |
| `B` (flake8-bugbear) | likely bugs: mutable defaults, `zip()` without `strict=`, ... |
| `DJ` (flake8-django) | Django pitfalls: `null=True` on text fields, model method order, ... |
| `UP` (pyupgrade) | old syntax where newer Python has a better form |
| `S` (flake8-bandit), **separately** | security: SQL built from strings, `eval`, weak hashes, XML parsing, ... |

- **Security rules** run on their own (`ruff check --extend-select S .`), so they never block a quick
  local lint. Tests, seeders, `user-journeys/` and `loadtest/` are left out in `pyproject.toml`. A finding on a
  line that is fine gets `# noqa: Sxxx` **with its reason** on the line above; never a bare `noqa`.
- **Formatting**: `ruff format .` (CI runs `ruff format --check .`). Migrations are left alone.
- **In the editor**: the devcontainer installs Ruff's VS Code extension and formats Python on save, with
  imports sorted, using the Ruff from `requirements-dev.txt` (`.devcontainer/devcontainer.json`). A container
  rebuild picks it up.
- **Before a commit (optional)**: `.pre-commit-config.yaml` runs ruff's lint and format plus a few safety
  checks (merge-conflict markers, private keys, files over 5 MB) on the staged files, once someone ran
  `pre-commit install` (`CONTRIBUTING.md`). Its ruff `rev` stays equal to `requirements-dev.txt`'s ruff.
- **Locally** before pushing:

  ```sh
  ruff check . && ruff check --extend-select S . && ruff format --check .
  python manage.py makemigrations --check --dry-run
  ```

**In CI** (GitHub Actions; details in `MAINTENANCE.md`, "Code audits"):

| Workflow | Checks |
|---|---|
| **Tests** (`tests.yml`) | missing migrations; the whole test suite against MySQL 8.4 and Redis 7.2; the results summary |
| **Code audit** (`audit.yml`) | `ruff check`, `ruff format --check`, the complexity gate (`quality/complexity_gate.py`), the security rules, `pip-audit` over both requirement files, `manage.py check --deploy` with `DEBUG` off, CodeQL |
| **Deploy to demo** (`deploy-demo.yml`) | on a push to `demo`: the Tests workflow, then `scripts/deploy.sh` to Level27 when it passes |
| **Help centre** (`docs.yml`) | the Sphinx build with warnings as errors, in three languages |

**Not checked automatically**, on purpose for now: a minimum coverage (measured, not gated; see its
section).

## Tests

**Running them** (inside the devcontainer, `CLAUDE.md`, "Commands"):

```sh
python manage.py test --debug-mode                      # everything, about 6 minutes
python manage.py test events                            # one app
python manage.py test events.tests.BookingTests         # one class
```

**How tests are written:**

- **Route tests** check the status code, the template, the gating (anonymous, the wrong role: 404 or 403)
  and **the database effect of a POST**, not only the response.
- **Services are tested directly**, including their refusals (the error and its message).
- **Concurrency** is tested with real threads in a `TransactionTestCase` (`BookingConcurrencyTests`), and so
  are Channels consumers (their database access runs on another thread).
- **Celery tasks** are called as functions, never `.delay()`. **Files** go to a throwaway `MEDIA_ROOT`
  (`core.testing.TempMediaMixin`). **Logins** through `core.testing` (`login_data`, `login_verified`).
- **New behaviour comes with its test** in the app's `tests.py`; a bug fix with a test that fails without it.

**Guard tests** enforce project rules on all code, including code not written yet:

| Test | Fails when |
|---|---|
| `privacy.tests.EveryFieldIsClassifiedTests` | a field of any model has no GDPR classification |
| `privacy.tests.ExportCoverageTests` | a model with personal data isn't in a person's data export |
| `core.tests.AuditLogCoverageTests` | a model has no audit-log decision |
| `core.tests.AdminStaysFullyUsableTests` | a superuser can't add, change or delete a registered model |
| `core.tests.StrNeverQueriesTests` | a model's `__str__` runs a query |
| `core.tests.SiteFormTextsAreTranslatedTests` | a form shows an untranslated label or help text |
| `core.tests.LazyOnlyAtModuleLevelTests` | the site calls `lazy()` inside a function (a new class each call, [`MEMORY_PROFILE.md`](MEMORY_PROFILE.md)) |
| `events.tests.EngagementTests.test_registrations_share_one_object_per_session_and_dojo` | the nightly engagement rebuild copies a session or dojo per booking again |
| `core.tests.SecurityHeadersTests` | a header is missing, or a template has an inline event handler |
| `core.tests.VendoredHtmxTests`, `FontsTests`, `geo.tests.MapWidgetAssetsTests` | a page loads a script or font from another site |
| `api.tests...test_the_schema_never_holds_sensitive_fields` | the API's schema exposes health, criminal or security data |
| `monitoring.tests.CapacityModelTests.test_every_growing_table_exists` | the capacity model names a table that's gone |

**Results on GitHub:** every Tests run shows a summary on its page (totals, a table per app, each failed
test with its traceback, the slowest tests), marks each failure on the line where it failed, and keeps the
JUnit XML 30 days; the README's badge shows `main`'s result.

## Test coverage

Measured with **coverage.py over the whole suite, branches included** (configured in `pyproject.toml`:
tests, migrations and tooling left out).

![Test coverage per app](quality/charts/coverage-per-app.png)

| | Statements | Branches | Covered (statements and branches) | Lines only |
|---|---:|---:|---:|---:|
| The site's own code | 18,777 | 4,140 | **93%** (94% on 2 October) | 95% |
| Seeders and import commands (development only) | 1,919 | 642 | 52% | 54% |
| Other management commands | 265 | 64 | 49% | 51% |
| **Everything** | 20,961 | 4,846 | **88%** (1,997 lines and 1,007 branches not run) | 90% |

The chat (`conversations`, 3,500 statements, new since October) is at 89%: what's left is mostly the
error paths of push and of reading replies from the mailbox, and a few pages' no-JavaScript fallbacks.

**What's covered well:** the business rules and their services (registrations, teams, awards, onboarding,
mail, privacy, sign-in), every page's gating, the API, monitoring, and every guard rule above. Most apps' own
code is at 91–99%.

**What isn't, and why:**

| Not covered | Where | Why, and whether to close it |
|---|---|---|
| Seeders and import commands | `seed_*`, `import_*` (51%) | development-only; they run whenever the devcontainer seeds its database, which is their real test. Leave. |
| Rule-violation branches of services | e.g. `dojos/team.py` (86%): "already handled", "the champion can't be removed", "only active members"; `accounts/invitations.py` (84%) | the refusals of a rule nobody tests yet. **Close these**: a refusal that silently stopped working is a real bug. |
| Segment attributes | `campaigns/segmentation/attributes/changes.py` (66%), `event.py` (71%) | the validation and sentence of "stage changed" and event rules. Close when touching segments. |
| Admin actions | `applications/admin.py` (80%), `mailing/admin.py` (89%) | the technical fallback; the dashboard pages are covered. Low priority. |
| Error paths of outside services | `mailing/bounce.py` (90%), `geo/geocoding.py` (83%) | mailbox and Nominatim failures; partly covered with mocks. |
| Routing glue | `website/asgi.py`, `notifications/routing.py`, `conversations/routing.py` (0%) | loaded by the server, not by tests (consumers are tested directly). A smoke test could import them. |
| Thin task wrappers | `*/tasks.py` (60–80%) | one-line Celery wrappers around tested functions. Leave. |

**How we use coverage** (good practice):

- **Coverage is a map, not a target.** It shows what no test runs; it can't show that a test checks the right
  thing. A test that runs a line without asserting its effect counts as covered. So there's no minimum in CI:
  a number to hit invites tests written for the number.
- **Branch coverage, always.** Line coverage hides the `else` nobody takes: the refusals above are exactly that.
- **Cover rules first.** Services, access checks and anything that decides about people's data or money-like
  limits (places, waiting lists, consent) should be close to 100% including their refusals; glue, admin
  fallbacks and seeders matter less.
- **Don't let it drop.** A change that lowers its app's coverage needs a reason; the quarterly measurement
  shows the trend per app.
- **A bug gets a test that fails without the fix** (as the booking race did), so it can't come back.

## Complexity and maintainability

Measured with **radon**: cyclomatic complexity per function (the number of independent paths through it) and
the maintainability index per module, over the same code as coverage (tests and migrations left out):
38,800 lines in 409 files.

![Complexity ranks](quality/charts/complexity-ranks.png)

| Rank | Complexity | Functions | Before the split (4 Dec) | Meaning |
|---|---|---:|---:|---|
| A | 1–5 | 1,846 (83%) | 1,825 | simple |
| B | 6–10 | 288 | 271 | fine |
| C | 11–20 | 90 | 81 | review when you change it |
| D | 21–30 | 2 | 10 | seeders (before: 8 of the site's) |
| E, F | over 30 | 4 | 6 | seeders (before: 2 of the site's) |

Average: **3.41** (3.44 before the split, 3.2 on 2 October). Every function over 20 is seed code; the
highest of the site itself is 20 (`conversations.queries._listed_chats`), then 19
(`accounts.sign_in.requirements_for`).

![The most complex functions](quality/charts/most-complex.png)

**The ten that had grown past 20, split on 4 December 2026** (the behaviour unchanged; the whole suite,
1,704 tests, as the check). They came with the chat, the report settings and the sign-up questions, and Ruff
let them through: mccabe doesn't count `and`/`or`, comprehensions or conditional expressions, so `bubbles` was
15 to Ruff and 51 to radon.

| Function | Before | After | How |
|---|---:|---:|---|
| `conversations.queries.bubbles` | 51 | 2 | `_BubbleLookups`: everything for a page of messages fetched once (`gather`, at most 15), then one small method per part of a bubble (reactions, ticks, what the viewer may do) |
| `reports.config.to_viewer` | 31 | 10 | `_map_columns`, shared with `to_stored`, renames the columns in the lists, settings and sort; `_viewer_filter` per filter |
| `conversations.queries.chat_list` | 29 | 9 | `_listed_chats` (each section's chats), `_with_pins_and_archive`, and `_title`, now shared with `chat_title` instead of a copy |
| `conversations.queries.link_previews` | 25 | 18 | `_linked_pages` (the links in a message) and `_card` |
| `conversations.services._checked_body` | 25 | 4 | one check per concern: the text, who posts, quote and thread, the send time |
| `conversations.views._page` | 25 | 11 | `_open_chat` (the open chat's context) and `_answering` |
| `conversations.announce._announce` | 24 | 6 | `_settled_without_mail` (read, muted, pushed, in tonight's summary) and `_mail_kind` |
| `reports.config.to_stored` | 24 | 9 | `_map_columns` and `_stored_filter` |
| `events.views.event_signup` | 22 | 12 | `_sign_up`: the posted sign-up and its errors |
| `conversations.services._deliver` | 21 | 9 | `_deliveries` and `_tell_the_team` |

`.github/scripts/test_report.py`'s `summary` (22, CI tooling) was split the same day, so the gate has no
exceptions.

**The six hotspots, split on 2 October 2026** (the behaviour unchanged, the whole suite as the check):

| Function | Before | After | How |
|---|---:|---:|---|
| `core.privacy_registry.Registry.register` | 28 | 6 | one check per rule in `FIELD_RULES`, run from a list; the field-name and subject checks apart |
| `events.engagement.rebuild` | 27 | 5 | a step per phase: sessions, registrations, the main dojo, the stage changes |
| `events.engagement._metrics` | 23 | 14 | a helper per figure (`_aimed_sessions`, `_missed_in_a_row`) |
| `privacy.erasure._Erasure._collect` | 23 | 11 | one way to find a person's rows per kind of subject; own rows and others' links apart |
| `events.views.event_signup` | 22 | 11 | `events.forms.SignUpForm` reads and checks the ticked children |
| `dojos.views.dojo_team_action` | 21 | 12 | `TEAM_ACTIONS`: a small handler per action, with what it needs |

**Maintainability index** (radon, 0–100, A above 19): every module ranks A. The chat's three large modules
ranked C (`conversations/services.py` 0.0, 1,560 lines; `views.py` 0.0; `queries.py` 5.8) and became
packages by area on 4 December 2026, each module re-exporting from `__init__.py` so callers didn't change:
`conversations/services/` (base, unread, live, team, opening, writing, polls, changes, reading, saved,
devices; the lowest `writing.py` 25.1), `conversations/queries/` (lists, bubbles, timeline, search; the
lowest `bubbles.py` 22.4) and `conversations/views/` (the shared helpers, the chat app, team chats, groups,
visitors; the lowest `chats.py` 22.4). A test that patches a name patches the module that holds it
(`services.live._broadcast`, `services.team.MAX_GROUP_FAMILIES`), and a module of a package calls a
name through its module when a test patches it (`live._broadcast`). The three large views modules that
were lowest on 2 October (`mailing/manage.py` 24.6, `accounts/views.py` 24.9, `dojos/views.py` 26.0) are
packages by area too (`dojos/views/`, `accounts/views/`, `mailing/manage/` and `campaigns/manage/`).

**Guidelines:**

- Keep functions at A or B. **Over 20 fails the Code audit**, counted as this page counts it:
  `python quality/complexity_gate.py` (radon, every `and`/`or`, comprehension and conditional expression a
  path). Ruff's `C901` (`max-complexity = 20` in `pyproject.toml`) runs too, but mccabe counts fewer paths:
  it let `conversations.queries.bubbles` grow to 51 (15 in Ruff's count). Split a function in the change
  that makes it grow; run the gate before pushing.
- A views module that gathers several pages grows into a package by area, re-exporting its views from
  `__init__.py` so `urls.py` and other imports don't change (as `dojos/views/` does).
- Seeders may stay long (they're scripts, exempt from `C901`), but `seed_ninja_history` (56) and
  `describe_account` (46) are hard to change safely: split them when they next need work.

## Layers between the apps

The apps form four layers; an app may import its own layer and the ones below, never one above. Within a
layer the apps may use each other (dojos and events need each other; the mail engine and the apps it mails
for too). `lint-imports` checks it (import-linter, the contract `[tool.importlinter]` in `pyproject.toml`),
also in the Code audit workflow.

| Layer | Apps | What it is |
|---|---|---|
| Top | `pages` | the site as visitors and the organisation meet it: the homepage, `/manage/`'s landing, the audit log page, `/health/`, the Django admin site |
| Across the domain | `api`, `campaigns`, `privacy`, `reports` | what reads every app: the API, campaigns and segments, the GDPR operations (export, erasure, retention), the organisation's reports |
| Domain | `accounts`, `applications`, `content`, `dojos`, `events`, `mailing`, `notifications`, `pathways` | the data and its rules, with the mail engine and the notifications they send through |
| Foundation | `core`, `geo`, `monitoring` | what every app builds on; knows no app |

- **When a lower layer needs something from a higher one, the higher one registers it** from its
  `AppConfig.ready()`, instead of the lower one importing it: the standard-image folders
  (`core.image_library.register_library`), `/metrics/`' mail queue (`monitoring.collect.register_source`),
  which campaigns use a mail template (`mailing.template_users`). Every app declares its personal data into
  the privacy registry, so it's foundation (`core/privacy_registry.py`).
- **Tests, test helpers (`testing.py`) and management commands may reach anywhere**: they're entry points
  run from outside, like the top layer.
- **A new app** picks its layer and gets its line in the contract.
- **Split on 2 October 2026:** `core` held the homepage and the management landing, which import most apps;
  they're the `pages` app now, and `core` imports none. Campaigns, segments and journeys left the mail
  engine for a `campaigns` app with their models (their tables kept their names, the content types moved,
  so permissions and the audit log follow), so the engine never depends on them.

## Type checking

**mypy with django-stubs' Django plugin, introduced gradually** (6 October 2026). The codebase was written
without type annotations; checking all of it at once gave hundreds of findings, mostly noise in views and
forms. So only the modules listed in `pyproject.toml`'s `[tool.mypy] files` are checked, and those are
fully annotated:

- **What's checked:** every module of the site that isn't a view, a form, an admin, a model, a template tag,
  a migration, a management command, a test or a `privacy.py` declaration: the services and rule modules,
  the Celery tasks, the caches, the segmentation, the mail engine, the privacy registry, export and
  erasure, the API's auth and client services, monitoring and geocoding (90 modules, 9 October 2026;
  the first seven on 6 October). A view's `request.user` is typed `User | AnonymousUser`, so a function that
  also takes a logged-out visitor says so (`dojos.access.managing_membership`), and one that needs a
  logged-in account gets it through a check that raises otherwise (`accounts.two_step._account`). Every
  function there has annotations
  (`disallow_untyped_defs`); what they import is read for its types, but its own errors aren't reported
  (`follow_imports = "silent"`). Libraries without type information are ignored.
- **Growing it:** a new module of that kind is written annotated and joins the list in the same change.
  Views, forms, admins, templates and tests stay unannotated; that's where the checker gives least.
  `warn_return_any` stays off: with everything above annotated it still finds 40 returns, nearly all a
  value from a `from_queryset` manager, the cache or django-otp (which have no types), each needing an
  annotated variable or a `cast` to say what it is.
- **Django specifics:** the plugin knows models, fields and lookups, and checks a `filter()`'s lookups
  against the model. A queryset carrying an annotation is typed with `WithAnnotations[Model, TypedDict]`
  from `django_stubs_ext` (a development package), imported only under `TYPE_CHECKING` (see
  `privacy.retention.with_inactive_since`). The site's managers are built as
  `class X(models.Manager.from_queryset(...))`, which the plugin can't type, so a result taken from one is
  annotated where it's assigned (`membership: DojoMembership | None = ...first()`). An import needed only for
  a type goes under `TYPE_CHECKING`, to avoid import cycles between the apps.
- **What it found in the first seven modules:** a lookup comparing a timestamp with a plain date in the
  retention job (Django made it a naive midnight and warned on every run); a milestone badge without a
  threshold (possible outside the form) that would have made marking attendance fail with a `TypeError`;
  a background-check decision whose required `reviewed_at` relied on the caller having set it; a field
  lookup that could in principle return a relation without a column; and `send()`'s documentation
  promising it took a dojo's id, which its foreign key wouldn't have accepted (no caller did). All fixed.
  The rest (9 October 2026) turned up no bug, only places where the code relied on something the checker
  can't see, now written so it can: an optional relation checked by its id and then used (`row.user_id`,
  then `row.user`), a dojo mailing's dojo taken as set (`campaigns.services._dojo_of`), a child's login
  taken as there after a separate check (`child_accounts._active_account`), a lambda's default argument
  standing in for `functools.partial`. Per-request memos on `HttpRequest` (`_sign_in_status`,
  `_account_navigation`) and attributes set on a row for its template (`Dojo.next_event`) carry a
  `type: ignore[attr-defined]`.
- **The layers hold for types too:** a type-only import goes under `TYPE_CHECKING`, and never upwards
  (`mailing.services.send` types its `campaign` as `Any`, since the mail engine may not import `campaigns`).
- **Running it:** `mypy` (no arguments: the configuration says what to check). It's a job in the Code audit
  workflow too (`types`), which installs the site's requirements and system libraries, since the plugin
  starts Django.

## Accessibility

The site aims at **WCAG 2.2 AA** on every page, public and management alike, in both themes. Checked on 6
October 2026: axe-core finds nothing on the 61 pages the user journeys visit, logged in as each persona, in the
light and the dark theme, and every page reflows at 320px wide.

- **Every page has a skip link and one `<main id="main">`** (both page shells, `core/base.html` and
  `core/_manage_shell.html`): the first Tab lands on *Skip to content*. The public menu is a `<header>`.
- **Headings never skip a level**, starting at the page's one `<h1>`: a form's section titles are `<h2>`
  (`cd-form__group-title`), with `<h3>` below them. Text a team writes in Markdown fits under the page's
  headings: `{{ text|markdownify }}` starts at `<h2>`, `|markdownify:3` under one of the page's `<h2>`s, and
  its levels are compressed so a lone `###` never jumps.
- **Form errors are read out**: Django points an invalid field's `aria-describedby` at `<id>_error`, which is
  the error list's id (`core/templates/core/forms/_help_and_errors.html`). Messages are `role="status"`.
- **A text in another language than the page is marked with it**: `{{ obj|localized:"field"|in_lang }}` wraps
  a fallback text in `<span lang>` (never in an attribute or `<title>`); a container of one gets
  `lang="{{ text.language }}"`. The *Only in …* note is in the page's language.
- **Contrast**: text uses the tokens' text colours (`--ink`, `--ink-muted`, `--primary-hover` for orange text
  on a raised surface), never a faded (`opacity`) row; a plain link gets `--secondary` in both themes; a page's
  own accent colour needs a dark-theme value too.
- **Targets of at least 24px** (WCAG 2.5.8): radios and checkboxes in forms are 24px, an icon button gets a
  24px box.
- **No empty table header**: an action column's `<th>` holds `<span class="visually-hidden">Actions</span>`.
  Something that scrolls sideways is focusable (`tabindex="0"`, a role and a name), and nothing makes the page
  wider than 320px (a long word in a preview: `overflow-wrap: anywhere`).
- **Many actions: one or two buttons, the rest in a menu button.** A card or top bar shows the usual next step
  as its button and puts the other actions in a `cd-menu` (`bundle.css`): a `<details class="cd-menu">` whose
  `<summary>` is the button and whose `.cd-menu__panel` holds links or submit buttons with `.cd-menu__item`
  (`--danger` for a destructive one, `<hr class="cd-menu__divider">` between groups). Plain HTML, so it works
  without JavaScript and is keyboard-usable; `bundle.js` closes it on an outside click or Escape. The session
  page (`dojos/dojo_event_detail.html`) is the example. The notification bell is never one of a page's
  buttons: it has its own slot at the right of the strip above the heading (`shell_bell` in
  `core/_manage_shell.html`).
- **Works without JavaScript**: an htmx form still posts somewhere sensible without htmx (the whole page, never
  a bare fragment).
- **Checked by** `core.tests.AccessibilityTests` (skip link and `<main>` in both shells, heading levels on the
  public pages, no empty `<th>`, `in_lang`) and `MarkdownifyTests`, and in a browser by
  `user-journeys/scripts/check_a11y.py` (axe-core in both themes plus the 320px reflow; it exits 1 on a
  problem): run it after changing a page's markup or styles, as the journey check below.

## Commits, reviews and keeping documents current

- **Commits**: a summary line that says what changed for whom, then a body with the why and the parts. Small,
  coherent commits on `main` (or a branch with a pull request for larger work). Commits made by Claude in the
  devcontainer carry Claude's identity and a `Co-Authored-By` line.
- **Before pushing**: the lint commands above and `mypy`, the tests of what you touched (the whole suite for anything
  shared), and the user-journey check for user-facing pages (`python3 user-journeys/scripts/check_journeys.py`),
  plus the accessibility check after a markup or style change (`user-journeys/scripts/check_a11y.py`).
- **CI must be green.** A security finding on a line that's fine gets its `noqa` with a reason; an advisory
  that can't be reached here gets an `--ignore-vuln` together with its row in `MAINTENANCE.md`'s security log.
- **Documents change with the code** (`CLAUDE.md`, "Workflow rules"): the help centre in three languages for
  a user-facing flow, `MAINTENANCE.md` for a dependency or image, `DATA_MODEL.md` for a model, `CAPACITY.md`
  for something that grows, `CLAUDE.md` for a convention, and this file when a standard or tool changes.

## Measuring again

In the devcontainer (coverage and radon are in `requirements-dev.txt`; the charts use the load test's venv
with matplotlib, `loadtest/requirements.txt`):

```sh
export EXCLUDE="*/migrations/*,*/tests.py,*/tests/*,docs/*,loadtest/*,user-journeys/*,staticfiles/*,media/*"
coverage run manage.py test --noinput --debug-mode         # the whole suite, about 8 minutes
coverage report --skip-covered --sort=cover                # the gaps, file by file
coverage html                                              # htmlcov/index.html: every missed line
coverage json -o /tmp/coverage.json
radon cc -j -e "$EXCLUDE" . > /tmp/cc.json
radon mi -j -e "$EXCLUDE" . > /tmp/mi.json
radon raw -j -e "$EXCLUDE" . > /tmp/raw.json
radon cc -nc -e "$EXCLUDE" .                               # every function ranked C or worse
lint-imports                                               # the layers between the apps
python3 quality/summarize.py /tmp/coverage.json /tmp/cc.json /tmp/mi.json /tmp/raw.json \
    > quality/results/$(date +%F).json
<venv>/bin/python quality/charts.py quality/results/$(date +%F).json
# Memory per function: on a seed_scale database of its own, see MEMORY_PROFILE.md, "Measuring again"
```

**Every Monday the Code quality workflow** (`.github/workflows/quality.yml`, also by hand from the Actions
tab) runs the same measurement in CI: the suite under coverage, radon, `quality/summarize.py`. Its run page
shows coverage per app, the complexity ranks, the most complex functions and the least maintainable modules
with the change since the previous run (`.github/scripts/quality_report.py`), and keeps the JSON and
coverage's HTML report 90 days as the `quality` artifact: download it to read every missed line. For the
dated figures in this file, measure by hand as above, then commit `quality/results/` and `quality/charts/`,
update the figures here and rebuild the technical PDF
(`user-journeys/scripts/build_technical.py`), whose chapter *Coding standards and quality* summarises this file.
