# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.0.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [1.2.0b12] - 2027-01-02

### Added

* New settings `CODE_REQUEST_RATE_LIMIT`, `LOGIN_CODE_RATE_LIMIT`, `MFA_VERIFY_RATE_LIMIT` and `AZURE_OIDC_TENANT_ID` [(#643)](https://github.com/Healthlane-Technologies/Zango/pull/643)

### Fixed

* Profile update saves only the name, profile picture and two-factor choice, and the auth config API changes only the two-factor choice; other fields are ignored [(#643)](https://github.com/Healthlane-Technologies/Zango/pull/643)
* Limit wrong login codes (attempts follow `AXES_FAILURE_LIMIT`), codes sent per user for login, two-factor and password reset, login code checks per client IP, and wrong two-factor codes [(#643)](https://github.com/Healthlane-Technologies/Zango/pull/643)
* Look up login codes only for the user who is signing in, and never give two stored codes the same value [(#643)](https://github.com/Healthlane-Technologies/Zango/pull/643)
* Require access to the app for the App Panel APIs for secrets, code execution, AI, tasks, packages, releases, audit logs and access logs; the creator of an app gets access to it [(#643)](https://github.com/Healthlane-Technologies/Zango/pull/643)
* Give the platform access token its own salt, tie it to one app and expire it after 30 minutes [(#643)](https://github.com/Healthlane-Technologies/Zango/pull/643)
* App Panel OpenID login: single-use 60-second login token, signed state, redirect only to a path on the same host, and an optional Azure tenant check [(#643)](https://github.com/Healthlane-Technologies/Zango/pull/643)
* Log out deactivated users [(#643)](https://github.com/Healthlane-Technologies/Zango/pull/643)

## [1.2.0b11] - 2026-12-30

### Fixed

* Sign SAML login tokens with `SECRET_KEY` instead of the public request id, and accept a token only for the request it was issued for [(#640)](https://github.com/Healthlane-Technologies/Zango/pull/640)
* Pin `sentry-sdk` to 2.66.1 [(#638)](https://github.com/Healthlane-Technologies/Zango/pull/638)

## [1.2.0b10] - 2026-12-22

### Fixed

* Check that a user holds a role, and that the role is active, before letting them select or switch to it, and drop a session role the user no longer holds [(#627)](https://github.com/Healthlane-Technologies/Zango/pull/627)

## [1.2.0b9] - 2026-09-03

### Fixed

* Restrict CORS to each tenant's own registered domains instead of reflecting any origin, keeping the static allow-list additive [(#613)](https://github.com/Healthlane-Technologies/Zango/pull/613)
* Reject `TRACE` requests and hide the nginx version banner in the deploy config [(#613)](https://github.com/Healthlane-Technologies/Zango/pull/613)

## [1.2.0b8] - 2026-08-07

### Added

* Include SAML NameID in the `user_not_found` ACS token to aid SSO login debugging [(#610)](https://github.com/Healthlane-Technologies/Zango/pull/610)

### Fixed

* Pin ruff version to 0.6.9 for deterministic CI [(#611)](https://github.com/Healthlane-Technologies/Zango/pull/611)

## [1.2.0b7] - 2026-07-22

### Added

* App suspension — block traffic + background tasks [(#605)](https://github.com/Healthlane-Technologies/Zango/pull/605)
* App- and role-level session (idle) timeout configuration [(#607)](https://github.com/Healthlane-Technologies/Zango/pull/607)

## [1.2.0b6] - 2026-07-02

### Added

* App- and role-level auth token TTL configuration [(#601)](https://github.com/Healthlane-Technologies/Zango/pull/601)
* Raise code execution timeout upper bound from 300s to 24h [(#602)](https://github.com/Healthlane-Technologies/Zango/pull/602)

### Fixed

* Dispatch code execution task after transaction commit + alias workspace imports [(#600)](https://github.com/Healthlane-Technologies/Zango/pull/600)

## [1.2.0b5] - 2026-06-18

### Fixed

* Fix celery task import for AI tool usage update [(#594)](https://github.com/Healthlane-Technologies/Zango/pull/594)

## [1.2.0b4] - 2026-06-09

### Fixed

* Make audit log multi-tenant safe + non-blocking [(#590)](https://github.com/Healthlane-Technologies/Zango/pull/590)

## [1.2.0b3] - 2026-06-05

### Added

* Platform Logs: producer-side fixes + cross-tenant Platform Logs page [(#583)](https://github.com/Healthlane-Technologies/Zango/pull/583)

### Fixed

* Fix audit log gap for direct-imported workspace models [(#584)](https://github.com/Healthlane-Technologies/Zango/pull/584)
* Fix app auth to handle numeric string role id in generate_auth_token [(#585)](https://github.com/Healthlane-Technologies/Zango/pull/585)
* Fix AI agent timeout_seconds wiring through to provider API calls [(#586)](https://github.com/Healthlane-Technologies/Zango/pull/586)

## [1.2.0b2] - 2026-06-02

### Fixed

* Fix AI migrations to resolve migration conflicts [(#580)](https://github.com/Healthlane-Technologies/Zango/pull/580)
* Drop unused policy seeding migration from `code_execution` — the three policies were never enforced at the view layer [(#578)](https://github.com/Healthlane-Technologies/Zango/pull/578)

## [1.2.0b1] - 2026-06-01

### Added

**Code Execution** [(#569)](https://github.com/Healthlane-Technologies/Zango/pull/569)

Developers can now write and run Python snippets directly from the App Panel, with every run executed inside the tenant's background worker. Results, logs, and files are captured per run and accessible from a dedicated history view.

* Write and edit snippets in a full-featured code editor with syntax highlighting and inline validation
* Attach input files to a snippet and read them inside your script; write output files that are available for download after the run
* View captured output, return values, and per-line logs for every historical run
* Abort a running execution at any time; stuck runs are automatically marked as failed
* Built-in security controls prevent cross-tenant access and block unsafe operations at both parse time and runtime

**Runtime Logs** [(#574)](https://github.com/Healthlane-Technologies/Zango/pull/574)

A new Logs tab inside each app surfaces live and historical output from the app server, task worker, and task scheduler — all scoped to the current tenant.

* Platform admins configure log sources once under Settings → Log Connectors; each app then sees only its own lines
* Live tail mode streams new log lines automatically with a configurable refresh rate
* Filter by time range (presets or a custom date/time picker), free-text search, and log stream
* Load earlier entries by paginating backward through the window
* Row detail view shows full metadata, with copy and pin actions


## [1.1.0b1] - 2026-05-29

### Added
* AI Agent Builder — configure LLM providers, build agents, manage prompts, attach tools, and inspect every invocation from the Panel UI [(#556)](https://github.com/Healthlane-Technologies/Zango/pull/556)
  * **Multi-Provider Support** — connect Anthropic and OpenAI; store and validate API credentials securely; enable/disable providers and individual models independently; set monthly spend budgets with automatic enforcement
  * **Agent Builder** — create reusable agents with provider, model, system prompt, and tools; automatic tool loop; structured (JSON) output support; test agents directly from the Panel
  * **Prompt Management** — named prompts with `{{variable}}` templates, full version history, promote any version to active without code changes
  * **Tool System** — define tools with a `@tool` decorator in your app module; sync to Panel with one click; JSON Schema generated automatically; every tool call logged with inputs, outputs, duration, and status
  * **File Attachments** — attach files to agent runs from Django model fields, uploads, raw bytes, or public URLs
  * **Agent Memory** — session-scoped memory across multiple interactions via `session_id`
  * **Invocation Logs** — every LLM call logged with tokens, cost, status, and full prompt snapshot; multi-round runs grouped under a single `run_id`; filter by date, status, agent, or provider
  * **Cost Tracking** — per-call cost computed for all providers including Anthropic cache pricing; monthly spend tracked per provider

## [1.0.5] - 2026-01-28

### Fixed
* Exclude packages from normal app migrations [(#547)](https://github.com/Healthlane-Technologies/Zango/pull/547)
* Disable task results cleanup [(#550)](https://github.com/Healthlane-Technologies/Zango/pull/550)

## [1.0.4] - 2025-12-29

* fix: Users cannot enable TWO-FA from profile (will be enabled once support for email and sms customization is added) [(#545)](https://github.com/Healthlane-Technologies/Zango/pull/545)

## [1.0.3] - 2025-12-13

### Fixed
* fix: ignore case while generating otp [(#542)](https://github.com/Healthlane-Technologies/Zango/pull/542)

## [1.0.2] - 2025-12-12

### Fixed
* fix: theme color key & backword compatible [(#540)](https://github.com/Healthlane-Technologies/Zango/pull/540)
* make healthcheck urls public [(#538)](https://github.com/Healthlane-Technologies/Zango/pull/538)

## [1.0.1] - 2025-12-11

### Fixed
* Tenant not found in tests [(#534)](https://github.com/Healthlane-Technologies/Zango/pull/534)
* use pypi version of allauth in requirements [(#536)](https://github.com/Healthlane-Technologies/Zango/pull/536)
* add: meta_tile config in app configuration [(#535)](https://github.com/Healthlane-Technologies/Zango/pull/535)
* fix: disable inactive user login for OTP based login [(#537)](https://github.com/Healthlane-Technologies/Zango/pull/537)

## [1.0.0] - 2025-12-05

### Added
* New authentication module with support for password login, OTP-based login, SSO, and 2FA [(#531)](https://github.com/Healthlane-Technologies/Zango/pull/531)
* App Panel v2 [(#531)](https://github.com/Healthlane-Technologies/Zango/pull/531)


## [0.6.2] - 2025-11-05

### Added
* ECS deployment changes & nested path support for modules [(#525)](https://github.com/Healthlane-Technologies/Zango/pull/525)

## [0.6.1] - 2025-06-17

### Added
* Added celery health check task [(#496)](https://github.com/Healthlane-Technologies/Zango/pull/496)

## [0.6.0] - 2025-05-30

### Added
* OIDC login support in App Panel [(#464)](https://github.com/Healthlane-Technologies/Zango/pull/464)
* Token Authentication for App Users [(#466)](https://github.com/Healthlane-Technologies/Zango/pull/466)
* Added support for managing app secrets via the App Panel, making them available for use within applications. [(#472)](https://github.com/Healthlane-Technologies/Zango/pull/472)

### Fixed

* Configurable image tags and names for production environment [(#481)](https://github.com/Healthlane-Technologies/Zango/pull/481)
* Internal request improvements [(#482)](https://github.com/Healthlane-Technologies/Zango/pull/482)
* Opentelemetry working with otel collector [(#486)](https://github.com/Healthlane-Technologies/Zango/pull/486)


## [0.5.3] - 2025-05-12

### Fixed

* support for forgot password in basicAuth package [(#473)](https://github.com/Healthlane-Technologies/Zango/pull/473)
* handle form data in internal requests and support new file formats [(#461)](https://github.com/Healthlane-Technologies/Zango/pull/461)

## [0.5.2] - 2025-04-19

### Fixed

* remove celery status loader from App Panel [(#457)](https://github.com/Healthlane-Technologies/Zango/pull/457)
* platforms for latest docker image release [(#470)](https://github.com/Healthlane-Technologies/Zango/pull/470)

## [0.5.1] - 2025-03-28

### Fixed

* health check api authentication error fix [(#462)](https://github.com/Healthlane-Technologies/Zango/pull/462)
* Test Workflow Fixed [(#459)](https://github.com/Healthlane-Technologies/Zango/pull/459)


## [0.5.0] - 2025-03-11

### Added

* health check api added [(#436)](https://github.com/Healthlane-Technologies/Zango/pull/436)
* Codeassist related changes [(#434)](https://github.com/Healthlane-Technologies/Zango/pull/434)

## [0.4.3] - 2025-02-15

### Added

* fixed git url parsing in release workflow [(#450)](https://github.com/Healthlane-Technologies/Zango/pull/450)

## [0.4.2] - 2025-02-14

### Added
* single beat used to run celery beat [(#435)](https://github.com/Healthlane-Technologies/Zango/pull/435)
* release workflow improved [(#443)](https://github.com/Healthlane-Technologies/Zango/pull/443)
* Post internal request change [(#444)](https://github.com/Healthlane-Technologies/Zango/pull/444)
* update actions/upload-artifact version to v4 [(#446)](https://github.com/Healthlane-Technologies/Zango/pull/446)
* update actions/download-artifact version to v4 [(#448)](https://github.com/Healthlane-Technologies/Zango/pull/448)
* update sigstore/gh-action-sigstore-python version to 3.0.0 [(#449)](https://github.com/Healthlane-Technologies/Zango/pull/449)

## [0.4.1] - 2025-01-10

### Added
* Setup App Panel Frontend for Local API Development [(#357)](https://github.com/Healthlane-Technologies/Zango/pull/357)
* openpyxl dependency added [(#431)](https://github.com/Healthlane-Technologies/Zango/pull/431)

### Fixed
* pkg config_url None if configure route fails [(#423)](https://github.com/Healthlane-Technologies/Zango/pull/423)
* default theme created when uploading template [(#424)](https://github.com/Healthlane-Technologies/Zango/pull/424)
* minor fixes in App Panel login page [(#351)](https://github.com/Healthlane-Technologies/Zango/pull/351)
* Color Picker Input Issue in App Panel Theme Configuration [(#432)](https://github.com/Healthlane-Technologies/Zango/pull/432)

## [0.4.0] - 2024-12-13

### Added
* Zango tests setup [(#350)](https://github.com/Healthlane-Technologies/Zango/pull/350)
* feat: release workflow, launch app from template [(#409)](https://github.com/Healthlane-Technologies/Zango/pull/409)
* docs version 2 [(#415)](https://github.com/Healthlane-Technologies/Zango/pull/415)
* Pre-commit and ruff configuration [(#340)](https://github.com/Healthlane-Technologies/Zango/pull/340)
* custom error pages added by [(#356)](https://github.com/Healthlane-Technologies/Zango/pull/356)
* Show configure for only packages with configure functionality [(#368)](https://github.com/Healthlane-Technologies/Zango/pull/368)
* tasks code and task history displayed in app panel [(#360)](https://github.com/Healthlane-Technologies/Zango/pull/360)
* celery flower service added [(#366)](https://github.com/Healthlane-Technologies/Zango/pull/366)
* package dependency check added [(#363)](https://github.com/Healthlane-Technologies/Zango/pull/363)

### Fixed
* removed space between key and value in app config page [(#353)](https://github.com/Healthlane-Technologies/Zango/pull/353)
* django version bump to 4.2.15 [(#373)](https://github.com/Healthlane-Technologies/Zango/pull/373)
* apply_async used instead of delay to create tenant [(#374)](https://github.com/Healthlane-Technologies/Zango/pull/374)
* fixed setup-project with directory bug  [(#346)](https://github.com/Healthlane-Technologies/Zango/pull/346)
* limit tenant set calls by @deepakdinesh1123 [(#369)](Healthlane-Technologies/Zango/pull/369)
* country code selection dropdown for phone number [(#362)](https://github.com/Healthlane-Technologies/Zango/pull/362)
* fix: release package git workflow, config url incase no domain configured [(#389)](https://github.com/Healthlane-Technologies/Zango/pull/389)
* Removed unnecessary if else conditions for get or create ORM method in Celery CrontabSchedule model [(#382)](https://github.com/Healthlane-Technologies/Zango/pull/382)
* version checked before releasing package [(#396)](https://github.com/Healthlane-Technologies/Zango/pull/396)

## [0.3.0] - 2024-08-06

### Added

- enabled nginx logs [(#281)](https://github.com/Healthlane-Technologies/Zango/pull/281)
- Access Logs [(#285)](https://github.com/Healthlane-Technologies/Zango/pull/285)
- github actions: zango release workflow [(#301)](https://github.com/Healthlane-Technologies/Zango/pull/301)
- github actions: frontend build generation workflow [(#316)](https://github.com/Healthlane-Technologies/Zango/pull/316)
- contribution doc and fix use_latest template tag [(#293)](https://github.com/Healthlane-Technologies/Zango/pull/293)
- Support for telemetry, loguru, refactored settings [(#296)](https://github.com/Healthlane-Technologies/Zango/pull/296)
- create_app_user util for objects [(#338)](https://github.com/Healthlane-Technologies/Zango/pull/338)
- 403 returned instead of 404 in internal_use_only decorator [(#339)](https://github.com/Healthlane-Technologies/Zango/pull/339)
- utils modified to take otel defaults if not defined in settings [(#341)](https://github.com/Healthlane-Technologies/Zango/pull/341)
- package name search added in app panel [(#333)](https://github.com/Healthlane-Technologies/Zango/pull/333)
- cypress e2e tests [(#342)](https://github.com/Healthlane-Technologies/Zango/pull/342)

### Fixed
- gitpod fix [(#286)](https://github.com/Healthlane-Technologies/Zango/pull/286)
- missing version for dependencies [(#320)](https://github.com/Healthlane-Technologies/Zango/pull/320)
- auditlogs now gets default timezone of host if timezone is not specified [(#322)](https://github.com/Healthlane-Technologies/Zango/pull/322)
- fix: installing requirements and postgres issue in project setup with docker [(#326)](https://github.com/Healthlane-Technologies/Zango/pull/326)

## [0.2.1] - 2024-06-26

### Fixed

- ``CODEASSIST_ENABLED`` setting issue [(#189)](https://github.com/Healthlane-Technologies/Zango/pull/189)
- memory leak issue in auditlogs [(#260)](https://github.com/Healthlane-Technologies/Zango/pull/260)
- ``pwd`` library removed [(#269)](https://github.com/Healthlane-Technologies/Zango/pull/269)
- Issue  [#252](https://github.com/Healthlane-Technologies/Zango/issues/252), [#173](https://github.com/Healthlane-Technologies/Zango/issues/173), [#170](https://github.com/Healthlane-Technologies/Zango/issues/170) fixed: [(#258)](https://github.com/Healthlane-Technologies/Zango/pull/258)
- Refactor App Panel Frontend Codebase [(#245)](https://github.com/Healthlane-Technologies/Zango/pull/245)
- ``setuptools`` added to fix breaking installation [(#273)](https://github.com/Healthlane-Technologies/Zango/pull/273)

## [0.2.0] - 2024-05-21

### Added

- rename zelthy to zango [(#224)](https://github.com/Healthlane-Technologies/Zango/pull/224)
- beautiful soup added to requirements [(#208)](https://github.com/Healthlane-Technologies/Zango/pull/208)
- Session Timeout [(#197)](https://github.com/Healthlane-Technologies/Zango/pull/197)
- Audit Log [(#231)](https://github.com/Healthlane-Technologies/Zango/pull/231)
- Securing platform access with IP [(#229)](https://github.com/Healthlane-Technologies/Zango/pull/229)
- Included gitpod in this repo (Earlier we were maintaining seperate repo for gitpod) [(#235)](https://github.com/Healthlane-Technologies/Zango/pull/235)

### Fixed

- Improve Error Message for Invalid Password in ``PlatformUserModel.create_user`` method [(#177)](https://github.com/Healthlane-Technologies/Zango/pull/177)
- Change App Panel Login message [(#190)](https://github.com/Healthlane-Technologies/Zango/pull/190)
- ``get_package_url`` http/https issue and production docker compose fixed [(#163)](https://github.com/Healthlane-Technologies/Zango/pull/163)
- package download method updated [(#230)](https://github.com/Healthlane-Technologies/Zango/pull/230)

## [0.1.2] - 2024-03-20

### Fixed

- missing requirement added for pytz [(#158)](https://github.com/Healthlane-Technologies/zelthy3/pull/158)

## [0.1.1] - 2024-03-14

### Fixed

- Healtheck for app container in docker based installation [(#148)](https://github.com/Healthlane-Technologies/zelthy3/pull/148)
- App Panel: Empty table issue in task management [(#152)](https://github.com/Healthlane-Technologies/zelthy3/pull/152)
- core-dynamic_models: Code cleanup [(#155)](https://github.com/Healthlane-Technologies/zelthy3/pull/155)

## [0.1.0] - 2024-03-05

### Added

- Initial release
