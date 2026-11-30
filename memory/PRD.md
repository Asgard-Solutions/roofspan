# RoofSpan — Product Requirements & Status

## Test-suite stabilization (2026-06) — full suite green (final run: 1209 tests = 1152 passed / 0 failed / 0 errors / 56 skipped / 1 xfailed; counts + stock unchanged)
- Isolation infrastructure (tests/conftest.py):
  - Fresh DB pools per test (asyncpg pools are bound to the loop that opened them).
  - Cross-worker locks:
    - EXCLUSIVE for suites that change the live licence/subscription/relay state (licensing_api, billing, stripe_billing, seat_enforcement, pairing, relay), SHARED for every other module.
    - Per-group EXCLUSIVE for the shared MOCKED ABC connection and for the company default price book. The original default is restored after each price-book module.
- Run-scoped cleanup now also tracks territories, canvass_sections, import_jobs, assemblies and inventory_locations.
- Manual/helper scripts (tests/_setup_round3_e2e.py, setup_iter122_remeasure.py) call `manual_begin()`. After UI checks, run `python tests/_test_data_cleanup.py end` to remove everything created since.
- Outdated tests updated to approved behaviour:
  - Sales sees only assigned leads, estimates, quotes and properties (phase2, phase3, final_e2e, round3_lock).
  - An estimate save without line ids is refused (409) when takeoff lines exist (iter121).
  - Idempotency-Key reused with a different body -> 409 (measurements).
  - Relay tiles use an office-signed tile token, and MapTiler may be configured.
  - The /ready readiness model changed; source-string checks follow current code (location pipeline).
- Environment fixes:
  - aiosqlite added to requirements.txt.
  - The Stripe suite skips explicitly when the sandbox key is rejected.
  - The fake asyncpg in test_windows_cp_db_bootstrap is restored after each test.
  - The hermetic SQLite mobile-revision cases run in a fresh interpreter (tests/_mobile_new_revision_cases.py via test_mobile_new_revision.py).
  - The migration downgrade test skips once later migrations exist.
- Test-data dependency fixes:
  - phase2 password change uses a temp user, never the real owner (it was causing 401s in parallel workers).
  - backend_test wrong-password test no longer burns the owner's lockout budget.
  - The outbox lease test only claims its own event.
  - Measurements use a run-owned property.
  - The map-config test no longer flips satellite on.
- Concurrency: quick-count comparisons read inside a stable window (iter127, kiss_r4).
- KNOWN ENV ISSUES:
  - The STRIPE_SECRET_KEY test sandbox key is EXPIRED, so the Stripe billing lifecycle is not verified.
  - uvicorn --reload watches backend/tests, so editing a test file restarts the backend mid-run.
  - Overlapping pytest sessions can each miss the other's records.
- Legacy data: about 349 of the 356 customers match current test generators. 7 are probable test data but have no current source (TEST_QuoteBug x2, TEST_Q, TEST_SalesView, UITest, TEST_E2E_ac, TEST_I124UI). Nothing has been deleted yet; it needs the user's decision.

## Test-data hygiene + Field lead assign validation (2026-06) — DONE (pytest; full suite run twice, business counts unchanged)
- Field app `POST /api/mobile/leads/{id}/assign` and Office `PUT /api/leads/{id}/assign` now use the shared `services/assignees.resolve_assignee` (user must exist, be active and have an assignable role; 422 otherwise; malformed lead id -> 404). Validation runs before any change, and mobile now writes the `lead.assign` audit entry (via=mobile). Mobile job assign uses the same helper.
- Tests: `tests/_test_data_cleanup.py` snapshots the ids of tracked tables (properties, customers, leads, inspections, measurement_sets, estimates, quotes, jobs, invoices, purchase_orders, materials, suppliers, visits) at pytest_configure. `purge_business` runs at pytest_sessionfinish, after price books and before users, and removes only the rows created during the run, children included.
  - Stock movements are removed only together with a material the run itself created. A run-created job/PO whose movements touched pre-existing stock is KEPT, as is everything it references. Audit logs are always kept.
- Test fixes:
  - test_inventory_core_slice2_6 now uses its own temp material; it was adding +5 on hand and a 2 reservation to the real "Mock Aluminum Drip Edge" on every run.
  - The migration test no longer downgrades the working DB once later migrations exist. The downgrade dropped and recreated the crews table, which changed the Crew A id; tests now look Crew A up by name.
- One-off: removed the records my own earlier test runs leaked this session (everything created after 2026-11-22 20:00 server time, all test-named; counts matched the session start exactly). Reversed the two test movements on Mock Aluminum Drip Edge (116 -> 111).
- Remaining: about 51 failures and 43 errors in the full suite. They are stale tests (e.g. phase2 sales property authorization, mobile_new_revision, stripe auth, relay), not caused by this round. Records created outside pytest (testing-agent ad-hoc scripts, manual UI tests) are not tracked. Older leftover test data from before this session remains (e.g. about 324 TEST_ customers).

## Job closeout (2026-06) — DONE & TESTED (iteration_131 + local pytest 61/61)
- Cleanup: deleted the 30 automated-test jobs with end<start (customer TEST_P4_Lead, created by phase4_test), their 30 job-material lines, 1 cost snapshot and draft invoice INV-0029. The 27 received POs were KEPT and unlinked (job_id=null). Inventory unchanged: 1561 txns, sum(delta) 13131.5, on hand 16031.5. Deleted 992 automated-test users (strict TEST_USER_RE in tests/_test_data_cleanup.py). Kept: owner, sales_bk, sales1_38f545f9, sales2_7ad4f5cd. Audit logs kept; refresh tokens deleted; visits.user_id set to null.
- Root cause: tests create random-suffix users and never delete them. Fix: conftest pytest_configure snapshots user ids, and pytest_sessionfinish purges new users that match the pattern. phase4_test no longer creates inverted dates.
- Job Manager picker: UserSearchPicker (server type-ahead /api/users/assignable?q=&limit=25, active users only, LIKE wildcards escaped, stale responses ignored).
- Sales purchasing restriction: /api/purchase-orders (list/detail/status-history) for sales only covers POs on jobs they manage, with total/unit_cost/line_total/abc_price null; other POs return 404. Job Detail purchase_orders for sales have no total (supplier_name and expected_date added). The PO card is not clickable for sales, and the /purchase-orders/:id route is RequireManage.
- Open: tests still leave leads/quotes/customers/jobs behind (only users and price books are purged). Mobile lead assign doesn't validate the user (500 on a bad uuid). Both are out of scope.

## UX Round 5: Job assignments, crews & scheduling (2026-06) — IMPLEMENTED & TESTED (iteration_129-130, 100%)
- User choices: Job Manager (user; = jobs.assigned_user_id, permissions unchanged) + Crew from a Settings-managed list; the lead's rep becomes Job Manager when a quote is accepted; Ready to install = start date + crew + no shortage (calculated automatically); full-width materials table with expandable details; one date-range calendar.
- Data: new `crews` table (unique lower(name)) + jobs.crew_id (alembic a9c8e7d6f5b4). The migration turned the free-text assigned_to values into crews (31 jobs -> "Crew A"). jobs.assigned_to is KEPT and synced to the crew name (on assign and rename) for older Office/Field clients. Legacy PATCH {assigned_to} maps to a crew, or creates one.
- API: /api/crews CRUD (manage roles; delete only when unused, otherwise deactivate; duplicate -> 409). /api/jobs list/detail return crew_id, crew_name, crew_active, scheduled_end, readiness {ready, reasons[{code,label}]} (services/job_readiness.py uses jp.shortages_by_job). PATCH validates end >= start, but only when dates are sent (Office and Mobile). Mobile assign validates the user, logs to the audit log and returns 422 for bad ids. Malformed path ids return 404, not 500.
- DEFECTS FIXED: quote acceptance created jobs with no manager (rep lost visibility); the mobile assign route had no validation or audit; job dates were stored at UTC midnight and showed one day early in US time zones (now saved as T12:00Z and shown from the date part: dayOnly/shortDay/dayToIso); a manually added job material did not refresh the plan; sales could read /jobs/{id}/material-plan and /materials for unassigned jobs and saw best_known_cost (now 403 / stripped); AppShell main lacked min-w-0 (page overflow on mobile).
- UI: Job Detail = Ready panel (manager, crew, dates + day count, materials, reasons) -> "Who's on this job" (manager + crew save immediately) + "Schedule & status" (DateRangePicker: 2 months >=768px, the first click starts a new range) -> full-width materials -> POs/costing/photos. The Jobs list has separate Job manager / Crew / Ready columns and Ready / Not ready filters. Settings > Production > Crews (/settings/crews).
- Known/open: 30 legacy test jobs have end < start (shown as "end is before start", not auto-changed). The Job manager select lists all ~868 active users (mostly test users; no search). Sales still see PO totals on Job Detail (product decision). The mobile app UI is unchanged; it shows Crew from assigned_to.
- Tests: tests/test_job_crews_readiness_iter129.py, tests/test_iter130_retest.py. test_job_material_automation reorder assertion updated to <= (approved Materials rule).
- NEXT: Sales follow-up/reminders & customer communication (P0); Windows CI verification (P1); Auto-updates phase 2 (P1).

## Materials closeout (2026-06) — IMPLEMENTED & TESTED (iteration_127-128, 100%)
- Threshold rules (user-approved), in services/inventory_core.py: `is_low_stock` = RP>0 && Available<=RP; `reorder_point_reached` = RP>0 && Projected<=RP (was <). RP 0 = no threshold. Used by the list low_stock flag/filter, reorder suggestions, materials_quick needs_ordering, the dashboard Low Stock card and Job Detail material low_stock. Job shortages stay in short_for_jobs.
- Performance (identical output verified): /api/materials 5s -> 0.4s (batch_quantities + batch_supplier_maps + pricing_prefetch; 0 diffs over 1211 materials). /api/purchase-orders 2.3s -> 0.55s (batched items/suppliers/ABC submissions; equal over 2211 POs). GZipMiddleware (min 2KB): materials 1.3MB -> 53KB, POs 3.3MB -> 265KB. The frontend renders 100 rows at a time with Show more/Show all. Receive patches the PO row from a single-PO fetch.
- Product Catalog shows a loading state (no fake empty table).
- Site-plan file endpoints return 404 "file missing, regenerate" instead of 500 when the stored object is missing (some objects were lost in an earlier restore).
- Tests: backend/tests/test_materials_threshold_rules.py. tests/test_inventory_core_hardening.py::test_db_rejects_two_active_preferred is flaky under xdist only.
- Deferred to the Job round: Job Detail materials table overflow, native date picker.


## UX Round 4: Materials daily workspace (2026-06) — IMPLEMENTED & TESTED (iteration_125-126)
- User choices: quick filters + slim table; one Manage menu; Purchase Orders tab opens on open orders, with ABC history inside it and ABC templates under Manage.
- Backend: services/materials_quick.py (single definition): short_for_jobs (active-job JobMaterial row shortage>0, the job_planning.shortage_rows formula), needs_ordering (short ∪ reorder rule threshold>0 & on_hand+on_order-required<threshold), on_order, arriving_week (open PO outstanding, expected<=now+7d). GET /api/materials/quick-counts (counts + short/needs_ordering ids); GET /api/materials?quick=<key>.
- Inventory.jsx: page "Materials". Shows 4 quick cards, search + supplier filter, More filters (category/manufacturer/active/low stock/saved filters), More columns switch (SKU, category, on hand, cost, price) and a row "…" menu (Edit/Adjust/Delete). Manage menu: catalog, locations (transfers/counts), transactions, CSV import, bulk edit mode, ABC templates dialog, create custom material. The PO tab adds Open/Received/Cancelled/All filters, Received x/y, Outstanding, late expected dates, row → PO detail, and the ABC order history toggle. Debounced search, stale-response guard, refresh overlay, and POs loaded lazily.
- MaterialDetail.jsx: the first screen shows quantities + status (same id sets) + preferred supplier + cost/price. Tabs: supplier pricing / open POs / jobs / by location / history / details. Deactivate/Delete sit in the "…" menu.
- Catalog: plainer labels and a single back link ("Materials").
- Defects/notes: the existing `low_stock` flag = available <= threshold (threshold 0 marks every zero-available material as low); left unchanged and used only by the "Low stock" filter. Pre-existing slow /api/materials (~5s for 1184) and /api/purchase-orders (~2.3s, 3.3MB).
- NEXT: Job Detail single assignment; follow-up reminders; performance of materials/PO lists.


## Estimate/Takeoff closeout (2026-06) — IMPLEMENTED & TESTED (iteration_123-124, 100%)
- Sales estimate authorization (server-side, same rule as quotes): `_get_estimate` / `_assert_lead_for_sales` cover all /api/estimates/{id}* routes plus /api/takeoff/estimates/{id}/status. The list is scoped to assigned leads; create requires an assigned lead. Owner/admin/office unchanged. The editor shows "Can't open this estimate".
- Line-identity contract: the editor sends line ids + `line_ids: true`. Legacy saves (no ids) on estimates WITH takeoff-linked lines get an atomic 409 ESTIMATE_LINE_IDS_REQUIRED ("This estimate contains items calculated from roof measurements. Update the app or edit this estimate in RoofSpan Office."). Without takeoff lines, legacy saves work. The position/content fallback was removed.
- Accepted-estimate lock now also covers price-book/apply and cost-refresh/apply (409). In the UI these actions are hidden and every field (including Unit) is disabled.
- Re-measure baseline: takeoff status compares against the newest VERIFIED revision; newer drafts are reported only as `pending_unverified_revision_number`.
- Test-data pollution: tests ran against the shared DB with no teardown, and test_material_pricing took over the company default price book. Added tests/_test_data_cleanup.py (strict regex TEST_PRICE_BOOK_RE) + conftest pytest_configure/pytest_sessionfinish (controller only, xdist-safe) to purge the run's test books and restore the default. Removed 178 test price books (166 + 12 from runs earlier that day). Re-set the migration-seeded "Standard" as the default.
- Tests: backend/tests/test_estimate_line_identity.py (8). test_purchasing_pricing_output sales-proposal test now expects 403 under the approved quote rule.
- NEXT: Round 4 Materials (daily view vs admin).


## UX Round 3: Estimate & Proposal (Measurement -> Scope -> Price -> Proposal) (2026-06) — IMPLEMENTED & TESTED (iteration_120-122)
- User decisions: takeoff USAGE moved into the Estimate Editor (no estimate picker left in Settings); simple line view by default (Item/Quantity/Unit/Price/Total) with a "Show cost & waste details" switch; Create proposal = save, create, open the preview.
- Estimate Editor sections: 1 Roof measurements (components/estimate/RoofTakeoffPanel.jsx), 2 Scope & price, 3 Proposal (Open proposal / Create (new) proposal). The More menu holds price book, refresh costs and site plan PDF. Shows unsaved changes; Calculate is disabled until saved. The editor is read-only when a proposal from the estimate is accepted (EstimateOut.locked).
- Takeoff panel: plain measurement summary (looked up by lead_id first, then property, then inspection); "Roof system" + Waste % + Calculate materials -> Add/Update estimate. Advanced holds measurement and template versions, drip override, per-structure waste, versions used, changed metrics, and the full details/packaging table. Sales see a read-only summary.
- /estimating/takeoff is now "Roof Takeoff Setup": default waste + templates (versions) only, with plain labels.
- DEFECTS FIXED: (1) PUT /api/estimates deleted and reinserted lines, which broke takeoff links (FK SET NULL). Takeoff re-apply duplicated lines and the hand-edit review never triggered. Line ids are now reused (editor sends id; fallback match by position + same item) and links are restored. (2) Takeoff apply now returns 409 on estimates with an accepted quote. (3) The old Takeoff page ignored lead-primary measurements (lookup only by property/inspection). (4) The "use latest" re-measure prompt now targets the newest VERIFIED revision.
- Known/accepted: no-id clients inserting lines at the front lose takeoff links; takeoff status changed_metrics compares against the latest draft; sales can GET estimates on unassigned leads (existing behaviour, permissions not changed this round); proposal email still MOCKED (stub).
- NEXT: Round 4 Materials daily vs admin; Job Detail single assignment; follow-up reminders.


## Pre-Round-2 fixes + UX Round 2: Lead Detail staged workspace (2026-06) — IMPLEMENTED & TESTED (iteration_119)
- QUOTE AUTHZ (user: block completely): `mobile_authz.assert_quote_access` and `quotes._get_quote` apply to all 13 `/api/quotes/{id}*` routes (view, document, pdf, proposal, proposal.pdf, share-link, site-plan(.pdf), PUT, DELETE, accept, decline, send). Sales get 403 unless the quote's lead is assigned to them. POST /api/quotes from sales requires an assigned lead. The list was already scoped. Owner/admin/office unchanged. ProposalPreview hides "Email to Customer" for sales.
- SHORTAGE COUNT: `job_planning.shortages_by_job` runs a batched aggregate (same formula as rollup, verified against 269 jobs with 0 mismatches). The dashboard counts ALL active jobs (the 200 cap is gone).
- JOBS PERF: /api/jobs went from ~1.5s to ~0.4s using the batched shortages. Cancelled jobs show material_status "none".
- LEAD STAGE: `services/lead_workflow.py` + GET /api/leads/{id}/workflow derive the stage from completed work, with no stored field. Rules: billing = a non-void invoice on the lead's quotes/jobs OR a completed job; production = an accepted quote or a job; estimate = an estimate or quote; inspection = a customer exists; otherwise overview. Returns facts used for the next step.
- LEAD DETAIL UI: StageBar (components/lead/StageBar.jsx) shows done/current/upcoming; clicking opens a panel without changing the calculated stage. Includes a mobile label. A NextAction banner suggests the next step. Panels: Overview (customer, assignment, progress), Inspection & Measurements (inspections, photos, worksheet), Estimate & Proposal, Production (only this lead's jobs), Billing (create invoice ignores void invoices). An error state replaces the infinite spinner. The dead old estimate modal was removed. The inspection free-text field is relabelled "Measurement notes (optional)".
- Open/minor: POST /api/invoices allows $0 invoices (not changed).
- NEXT: Round 3 = simpler Estimate/Takeoff; Round 4 = Materials daily view vs admin; Job Detail single assignment model.


## UX Simplification Round 1 — Menu, Home, Jobs, wording (2026-06) — IMPLEMENTED & TESTED (iteration_117/118)
- Rule: UX/navigation only, no capability removed. User decisions: round 1 = menu/Home/Jobs/wording; Quotes moved into Sales (not duplicated in Billing); ABC + map technical fields go under Advanced.
- Nav: Home | Sales | Map | Jobs | Materials | Billing (manage roles) | Reports, with Settings at the bottom (manage roles). Sales subnav: Leads / Customers / Quotes & Proposals (/sales/quotes). Materials subnav: Inventory & Purchasing / Suppliers. /finance redirects to /billing.
- Settings hub /settings: Company, Team & Access, Estimating Setup (takeoff/assemblies/price books), Integrations, Backup & Plan, System (audit, advanced). /admin/settings tabs: Company (default) / Integrations (status only) / Maps / Advanced (API keys, cadastre, version). ABC page: Connection + Account visible; config, go-live, scopes and redirect help sit in a collapsed Advanced section.
- Home: GET /api/dashboard/attention (follow-ups, inspections in the next 7 days, proposals waiting, jobs scheduled or in progress, money due for manage roles; sales-scoped). Material problems come from /dashboard/purchasing (sales-scoped, no PO actions for sales). The purchasing snapshot is collapsible. The backup alert shows only when health is not ok.
- Jobs: install date, customer/property, crew/assigned, material readiness (Ready/Short/Not planned), filters. /api/jobs adds scheduled_start, assigned_to, customer_name, property_address, material_status.
- Billing: balance due / overdue / paid cards plus filters; invoices only.
- Wording: MWAC -> Average Cost; Phase messages removed; "Property Acquisition" -> "Territories & Canvassing".
- /api/quotes list is now scoped to assigned leads for the sales role.
- Known minor items (existing before this round): quote GET/PUT/DELETE by id is not sales-scoped; the purchasing card counts only the first 200 jobs; /api/jobs takes ~1.5s with 782 jobs.
- NEXT ROUNDS (P0): Lead Detail staged workspace; simpler Estimate/Takeoff; split Materials daily view from admin. P1: Job Detail single assignment model, customer column in Billing/Quotes, Leads search/filters/next follow-up, reports for pipeline/AR.


## Feature — First-Run "New Company Setup" wizard (fresh install onboarding) — IMPLEMENTED & VERIFIED (2026-06)
- PROBLEM: On a clean install the Windows installer provisions PostgreSQL but NO owner account (ADMIN_EMAIL/ADMIN_PASSWORD were never written to roofspan.env), so nobody could sign in. User decisions: 1a (built-in first-run wizard, single exe), 2a (owner only), 3b (replace env seeding entirely).
- BACKEND: new `backend/routers/setup.py` (prefix `/api/setup`, public):
  - `GET /api/setup/status` -> `{needs_setup: bool}` (true only when the users table is empty).
  - `POST /api/setup/initialize` -> creates the first owner (role=owner) + company_profile AppConfig, mints access+refresh tokens (mirrors auth login), logs `setup.initialize`. FAILS CLOSED with 409 the moment any user exists (cannot create a 2nd privileged account or reset an install).
  - Schemas added to `schemas.py`: SetupStatus, SetupCompany, SetupInitializeRequest (owner_password min_length=8).
  - `server.py`: registered router; REMOVED `seed_owner()` env-var seeding + now-unused imports.
  - `licensing/middleware.py`: added `/api/setup` to the SubscriptionGuardMiddleware allowlist so the wizard is reachable on a fresh/unlicensed install (like `/api/auth`).
- FRONTEND: new `frontend/src/pages/Setup.jsx` two-step wizard (Step 1 Company details, Step 2 Owner account) matching the Login brand aesthetic; `AuthContext.completeSetup()` stores session; `App.js` route `/setup`; `Login.jsx` redirects to `/setup` when needs_setup; `Setup.jsx` redirects to `/login` when already set up.
- VERIFIED: isolated scratch-DB pytest `backend/tests/test_first_run_setup.py` (empty DB -> status true -> initialize creates owner -> token authenticates -> status flips false -> 2nd initialize 409 -> company profile persisted) PASSES. Live: status=false + initialize 409 (guard) + login intact. Frontend: wizard both steps render, gating verified both directions (screenshots).
- NOTE: Windows installer/CI untouched under this plan (app-level first-run detection works regardless of install method). The pre-seeded pjacobsen owner persists in the dev/preview Postgres volume so existing login continues to work.



## P0 — Windows Installer: fresh install fails "signin page only" on a machine with removed services (2026-06)
- CUSTOMER SYMPTOM: fresh install "only shows the signin page". SETUP LOG (v0.4.8) evidence: install FAILED and ROLLED BACK - PostgreSQLPasswordPrep exited 0x1 -> Burn `Apply complete, result: 0x80070001`, Office MSI cache removed. Launch fix confirmed working (powershell started with correct absolute [WixBundleExecutePackageCacheFolder] path; NO 0x80070490). The signin page was a PRIOR install; this run installed nothing.
- ROOT CAUSE (definitive, from customer's C:\ProgramData\RoofSpan\prereq-diag.log): `PREP-STOP: An existing RoofSpan configuration (roofspan.env) was found but the 'RoofSpanPostgreSQL' service is missing.` The box previously had a working install (earlier PREP-END-SKIP-MANAGED + VERIFY-END-OK), then its RoofSpanPostgreSQL + RoofSpanBackend services were removed but `config\roofspan.env` and `identity\pg_super.bin` were left behind. State confirmed: NO postgres service, nothing on port 5432, no RoofSpanBackend. The prep script's "preserve legacy DB" safety stop (added in the pulled-in commits) refused to proceed on the stray files.
- USER DECISION: option (b) - if only leftover config/identity files remain but there is NO PostgreSQL service AND NO database data dir, treat as clean and proceed with a fresh install.
- FIX (windows/installer/scripts/Prepare-PostgreSQL.ps1): added `Test-ExistingPgCluster` (scans `C:\Program Files\PostgreSQL\*\data\PG_VERSION`). When leftover roofspan.env and/or pg_super.bin exist but no RoofSpanPostgreSQL service: STOP ONLY IF another PostgreSQL service OR a real cluster data dir is present (preserve data); OTHERWISE ARCHIVE the stray files to `C:\ProgramData\RoofSpan\reclaimed-<utc>\` (NEVER delete) and proceed to fresh credential generation. Verify then authenticates via the freshly generated superuser secret. Preserves the "never reinstall over an existing database" guarantee.
- TESTS (windows/tests/test_legacy_postgres_upgrade.py): run_helper gained `cluster`/`reclaim` params + a fake PG cluster root; `test_prep_does_not_create_new_database_over_existing_config` now uses cluster=True (still STOPS to preserve a real DB); added `test_prep_reclaims_stale_leftovers_when_no_service_or_cluster` (win32-only, since it reaches DPAPI generation) asserting reclaim+archive+fresh files.
- VALIDATION here (Linux, no pwsh): windows/tests = 128 passed, 61 skipped (pwsh + win32 reclaim tests skip), 3 pre-existing unrelated failures. Prepare-PostgreSQL.ps1 ASCII. Windows CI (pwsh legacy suite + full clean-machine install) PENDING. NOTE: a NEW build (bump windows/VERSION) is required for the customer; the fix ships in the installer scripts.


## P0 — Windows Installer: burn-prep-runtime harness fix (WiX stdout leak) + classifier correctness (2026-06)
- WINDOWS EVIDENCE (latest run): PostgreSQL preparation now STARTS and COMPLETES on Windows - breadcrumb PREP-END-OK, package exit 0x0, Burn exit 0x0. The prerequisite step itself is proven working. The remaining failure was in the TEST HARNESS, after prep.
- ROOT CAUSE (harness, not installer): `Invoke-Prep` ran `wix build ... -o $prepSetup` WITHOUT redirecting stdout, so WiX's build messages leaked into the function's PowerShell output stream and were concatenated with the returned `$optPw`. `$got` became `[wix text..., password]`, so the (correct) supplied-password equality check failed.
- FIX (test harness only): capture all `wix build` streams to `prep-wixbuild.log`/`cleanup-wixbuild.log` (preserved in the diagnostics artifact) with `*>`, check `$LASTEXITCODE` immediately; `Invoke-Prep` now emits EXACTLY one string (`Write-Output $optPw`); new `Assert-SinglePassword` asserts output count == 1 AND type `[string]` BEFORE comparing; the password-equality assertion is kept intact; neither password is printed (only lengths, on mismatch). Supplied + generated + cleanup paths all still run.
- CLASSIFIER CORRECTED: (a) a helper `*-END-OK` + package exit 0 => the prerequisite COMPLETED; look at subsequent harness assertions, not the script/launch; (b) PREP-START alone does NOT establish where the failure occurred; (c) a MISSING breadcrumb is INCONCLUSIVE (the breadcrumb writer suppresses its own errors via try/catch), so it is not proof the script never ran - decide from the wix build log, Burn log + package exit code.
- LAUNCH-CHANGE FRAMING: kept the production absolute-path launch (`[WixBundleExecutePackageCacheFolder]`) as a robustness contract; bundle.wxs comment no longer attributes the earlier 0x80070490 SOLELY to relative paths (that cause was never isolated).
- Files: .github/workflows/windows-build-scripts.yml, windows/installer/bundle.wxs (comment).
- VALIDATION here (Linux): windows/tests = 128 passed, 5 skipped; installer tests all pass; same 3 pre-existing unrelated failures. YAML parses. Windows re-run of burn-prep-runtime (supplied/generated/cleanup) still PENDING on GitHub Actions. Outstanding acceptance checks retained: clean-machine full install + WebView2-absent offline (manual clean-VM).


## P0 — Windows Installer: diagnostics + cleanup-enforcement refinements (2026-06)
- DIAGNOSTICS / LOG PRESERVATION: `burn-prep-runtime` now preserves the generated `.wxs`, built test `.exe`, Burn `/log` files, %TEMP% Burn engine logs, and the prereq breadcrumb as an uploaded artifact (`actions/upload-artifact`, `if: always()`) - including failures BEFORE package execution. `clean-machine-full-install` uploads `setup.burn.log`, ProgramData logs, and the breadcrumb.
- BOOTSTRAPPER PARITY: the `burn-prep-runtime` test bundle now MIRRORS the production BA - it reads `Theme=`/`LicenseUrl=` from `bundle.wxs` (`hyperlinkLicense`) and uses the SAME values (was `Theme="none"`), so a BA-startup/elevation difference can't mask a real defect.
- ROOT-CAUSE ATTRIBUTION: all three helper scripts write a durable breadcrumb to `C:\ProgramData\RoofSpan\prereq-diag.log` (PREP/CLEANUP/VERIFY -START/-END, Burn does not capture ExePackage stdout). A `if: failure()` CI step reads it to CLASSIFY: no log at all = failure before execution (bundle build / Burn engine / payload) -> not the script body; PREP-START present = failure inside the script. Establishes whether PowerShell/the script started BEFORE assigning a cause.
- CLEANUP ENFORCEMENT: `Cleanup-PostgreSQL.ps1` now REPORTS deletion failures (strict `Stop`, try/catch, re-checks Test-Path, exits non-zero with an actionable message) instead of silently continuing. The Vital `Verify-PostgreSQL.ps1` now REQUIRES the transient plaintext option file to be GONE (first check, before service/version) so Office never proceeds while the plaintext superuser password is on disk - even if the non-vital cleanup failed.
- OUTSTANDING ACCEPTANCE TEST (documented in windows/BUILD.md + a workflow comment): a clean VM with WebView2 truly ABSENT and networking blocked, proving the embedded WebView2 runtime installs offline. Hosted runners preinstall WebView2 (not cleanly removable), so this stays a manual clean-VM sign-off; CI still proves the real WebView2 installer+args work and that PostgreSQL+Office install offline.
- Files: windows/installer/scripts/{Prepare,Cleanup,Verify}-PostgreSQL.ps1, .github/workflows/windows-build-scripts.yml, windows/tests/test_bundle_compile.py, windows/BUILD.md.
- VALIDATION here (Linux): windows/tests = 128 passed, 5 skipped; all new/updated installer tests pass; the same 3 pre-existing unrelated failures remain. YAML parses; all 3 `.ps1` payloads ASCII. Windows execution still runs only on GitHub Actions windows-latest (pending).


## P0 — Windows Installer: follow-up after commit 80e9b14 CI review (launch fix + 3 gaps) (2026-06)
- CI evidence: bundle-compile PASSED, build-script validation PASSED, db-bootstrap PASSED; `burn-prep-runtime` FAILED with `0x80070490` (ERROR_NOT_FOUND).
- ROOT CAUSE (confirmed via WiX maintainer docs): Burn's per-package working directory is NOT reliable, so the relative `-File Prepare-PostgreSQL.ps1` could not be located at runtime (the 0x80070490 launch failure). FIX: invoke every helper script by its ABSOLUTE cached path using the legitimate Burn engine variable `[WixBundleExecutePackageCacheFolder]` (e.g. `-File "[WixBundleExecutePackageCacheFolder]\Prepare-PostgreSQL.ps1"`). This is a real Burn variable substitution (like `[PgSuperPassword]`), NOT a PowerShell type accelerator, so the Burn-formatting safety is preserved. The `burn-prep-runtime` job consumes the exact production InstallArguments from bundle.wxs, so it now exercises the fixed absolute-path launch.
- GAP 1 (PostgreSQL health validation): added a NEW Vital `PostgreSQLVerify` ExePackage + `windows/installer/scripts/Verify-PostgreSQL.ps1` that runs before the Office MSI and proves the RoofSpan-managed server is genuinely usable — RoofSpanPostgreSQL service present, DPAPI credential AUTHENTICATES over TCP on 127.0.0.1:5432 (via the service's own psql.exe), and server_version_num >= floor. Validates BOTH the fresh-install and the skip (pre-existing) paths; halts with an actionable error otherwise. Password decrypted only in memory + PGPASSWORD cleared; never logged.
- GAP 2 (cleanup after EDB failure): made the EDB ExePackage `Vital="no"` and the cleanup ExePackage run ALWAYS (no InstallCondition, `Vital="no"`), so the transient plaintext option file is removed even when the EDB installer fails; the subsequent Vital `PostgreSQLVerify` re-imposes "PostgreSQL healthy before Office" and stops with an actionable error. Prep now ALWAYS runs (branches internally) so it can validate/decide in every state.
- GAP 3 (full-install test realism): the `clean-machine-full-install` job now builds via the REAL `stage.ps1` + `build.ps1` (genuine self-contained .NET WebView2 Office shell + production yarn frontend, not where.exe/placeholder HTML), proves the REAL WebView2 Evergreen Standalone installer + `/silent /install` args, and installs with the network BLOCKED (Windows Firewall outbound-Internet rule; loopback unaffected) AND the source prerequisites deleted — proving true offline, self-contained install (not just file independence). It asserts a genuine EDB RoofSpanPostgreSQL service, backend health, and provisioned roofspan.env.
- Files changed (follow-up): windows/installer/bundle.wxs, windows/installer/scripts/Prepare-PostgreSQL.ps1 (comment), windows/installer/scripts/Verify-PostgreSQL.ps1 (NEW), windows/tests/test_bundle_compile.py, .github/workflows/windows-build-scripts.yml.
- VALIDATION here (Linux): windows/tests = 125 passed, 5 skipped; all new/updated installer tests pass; 3 pre-existing unrelated failures remain (website flag, db_bootstrap `_Logger.error`, relay env var). Workflow YAML parses; all 3 `.ps1` payloads ASCII. Windows execution (WiX compile, burn-prep-runtime with the absolute-path launch, clean-machine-full-install) still runs only on GitHub Actions windows-latest — NOT verified from this container.

## P0 — Windows Installer: one RoofSpanSetup.exe installs Office + PostgreSQL + full WebView2 (clean machine) — IMPLEMENTED; Windows validation PENDING CI (2026-06)
- SCOPE: Windows installer, build scripts, prerequisite setup, and their tests ONLY (per user directive; decisions 1a/2a/3a approved).
- CONFIRMED ROOT CAUSES:
  1. `WIX0103` (bundle would not compile from the repo root): `bundle.wxs` referenced the PowerShell payloads by a *relative* `SourceFile="scripts\..."`, resolved against the caller's CWD. FIX: anchored to the bundle's own dir via `$(sys.SOURCEFILEDIR)scripts\...` + explicit `Payload Name=`.
  2. `WIX0006` empty `InstallArguments` in the `burn-prep-runtime` CI test: its `New-Bundle($id,$upgrade,$args,$payload)` used `$args`, which collides with PowerShell's automatic `$args`. FIX: renamed the param to `$installArgs` and made the test CONSUME the real InstallArguments + payload names parsed from `bundle.wxs` (no hardcoded copy), testing BOTH a supplied and a generated password through the real Burn path.
  3. Wrong PG detection: old `util:RegistrySearch` on `SOFTWARE\PostgreSQL\Installations` let an unrelated PG satisfy the dependency. FIX: RoofSpan-managed = `RoofSpanPostgreSQL` service (`util:RegistrySearch` on the service key) AND the RoofSpan DPAPI credential `pg_super.bin` (`util:FileSearch`). `InstallCondition="NOT (PgServicePresent AND PgSecretPresent)"`, `DetectCondition="PgServicePresent AND PgSecretPresent"`.
  4. Elevation/WebView2: ExePackages weren't explicitly per-machine and WebView2 used the download bootstrapper. FIX: every package `PerMachine="yes"` (double-click => UAC, no "Run as administrator"); WebView2 switched to the FULL Evergreen Standalone x64 installer (offline). Build param renamed `-WebView2Bootstrapper` -> `-WebView2StandaloneInstaller` (bundle var + build.ps1 + all tests + CI + docs).
- POSTGRES STATE HANDLING (`Prepare-PostgreSQL.ps1`, runs before EDB, Vital): absent+port-5432-free -> honor/generate password, DPAPI-protect to `pg_super.bin`, write transient option file; working RoofSpan-managed -> Burn skips; unrelated PG on 5432 -> STOP with actionable message (never stops/reconfigures another service); service-without-secret OR secret-without-service (stale/incomplete) -> STOP with actionable message. An EXISTING `pg_super.bin` is NEVER overwritten (preserves the DB that still uses the previous password). Transient plaintext option file removed on handled failure paths; secrets never logged.
- BUILD OUTPUT SAFETY (`build.ps1`): builds into a clean isolated folder, checks `$LASTEXITCODE` after MSI compile, bundle compile, and signtool; promotes artifacts + refreshes the stable `RoofSpanSetup.exe` ONLY on full success; prints version, size, and SHA-256. A failed rebuild can no longer publish/copy an older installer.
- CI (`windows-build-scripts.yml`): fixed `burn-prep-runtime` (supplied + generated password, production args/payloads, exit-code checks); added a NEW `clean-machine-full-install` job — disables any preinstalled PG + asserts 5432 free (no stub, no preinstalled server accepted), downloads the REAL EDB PostgreSQL + REAL WebView2 Evergreen Standalone x64, builds the full RoofSpanSetup.exe via the production `build.ps1`, DELETES the source prerequisites (proves no-download-at-install), runs the EXE `/quiet`, and asserts a genuine `RoofSpanPostgreSQL` EDB service (binPath under `C:\Program Files\PostgreSQL`) + running + `pg_super.bin` kept + option file cleaned + WebView2 present + backend `/api/health` 200 + provisioned `roofspan.env`.
- Files changed: `windows/installer/bundle.wxs`, `windows/installer/scripts/Prepare-PostgreSQL.ps1`, `windows/installer/build.ps1`, `windows/tests/test_bundle_compile.py`, `windows/tests/test_installer_static.py`, `windows/tests/test_build_scripts.py`, `.github/workflows/windows-build-scripts.yml`, `windows/BUILD.md`, `windows/README.md`.
- VALIDATION (this Linux container): pure-Python suite `windows/tests/` = 122 passed, 5 skipped (WiX compile skips off-Windows). All NEW/UPDATED installer tests pass. 3 FAILURES are PRE-EXISTING and unrelated (documented 2026-09): `test_public_website_download_wired_to_cloudfront` (website flag intentionally FALSE), `test_windows_auth_secrets::...repairs_missing_auth_secrets` (`db_bootstrap.py` logger.error on `_Logger`), `test_windows_services::test_relay_does_not_require_user_shell_env_var`. Workflow YAML parses; both `.ps1` payloads ASCII.
- WINDOWS EXECUTION PENDING: WiX/Burn compile, the `burn-prep-runtime` real-Burn run, and the `clean-machine-full-install` real-EDB+WebView2 run execute only on GitHub Actions `windows-latest`. NOT verified from this container. WebView2 "truly absent" path can't be exercised on hosted runners (WebView2 is preinstalled and not cleanly removable there) => remains a manual clean-VM check.



## P0 Bug Fix — Windows Installer PostgreSQLPasswordPrep 0x1 on clean computer — FIXED (2026-06)
- ROOT CAUSE (confirmed in source): the `PostgreSQLPasswordPrep` ExePackage embedded a full PowerShell program inside Burn `InstallArguments`. WiX Burn formats `[...]` tokens in InstallArguments, so it stripped type accelerators `[string]/[Convert]/[Security.Cryptography...]/[Text.Encoding]/[IO.File]` and the `-replace '[+/=]'` set → the executed command became `::IsNullOrWhiteSpace`, `-replace '',...`, `::Protect`, `::WriteAllBytes` → powershell exited 1 → EDB installer never ran.
- FIX: moved the prep + cleanup logic into checked-in, bundle-embedded script PAYLOADS (`windows/installer/scripts/Prepare-PostgreSQL.ps1`, `Cleanup-PostgreSQL.ps1`). ExePackages now run `powershell.exe -File <script>.ps1`; the ONLY bracket token left in InstallArguments is the legitimate Hidden `[PgSuperPassword]` Burn variable. Payload file contents are never Burn-formatted. Behavior unchanged: honor supplied password else generate a cryptographically strong one, DPAPI-protect (LocalMachine) to `pg_super.bin`, write transient `pg_install.optionfile`; EDB flags/`--optionfile`/servicename preserved; cleanup removes only the option file (keeps pg_super.bin).
- SELF-CONTAINED: scripts carried via `<Payload>` (Compressed), relative to bundle.wxs → auto-included by `build.ps1` with NO new build parameter.
- SECURITY: PgSuperPassword stays Hidden (masked in Burn logs); no committed/hardcoded/printed password; random gen preserved; DPAPI LocalMachine preserved. KNOWN/UNCHANGED: an admin-supplied PgSuperPassword still appears on the powershell command line (as before) — Burn's ExePackage override contract has no per-package env-var injection, so this could not be removed without changing the override contract (reported, not silently changed).
- TESTS: rewrote `test_postgres_step_...` to assert the script payload; added static anti-regression tests (`test_prep_install_arguments_have_no_burn_formatting_type_expressions`, `test_no_exepackage_install_arguments_use_inline_command_script`, `test_prep_and_cleanup_scripts_are_committed_and_ascii`, `test_cleanup_script_preserves_identity_secret`). Added a REAL Windows Burn runtime CI job `burn-prep-runtime` that builds a minimal bundle reusing the exact prep/cleanup InstallArguments + real script payloads, runs it via `/quiet`, and asserts: no corrupted `::`/`-replace ''` in the Burn log, pg_super.bin + option file created, superpassword honored, DPAPI round-trip matches, cleanup removes the option file and preserves pg_super.bin.
- Files changed: windows/installer/bundle.wxs, windows/installer/scripts/Prepare-PostgreSQL.ps1 (new), windows/installer/scripts/Cleanup-PostgreSQL.ps1 (new), windows/tests/test_bundle_compile.py, .github/workflows/windows-build-scripts.yml.
- VALIDATION: pure-Python suite runnable here — test_bundle_compile.py 10 passed/2 skipped (WiX compile skips off-Windows), test_build_scripts.py + test_installer_static.py pass (one PRE-EXISTING unrelated failure: `test_public_website_download_wired_to_cloudfront`, website installer flag intentionally FALSE — NOT touched by this fix). WiX compile + the authoritative Burn runtime regression run on the Windows CI runner (cannot execute in this Linux container). build.ps1 unchanged and still produces the MSI + Setup artifacts.


## Bug Fix — Field "View Roof Sketch" on a LOCKED revision showed a single line / 0 planes — FIXED & VERIFIED (2026-06)
- Symptom: opening View Roof Sketch on a locked (read-only) measurement rendered a stray single-line sketch ("0 SF · 0 planes") while the measurement-card thumbnail (rendered from measurement facets/edges) and RoofSpan Office both showed the full roof.
- ROOT CAUSE: `resolveInitialSketch` (mobile/src/roofSketchFieldController.js) preferred a leftover local DRAFT over the authoritative Office/server sketch even in read-only mode, so a stale single-line draft shadowed the full saved sketch. Backend was fine — mobile & office sketch GETs share `services.measurement_sketches.get_sketch` and return identical documents.
- FIX: added a `readOnly` short-circuit — when `readOnly` and a server (or cached-server) document exists, always present the server document (decision `office_readonly`), never the draft. Wiring `resolveFieldSketchViewerOpen` now passes `readOnly` through.
- Files: `mobile/src/roofSketchFieldController.js`, `mobile/src/roofSketchFieldWiring.js`, new regression in `mobile/src/tests/roof_sketch_locked_viewer.node.test.js` (#6), plus testing-agent's `backend/tests/test_field_locked_sketch_parity.py`.
- VERIFIED (testing_agent iteration_114): backend 100% (mobile↔office sketch document parity, sketch_not_found 404 contract, scope 403) + node resolver 100% (roof_sketch_locked_viewer 10 incl. new case, open_decision, editor 44, read_through 8). No issues; retest not needed. Physical-device acceptance pending (user).


## Enhancement — Hide Zero-Property Territories from Office + Field selectors — DONE & VERIFIED (2026-06)
- Field (`backend/routers/mobile.py` `/map/areas`): territory areas with 0 coord'd properties are skipped (Field users can't import, so empties are pure clutter). Non-empty territories + canvass + zip unchanged.
- Office (`frontend/src/pages/MapView.jsx`): added `showEmptyTerritories` state (default false) + `visibleTerritories`/`emptyTerritoryCount` memos. The list shows only territories with `property_count > 0`, PLUS the currently selected territory always (so a freshly drawn/empty territory stays reachable for Import/Delete). A compact `toggle-empty-territories` button ("Show N empty territories" / "Hide empty territories") reveals/hides the rest. Header badge reflects the visible count.
- Verified: backend `test_mobile_map_areas.py` 12/12 (incl. new `test_empty_territory_hidden_from_field_selector`) + `test_mobile_map_properties.py` 9/9; MapView transpiles; frontend webpack compiled; Office screenshot: 170 non-empty shown by default, "Show 5 empty territories" → 175, toggles back. User does final visual acceptance.


## Cleanup — Office Map: Collapsible Territories + Canvass Sections (collapsed by default) — DONE & VERIFIED (2026-06)
- `frontend/src/pages/MapView.jsx` only. Added two independent presentation-only states `territoriesExpanded`/`canvassExpanded` (both default `false`), plus clickable section headers using lucide `ChevronRight` (collapsed) / `ChevronDown` (expanded) and a compact count badge reusing in-memory `territories.length` / `sections.length` (no new API calls).
- Territories: wrapped the card list in a `territories-toggle` header + gated `territories-list`. Canvass Sections: made the header a `canvass-toggle` (keeps the "Show all"/clearSection button beside it) + gated the body (list + Draw Canvass Section).
- Collapse/expand is UI-only: does NOT deselect territory/section, remove polygons/pins, move camera, reset filters, or reload data (selectedId/selectedSectionId untouched). Sections operate independently (both can be open). No accordion behavior. No persistence (fresh session = both collapsed).
- Preserved & verified: select territory (highlight + camera + Import button), select/draw/reassign/delete canvass section, Draw new territory, Property Locations Checked flyout, filters, pins, Street/Satellite. Previously-removed controls (Contactable toggle, "Showing X of Y", Build walking route, Buildings mode) remain removed (grep count 0).
- Verified: MapView transpiles; frontend webpack compiled; screenshots confirm both sections collapsed on load, independent expand, territory selection + map unaffected. User does final visual acceptance.


## Cleanup — Office Map: "Property Locations Checked" moved into a per-Territory-card flyout — DONE & VERIFIED (2026-06)
- Moved the large standalone location-status panel (previously portaled to the bottom of the territory panel via `AppShell.jsx`) into a compact shadcn **Popover** flyout opened from a trigger icon (lucide `Navigation`, title "Property location status") on each Territory card header.
- Territory-specific data: added optional `territory_id` query param to `GET /api/location-resolution/progress` (`backend/routers/location_resolution.py`) filtering `Property.territory_id`; existing computation reused (no invented stats). Proven: global total=329 vs a specific territory scoped correctly (e.g. 1-property territory → "1 of 1 checked, 100%").
- `LocationResolutionProgress.jsx`: refactored from a global self-portal into a `{ territoryId }`-scoped inline component with loading (`location-resolution-loading`), error (`location-resolution-error`), and empty (`location-resolution-empty`) states; removed `createPortal`/`territory-panel` target logic; polls the scoped endpoint every 2s while the popover is open (content mounts only when `statusOpenId === t.id`).
- Single-open behavior via one `statusOpenId` state; Radix Popover closes on outside-click + Escape; trigger + content `stopPropagation` so opening does NOT select the territory / move camera / reset filters.
- Removed the standalone mount + now-unused imports in `AppShell.jsx` (`LocationResolutionProgress`, `useLocation`, `location`).
- Preserved: territory selection, property counts, Import, Delete, Draw territory, filters, pins, canvass, ZIP search, Street/Satellite.
- Verified: MapView/LocationResolutionProgress/AppShell transpile clean; frontend webpack compiled; backend syntax OK + scoped endpoint curl; screenshot confirms standalone panel gone, per-card trigger present, flyout opens with correct territory data. User does final visual acceptance.


## Cleanup — Office Map: Removed Contactable-Leads Toggle, Duplicate "Showing X of Y", Walking-Route Feature — DONE & VERIFIED (2026-06)
- Office `frontend/src/pages/MapView.jsx` ONLY (Field/mobile untouched). Removed three sidebar items + all code used solely by them:
  - "Contactable leads only" toggle: removed the button, `contactableOnly`/`setContactableOnly` state, and its `filteredFeatures` filter branch/dependency (real auth + Do Not Knock behavior unchanged).
  - Duplicate "Showing X of Y" line (`data-testid=filtered-count`): removed (the useful per-territory count elsewhere is retained).
  - "Build walking route" feature: removed the build/clear/assign buttons, route-info line, the assign-route Dialog, and all route-only code — `routeMarkers` ref, `routeInfo`/`builtRoute`/`assignOpen`/`routeName`/`routeRepId`/`savingRoute` state, `clearRoute`/`_haversineMi`/`buildRoute`/`openAssign`/`saveRoute` handlers, the `clearRoute` on-features effect, and the map `route` source + `route-line` layer. Removed now-unused `useNavigate`/`navigate` and the `UserPlus` icon import.
- Kept (shared, verified still used): `reps` (canvass rep selects), `canManage`, `Loader2`, `zipHit`, `selected`, `filteredFeatures` (cluster rendering), property filters, territory/canvass controls, ZIP search/import, Street/Satellite, property sheet.
- Backend: NO `/api/routes` router exists (the removed `api.post("/routes")`/`navigate("/routes/:id")` pointed at unimplemented endpoints), so nothing was left in place or removed server-side.
- Verified: MapView.jsx transpiles clean; frontend webpack compiled (warnings benign); grep shows zero dangling references to any removed symbol; Office /map screenshot + testid probes confirm contactable-toggle/filtered-count/build-route-button/assign-route-button ABSENT while occ-filter-all/owned/rented/unknown + basemap-map/satellite PRESENT, territories + Draw-new-territory + geocoding status intact.


## Audit — Office↔Field Map Parity + Scope + Buildings-Removal — VERIFIED, no defects (2026-06)
- Added a camera-precedence regression (fixtures only, no prod coords): mobile `map_areas.node.test.js` proves a selected area's bounds drive the camera and `safeCenter(cfg)` is ONLY the no-area fallback (Austin/default-center defect can't recur); backend `test_mobile_map_areas.py` proves territory bounds come from stored geometry (far from a default center) + Field/Office geometry+count parity via `GET /api/territories/{id}`.
- testing_agent iteration_113: backend 100% (20/20 across map_areas + map_properties: default-priority order, territory area shape, territory-scoped map-safe features [lon,lat] + no secrets, sales 403 out-of-scope, cross-sales canvass 403, Field↔Office property-ID + geometry + count parity) + Office UI 100% (Map view = Street|Satellite only, `basemap-buildings-button` ABSENT, Satellite via secure proxy renders, Street toggles, territory list + pins render, no buildings console errors). No critical/minor issues; no action items.
- Local regressions also green: node map_areas 10 / mapconfig / canvass; backend canvass_sections 9, mobile_api 11, salesperson_p1 23, property_patch 1. No app code changed in this audit (test-only additions).


## Cleanup — Buildings Map Mode Removed from Office + Field — DONE & VERIFIED (2026-06)
- Removed the user-facing "Buildings" map mode from both products; map selector is now Street | Satellite only. Satellite (secure tile-ticket/Relay) and Street unchanged; MapLibre/Expo/RN untouched.
- Field (`mobile/src/screens/MapScreen.js`): removed `overlayBuildings` state, `toggleBuildings`, the Buildings selector button, `buildingsUrl`, the buildings VectorSource/FillLayer/LineLayer block, `VectorSource` from the MapLibre destructure, and the buildings branch of the imagery-loading hint; `imageryReady` no longer depends on buildingsUrl.
- Office (`frontend/src/pages/MapView.jsx`): removed the Buildings button + zoom hint, the buildings vector source + `buildings-fill`/`buildings-outline` layers, the buildings visibility toggling + zoom toast in `switchBase`, and the `/map/tiles/buildings/` branch of `transformRequest` (satellite auth retained).
- Backend: `GET /api/map/tiles/buildings/{z}/{x}/{y}` (`routers/building_tiles.py`) LEFT IN PLACE (smallest safe change) — now UI-dead. NOTE: `backend/maptiler.py`'s building-tile fetch is a SEPARATE property-location-resolution feature (direct MapTiler call, not this endpoint) and is unaffected.
- Verified: MapScreen.js + MapView.jsx transpile clean; frontend compiled successfully; `map_areas`/`mapconfig` node tests green; grep shows zero remaining Buildings references in either file; Office screenshot shows Street|Satellite only with Satellite rendering + territories/property controls intact. Field on-device verification pending (user).


## P0 — Field "My Area" Territory Scope + Default-Area Hierarchy (Austin/wrong-area + 8,554-property bug) — FIXED & VERIFIED (data/logic layer) (2026-06)
- Device symptom (MapLibre confirmed working on Android): Field showed 8,554 properties, "No area assigned yet — showing your full property map", camera on Austin TX; Office correctly showed the Oklahoma territory.
- ROOT CAUSE: `GET /api/mobile/map/properties` returned the ENTIRE map-safe DB with NO territory filter, and the client `filterFeaturesForArea(features, null)` returned ALL features when no area was selected; a sales/owner with no selectable area therefore saw every property and the camera fell back to `map-config.default_center` (Austin).
- FIX (backend `routers/mobile.py`):
  - New scope helper `_map_territory_scope(db,user)` → None (all active territories) for management AND for sales with no assigned canvass section; the section's territories for sales WITH assignments. (No `Territory.assigned_user_id` fabricated; full Property DETAIL auth stays separate.)
  - `GET /api/mobile/map/properties?territory_id=|zip=` is now SCOPED + server-authoritative (403 if a sales rep requests an out-of-scope territory). Added coordinate-range validation (`_valid_lonlat`, rejects NaN/out-of-range) and `territory_id` on each feature. Never returns the whole DB.
  - `GET /api/mobile/map/areas` now returns THREE kinds in default-priority order: `canvass_section` → `territory` (Office `Territory` + `Property.territory_id`, real polygon geometry, bounds, scoped count, id `territory:<uuid>`, ordered created_at DESC like Office) → `zip` (scoped to authorized territories).
- FIX (mobile): `mapAreas.pickDefaultArea` priority = canvass_section > territory > zip > none (ZIP never overrides a Territory); `filterFeaturesForArea(_, null)` → [] (NEVER all). `MapScreen.js` loads properties PER SELECTED AREA from the scoped endpoint (canvass → `/canvass-sections/{id}/properties`, territory → `?territory_id=`, zip → `?zip=`), each with its own cache; draws the selected Territory boundary; header shows "Territory: X / Canvass: X / ZIP: X" with the scoped count; compact `map-no-area` state replaces the "showing full property map" fallback.
- AUTHORIZATION RULE IMPLEMENTED (reported): sales WITH canvass section(s) → scoped to those territories; sales WITHOUT any section → active Office territories' map-safe layer (Priority-2 fallback); management → all. Canvass-section isolation unchanged (a rep never sees another rep's section).
- MapLibre / Expo / RN NOT changed.
- VERIFIED: backend pytest `test_mobile_map_properties.py` 9/9 + `test_mobile_map_areas.py` 9/9 (territory scoping, 403 isolation, Office/Field parity, invalid-coord exclusion, default-priority order); mobile node `map_areas.node.test.js` (priority, no-area→empty, scoped-loader wiring) + canvass/mapconfig green; live curl parity: territory `d076a49a` → mobile 20 features == Office 20, all `[lon,lat]` valid. Physical-device acceptance PENDING (user).


## P0 — Field Map Empty Pins/Polygons: Master Map Decoupled from Canvass (root cause) — FIXED & VERIFIED (data layer) (2026-06)
- Device symptom: basemap renders but NO property pins and NO assigned canvass polygons for a sales user who HAS sections in Office.
- Root cause: `GET /api/mobile/map/properties` derived the master map from canvass-section territories, so if a sales user's active-section assignment didn't resolve on the request path, BOTH the property map AND canvass came back empty (shared failure mode).
- Fix (Phase 3): the map endpoint now returns the FULL map-safe property set (all properties with coordinates) for EVERY Field role, INDEPENDENT of canvass; sales map == management map; zero-section sales still gets the full populated map. Map-safe fields only (detail auth stays separate). Removed the incorrect "zero-section → empty" contract. (Phase 4): MapScreen renders ALL active assigned sections via `buildAllSectionsFC` (data-driven selected emphasis; geometry deep-copied for mutation isolation), not just the selected one. (Phase 1): `buildMapLoadDiagnostic` writes a runtime load snapshot to `map_diag_load` on EVERY load with real COUNTS + statuses (property/section counts, cached-vs-live, per-section geometry, user id/email/role, maplibre_version, source_api) — a 200-with-zero-records is now distinguishable from a failure; surfaced in the Diagnostics "My Area load" card. No secrets.
- Verified: testing_agent iteration_111 = backend 100% (28/28: Phase-3 contract + Phase-2 assignment lifecycle via real /api/auth/login) + mobile pure-Node 100% (map_diagnostics 92, canvass 30, map_data_flow 66, mapconfig 44). API returns NON-ZERO for every role incl. zero-section sales; assigned_user_id matches authenticated User.id through the real login flow.
- DEVICE STATUS (honest): whether MapLibre v10 draws non-empty GeoJSON on Expo 57 / RN 0.86 is NOT determined here — mobile node_modules/Expo Doctor/Metro/native builds are NOT runnable in this container. If pins/polygons are still absent on device AFTER this data fix, read the Diagnostics "My Area load" card: if property_feature_count>0 & section_count>0 but nothing draws → it's the native renderer (Phase 6 v11 migration, gated on that on-device evidence). Phase 7 native fixture screen also requires a device.

## Field "My Area" — Release-Readiness Audit + Permanent Regression Lock — VERIFIED (2026-06)
- Audited the applied map fixes (no defects found; no code path clears the master property collection or valid cache). Locked RT1–RT5 + authorization-bypass as PERMANENT named tests: backend `test_mobile_map_properties.py` (+`test_RT1_no_canvass_assignment_...`, +`test_RT_authorization_map_endpoint_does_not_widen_scope` — sales set ⊂ management set, cross-territory refused on both map + detail endpoints); mobile `map_data_flow.node.test.js` (+21 RT1–RT5 named assertions incl. static MapScreen wiring checks: loadMapProps catch never re-caches empty; selectSection is a pure setter).
- Runnable results (testing_agent iteration_110): backend 28/28 (map_properties 8, canvass_sections 10, mobile_api 10); mobile pure-Node 12/12 suites (map_data_flow 48, map_diagnostics 33, canvass 11, mapconfig 44, + sync/transport/pairing/scope/etc). 
- NOT RUNNABLE in container (honestly flagged, not claimed): Expo Doctor, Metro bundle, native Android/iOS build (mobile node_modules absent; no Android SDK/Xcode/EAS). Physical-device acceptance for MapLibre v10 on Expo 57 / RN 0.86 STILL REQUIRED.
- Open follow-ups (non-blocking): N+1 last-Visit query in map endpoint; optional product decision on whether map scope should equal (stricter) property-detail scope vs the current territory-wide overview scope.

## P0 — Field Map Renderer Diagnostics: Stop Swallowing the Error (Expo 57 / RN 0.86) — FIXED & VERIFIED (data/logic layer) (2026-06)
- Root cause of blindness: `MapScreen.MapErrorBoundary` had `componentDidCatch(){}` — it swallowed the real native/JS map-init error, so every failure looked like a generic "map unavailable" and engineers couldn't tell native-module vs style vs config vs data failure.
- Fix: `componentDidCatch` now forwards to `props.onError`; `recordMapError` builds a REDACTED, operational-only diagnostic (new pure `src/mapDiagnostics.js`: app version, exec env, RN version, maplibre_js_loaded, maplibre_native_available, map_style_built, map_config_loaded/properties_loaded/canvass_loaded, active_base_layer, maptiler_configured, tile_ticket_present [BOOLEAN], error name/message/stack) and persists it to `map_diag_last`; the Diagnostics screen shows a "Map renderer" card. `loadStateRef` (from the independent load() results) makes a canvass/property/MapTiler DATA failure distinguishable from a native render crash. Secrets never recorded (call site passes booleans; `scrubSecrets` scrubs Bearer/JWT/token=/key=/access_token= as defense-in-depth). MapLibre kept at v10 (no device evidence justifies a v11 migration).
- Verified: testing_agent iteration_109 = 4/4 mobile pure-Node suites (map_diagnostics 33, map_data_flow 27, canvass 11, mapconfig 44) + static wiring/redaction review.
- EXPLICIT LIMIT: mobile node_modules is NOT installed in this container, so Expo Doctor / Metro bundle / native Android+iOS builds / on-device rendering were NOT run and are NOT claimed. The actual native root cause (does MapLibre v10 init on Expo 57 / RN 0.86 on a device) is PENDING a real EAS/dev build + physical device — but if it fails there, the redacted cause is now captured in Field Diagnostics instead of being swallowed.

## P0 — Field "My Area" Map: Full Property Dataset Decoupled from Canvass Sections — FIXED & VERIFIED (2026-06)
- Root cause: `MapScreen.js` loaded canvass sections, picked a default section, and used that SECTION's properties as the map's master dataset (`if (!sectionId) setFeatures([])`), so a Field user with zero assigned sections saw NO map. `/mobile/canvass-sections` and `/map-config` also shared one `Promise.all`, so one failure broke both.
- Backend: NEW `GET /api/mobile/map/properties` returns the FULL authorized property GeoJSON (server-enforced visibility: management = all; sales = properties in territories where they have an assigned active section; zero sections → valid empty FC, never the section endpoint). Excludes properties without coordinates. Feature props: id, address, property_type, owner_occupied, occupancy, do_not_knock, last_outcome, last_visited_at. Added `_authorized_territory_ids` (reuses `_sales_only`).
- Mobile `MapScreen.js`: full property GeoJSON, sections, selected section, and map config are now INDEPENDENT (per-request isolation, one failure can't break the map). Property ShapeSource uses the FULL dataset; sections are overlays; `selectSection` only highlights + moves the camera (never mutates features). Zero-section users get basemap + full property layer + an inline note. Independent durable caches `CACHE_MAP_PROPS` (not section-keyed), `CACHE_SECTIONS`, `CACHE_MAP_CFG`; offline reopen restores last-good map. Full-screen empty state only when offline AND no cache at all.
- Verified: testing_agent iteration_108 = backend 100% (6/6 new `test_mobile_map_properties.py` + 20/20 canvass/mobile regression = 26/26) + 3 mobile node suites (new `map_data_flow.node.test.js`, 27 assertions). Native renderer NOT tested (separate task).
- NOTE: native/device map renderer (Expo SDK 57 / RN 0.86) is a SEPARATE issue and is NOT claimed fixed here. Minor follow-up: N+1 last-Visit query in the endpoint (fine at current scale).

## P0/P1 — Branch-Level Delivery-Service Availability (services vary by branch) — FIXED & VERIFIED (2026-06)
- Gap: RoofSpan validated only that `delivery_service` was one of the 7 global codes. ABC states services available vary by branch, so a globally-valid code could still be unsupported at the selected branch.
- Fix (backend): `locations.branch_delivery_service_codes()` resolves a branch's supported codes from Get Branch (`branch.deliveryServices` list, else best-effort maps the free-text `services[].value`; None when undeterminable). `_abc_orderability_preflight(..., delivery_service=)` now fetches Get Branch once (reused for status + services) and blocks submit when the code isn't offered by the branch ("ABC branch X does not currently support delivery service Y…"), failing closed (retryable, no pending submission, no Place Order) when services can't be verified. Global enum remains the first layer. New endpoint `GET /abc/branches/{branch}/delivery-services` (502 on failure) powers the UI.
- Fix (frontend `AbcOrderPanel.jsx`): delivery-service dropdown loads only the PO branch's supported services, reloads on branch change, clears a now-invalid selection, and shows a message (not all seven) on lookup failure. Backend stays authoritative.
- Mock: per-branch `deliveryServices` (18=OTG/OTR/CPU/COM, 409=OTG/EXP/CPU/TPC, 700=CPU) + `SVCERR` (503) and `TOGGLE` (OTR drops after first call) for the review-vs-submit race.
- Verified: testing_agent iteration_107 = backend 100% (11/11 new `test_abc_branch_delivery_services.py` A–G + 118/118 regression) + frontend dropdown filtering (branch 18 vs 409, OTR correctly absent). All existing creation paths still reach MOCK-CONF-* with valid branch+service. Mock+contract only — Sandbox certification separate.

## P0/P1 — Product AVAILABILITY Preflight (pricing ≠ availability) — FIXED & VERIFIED (2026-06)
- Root cause: `_validate_and_price` treated a successful ABC *price* as proof the item was orderable at the branch. ABC's Price Items docs say pricing is NOT real-time availability — the Product Availability API is authoritative.
- Fix: new `integrations/abc_supply/products.py` helpers `get_item_availability` (GET `{PRODUCT_PREFIX}/availability/items/{itemNumber}/branches`), `availability_branch`, `length_available`. A per-line availability preflight runs inside `_validate_and_price` (shared by abc-submit-review, review, and the authoritative abc-submit): blocks when the selected branch isn't returned for the item; for dimensional items blocks when the requested length isn't an available variation (no silent substitution); on availability transport failure returns a clear RETRYABLE error and returns BEFORE any durable `AbcOrderSubmission` is created or Place Order sent. Non-ABC PO behavior unchanged; idempotency/unknown preserved.
- Mock: new GET availability endpoint + `_AVAIL_OVERRIDE` (list = orderable branches; dict = dimensional lengths/branch), priced-but-unavailable item `MOCK-UNAVAIL-AT-18`, and `MOCK-AVAIL-ERR` (503) — availability modeled independently of pricing.
- Verified: testing_agent iteration_106 = backend 100% (new `test_abc_product_availability_preflight.py` A–F + $0 regression, plus full 13-file ABC regression = **142/142**). NOTE: mock + documented-contract only — real ABC Sandbox certification remains separate (see checklist).

## ABC Go-Live #9 — E2E Contract Tests for Every Creation Path Through abc-submit — DONE & VERIFIED (2026-06)
- New consolidated regression suite `backend/tests/test_abc_creation_paths_e2e.py` drives EVERY ABC PO creation path (Direct/product-catalog create, Reorder-Suggestions style, Job-Material-Plan style, ABC Template convert) all the way to a confirmed `abc-submit` (MOCK-CONF-*), plus negatives: MOCK-REJECT (failed), MOCK-TIMEOUT (unknown + reconcile), same-key idempotency, preflight rejections (credit hold / inactive / unassociated branch / missing) with no-stuck-pending retry, price-change gating, unmapped-material downgrade, and >255 instructions overflow. Because the mock uses the SAME `validate_place_order`, a "confirmed" result is live proof the built payload satisfies the versioned contract.
- Verified: testing_agent iteration_105 = backend 100% (16/16, single-worker).

## ABC Go-Live #10 — Sandbox Certification Checklist — DELIVERED (2026-06)
- `/app/memory/ABC_SANDBOX_CERTIFICATION_CHECKLIST.md`: full manual real-Sandbox matrix (C1 ground / C2 rooftop / C3 pickup / C4 dimensional / C5 50+ lines / C6 comments / C7 appointment+instructions / C8 price change / C9 timeout-unknown reconcile / C10 account+branch rejection) + idempotency/lifecycle + sign-off. Strict credential policy: sandbox creds go ONLY in Settings→ABC Supply / env, never in code, git, fixtures, or chat.

## P2 — Stricter ABC Submit Gating + Explicit Price-Change Acceptance — FIXED & VERIFIED (2026-06)
- Bug: `AbcOrderPanel` inferred price acceptance from `!!review?.price_changes?.length` and the Submit button wasn't defensively gated — a failed review (`review=null`) still allowed Submit.
- Fix: explicit `priceChangesAccepted` state (set only by a user checkbox after seeing the latest pricing; reset on every review load/refresh and on any `price_changed` response). `submit()` sends `accept_price_changes = (changes.length>0 && priceChangesAccepted)`. Submit disabled unless a successful current review exists AND no errors AND not unknown AND (no price changes OR the box is ticked). Checkbox lives in the single price-change block (`abc-price-changes` / `abc-accept-price-changes`; duplicate testid removed).
- Verified: testing_agent iteration_104 = frontend 100% (7/7): happy path enabled; null-review + errors disable Submit; price-change gates on the checkbox; refresh resets acceptance; submit sends accept_price_changes=true and confirms (MOCK-CONF-*).

## P2 — Refresh Pricing No Longer Wipes Unsaved Delivery Edits — FIXED & VERIFIED (2026-06)
- Bug: `AbcOrderPanel.loadReview()` (used on open AND by "Refresh ABC Pricing") unconditionally did `setDelivery(data.delivery||{})`, so clicking Refresh wiped the requested date / appointment / delivery fields the rep had just typed.
- Fix: `loadReview(opts={})` now seeds delivery from the server only on initial open; the Refresh button calls `loadReview({preserveLocal:true})` which updates ONLY pricing/review data and keeps the current local delivery edits. order/line comments were already separate state.
- Verified: testing_agent iteration_103 = frontend 100% (3/3): local edits survive Refresh, initial load still seeds from server, and the preserved requested date flows through to a confirmed ABC submission (MOCK-CONF-*).

## P1 — Single Versioned ABC Place Order Contract (mock ↔ production cannot drift) — FIXED & VERIFIED (2026-06)
- Problem: the ABC mock validated payloads ad-hoc, letting wrong shapes (WCL/OTB codes, freeform appointment strings, bare `comments`, list line-comments) pass in tests while ABC's real contract differs — that's how earlier defects survived.
- Fix: new `integrations/abc_supply/place_order_contract.py` — a versioned contract (`CONTRACT_VERSION`) with `validate_place_order(order)->list[str]` covering the full Place Order schema (identity fields, `deliveryService` enum via single-sourced `DELIVERY_SERVICE_CODES`, line shape, `orderComments` H/F/D array, single-object line comments, `deliveryAppointment` codes + fromTime/toTime rules + 255-char instructions, and rejection of legacy `dates.deliveryAppointmentTime` / bare `comments`). BOTH the mock (`place_order_mock`) and production (`abc_submit`, defense-in-depth before send) call this one validator, so they cannot drift. Added fixture tests from ABC's documented examples.
- Verified: testing_agent iteration_102 = backend 100% (127/127) — unit contract (`test_abc_place_order_contract.py`), new HTTP mock-strictness suite (`test_abc_mock_strictness_http.py`), end-to-end submit happy path, and all 8 sibling ABC regression suites.

## P1 — Submit-Time ABC Account/Branch Orderability Preflight — FIXED & VERIFIED (2026-06)
- Bug: a PO can sit for days before submit; RoofSpan never revalidated ABC orderability at submit time. ABC's `isSellable=false` means credit hold (cannot order); Ship-To/branch may also go inactive or become unassociated.
- Fix: new server-side `_abc_orderability_preflight` in `abc_submit` (run immediately before placing the order, BEFORE the durable submission record is created). Fetches the Ship-To from ABC and blocks submit (`validation_failed` + clear error) when: Ship-To missing; status not active; `isSellable is False` (credit hold); selected branch no longer associated; or branch status not active/open. Fails closed on transport error (retryable message). Product-at-branch suitability stays covered by the mandatory fresh pricing. Mock `get_ship_to` extended (CREDITHOLD*/9999999/NOBRANCH*/MISSING* + isSellable) to exercise scenarios.
- Verified: testing_agent iteration_101 = backend 100% (6/6 new `test_abc_orderability_preflight.py` — happy path, credit hold, inactive Ship-To, branch unassociated, missing Ship-To, no-stuck-pending retry — plus 32/32 regression across ABC suites).

## P1 — Confirmed ABC PO Cannot Be Falsely Cancelled Locally — FIXED & VERIFIED (2026-06)
- Bug: the generic status endpoint let a user set an ABC PO to `cancelled` even after it had an ABC confirmation number. ABC's Order API has NO cancellation endpoint, so RoofSpan would read "Cancelled" while ABC kept processing/delivering — a dangerous false-authority divergence.
- Fix: `set_status` (`routers/purchasing.py`) returns HTTP 409 (PO unchanged) when `status=='cancelled'` AND `integration_provider=='abc_supply'` AND `external_confirmation_number` is set, with guidance to contact the ABC branch (ABC status stays authoritative). Frontend `PurchaseOrderDetail.jsx` hides the normal Cancel button for a confirmed ABC PO (`abcLocked`) and shows a `po-abc-cancel-blocked` "Contact ABC branch to cancel/change" info button instead. Draft ABC POs (no confirmation) and non-ABC POs cancel normally.
- Verified: testing_agent iteration_100 = backend 100% (5/5, `test_abc_cancel_guard.py`) + frontend 100% (button swap + guidance + status unchanged).

## P1 — Delivery Instructions Routed to ABC (deliveryAppointment.instructions + overflow) — FIXED & VERIFIED (2026-06)
- Bug: RoofSpan collected `delivery.instructions` (ABC delivery editor) but the final ABC order never reliably sent them. ABC supports them via `deliveryAppointment.instructions` (255-char limit); longer notes belong in `orderComments`.
- Fix (`routers/purchasing.py`): `_build_delivery_appointment` now returns `(appointment, overflow)` — instructions go into `deliveryAppointment.instructions` capped at 255; anything beyond 255 is returned as overflow and appended to `order["orderComments"]` as a `{code:"D", description:"Delivery instructions (continued): …"}` entry (alongside any user "H" header comment). Nothing is lost.
- Verified: testing_agent iteration_99 = backend 100% (12/12 new `test_abc_delivery_instructions_routing.py` + 36/36 sibling contract suites, no regression).

## P0 — Job Material Plan ABC PO Auto-Persists Default Ship-To/Branch — FIXED & VERIFIED (2026-06)
- Bug: `JobMaterialPlan.jsx` supplied line-level `abc_item_number`/`abc_uom` but never the PO's `abc_ship_to_number`/`abc_branch_number`, so ABC submit rejected the PO. There was no UI to repair the missing context.
- Fix: handled at the SAME backend choke point (`create_po`) so EVERY PO-creation source behaves the same — for an ABC PO, the ABC integration's default Ship-To/branch are resolved and PERSISTED onto the PO and each ABC line at creation (caller-supplied line ABC identity is kept). If defaults are missing (or a line is unmappable), the PO downgrades to a standard draft with `abc_setup_warning` rather than an unsubmittable ABC PO. Explicit body Ship-To/branch are respected (not overwritten). `JobMaterialPlan.jsx` now also surfaces the warning as a toast.
- Verified: testing_agent iteration_98 = backend 100% (7/7 across `test_abc_po_setup_warning.py` + new `test_abc_po_jobmaterialplan_body.py`): JMP-style body (lines with ABC identity, no PO Ship-To/branch) → defaults auto-populated + submittable; missing defaults → downgrade + warning; explicit override respected.

## P0 — Reorder Suggestions ABC PO Now Resolvable/Submittable (or flagged) — FIXED & VERIFIED (2026-06)
- Bug: `ReorderSuggestions.jsx` created POs with `integration_provider='abc_supply'` but only sent generic material info — no ABC item number, UOM, Ship-To, or branch — so `abc-submit` rejected them ("ABC-shaped paperweights").
- Fix (server-side in `routers/purchasing.py create_po`): when the PO is ABC, resolve each line's ABC identity from `Material.abc_item_number/abc_uom` → fallback to the linked `AbcCatalogItem` (item number, UOM, description, family, image), and apply the ABC integration's default Ship-To/branch. If ANY line is unmappable OR defaults are missing, the PO is downgraded to a standard manual draft (no partial ABC identity) and returns a clear `abc_setup_warning` (new `POOut` field) describing exactly what to fix. `ReorderSuggestions.jsx` surfaces that warning as a toast.
- Verified: testing_agent iteration_97 = backend 100% (4/4, `backend/tests/test_abc_po_setup_warning.py`: mapped+defaults → submittable ABC PO with full line identity; unmapped material → standard draft + warning; missing defaults → standard draft + warning; non-ABC PO regression intact) + frontend smoke (reorder dialog + warning-toast wiring).

## P0 — ABC Supply deliveryService Enum Corrected + Centralized — FIXED & VERIFIED (2026-06)
- Bug: `AbcOrderPanel.jsx` hardcoded OTB (Boom/Rooftop) and WCL (Will Call) which are NOT in ABC's current published `deliveryService` enum. Correct enum: COM=Common Carrier, CPU=Customer Pickup, EXP=Express Pickup, OTR=Our Truck Roof, OTG=Our Truck Ground, OTW=Our Truck Window, TPC=Third-Party Carrier.
- Fix: single source of truth in `integrations/abc_supply/orders.py` (`DELIVERY_SERVICES`, `DELIVERY_SERVICE_CODES`, `DEFAULT_DELIVERY_SERVICE='OTG'`, `is_valid_delivery_service()`). New `GET /api/purchase-orders/abc/delivery-services` returns `{services:[{code,label}], default}`. `abc_submit` rejects an invalid `delivery_service` → `validation_failed`. Frontend `AbcOrderPanel.jsx` now fetches the enum on open (removed the hardcoded list), so UI/backend cannot drift.
- Verified: testing_agent iteration_96 = backend 100% (17/17, `backend/tests/test_abc_delivery_services_enum.py`) + frontend 100% (dropdown lists the 7 documented services; OTB/WCL gone). NOTE: that test file must run single-worker (module-scoped ABC reconnect fixture races xdist).

## P0 — ABC Supply Delivery Appointment Contract (deliveryAppointment object) — FIXED & VERIFIED (2026-06)
- Bug: RoofSpan sent a freeform string (e.g. "09:00-12:00") under `dates.deliveryAppointmentTime`, which ABC does not define. ABC expects a separate `deliveryAppointment` object: `instructionsTypeCode` (AT/AM/PM/FS/ST/TR), `instructions` (≤255), `fromTime` (ST & TR), `toTime` (TR only); the date stays under `dates.deliveryRequestedFor`.
- Backend (`routers/purchasing.py`): `_normalize_delivery` now carries `appointment_type`/`appointment_from`/`appointment_to` (was `appointment_time`); new `_build_delivery_appointment()` emits the ABC object (fromTime for ST/TR, toTime only for TR; defaults to AT when only instructions given); `_validate_appointment()` (run inside `_validate_delivery`) rejects invalid codes, ST-without-from, TR-without-to. `abc_submit` sets `order["deliveryAppointment"]` and never `dates.deliveryAppointmentTime`.
- Frontend (`components/AbcOrderPanel.jsx`): replaced the single freeform text field with a Type dropdown (`abc-appointment-type`: No appointment/Anytime/Morning/Afternoon/First Stop/Specific Time/Time Range) + conditional `abc-appointment-from` (ST/TR) and `abc-appointment-to` (TR) `type=time` inputs; stale From/To cleared when type changes away from ST/TR.
- Mock (`integrations/abc_supply/mock_server.py`): new `_validate_appointment()` rejects legacy `dates.deliveryAppointmentTime` and malformed `deliveryAppointment` with HTTP 400.
- Verified: testing_agent iteration_95 = backend 100% (23/23, `backend/tests/test_abc_delivery_appointment_contract.py`) + frontend 100% (UI dropdown/conditional inputs, legacy field removed, live TR submit → MOCK-CONF-10017).

## P0 — ABC Supply Order Comments Contract (orderComments array) — FIXED & VERIFIED (2026-06)
- Bug: `backend/routers/purchasing.py abc_submit` sent `order["comments"] = <string>` and per-line `ol["comments"] = <string>`. ABC's production API requires `orderComments` as an ARRAY of `{code, description}` objects (code ∈ H=header / F=footer / D=detail); line items likewise need `{code, description}` object arrays. The bare-string shape passed our mock but violated ABC's contract.
- Fix: order-level note → `order["orderComments"] = [{"code":"H","description":note[:1000]}]` (an ARRAY); per-line note → `ol["comments"] = {"code":"D","description":note[:500]}` (a single OBJECT — ABC's line comment is an object, not an array). Tightened the ABC mock (`integrations/abc_supply/mock_server.py` new `_validate_comments()` in `place_order_mock`) to return HTTP 400 for any bare `comments` string, a line comment that is not an object, or any entry with an invalid code / missing description — so regression to the old shape now fails fast.
- Verified: 13/13 in `backend/tests/test_abc_order_comments_contract.py` (e2e submit for H order comment, D line comment, both, none → all confirmed; direct mock rejection of legacy string, invalid codes, line-comment-as-list).


## Office Update Install Fails 0x80070666 (1638) — Version Not Bumped — FIXED (2026-09)
- Bug: running the Office update installer gave `0x80070666 - Another version of this product is already installed`. Root cause: the update installer was built while `windows/VERSION` was still `0.4.5` — the SAME version already installed. The entire Windows stack is version-gated off that single file (WiX MSI `ProductVersion` = `$(var.Version)`, the Burn bundle `Version`, and the update-service `decide_update` which only applies when `installed < manifest.version`). Installing 0.4.5 over an installed 0.4.5 → MSI/Burn refuse (1638). An update MUST carry a higher version.
- Fix: bumped `windows/VERSION` `0.4.5` → `0.4.6` (single source of truth). Verified: `version.py` reads 0.4.6; `parse_version('0.4.6') > parse_version('0.4.5')`; `updater/manifest.compare_versions('0.4.5','0.4.6') == -1` (update now offered, was `0` = the bug). Also fixed a stale `test_version_is_valid_semver` that hardcoded `"0.1.0-dev"` → now asserts `DISPLAY_VERSION == f"{ROOFSPAN_VERSION}-dev"` (format, not a frozen number).
- Verification: Windows `tests/` pytest suite — version/installer-static/updater invariants green. The MSI stack was NOT rebuilt here (no Windows/WiX in the Linux pod); the user must rebuild on Windows: `installer\stage.ps1` → `installer\build.ps1` → run the produced `RoofSpanSetup-0.4.6.exe` over the installed 0.4.5 (MajorUpgrade removes old, installs new).
- Pre-existing UNRELATED windows-test failures in the user's checkout (NOT caused by this change, confirmed by re-running at 0.4.5): `test_public_website_download_wired_to_cloudfront` (website `.env` intentionally keeps the installer flag FALSE), `test_windows_auth_secrets::...repairs_missing_auth_secrets` (`db_bootstrap.py` calls `logger.error` on a `_Logger` that lacks it), `test_windows_services::test_relay_does_not_require_user_shell_env_var` (relay_entry.py). Flagged for the user.


## Windows Build Script — pywin32 Presence Check No Longer Aborts (PowerShell Stop quirk) — FIXED (2026-09)
- Bug: `windows/winbuild/build_exes.ps1` failed at line 63 (`& $pip show pywin32 *> $null`). With `$ErrorActionPreference="Stop"` (line 7), pip's `WARNING: Package(s) not found: pywin32` on STDERR raised a terminating `NativeCommandError` BEFORE the `if ($LASTEXITCODE -ne 0)` branch that installs pywin32 could run. (`pywin32` is intentionally NOT in requirements.txt — it's Windows-only; the script installs it at build time.)
- Fix: wrapped ONLY the presence probe by temporarily setting `$ErrorActionPreference="Continue"`, capturing `$LASTEXITCODE` into `$pywin32Present`, restoring the previous preference, then installing pywin32 when absent. A missing package is now a normal, non-terminating condition.
- Verification: the PowerShell fix cannot be executed in the Linux container (no PowerShell/Windows). testing_agent (iteration_93) verified the build's Linux-runnable dependency — the backend import preflight from build_exes.ps1 lines 75-76 → "backend import preflight OK" (exit 0) — plus /api/health 200, control_plane.ready, and owner login 200. The pywin32 branch itself must be validated by re-running `build_exes.ps1` on the user's Windows machine.


## Persistent Diagnostics + Push Attempt/Success Correctness + Roof-Sketch Refresh Hardening — DONE & VERIFIED (2026-06)
- **Push attempt vs success** (`syncDiagnostics.js`, `sync.js`): the old `recordPush()` (fired after every attempt but was exposed as `last_successful_push_at`) is split into `recordPushAttempt()` (→ `last_push_attempt_at`, set when a push cycle STARTS) and `recordPushSuccess()` (→ `last_successful_push_at`, set ONLY when ≥1 mutation reached `synced`/authoritative ack). A fully-failed attempt no longer looks like a successful push.
- **Persistent diagnostics ring** (survives app kill/force-stop/restart): the bounded (50) per-mutation ring + the three timestamps are `snapshot()`'d to scoped SQLite via `putCache("sync_diag", …)` after every push/pull/mutation, and `hydrate()`'d on `startAutoSync()`. Each record carries relay error code, HTTP status, request path category (id-free, e.g. `/api/measurements`), mutation generation, revision id, server token (updated_at/document_version), cache source, and recovery action. PRIVACY: records NEVER include access/refresh tokens, device credentials, homeowner-sensitive notes, or photo payloads (only whitelisted operational fields are copied).
- **Diagnostics support screen** (`screens/Diagnostics.js` + `MoreNav` stack in `App.js`, reachable via More → "Sync diagnostics", testID `more-diagnostics`): shows the four timestamps (incl. `last_fully_converged_at`), per-state queue counts, a "Run sync now & refresh" action, and the recent-mutation ring with all diagnostic fields.
- **Roof-sketch refresh hardening** (`sketchRefreshDecision.js` pure helper wired into `sync.refreshLead`): fixes the "structure row stuck on 'Sketch Roof' after Office created the first sketch" gap. Decision: missing local sketch + Office version>0 (+ no local draft/active mutation) → PULL + cache the Office sketch; versions differ → floor CAS to Office AND pull; SAME version + divergent local draft + no active mutation → explicit REVIEW (emits `sketch_review`), never silent local-wins; an active local draft/mutation always keeps the rep's unsynced work authoritative (no pull-over).
- **Verified:** updated `sync_diagnostics.node.test.js` (attempt≠success, privacy, hydrate/snapshot) + NEW `sketch_refresh_decision.node.test.js` (7) + `sync_status.node.test.js` (5) — ALL 43 mobile node suites green. Metro bundled 1260 modules (new screen/nav/modules resolve, no require-cycle; only in-container `hermesc` can't run = known). RN on-device acceptance PENDING.

### Status of the user's "tests still required" list (this + prior sessions)
Covered by existing automated suites: superseded-create A→B (`measurement_acceptance`/`measurement_ack_reconcile`), crash-during-create-handoff (`measurement_recovery`), recovery comparison every field (`measurement_canonical_completeness`/`measurement_field_parity`), Use-Office atomic + Keep-Mine 3-way merge (`measurement_three_way_merge`, test:resolve), migration duplicate-revision-number renumber + canonical key (backend pytest `test_relay`/migrations), real relay invalidation e2e (`tests/integration/test_relay_broadcast_e2e.py`). STILL PENDING (human/infra): a single green FULL CI run, then the physical Android+iOS device-acceptance matrix (online/offline/reconnect/background/force-stop/restart/session-refresh/office-lock/conflict/app-upgrade-from-stuck-build) — cannot run headless here.


## Global Sync Status Cleanup — Separated Counts + Honest Convergence Timestamps — DONE & VERIFIED (2026-06)
Fixed the confusing global sync status (e.g. "Last synced just now / 1 failed") on the mobile Home/More screens.
- **Separated state counts** (`syncStatus.js`, pure + Node-tested; consumed by `sync.pendingSummary()`): `pending_count`, `failed_count`, `conflict_count`, `locked_count` are reported INDEPENDENTLY. `waiting` now means ONLY pending (in-flight) work — a failed / conflict / locked item is NEVER described as "waiting to sync". Label priority: Synchronizing → conflict → failed ("failed to sync — retry needed") → locked → pending → "All changes synced".
- **Honest timestamps** (`sync.js`): `last_push_attempt_at` (set when a push cycle starts), `last_successful_push_at` (set only when ≥1 mutation reached `synced` this cycle), `last_successful_pull_at` (set on a successful Office→Field watermark read in `refreshLead`), and `last_fully_converged_at`.
- **Convergence gate** (`storage.markConvergedIfClean`, serialized/atomic like the old clean-marker): `last_fully_converged_at` advances ONLY when NO pending, failed, conflict, OR locked mutation remains (global, all scopes). `runSync` now calls it every pass (no-ops unless truly clean); `lastSyncAt()` (the "Last synced" chip) now returns `last_fully_converged_at`, so it can never show "just now" while issues remain. Home's warning state also covers locked.
- **Verified:** NEW `src/tests/sync_status.node.test.js` (5 checks: separated tallies, failed≠waiting, waiting==pending only, `fully_converged` false with ANY of failed/conflict/locked/pending, label priority) — added to `test:measurements`, full suite green. Metro bundled all 1258 modules (new `syncStatus` import resolves, no require-cycle; only in-container `hermesc` can't run = known). RN on-device acceptance PENDING.


## Office->Field INSTANT SYNC — Server-Side Broadcast Emit (durable outbox + relay fan-out) — DONE & VERIFIED (2026-06)
Completed the previously-missing server-side broadcast so an Office save now PUSHES to connected Field devices (no longer relying only on the 7 watermark/poll triggers). Full path, all new code testable headlessly:
- **Durable transactional outbox** (`models.RelayOutboxEvent`, migration `d5e6f7a8b9c0`, head; `services/office_outbox.py`): every Office measurement write enqueues a lightweight invalidation IN THE SAME DB TRANSACTION (transactional outbox — never lost, never emitted for an uncommitted write). Row `id` is the STABLE event id echoed end to end; carries NO business document (only `lead_id, measurement_set_id, revision_id, updated_at`, plus `structure_id`+`sketch_document_version` for sketches). `lease()` uses `SELECT ... FOR UPDATE SKIP LOCKED` + lease-expiry so delivery is AT-LEAST-ONCE with retry; `ack()` is idempotent.
- **Office emit wiring** (`routers/measurements.py` + `routers/measurement_sketches.py`): create / update / status-change / new-revision / unlock / sketch create+update all call `office_outbox.emit_for_revision(...)` before commit. (Lock is a status change → covered.)
- **Loopback lease/ack endpoints** (`routers/relay_connector.py`, loopback-ONLY + `X-Connector-Token` from a durable AppConfig secret, also returned by `/connector/identity`): `POST /outbox/lease` LONG-POLLS (waits up to ~25s for events); `POST /outbox/ack` retires delivered rows.
- **Connector pump** (`relay/tunnel_client.py` `InstallationTunnel`, opt-in via `outbox_token`): long-polls the lease endpoint, forwards each `measurement_changed` frame UP the tunnel, WAITS for the Relay's explicit acceptance (`broadcast_ack`) BEFORE acking the outbox (un-acked → lease-expiry redelivery). All socket writes serialized behind a send lock.
- **Relay fan-out** (`relay/hub.py` + `relay/server.py` + `protocol`/`envelope`/`registry`/`transport`): relay `/mobile` now registers each paired device (`hub.register_device`, sends serialized via `DeviceConn`); relay `/installation` handles an inbound `measurement_changed` → `hub.broadcast(installation_id, frame)` → replies `broadcast_ack`. `hub.broadcast` delivers to LOCAL devices immediately, then publishes ONCE to a shared Valkey broadcast channel every node subscribes to; the ORIGIN node drops its own echo (`_on_broadcast` origin-match) so a device on the origin node is never double-delivered. `InProcessBus` now supports multiple subscribers/channel and `ValkeyTransport` subscribes to node + broadcast channels (channel-dispatched reader).
- **Standalone relay CP bootstrap fix** (`relay_app.py`): a standalone relay node now runs `init_control_plane()` on startup (it authenticates installations/devices against the CP DB) — previously a fresh relay process failed closed with `control_plane_unavailable`.
- **Mobile**: already ready (no change) — `transport.setRelayEventHandler` → `sync.handleOfficeInvalidation` → `refreshLead` pulls the canonical copy; the watermark endpoint remains the recovery path for events missed while disconnected.
- **Verified:** `tests/test_relay_broadcast.py` (7: local, cross-node, origin-echo dedupe, both-nodes, memory-mode, unregister, no-device) + `tests/test_office_outbox.py` (enqueue/lease/ack idempotent, delivered-never-released, lease-expiry redeliver + attempts++) + FULL multi-process E2E `tests/integration/test_relay_broadcast_e2e.py` (gated `RELAY_RUN_INTEGRATION=1`: Office outbox -> connector -> relay node A -> real Valkey -> relay node B -> synthetic mobile WS receives the invalidation; outbox acked only after relay acceptance) — all green (28 passed incl. the pre-existing cross-node valkey E2E, no regression). Live proof: `POST /api/measurements` produced a `measurement.create` outbox row with the correct lead+revision. Pre-existing tile-proxy tests fail only because MapTiler isn't configured here (confirmed unchanged by stashing my code). Physical Android/iOS on-device acceptance remains PENDING (native Expo not runnable headless).


## CI Infra Unblock — Corrupt Path Removed + Path-Safety Guard + yarn.lock + Dynamic Alembic Head — DONE & VERIFIED (2026-06)
Three CI/checkout blockers fixed (bash/YAML-validated; no app code change):
- **Corrupt Windows-incompatible file removed**: `git rm mobile/*@@*` deleted the 0-byte control-character binary path (`\001\220\370@@\320\3039@8`) that broke Windows checkouts. NEW workflow `.github/workflows/repo-path-safety.yml` rejects any tracked path with control chars, Windows-reserved chars (`<>:"|?*`), or a segment ending in dot/space — verified locally: 1284 tracked paths all Windows-safe (0 offenders).
- **`frontend/yarn.lock` finalized**: working-tree lockfile (+125 lines) proven consistent — `yarn install --frozen-lockfile` inside `frontend/` succeeds ("Already up-to-date", no "lockfile needs to be updated"). Unblocks the Office build + `hosted-mobile-pairing` frozen-install jobs.
- **Alembic CI made dynamic** (`roof-takeoff-contract.yml`): the "Verify Alembic migration graph" step no longer hardcodes `grep -q '^e0f1a2b3c4d5 '` (stale; real head is now `c4d5e6f7a8b9`). It now only asserts EXACTLY ONE head exists (`grep -c '(head)' == 1`, verified locally = 1). End-to-end `alembic upgrade head` is already run against Postgres in the `sketch-backend-contract` job (line ~270, no hardcoded id), so upgrade success stays covered without a DB in the graph-verify job.
- **Verified:** both edited/new YAML files parse (`yaml.safe_load` OK); single-head check = 1; frozen yarn install clean; path-safety script passes. No migration, no runtime code touched.


## P0 — Canonical-Set Migration Revision-Number Protection + Lead-Primary Resolution — DONE & VERIFIED (2026-06)
- **Renumber on merge**: `a2b3c4d5e6f7._merge_by` now calls `_renumber_set(canon_id)` after repointing revisions — assigns a UNIQUE, deterministic chronological (`created_at ASC, id ASC`) `revision_number` sequence so a merged canonical set can never hold tied numbers. `supersedes_revision_id` references revision IDs (unchanged) and is preserved.
- **Unique constraint + backfill migration `c4d5e6f7a8b9`**: renumbers any pre-existing tied `(set_id, revision_number)` collisions in already-migrated DBs, then adds `UNIQUE(measurement_revisions.set_id, revision_number)` (`uq_measurement_revisions_set_number`) so ties can never recur, and prints a migration report (`sets_fixed / revisions_renumbered / remaining_lead_relationship_conflicts`).
- **Lead-primary business key (conditional)**: `resolve_measurement_set` now matches by `lead_id` ALONE when a lead is present (property/inspection remain validated backfill links, not broad OR alternatives), so a new lead on a shared property can never inherit an older lead's measurement history. When there is no lead, property/inspection OR-matching is retained.
- **Verified:** testing_agent **iteration_92 = 100% (8/8)**: the unique constraint exists in `pg_constraint` and is DB-enforced (duplicate insert → UniqueViolation); revision numbering after create + updates is unique/chronological (1..N); lead-primary confirmed (distinct leads on distinct properties → disjoint sets; note `POST /api/mobile/leads` dedupes by property+rep, so same-rep/same-property leads are intentionally one lead); Office and Field return identical revision families; lifecycle regressions intact (201 / 200-rotated / 409 detail.server / 422). Migrations at head `c4d5e6f7a8b9`.


## P0/P1 — Atomic Measurement Conflict Resolution (Use-Office + Keep-Mine 3-way merge) — DONE & VERIFIED (2026-06)
- **P0 — "Use Office Version" left the working draft active**: the handler removed the queued update + cached Office but never cleared the content-bearing WORKING draft, so the next `load()` re-prioritized the very local values the rep discarded. Fix: `sync.resolveMeasurementConflictUseOffice(revisionId, scope, serverDetail)` — a serialized, generation-checked transition that removes the exact update mutation, clears the saved draft AND the working draft, caches the authoritative Office revision, and upserts the scoped list, all together. The screen additionally seals the working-draft store and recreates it (`wdEpoch`) so a late debounced autosave can never resurrect the discarded draft.
- **P1 — "Keep My Changes" clobbered unrelated Office edits**: `rebaseMeasurementUpdate` only changed If-Match and re-sent the whole stale Field document. Fix: `measurementRecovery.threeWayMergeMeasurement(base, field, office)` (collection + summary-key granularity) applies Field-only changes, PRESERVES Office-only changes, and flags any group changed on BOTH sides as a conflict for explicit review (never silently overwritten). `persistWorking` now records `base_body` (the baseline snapshot) so the merge has all three inputs; `rebaseMeasurementUpdate(rev, ifMatch, mergedBody?)` applies the merged body when clean, otherwise the screen keeps the conflict banner with `mergeConflicts`.
- **Verified:** NEW `measurement_three_way_merge.node.test.js` (7 assertions: disjoint merge keeps both, Field-only override, Office-only preserved, both-changed collection → conflict, both-changed summary key → conflict, no-Field-change → Office wins) + full `yarn test:measurements` green; Metro bundled all 1257 modules (no cycle). testing_agent **iteration_91 = 100%** (ran the merge suite + full mobile suite + backend lifecycle regression 4/4: 201 / 200-rotated / 409 detail.server / 422). RN on-device acceptance PENDING (env cannot run native Expo).


## P0 Data-Loss Fix — Startup Recovery Erasing Legitimate Unsaved Fields — DONE & VERIFIED (2026-06)
Root cause: `measurementRecovery.canonicalMeasurement` (used by startup recovery to decide whether a content-bearing working draft equals its base) ignored many editable fields, so changing ONLY e.g. roof material / roof-line notes / a secondary plane / a penetration diameter and terminating before Save let recovery wrongly conclude "no real edit" and CLEAR the draft.
- **Complete shared canonical representation**: `canonicalMeasurement` now includes EVERY persisted field + stable relationship — structures (incl. `notes`); facets/roof-planes (incl. `structure_id` assignment, `roof_material`, `orientation_azimuth`, `geometry`, `notes`); edges/roof-lines (incl. primary `facet_id` + `facet_id_secondary`, `label`, `notes`); penetrations (incl. `facet_id` plane assignment, `diameter_in`/`width_in`/`length_in`, `notes`); all scalar summary values. Only non-business metadata (temporary React `ref`/keys) is ignored.
- **`base_fingerprint` (strongest path)**: `persistWorking` records `canonicalFingerprint(baseline)` (the same normalized payload sent to the backend) on every working draft. `classifyOrphanWorkingDraft` now auto-clears a content-bearing draft ONLY when its full fingerprint equals the recorded `base_fingerprint` AND the base revision token still matches AND there is no active mutation; anything uncertain → preserve; an advanced Office token → conflict. Older drafts without a fingerprint fall back to the (now complete) `canonicalEqual` vs the base revision.
- **Verified:** NEW `measurement_canonical_completeness.node.test.js` — 19 paranoid assertions, one per omitted field group (each proves the edit is DETECTED and the draft PRESERVED, never cleared), plus React-key noise-immunity, true-unchanged clears, advanced-token conflict, and active-mutation keep. testing_agent **iteration_90 = 100%**: ran the completeness suite (19/19) + full `yarn test:measurements` (all groups pass) + a backend lifecycle regression (201 create / 200 update rotates updated_at / 409 stale with detail.server). Metro bundled all 1257 modules (no cycle). RN on-device acceptance PENDING (env cannot run native Expo).


## P0 Data-Loss Fix — Superseded New-Measurement Create Loses the Newer Edit — DONE & VERIFIED (2026-06)
Root cause: when Office acknowledged a create (R1) while a NEWER create generation was still pending under the SAME idempotency key (client reuses the draft client_id for repeated new-measurement saves), `_reconcileMeasurementAcks` only rebased superseded **measurement_update** rows — it did nothing for a superseded **create**. The newer row was re-sent as another POST with the same key, the backend replayed R1 without applying the new body, and the draft could be retired → the second edit was silently lost.
- **Client fix (`sync.js` superseded branch + `storage.convertSupersededCreateToUpdate`)**: a superseded create is now ATOMICALLY converted (single serialized txn: durable WRITE of the new row, THEN delete of the original create) into `PUT /mobile/measurements/{R1}` with `client_id = measurement-update:{R1}`, `If-Match = ack.updated_at`, preserving the newer body/generation/local_edit_generation (`measurementReconcile.buildConvertedUpdateMutation`). The working draft is rebased onto the new revision (`rebaseWorkingDraftToRevision`), and `_rerunRequested` fires so the converted update runs automatically. The draft is retired only after the converted update gets its OWN ack (screen/recovery clear it once the server copy is authoritative).
- **Backend defense-in-depth (`models.IdempotencyKey.request_fingerprint`, migration `b3c4d5e6f7a8`; `_reserve_idem` + `_request_fingerprint`)**: idempotency records now store a sha256 fingerprint of the create body. Reusing a key with a DIFFERENT body returns **409 "Idempotency-Key reused with a different request body"** instead of silently replaying the old result. Legacy rows with NULL fingerprint stay replay-safe during the migration window.
- **Verified:** NEW pure assertions in `measurement_acceptance.node.test.js` (10 checks: PUT conversion, revision-stable update client_id, If-Match carry, newer body/generation preserved, network fields reset, working-draft rebase preserves content + scoping) all pass; full `test:measurements` green; Metro bundled all 1257 modules (storage↔measurementReconcile import clean, no cycle). Backend verified by testing_agent **iteration_89 = 4/4, 100%** (same-body replay parity, different-body → 409, lifecycle regression create/update/stale/invalid, cross-operation 409). RN on-device acceptance of the live convert-and-resend flow PENDING (env cannot run native Expo).


## Measurement-Sync Acceptance Coverage + Device Diagnostics — DONE & VERIFIED (2026-06)
Added the missing automated coverage and the device diagnostics the acceptance conditions require.
- **Device diagnostics** (`syncDiagnostics.js`, pure + wired into `sync.js`): tracks the last successful PULL (Office→Field read, set in `refreshLead`) SEPARATELY from the last successful PUSH (Field→Office write, set in `runSync`), plus a bounded per-mutation log recording mutation state, HTTP result, revision id, server token (updated_at / document_version), cache source and error (recorded for every processed row + each measurement ack). Exposed via `sync.syncDiagnostics()`.
- **`planStartupRecovery`** (pure, in `measurementRecovery.js`, now consumed by `recoverMeasurementsOnStartup`): classifies the on-device queue at restart — synced measurement creates/updates are settled (their stranded drafts retired), failed/conflict rows surfaced for review, pending left untouched. Makes restart-after-ack behavior unit-testable and the real code path.
- **New automated suites** (Node): `sync_diagnostics` (pull/push separation, per-mutation fields, bounded log), `measurement_acceptance` (the acceptance conditions as pure assertions: synced never "Waiting to sync"; terminal failed never "waiting"; create ack retires the matching draft; superseded/late ack preserves newer work; content-bearing working draft never silently deleted; restart recovery settles the synced create + surfaces failed/conflict, leaves pending alone). Plus the earlier `roof_sketch_open_decision`, `measurement_sync_coordinator`, `measurement_recovery`, `measurement_ack_reconcile` suites.
- **Verified:** all mobile Node suites green (`test:measurements` + `test:sketch`); Metro bundled all 1257 modules (no require-cycle; only in-container `hermesc` can't run). Backend acceptance verified by testing_agent **iteration_88 = 6/6, 100%**: Office (`GET /api/measurements`) and Field (`/mobile/measurements` + watermark, by lead_id AND property_id) return the SAME revision family via the canonical resolver; `build_out` sketch metadata parity (has_sketch/document_version match the sketch endpoint); update rotates updated_at; stale If-Match → 409 with `detail.server`; invalid field → 422.
- **HONEST GAP — physical-device coverage NOT run**: the RN client-only scenarios (app-kill/restart, foreground, relay disconnect/reconnect, and iOS/Android parity) cannot be exercised in this headless environment. They are covered by the pure Node decision suites + the verified server contract; on-device (EAS) acceptance is PENDING and listed as a next step.


## Office-Sketch Discovery in Field + Editor-Open Validation — DONE & VERIFIED (2026-06)
Field can now discover Office sketches and validate the authoritative document_version even when a local draft exists.
- **Backend `build_out` per-structure sketch metadata**: every structure now carries `has_sketch`, `sketch_document_version`, `sketch_updated_at` (from `measurement_sketches.list_sketches`, merged by structure id) — Field discovers which structures have an Office sketch and its version straight from the measurement detail, no separate call. (The sketch-list + watermark endpoints remain available as the alternative merge-by-id path, as Office uses.)
- **Editor-open 4-way validation** (`roofSketchFieldController.resolveInitialSketch`, pure, now takes `hasActiveMutation` + always receives the Office copy): (1) identical content at the same version → retire the obsolete draft, Office wins; (2) an active unsynced local edit → local remains authoritative; (3) Office version advanced past the draft → conflict review (local preserved, never silently overwritten); (4) no local work → Office wins. Same-version-but-different-content with no active mutation preserves local (never loses work).
- **Field RoofSketch screen**: on open it ALWAYS reads the Office sketch (previously skipped whenever a draft existed — the discovery bug), computes `hasActiveMutation` from the durable sketch mutation, and applies the decision — retiring the obsolete draft + caching the Office sketch on case (1), and surfacing an inline open-time conflict banner (`open-conflict-banner`) with **Use office version** (`clearSketchDraft` + `cacheSketchDetail` + `adoptOfficeDocument`) and **Keep my changes** (`adoptServerVersion` rebase to the Office version/base) on case (3). Editing is blocked until the open conflict is resolved.
- **Verified:** NEW `roof_sketch_open_decision.node.test.js` (8 assertions across all four cases + no-lose-work guards) + full `test:sketch` + `test:measurements` green; curl proved `build_out` returns `has_sketch:false/version:null` for a sketch-less structure and `has_sketch:true/version:1/updated_at` after a sketch PUT; Metro bundled all 1256 modules (no require-cycle; only in-container `hermesc` can't run). RN on-device acceptance PENDING (env cannot run native Expo).


## Canonical Measurement-Set Resolution (shared Office+Field) + Dedup Migration — DONE & VERIFIED (2026-06)
Office and Field now resolve the measurement set through ONE backend resolver instead of each independently picking a scope key with an unordered `.first()`.
- **`services/measurements.resolve_measurement_set`** (shared): resolves the inspection (and property) FROM the lead when appropriate (`_enrich_scope_from_lead`), MATCHES ALL supplied identifiers via `WHERE or_(inspection_id, property_id, lead_id)` (never stops at the first key), returns a DETERMINISTIC current set via `ORDER BY created_at ASC, id ASC` (no unordered `.first()`), and BACKFILLS missing lead/property/inspection links onto the chosen set. `create=True` variant = `get_or_create_set` (used by `create_revision`); `create=False` = `find_measurement_set`.
- **All set-selection sites refactored** to the resolver: Office `routers/measurements.list_revisions`, Field `routers/mobile.list_measurements` + `measurements_watermark`, and `create_revision`. The old per-site `select(MeasurementSet).where(single).first()` blocks (unordered, first-key-only) are gone.
- **DB constraint**: migration `a2b3c4d5e6f7` adds three PostgreSQL PARTIAL UNIQUE indexes — `uq_measurement_sets_{lead,property,inspection}` (each `WHERE <col> IS NOT NULL`) — preventing any new duplicate active set per identifier.
- **Dedup migration**: before adding the indexes, `_merge_by` folds historical duplicates sharing a lead/property/inspection into the canonical (earliest created_at, then id) set by repointing `measurement_revisions.set_id` (sketches, photos and audit follow by `revision_id`, so all are preserved), backfilling the canonical's missing links from the duplicates, then deleting the emptied duplicate sets.
- **Verified:** `alembic upgrade head` clean (single head `a2b3c4d5e6f7`); all three partial-unique indexes confirmed present in Postgres; curl e2e — a measurement created via `lead_id` (lead linked to a property) is then found by `property_id` AND `lead_id` as the SAME canonical set (backfill proven); backend pytest `test_mobile_measurements_ack` + `test_measurement_sketch_api` = 6 passed. Field/Office both consume the shared resolver.


## Lead-Aware Measurement Sync Coordinator + Relay Invalidation + Watermark — DONE & VERIFIED (2026-06)
Synchronization is no longer owned by whichever screen is open. Added a central coordinator keyed by lead + revision that converges on all the required triggers.
- **`measurementSyncCoordinator.js`** (pure, Node-tested): tracks an active-lead registry, per-revision `updated_at` watermarks and per-structure sketch `document_version` watermarks (monotonic — out-of-order older events never regress), decides staleness from the WATERMARK (never from local-draft presence: `isRevisionStale`/`isSketchStale`), and coalesces triggers (`shouldRefresh` — FORCE triggers always refresh; plain foreground/periodic honor a 4s min-interval unless the lead was invalidated/dirty). `parseInvalidation` validates the relay event.
- **Runtime wiring (`sync.js`)**: `registerActiveLead`, `refreshLead(scope, trigger)` (uses the new watermark endpoint to decide currency, then read-throughs only stale revisions that have NO active local mutation — never clobbers optimistic work — and floors stale sketch CAS; emits `measurement_reconciled`/`measurement_changed`), `refreshActiveLeads`, `handleOfficeInvalidation`. Triggers wired: **lead opened** (LeadDetail), **Measurements focus**, **app foreground** + **connectivity return** (startAutoSync), **acknowledgement** (notes watermark in `_reconcileMeasurementAcks`), **manual sync** (`syncNow`), **Office invalidation** (relay).
- **Relay protocol extension**: `transport.js` persistent relay socket now routes unsolicited server frames (no `request_id`) to a `setRelayEventHandler`; startAutoSync registers it so a `measurement_changed` frame pulls the canonical copy for the affected lead. Backend `relay/protocol.py` adds `T_MEASUREMENT_CHANGED` + a `measurement_changed(lead_id, measurement_set_id, revision_id, updated_at)` builder (carries NO business document by design — Field retrieves the canonical copy). NOTE: the server→device broadcast EMIT (tunnel hub push) is the remaining infra step; until then convergence comes from the 7 watermark-driven triggers.
- **Watermark endpoint**: `GET /api/mobile/measurements/watermark?lead_id|property_id|inspection_id` returns `{measurement_set_id, revisions:[{revision_id, revision_number, status, updated_at, sketches:[{structure_id, document_version, updated_at}]}]}` — lightweight currency check, no full documents. Declared before `/{revision_id}` so it routes literally.
- **Verified:** NEW `measurement_sync_coordinator.node.test.js` (20 assertions: registry, watermark monotonicity, revision+sketch staleness, trigger coalescing/dirty-invalidation, event parsing) + full `test:measurements` green; watermark endpoint curl-proven e2e (returns set id + per-revision updated_at + sketch versions); Metro bundled all 1256 modules (no require-cycle; only in-container `hermesc` can't run). Backend measurement lifecycle already 100% (iteration_87). RN on-device acceptance PENDING (env cannot run native Expo).


## P0 follow-up — One-Time Startup Recovery for Already-Stuck Devices — DONE & VERIFIED (2026-06)
Correcting only future saves would leave phones that ran the pre-fix build stuck. Added an idempotent, best-effort startup routine (`sync.recoverMeasurementsOnStartup`, fired once inside `startAutoSync` BEFORE the first sync pass) that heals existing bad state through the same serialized storage boundary — it NEVER wipes app data and NEVER silently deletes unsynced work.
- **Synced create/update with a lingering draft** (the exact pre-fix bad state): locate the authoritative revision via `serverValue` (or fetch by `server_id` read-through; skipped if offline → preserved), cache it into `measurement_detail`, upsert the scoped list, retire ONLY the matching create draft + belonging working draft, then retire (`_removeMutation`) the settled row.
- **Failed mutation**: preserved; listed for routing; the measurement screen shows the exact error and contextual controls — Retry sync (`meas-sync-retry`), Use Office version (updates, `meas-failed-use-office`), Remove local change (creates, `meas-failed-remove-local`).
- **Conflict mutation**: both versions preserved; surfaced on the Home "Measurements needing review" list (`home-meas-review`) that routes to the affected lead; requires explicit Keep/Use-Office resolution on the measurement screen. Never auto-resolved.
- **Orphaned working draft** (`measurementRecovery.classifyOrphanWorkingDraft`, pure): cleared automatically ONLY when empty or provably identical to its recorded base revision (strict canonical compare across edit-shape vs server-detail shape) AND no active mutation; if it differs and Office advanced past the base → surfaced as a conflict; otherwise kept. Never silently deleted.
- **New APIs**: `sync.recoverMeasurementsOnStartup()`, `sync.measurementAttention()` (+ `measurement_recovery_done` event), `storage.rebasePendingMeasurementIfMatch`, `measurementCache.workingKey`.
- **Verified:** NEW `mobile/src/tests/measurement_recovery.node.test.js` (16 assertions: canonical cross-shape compare, working-key/client_id parsers, all classify branches incl. keep-on-uncertain, attention-item routing) all pass; `yarn test:measurements` (incl. the ack suite) green; Metro bundled all 1255 modules (imports resolve, no require-cycle; only in-container `hermesc` can't run = known JSC path). Backend GET/LIST dependency already verified by testing_agent iteration_87. RN on-device acceptance PENDING (env cannot run native Expo).


## P0 — Field Measurement State Machine Repair (Ack Lifecycle) — DONE & VERIFIED (2026-06)
Root cause: the mobile offline sync engine had a `_reconcileSketchAcks` + `_reconcileFieldAcks` lifecycle but **no measurement equivalent**, so acknowledged `measurement` (create) / `measurement_update` mutations never wrote the authoritative Office revision back, never retired local drafts, and never notified the open screen (converged only via the 15s poll). Separately, a `failed` mutation was mis-shown as "Waiting to sync", and durable 409 conflicts from the queue were never surfaced.
- **`_reconcileMeasurementAcks(processed)`** (`mobile/src/sync.js`), mirrors the sketch ack lifecycle through the SAME serialized storage boundary (`putCacheSerialized`/`mutateCache`): on each synced measurement ack it (a) validates `serverValue` (must carry `id`+`updated_at`), (b) writes the authoritative revision into `measurement_detail:<id>`, (c) upserts it into the scoped `measurement_scope:*` list cache, (d) for a create retires the durable draft **only when its `client_id` matches**, (e) retires the working draft **only when it belongs to this generation and holds no newer content**, (f) advances the authoritative token, and (g) emits `measurement_reconciled`. **Supersession safe:** if a newer local edit (higher `mutation_generation`) is pending, drafts are NEVER deleted — only the pending row's `If-Match` is rebased (`storage.rebasePendingMeasurementIfMatch`) so it re-applies cleanly.
- **Explicit state table** (`measurementReconcile.measurementSyncState` + extended `resolveMeasurementView`): pending → Waiting to sync / Synchronizing; synced → authoritative Office revision (Synced); **failed → "Sync failed — retry needed" + the actual reason** (never "waiting") with a Retry banner (`meas-sync-failed-banner`/`meas-sync-retry`); conflict → "Conflict — review required"; locked → server revision shown locked with the new-revision path (`meas-locked-banner`); no mutation → server authoritative.
- **Durable conflict wired to review controls**: the 409's persisted `serverValue` (backend `detail.server`) drives the Keep-my-changes / Use-Office banner; conflict persists until one choice completes atomically (`discardMeasurementUpdate` / `rebaseMeasurementUpdate`). Screen also subscribes to `onSyncChange` to adopt the authoritative revision immediately when not mid-edit.
- **Verified:** NEW `mobile/src/tests/measurement_ack_reconcile.node.test.js` (34 assertions: state table, list upsert, supersession safety, draft/working-draft retirement guards, full view state table incl. durable-409 serverValue) all pass; `yarn test:measurements` + `yarn test:sketch` green (renamed conflict status updated in `measurement_persistence` test). Metro bundled all 1254 modules (imports resolve; only `hermesc` binary can't run in-container = known JSC path). Backend contract verified by testing_agent iteration_87 = **backend 100% (5/5)**: create/update return `id`+`updated_at`, idempotent replay returns same id, stale `If-Match` → 409 with `detail.server` authoritative copy. RN device UI acceptance PENDING (env cannot run native Expo).


## Signature Stamp on Accepted PDF + Notify Rep on Accept — DONE & VERIFIED (2026-06)
- **Signature stamp** — the accepted proposal PDF (`services/proposal.py build_pdf`) now renders a signature block: "✓ Proposal Accepted", "Signed by {name} on {date}", and "Electronically signed and accepted online · IP {ip}". The IP is recovered from the existing `quote.accept` AuditLog entry via `proposal._acceptance_ip` (no schema change/migration) and surfaced as `quote.acceptance_ip` in `proposal_data`.
- **Notify rep on accept** — `perform_quote_acceptance` now fires a best-effort `_notify_rep_on_accept`: resolves the recipient as the lead's `assigned_to` → assigned user's email → `quote.created_by`, and sends via the app-wide `email_sender.send_accept_notification` (stubbed until a provider is configured). Audit-logged `quote.accept.notified`. Never blocks acceptance (wrapped in try/except).
- **Verified:** public accept with `X-Forwarded-For: 203.0.113.77` → proposal JSON `acceptance_ip=203.0.113.77`; regenerated proposal.pdf (pypdf text extract) contains "Proposal Accepted / Signed by Sam Signer / 203.0.113.77 / Electronically signed"; audit shows `quote.accept.notified`. Backend clean.


Customers can review and accept a proposal from a public, no-login share link (auto-creates the Job, same as Office accept).
- **Signed share token** — `core.create_proposal_share_token` / `verify_proposal_share_token` (JWT `type:proposal_share`, quote-scoped, 400-day exp; follows the existing tile-token pattern — NOT user auth). `GET /api/quotes/{id}/share-link` (FIELD roles) mints `{token, path:"/p/{token}"}`.
- **Public endpoints** (`routers/public_proposals.py`, `public_router`, NO auth): `GET /api/public/proposals/{token}` returns the customer-safe `proposal_data` (no internal cost) + `share.{status,expired,can_accept,multi_package}` + `site_plan_available`; `POST /{token}/accept` ({acceptance_name, agreed, package_id}) validates name+agreement+expiry then runs the shared `perform_quote_acceptance` (refactored out of `accept_quote`; idempotent; creates the Job; `accepted_by="customer:{name}"`); `GET /{token}/proposal.pdf` + `/{token}/site-plan.pdf`. Accept blocked past `expiration_date` (viewable still).
- **Admin default expiration** — `CompanyProfile.quote_expiration_days` (int, default 30; JSON blob, no migration) editable in Settings → Company Profile (`company-quote_expiration_days`). `create_quote` sets `expiration_date = issue_date + days` when no explicit date (verified: 45-day setting → quote issued 09-06 expires 10-21).
- **Frontend** — `ProposalPreview.jsx` "Share Link" button (`proposal-share-link`, copies `origin+/p/{token}` to clipboard). New public page `pages/PublicProposal.jsx` at route `/p/:token` (OUTSIDE ProtectedRoute; uses a bare axios so a logged-out customer is never bounced to /login): branded layout, Site Plan/Download PDF, package radio for multi-option, name-signature + agree checkbox + Accept, and a "Thank you — accepted!" confirmation that locks the form.
- **Verified:** backend curl end-to-end (default-exp math; share-link; public GET leaks no cost; empty-name→400; accept→status accepted + Job + accepted_by=customer:Jane Homeowner) + live screenshots (Office proposal shows Share Link · Email · Download; logged-out public page renders the accept form). Frontend compiles clean.


- **Email proposal (stubbed-ready)** — new `POST /api/quotes/{id}/send` (MANAGE roles) builds the proposal PDF (with embedded site plan) + attaches the lead's latest saved site-plan PDF and routes through the app-wide `email_sender.send_email` choke point (new `send_quote_email`). Delivery stays STUBBED (per product decision) until an `EMAIL_PROVIDER` is configured — the endpoint returns `{stubbed:true, site_plan_attached, message}` and logs `quote.send`. UI: `ProposalPreview.jsx` "Email to Customer" button (`proposal-email-customer`); toasts the stubbed/sent message.
- **Restore version** — `POST /api/measurements/{rev}/site-plan-v/{version}/restore` copies that version's assets into a fresh top version and re-points the top-level pointers at it (the stored/attached plan). UI: per-row `site-plan-history-restore-{v}` (non-latest rows) → refreshes history + sets the saved badge; audit-logged `measurement.site_plan.restore_version`.
- **Version labels** — `PATCH /api/measurements/{rev}/site-plan-v/{version}` `{label}` sets/clears a short note (≤120 chars) stored on the history entry and returned in `_history_meta`. UI: inline "Add a note…" input per row (`site-plan-history-label-{v}`, saves on blur/Enter; read-only shows italic note).
- **Verified:** backend curl (label set; restore v2→v3 with "(restored)" label + top-level re-point; quote send 200 stubbed with `site_plan_attached:true`) + live screenshots (proposal shows Site Plan PDF · Email to Customer · Download PDF; history rows show thumbnail + note input + download + restore + delete). Frontend compiles clean. No migration.


Extends the site-plan history panel (`CombinedSitePlan.jsx`).
- **Version Compare** — each history row now shows a small image preview of that saved version (`site-plan-history-thumb-{v}`), fetched as an authed blob from new `GET /api/measurements/{rev}/site-plan-v/{version}.png` (streams the stored version image as `image/jpeg`). Blobs are object-URL'd on panel open and revoked on refresh/unmount.
- **Plan Pruning** — editable reps get a trash button per row (`site-plan-history-delete-{v}`, hidden when only 1 version remains) → `DELETE /api/measurements/{rev}/site-plan-v/{version}`. The backend drops the entry, best-effort removes the local objects, and re-points the top-level `pdf_key`/`image_key`/`assets_updated_at`/`fingerprint` at the newest remaining version (clears them if none remain); audit-logged as `measurement.site_plan.delete_version`.
- **Verified:** backend curl (version image 200 `image/jpeg`; delete v1 → history=[2], top-level falls back to v2) + live screenshot (history panel shows v3/v2/v1 with thumbnails, download links, and delete buttons). Frontend compiles clean. No migration.


(testing_agent iter_86 = 100% frontend, 7/7; backend curl-proven.)
- **Estimate & Proposal attachment** — the latest saved combined site-plan PDF is now a standalone download on the estimate screen (`EstimateEditor.jsx`, `estimate-site-plan-pdf`, via `GET /api/measurements/lead/{lead_id}/site-plan` + `.pdf`) and the proposal/quote screen (`ProposalPreview.jsx`, `proposal-site-plan-pdf`, via `GET /api/quotes/{id}/site-plan` + `.pdf`). Backend helper `_latest_site_plan_rev` returns the lead's newest revision that has a saved `pdf_key`.
- **One-Tap Re-Save** — the drift nudge is now a button (`site-plan-stale-nudge`, editable mode) that re-saves the stored plan/PDF in place (shared `saveAssets()` used by both the worksheet-Save auto-save and the button), shows a "Site plan re-saved" toast, and clears the nudge via a `localSaved` override (no full worksheet save, no dirtying). Read-only mode keeps an informational chip.
- **Plan History** — `save_site_plan_assets` now versions each asset-carrying save into `site_plan.history` (versioned object keys `site-plans/{rev}-v{n}.{ext}`, capped at last 10); top-level keys still point at the latest (quote/proposal embed + badge). New `GET /{rev}/site-plan-history` and `GET /{rev}/site-plan-v/{version}.pdf`. UI: `site-plan-history-toggle` → `site-plan-history-panel` listing versions (newest = "latest") with per-version download (`site-plan-history-download-{v}`).
- **Verified:** backend curl (v1/v2 versioning, history newest-first, per-version + lead + quote scoped downloads all 200); testing_agent iter_86 drove all UI flows incl. seeding a 2-structure revision. No migration (reuses `site_plan` JSONB).


Builds on the Saved Plan Badge. `CombinedSitePlan.jsx`:
- **Relative "saved Xm/h/d ago"** — the green saved badge (`site-plan-saved-badge`) now shows `relativeTime(assets_updated_at)` ("saved just now / 12m ago / 2h ago / 3d ago", falls back to a date >30d), with the exact timestamp in the title tooltip. A 60s interval re-renders so the label stays fresh while the worksheet is open.
- **Drift nudge** — new deterministic FNV-1a `measurementFingerprint(facets, edges, penetrations, offsets)` (sorted plane/line/penetration/offset values). Sent as `fingerprint` in the `PUT /api/measurements/{rev}/site-plan-assets` auto-save payload; backend stores it in `site_plan.fingerprint` and returns it via `GET /api/measurements/{rev}`. When the saved fingerprint differs from the live one, an amber `site-plan-stale-nudge` chip ("Measurements changed — re-save to update") appears next to the badge. Re-saving the worksheet refreshes both the stored plan/PDF and the fingerprint, clearing the nudge.
- **Verified:** backend fingerprint round-trip curl-proven (PUT stores `fingerprint`, GET returns it alongside `assets_updated_at`); frontend compiles clean. Backend change: `backend/routers/measurements.py` `save_site_plan_assets` now persists `body["fingerprint"]`. No migration (reuses `site_plan` JSONB).


## Saved Plan Badge + Site Plan In Proposal Doc — DONE & VERIFIED (2026-06)
(testing_agent iter_84 = 100% frontend; proposal embed backend curl-proven.)
- **Saved plan badge** — `CombinedSitePlan.jsx`: once the plan is auto-saved (revision `site_plan.pdf_key`/`assets_updated_at` present), a green "Site plan saved · download" badge (`site-plan-saved-badge`) appears; clicking it fetches `GET /api/measurements/{rev}/site-plan.pdf` as an authed axios blob and downloads the stored packet (verified 164 KB download, no re-export).
- **Site plan in proposal doc** — `proposal.py build_pdf` now appends a "Roof Site Plan" page (PageBreak + scaled RLImage) when `data.site_plan_png` is set; `quotes.py quote_proposal_pdf` populates it via `_lead_site_plan_png(db, lead_id)`. Proven: proposal.pdf 124 KB with plan vs 2.3 KB without (both 200). Both customer docs (quote + proposal) now carry the site plan.


## Save Site Plan To Lead + Site Plan In Quote PDF + Prepared-For — DONE & VERIFIED (2026-06)
Ties the browser-rendered site plan into storage and the customer-facing quote PDF (testing_agent iter_83 = 100% frontend; backend curl-verified incl. embed proof).
- **Save to lead (auto)** — new backend `PUT /api/measurements/{rev}/site-plan-assets` ({image_base64, pdf_base64}) stores the PNG (for embedding) + full multi-page PDF packet via the existing dual-mode `object_storage`, merging `image_key`/`pdf_key`/`assets_updated_at` into the revision's `site_plan` JSON (offsets preserved). `GET /api/measurements/{rev}/site-plan.pdf` streams the stored packet. Frontend auto-uploads after every worksheet Save (`saveNonce`→effect in `CombinedSitePlan`); `setSiteOffsets` merges so asset keys survive drags/saves. No migration (reuses `site_plan` JSONB).
- **Site plan in quote PDF** — `invoice_pdf.build_quote_pdf(..., site_plan_png=)` appends a 'Roof Site Plan' page (reportlab PageBreak + scaled RLImage) when present; `quotes.py` `quote_pdf` fetches the lead's latest revision `site_plan.image_key` via new `_lead_site_plan_png()`. Proven: same quote 3.7 KB → 125 KB after storing a 500×400 image; quotes with no plan still render (regression 200).
- **Prepared-For editing** — editable 'Prepared for' input (`site-plan-prepared-for`, defaults to lead/customer name) on the combined plan, used in the PDF cover sheet.


## Snap Tuning + Address Everywhere + PDF Cover Sheet — DONE & VERIFIED (2026-06)
Final Combined Site Plan polish (testing_agent iteration_82 = 100% frontend, all regressions green).
- **Snap threshold tuning** — `CombinedSitePlan.jsx`: rep-facing dropdown (`site-plan-snap-select`) Off/Subtle/Normal/Strong → thresholds 0/8/14/22 vb units, default Normal (wider than the old 9), persisted per-rep in `localStorage['sitePlanSnap']` (survives reload). "Off" disables the snap guide/toast.
- **Address everywhere** — property address now prints as a header on every per-structure PDF page and on the cover sheet (plus the on-screen `site-plan-address`). `customerName` (lead.customer_name||name) flows LeadDetail→worksheet→CombinedSitePlan.
- **PDF cover sheet** — exported `site-plan.pdf` is now a proposal packet: Page 1 = branded cover (colored header + logo, "Roof Measurement Site Plan", Property, "Prepared for: {customer}", Date, "Prepared by: {rep}"); Page 2 = combined plan; Pages 3+ = per-structure sketches. Verified 5-page/164 KB output (JPEG q0.85, down from 21 MB PNG).


## Company Branding PDF + Address Auto-Fill + Roof-Line Quick-Add + Snap Toast — DONE & VERIFIED (2026-06)
Final Combined Site Plan / worksheet polish (testing_agent iteration_81: 3/4 fully e2e + snap toast code-verified; all regressions green).
- **Company logo + brand colors on PDF** — added `CompanyProfile.primary_color` (schemas.py, JSON blob → no migration) + a Brand-color picker in Settings (`company-primary_color`). `CombinedSitePlan` fetches `/api/company` and the exported PDF gets a branded title block: colored header bar (`primary_color`), company logo (`loadImageDataUrl`), name + phone/license/website. PDF images embedded as JPEG q0.85 (was 21 MB PNG → now email-friendly).
- **Address auto-fill** — property address flows LeadDetail→MeasurementWorksheet(`propertyAddress`)→CombinedSitePlan; shown on-screen (`site-plan-address`) and in the PDF title block for every lead.
- **Roof-Line Quick-Add** — inferred structures show an "Add roof lines" button (`add-roof-lines-btn-{i}`) that materializes `inferTopologyEdges` output into editable ridge/eave/hip rows (exported from core `index.js`), turning an auto-inferred roof into a measured one in one tap; the auto-inferred badge then clears. Verified persists after Save.
- **Snap feedback toast** — dragging a structure to a neighbour fires a one-shot "Snapped to {neighbour} wall" toast (guarded by `snapKeyRef`, reset on release) alongside the blue snap guide.


## Snap-to-Wall + Title Block + Refine Badge + Multi-Page Export — DONE & VERIFIED (2026-06)
Combined Site Plan / worksheet polish (testing_agent iteration_80 = 100% frontend; all regressions green).
- **Snap-to-Wall drag** — `CombinedSitePlan.jsx`: drag now works in viewBox units; each structure exposes its viewBox bbox (`g.vb`), and `onPointerMove` snaps the dragged structure's left/right/center (x) and top/bottom/center (y) to any neighbour's corresponding edge within ~9 vb units, showing a blue dashed guide (`site-plan-snap-guide`). Commit converts the snapped translate to feet.
- **Site Plan Title Block** — exported PDF page 1 has a bordered title block: "Combined Site Plan", property address, Date, "Prepared by: {rep}", structure count + scale/north note. Address flows LeadDetail→MeasurementWorksheet(`propertyAddress`)→CombinedSitePlan; rep = `user.name||full_name||email`.
- **Refine Hint Badge** — worksheet Structures list shows an amber "Auto-inferred — add roof lines to refine" badge (`structure-inferred-badge-{i}`) when a structure has ≥2 planes and 0 roof-line edges (exact inference trigger). Verified: shows on Attached Garage only.
- **Multi-Page Export** — PDF appends one landscape page per placed structure with that structure's own roof sketch (rendered via `generateSketchGeometry`→standalone SVG string→2x canvas PNG in `structurePng()`), labeled with name + W×D.


## North Arrow + Scale Bar + Export + Overlap Guard — DONE & VERIFIED (2026-06)
Combined Site Plan polish (core unit-tested; testing_agent iterations 78-79 = 100% frontend).
- **North arrow & scale bar** — `CombinedSitePlan.jsx`: north arrow (top-right, `site-plan-north`) + a "nice"-rounded foot scale bar (bottom-left, `site-plan-scalebar`, via `niceScaleFeet`) with a semi-white backing.
- **Export** — `PNG` (`site-plan-export-png`) and `PDF` (`site-plan-export-pdf`) buttons rasterize the SVG client-side (SVG→Image→2x canvas→white bg) → PNG blob download, or embed into a labeled landscape letter PDF via `jspdf` (added `jspdf@^4.2.1`, `--ignore-engines`). Text fills switched to inline `fill=` so rasterization keeps colors; failures now surface a sonner toast. Verified real `site-plan.png` / `site-plan.pdf` downloads.
- **Overlap guard** — `combineStructures.js` Phase 2: after applying user drag offsets, deterministically nudges any interior-overlapping structure apart. Only the higher-indexed (later/smaller) structure moves, by the **minimal translation to the nearest side** (candidates right/left/down/up → smallest), which fully clears even a small structure dragged INSIDE a large one. Flush attached structures only touch (no interior overlap) so they're untouched. Locked by 2 tests (colliding side-drag; small-inside-large).
- **INFRA:** `yarn add jspdf` clobbered the `@roofspan/roof-sketch-core` symlink into a stale COPY (see `/app/memory/roof_sketch_core_symlink_gotcha.md`). Restored the symlink; frontend now reliably loads source.


## Smarter Garage + Site Plan Labels + Editor Offset Guide — DONE & VERIFIED (2026-06)
Three refinements (all unit-tested; testing_agent iteration_77 = 3/3 frontend green).
- **Smarter Garage (inference proportions)** — `inferTopology.js` now derives the roof DEPTH from the two main slope planes' own widths (`planRun(width,pitch)` per slope, summed) instead of a synthesized end eave, and insets each hip END by that end plane's plan run (`planRun(end.width,pitch)`) so the ridge length + hip triangle match the measured planes. The d0df5baa garage now draws 21′(ridge)×~36′(depth); its hip-end plan footprint ≈ 224 SF = G3's measured area (was a wrong ~16 ft depth). Locked by a test asserting depth≈35.8 and end-area≈224.
- **Site Plan Labels** — `CombinedSitePlan.jsx` renders a `width′ × depth′` dimension tag under each structure (`site-plan-dim-{structureId}`) from `placement.bbox`. Verified: House 50×40, Garage 21×36, Porch 20×8.
- **Editor Canvas Offset Guide (verified)** — `RoofSketchCanvas.jsx` draws an amber dashed guide `canvas-offset-guide-{label}` at model-x = a facet's `position_offset_ft`; `frameRoof.facetRecord` carries the offset so generated+saved sketches expose it. Verified E2E: set offset on House F1 → Save → Sketch Roof → Generate → Use Proposed → Save → `canvas-offset-guide-F1` rendered on the canvas.


## Garage Solve + Site Plan Fidelity + Offset Guides — DONE & VERIFIED (2026-06)
Three follow-ups on the roof-sketch system (all core logic unit-tested; testing_agent iteration_76 = 5/5 frontend flows pass).
- **Garage Solve (topology inference)** — `packages/roof-sketch-core/inferTopology.js` `inferEdgesFromFacets`: when a structure has roof PLANES but ZERO roof-line edges, synthesize a minimal deterministic topology (largest equal plane pair => main gable ridge+eaves; 1-2 leftover planes => hipped END(s) via 2 hips + short eave; extras reported as `ignored`). Wired into `generateSketchGeometry` entry (only when `edges.length===0 && facets>=2`; ANY real edge disables it — measured lines always win). Result flagged `inferred_topology:true` + a `inferred_topology` warning diagnostic ("auto-inferred — add roof lines to refine"). The real d0df5baa Attached Garage (G1/G2 20×21 gable pair + G3 14×16) now auto-draws as a gable-with-one-hip-end (was "needs review"). `frameRoof.facetRecord` now also carries `position_offset_ft`.
- **Site Plan Fidelity** — `combineStructures.js`: attached structures (`attached_garage`, `porch`, `carport`, `breezeway`, `addition`, `lean_to`, anything containing "attach") snap FLUSH (0 gap) against the previous structure's wall; detached keep the 12 ft gap. All structures now share a common BOTTOM/eave baseline (was top-aligned). Per-structure drag offsets still applied on top; `placements[].attached` exposed.
- **Offset Guides** — `RoofThumbnail.jsx`: enlarged to 148×108, draws an amber dashed vertical guide + "{n}′" label at world-x = each plane's `position_offset_ft`, plus a bottom foot-ruler (ticks every 5/10/20 ft by span). testid `roof-offset-guide-{facetLabel}`. `RoofSketchCanvas.jsx`: amber dashed offset guide at model-x = `position_offset_ft` for facets carrying it (rides the existing 1-ft grid + pan/zoom). testid `canvas-offset-guide-{facetLabel}` (code in place; not visually confirmed for d0df5baa since it had no saved sketch — low priority).
- **Tests:** `test/combineStructures.node.test.js` extended (garage auto-infers + draws + flagged; real edges disable inference; attached flush + bottom-aligned). Full core `npm test` green. Mobile suites green.


## Roof Plane "Offset from left (ft)" + Combined multi-structure Site Plan — DONE & VERIFIED (2026-06)
Two user-approved features on top of the roof-framing solver.
- **`position_offset_ft` on each Roof Plane (facet)** — optional distance (ft) from the host slope's start to PIN a dormer/wing exactly instead of auto-centering. Full stack:
  - DB: new nullable `measurement_facets.position_offset_ft` (migration `f8a1b2c3d4e5`, single head). Model + `FacetIn`/`FacetOut` + create/update/clone/serialize in `services/measurements.py`.
  - Core: carried into `generateSketch.js` `constraints.planes` + `document.facets` + fingerprint; `frameRoof.js` `tryCrossGable` now reads it on a wing plane to set the wing centre `cx` (else even spread), and clears the `approx_wing_position` warning when pinned. `seatDormer` already honored it.
  - UI: Office `MeasurementWorksheet.jsx` facet row input `facet-offset-{i}`; Field `mobile/src/screens/Measurements.js` `meas-facet-offset-{i}` + payload mapping.
- **Combined Site Plan (`combineStructuresSitePlan`)** — merges every IN-SCOPE structure's deterministically-framed roof into ONE document, laid side-by-side (largest footprint first, 12 ft gap, aligned to a common top), each vertex/edge/facet tagged with `structure_id` and globally re-ided (no collisions). Optional per-structure `{dx,dy}` offsets make positions draggable. Exported via core `index.js`.
  - Persistence: new nullable `measurement_revisions.site_plan` JSONB `{offsets:{<structureId>:{dx,dy}}}` (same migration). Office-owned: update overwrites ONLY when the client sends it (Field saves omit it, never wiping the layout). Reset sends `{offsets:{}}` (NOT null) so it clears rather than preserves.
  - UI: Office `frontend/src/components/roof-sketch/CombinedSitePlan.jsx` (SVG, pointer-drag to reposition, `combined-site-plan` / `site-plan-structure-{id}` / `combined-site-plan-reset` / `combined-site-plan-empty` testids); shown in the worksheet whenever the revision has >= 2 saved structures.
- **Verified:** core `node test/combineStructures.node.test.js` (3 assertions: offset pins a wing + clears the approx flag; combine side-by-side/largest-first/non-overlapping/unique-ids; drag offsets honored deterministically) + full `npm test` green (frameRoof 18, all suites). Mobile `test:sketch`/`test:measurements` green. Backend curl + testing_agent iteration_75: **backend 100% (5/5)** (GET exposes both fields, PUT round-trips, null-site_plan preserves), **frontend 6/6 after fix** (offset input persists; combined plan renders + drag persists; the one reported bug — Reset-layout not clearing because null=preserve — fixed by sending `{offsets:{}}`). Field/Expo not headless-testable.


## Deterministic Roof-Framing Solver — Stages 0-5 + Uneven Pitch + Dormers + Thumbnail DONE & VERIFIED (2026-06)
Replaced the old fan-out "pinwheel" heuristic for all topologies below with a real ridge-based framing solver. Blueprint in `/app/memory/ROOF_FRAMING_SOLVER_PLAN.md`.
- **`packages/roof-sketch-core/frameRoof.js`** (`frameRoof(base, edgesIn, resolutions)`, exported). Builds roofs from the RIDGE outward as rectangular cores; deterministic, validated, defers (returns null) anything it can't uniquely solve so the legacy `resolvePlacement` scaffold still catches the rest (no regression, no pinwheel).
  - **`trySingleCore`**: one core = 1 ridge + 0..2 hip-end triangles → simple gable, standard hip, half-hip. **Uneven pitch supported**: ridge sits off-centre, proportional to each main slope's plan depth (equal pitch → mid-depth). Asymmetric hips now SOLVE (previously deferred).
  - **`tryLRoof`**: two perpendicular equal-pitch, equal-width arms → 4 planes, real convex HIP (outer corner) + real concave VALLEY (reentrant corner). Validation-gated.
  - **Dormers (`classifyDormers`/`seatDormer`)**: a pair of planes sharing a ridge, each valley-joined to a common host core plane = a gable dormer (also covers a T/cross-gable wing abutting a main slope). Seated on the host slope as two triangles with real valleys; dormers spread along the host eave, position flagged approximate. Because a dormer physically sits ON the host (plan polygons overlap it), dormer-containing results are emitted in `manual_polygon` mode so overlap/independent polygons are validator WARNINGS, not errors. **The golden 8-plane roof (hip core F1-F4 + two front dormers) now solves.**
- **Wired (Stage 7)** into `generateSketchGeometry._layoutConnected`, tagged `roof_framing_solved`; simple archetypes (single/gable) untouched.
- **Roof Preview Thumbnail** (`frontend/src/components/roof-sketch/RoofThumbnail.jsx`): each SAVED structure row in `MeasurementWorksheet.jsx` shows a small auto-generated 2D roof SVG (polygons + colour-coded ridge/hip/valley/eave/rake lines) from the framing solver, with a graceful placeholder when measurements are insufficient. Presentational only.
- **Verified:** `test/frameRoof.node.test.js` 13 assertions (gable, hip footprint/apexes, L-roof hip+valley, orchestrator wiring, uneven-pitch off-centre ridge, gable dormer, golden 8-plane, T/cross wing). ALL 12 core Node suites + mobile `test:sketch` green (resolvePlacement 7/7, connected 42/42 unregressed). `scripts/verify_lroof.js` + `scripts/verify_thumbnail.js` (live/pipeline checks). **Office E2E iteration_70 (L-roof renders) 100% + iteration_71 (thumbnail renders) 100%.**
- **Remaining (safely DEFER to the resolve-placement scaffold — no pinwheel):** unequal-width L *at a corner* and crossing/through wings (true 3D ridge-height-mismatch framing); dormers on a hip-end triangle host; multi-core >2 blocks. Plan Stages 0-7 complete + extras below.

## Real-data robustness fix — 8-plane hip core + shed dormers now auto-draws (2026-06)
User reported a real roof (structure 'House', 8 planes) still showed "Needs review". Root cause: it's a HIP CORE (2 mains + ridge + 2 hip ends) with FOUR SINGLE-PLANE (shed) dormers, whose long/short eaves were recorded as SHARED facet-to-facet eaves and whose dormers had NO ridge between them — so the old ridge-keyed detectors bailed. Hardened the solver:
- **`classifyDormers` rewritten (component-based)**: core = the largest RIDGE/HIP-connected component; every OTHER component is a dormer (1 plane = shed, 2 = gable). No longer requires dormers to share a ridge.
- **`seatDormer`** now draws single-plane (shed) dormers (one triangle) as well as gable pairs.
- **`trySingleCore`**: only valleys block; stray facet-to-facet eaves are ignored; footprint L/W are derived from eave LINE lengths even when the eave is recorded as shared (real hip data records the long/short eaves as facet-to-facet), falling back to length_ft only if absent.
- **Verified:** `frameRoof` Node suite now 18 assertions (adds a real-data HIP_SHED fixture — single_core_with_dormers, 8 facets, 4 hips, 4 valleys, uses the real 50 ft eave). All core + mobile `test:sketch` green. **Office E2E iteration_74: 100%** on the user's actual lead (d0df5baa / structure 'House' 9b2149b4) — hip core + 4 dormers auto-draws at High confidence, thumbnail shows it, no more "Needs review".

## Framing-solver extras II — Multi-Wing / Unequal-Width Wings + Drag Penetrations DONE & VERIFIED (2026-06)
- **Multi-Wing / Unequal-Width Wings (`tryCrossGable`, generalised to N wings)**: a main gable + one OR MORE perpendicular projecting gable wings, each possibly a DIFFERENT width (>= half, <= the main width), each NOTCHING the host slope with its own two real valleys. Wings are spread deterministically along the wall (positions flagged approximate; defers if notches would collide or a wing is dormer-sized). Method tag `cross_gable` (1 wing) / `cross_gable_multi` (N). Covers L / T / cross / sprawling multi-wing homes. Clean, connected, non-overlapping.
- **Drag Penetrations**: auto-placed penetrations arrive with an x/y position, so they render on the canvas as draggable markers (existing `movePenetration` drag) and persist across Save (whole-document PUT). `RoofSketchEditor` no longer mislabels auto-placed pens as "needs manual placement" and shows a `generate-pen-autoplaced` hint ("drag to fine-tune").
- **Verified:** `frameRoof` Node suite now 17 assertions (adds a 2-wing MULTI_WING fixture — cross_gable_multi, 6 facets, 4 valleys, no overlap, distinct wing widths); all core suites + mobile `test:sketch` green. Seed `scripts/seed_multiwing.py`. **Office E2E iteration_73: 100%** — multi-wing renders (two different-width wings, 4 valleys, no pinwheel), auto-placed penetration visible on its plane, dragged position persisted across save+reopen.
- **Still deferred (safe, no pinwheel):** true corner unequal-width L with 3D ridge-height reconciliation (the narrow ridge submerging under the wide slope, which introduces extra hips/valleys) and >2 independent connected cores that are not wings-on-one-host.

## Framing-solver extras — Unequal-Width Wings + Penetration Auto-Place + Field Thumbnail DONE & VERIFIED (2026-06)
- **Unequal-Width Wings (`tryCrossGable`)**: a projecting cross-gable — a perpendicular gable WING that projects past a main gable's eave, NOTCHING the host slope and forming two real concave VALLEYS. Clean, connected, NON-overlapping planar subdivision (unlike small dormers which overlay). Equal pitch; wing must be >= half and <= the main width (else defers). Wing centred on the wall (position flagged approximate). Runs before dormer detection; small wings still seat as dormers.
- **Penetration Auto-Place (`autoPlacePenetrations`)**: each penetration is seated at its assigned facet's centroid as a SUGGESTED start (multiple on one facet spread in a row); `position_known:false` + `auto_placed:true` so it's never treated as an authoritative measured position. Applied in both solve paths.
- **Field Preview Thumbnail** (`mobile/src/components/RoofThumbnail.js`, react-native-svg): the same framing-solver mini roof SVG on each saved structure row in the mobile Measurements screen (normalises the RN ref-based edit-state into the generator's relational shape). Pipeline verified in Node; RN visual pending device (RN not runnable headless here).
- **Verified:** `frameRoof` suite now 16 assertions (adds cross-gable no-overlap + notched host + wing projection + penetration auto-place); all 12 core suites + mobile `test:sketch` green. Seeds `scripts/seed_crossgable.py`. **Office E2E iteration_72: 100%** — cross-gable renders as a projecting wing + two valleys (no pinwheel), penetration pre-placed, thumbnail shows the T shape, Use Proposed adopts cleanly.

## (superseded) NEXT MAJOR EFFORT — Deterministic Roof-Framing Solver (original plan; start fresh on fork)
The heuristic complex-roof auto-layout (`resolvePlacement.js` fan-out) is NOT faithful for hip-roofs-with-dormers — it produces overlapping pinwheel geometry (user-confirmed via screenshots). User approved a dedicated, staged rebuild: a real roof-framing solver that reconstructs the hip/gable core from the ridge + eaves, seats dormers on host planes, and cuts real concave valleys. FULL PLAN + golden fixture + stages + invariants + logistics in **`/app/memory/ROOF_FRAMING_SOLVER_PLAN.md`** — read it first on the fork. Simple archetypes (single/gable/standard-hip) already work and must not regress. Per-line LF labels + measurements panel already work (accurate manual drawing).



## Roof Sketch — Resolution-driven placement for COMPLEX connected roofs (2026-06) — Office + Field, VERIFIED
User need: complex roofs (multi-plane hip/valley, e.g. the 8-plane cross-gable) return "Needs review" with an empty canvas because measurements establish adjacency but not WHICH SIDE each plane sits on. User chose: (a) pick the parent's side, (a) persist on the sketch, (a) full complex roof, (a) draw + flag approximations. Must work in BOTH Office and Field via the shared engine.
Shared engine `packages/roof-sketch-core/resolvePlacement.js` (+ hooked into `generateSketchGeometry._layoutConnected`, exported via index.js):
- `planPlacement(base)`: deterministic BFS scaffold from the largest-area anchor plane; each non-anchor plane gets a `placement_request` { plane, label, parent, parentLabel, via_type, prompt, options:[N/E/S/W sides of parent] }. Attached to the result as `result.placement_requests` whenever a single-component roof is complex (not a standard hip).
- `layoutFromResolutions(base, edges, resolutions)`: given the user's `{plane, side}` choices, lays the roof out deterministically — anchor as an axis-aligned rectangle, each resolved plane attached (rectangle) to the chosen parent side extending outward, sloped Width deprojected by pitch. Cardinal sides are SCREEN-consistent (SVG y-down → North = top). Emits `approximations` (never fabricates dimensions silently) and writes `doc.placement_resolutions` so choices persist with the sketch (offline-safe, Office↔Field parity). Returns success when all planes resolve + valid, else partial (draws resolved planes, lists the rest).
- `generateSketchGeometry` now accepts `input.resolutions`.
- Persistence: `schema.js` document gains `placement_resolutions: []` (created + normalized).
Office `RoofSketchEditor.jsx` + Field `RoofSketch.js`: `resolutions` state (seeded from the loaded doc), fed into generate/regenerate; a "Resolve placement" panel (Office: `placement-resolver` with a `<select>` per plane + `placement-apply-btn`; Field: touch side-buttons `field-placement-side-<plane>-<key>` + `field-placement-apply-btn`) shown whenever `placement_requests` are present in the proposal/regen result.
Verified: Node `test/resolvePlacement.node.test.js` 6/6 (scaffold, deterministic layout, persistence, partial); sketch regression intact; Office E2E testing_agent iteration_69 (frontend 100% — resolver appears for a 4-plane complex roof, side choices draw the multi-plane roof, adopt + Save PUT 200, simple roofs skip the resolver). Fixed a cardinal/SVG y-axis inversion so N/E/S/W match the screen (deterministically confirmed North places above). Field shares the identical engine + parallel UI (cannot run natively in this env; covered by core tests).
NOTE (Phase 1 scope): planes are placed as rectangles attached to the chosen side with approximation flags; exotic miter/triangle-hip fidelity is a follow-up. Physical-device acceptance pending.

## Roof Sketch placement — geometry tightening (2026-06, follow-up to Phase 1)
- HIP junctions now draw a true hip-end TRIANGLE (base along the shared hip, apex at the outward midpoint, two hips rising to the apex) instead of a rectangle. Valley/ridge junctions remain rectangular wings. Deterministic; passes canonical validation. Node test `resolvePlacement.node.test.js` now 7/7 (adds the hip-triangle assertion). Valley-miter reconciliation is the next fidelity step.

## Roof Sketch — valley-miter + line-length labels (2026-06)
- VALLEY / DEAD_VALLEY junctions now draw mitered TRIANGLES too (base = shared valley, two valley edges rising to an apex) — matching the hip treatment so junction planes meet at a point instead of a flat rectangle. Ridge junctions stay rectangular (gable partner). Deterministic, passes validation. Node test asserts both hip (F4) and valley (F3) planes are 3-edge mitered triangles with correctly-typed rising edges.
- LINE LENGTH LABELS: both canvases already render an `edge-dim-<id>` label per edge; broadened shared `edgeDimensions.edgeDimension()` so a length shows whenever the edge has one — geometry-scaled when calibrated, else the edge's confirmed_length_ft (locked/measured) or drawn_length_ft — so users can verify lines are exact even before scale calibration. Applies to Office and Field (shared core). Generated/resolved roofs (feetPerUnit=1) already display exact LF per line.



## Office — "Generate New Proposal from Measurements" UX fix (2026-06) — VERIFIED
User report: clicking "Generate New Proposal from Measurements" (existing-sketch flow) "does nothing / doesn't create the roof image". Root cause (iteration_67): NOT a functional break — the engine + compare run correctly and the review panel opens, but it was undiscoverable (right sidebar, no toast, no scroll) and the identical-proposal case left the "Use Proposed" button enabled yet visibly no-op. Per product rule the existing-sketch flow must NEVER auto-replace the current sketch, so fix improved feedback, not auto-draw.
Fix in `frontend/src/components/roof-sketch/RoofSketchEditor.jsx`: (a) immediate sonner toast on regenerate for all three outcomes (identical / proposal-ready / insufficient-measurements); (b) `scrollIntoView` on the `regen` panel via new `regenPanelRef`; (c) stronger highlighted border+ring on `regen-review-panel`; (d) `regen-use-btn` disabled when `comparison.identical`. Engine/compare unchanged; empty-sketch auto-draw and Keep-Current regressions confirmed intact. Verified by testing_agent iteration_68 (frontend 100%, no issues).



## Mobile — RN Navigation 7 Lockfile Reproducibility Correction (2026-06) — COMPLETE & REPRODUCIBLE. Lockfile-only; no framework/nav/sync code change.
Root cause: the migration commit (c11c638) captured `mobile/package.json` (RN7) + Home/More/Property `{pop:true}` + `navigation_v7.node.test.js`, but the root workspace `package-lock.json` update stayed UNCOMMITTED — so committed HEAD lockfile still recorded RN6 (native ^6.1.0→6.1.18, native-stack ^6.9.0→6.11.0, bottom-tabs ^6.5.0→6.6.1 hoisted at top-level node_modules). A fresh clone/EAS build would have installed RN6.
- **Fix (no hand-edit):** deleted root `package-lock.json` and re-ran `npm install` at the workspace root to regenerate it from the declared ranges. No separate `mobile/package-lock.json` exists (root is the sole workspace lockfile owner).
- **Regenerated lockfile resolves:** native **7.3.18**, native-stack **7.18.10**, bottom-tabs **7.18.18**, core **7.21.13**, routers **7.6.4**, elements **2.9.40** (under `mobile/node_modules/@react-navigation/*`). Scan: **RN6 count = 0, RN8 count = 0**. Frameworks unchanged: expo **54.0.37**, react-native **0.81.5**, react **19.1.0**, react-native-screens **4.16.0**, react-native-safe-area-context **5.6.2**.
- **Clean-install reproducibility PROVEN:** `npm ci` (wipes node_modules, installs strictly from the committed lockfile) succeeded — added 752 packages, no errors. From that clean state `npm ls @react-navigation/{native,native-stack,bottom-tabs,core,routers,elements}` shows the full v7 graph with zero RN6/RN8.
- **Post-clean-install validation (all green):** `test:nav` 5/5, `test:measurements`, `test:sketch`, `test:transport`, `test:pairing`, `test:map`, `test:canvass`, `test:reconcile`, `test:resolve`; `npx expo-doctor` 18/18; `npx expo install --check` up to date; **Android Expo export** succeeded (deterministic 2.72 MB bundle, identical hash across runs).
- **`test:sync` — environment-dependent, NOT a regression (no code changed):** fails with HTTP 404 only because it hardcodes a fallback backend `https://unified-mono-deploy.preview.emergentagent.com` (no mobile `.env` sets `REACT_APP_BACKEND_URL`). That host root returns 200 but `/api/auth/login` and `/api/properties` both return 404 (decommissioned preview backend). Same failure as pre-correction. Sync core logic is covered by other passing suites; test-harness/env fix deferred per instructions.
- **Untouched (deferred to later dependency-health phases):** `inflight`, `glob@7`, `rimraf@3`, `uuid@7`, `@expo/ngrok`; no npm overrides added.
- STATUS: **RN Navigation 7 migration: COMPLETE & REPRODUCIBLE — physical-device acceptance pending.** Corrected root `package-lock.json` is staged in the working tree (uncommitted) and must be pushed via "Save to Github".



## Mobile — React Navigation 6 → 7 Migration (2026-06) — COMPLETE & VALIDATED. Scoped upgrade; no Expo/RN/React change, no RN Navigation 8, no Plan 2.
Baseline from the preceding mobile dependency-health audit. Upgraded ONLY the 3 direct React Navigation packages; let core/routers/elements resolve as their v7 transitive deps.
- **package.json (mobile):** `@react-navigation/native`, `@react-navigation/native-stack`, `@react-navigation/bottom-tabs` bumped `^6.x` → `^7.0.0`. Resolved: native **7.3.18**, native-stack **7.18.10**, bottom-tabs **7.18.18**, core **7.21.13**, routers **7.6.4**, elements **2.9.40**. No v6 residue, no v8. Locked & unchanged: Expo **54.0.37**, React Native **0.81.5**, React **19.1.0**, react-native-screens **4.16.0**, react-native-safe-area-context **5.6.2**.
- **RN7 breaking change addressed (`navigate` no longer goes back — it pushes):** added `{ pop: true }` (documented RN6-compat option; strictly neutral-or-correct) to the cross-tab / revisitable navigations that relied on RN6 "return to existing screen": `Home.js` (goLeads/goNewLead/goJobs + "leads needing action" → LeadDetail), `More.js` ("Review & update" conflict → owning record), `Property.js` (createLead → LeadDetail, → Inspection via `getParent()`). Plain tab switch `navigate("Map")` and all forward pushes (Leads→LeadDetail, Measurements→RoofSketch, Map→Property, LeadDetail→Inspection, Inspection→Measurements, header "+ New", Welcome→Connect) left unchanged. All nested navigations already used the explicit `navigate(Parent,{screen,params})` form, so the "navigate-to-nested-child removal" needed no `navigationInChildEnabled`. App.js navigators/options (title, headerShown, headerRight, tabBarIcon/tint) use no removed RN7 APIs → no change. No custom `theme` passed → no incomplete-theme crash.
- **Regression coverage:** NEW `src/tests/navigation_v7.node.test.js` (`yarn test:nav`, 5 assertions) drives the REAL installed v7 `StackRouter`/`TabRouter` to lock the contract: navigate-without-pop pushes (documents change); navigate-with-pop pops back to the list root; cross-tab detail revisit reuses the existing screen + updates params; Measurements→RoofSketch→goBack round-trips; TabRouter switches tabs keeping all mounted.
- **Validation:** `test:nav` 5/5, `test:measurements`, `test:sketch`, `test:transport`, `test:pairing`, `test:map`, `test:canvass`, `test:reconcile`, `test:resolve` — all green. `npx expo-doctor` **18/18**. `npx expo install --check` "Dependencies are up to date". **Android Expo export** succeeded (2.72 MB bundle; RN Navigation v7 native-stack/elements assets bundled — proves ESM/package-exports resolve under Metro). NOTE: `test:sync` fails with a 404 only because it runs against a LIVE backend at a stale preview URL (network/env dependency), unrelated to navigation — sync core logic is covered by other passing suites.
- **Untouched by design (per instructions):** deprecated build/tooling transitives `inflight`, `glob@7`, `rimraf@3`, `uuid@7` (pinned by Expo 54 / RN 0.81.5) and `@expo/ngrok` left as-is; no npm overrides added.
- STATUS: **RN Navigation 7 migration: COMPLETE — automated-validated.** Physical-device smoke recommended before sign-off (environment cannot run native Expo).



## Proposed Roof Sketch — FINAL GABLE AXIS-SEMANTICS GUARD (2026-06) — COMPLETE (device acceptance pending). Focused shared-core fix; no UI/persistence/archetype/Plan-2 change.
Enforces the locked dimensional semantics on the gable path in `packages/roof-sketch-core/generateSketchGeometry.js`: removed the legacy Width/Length axis-swapping fallback in `planeDepth`.
- **New `planeDepth`:** `length_ft` MUST equal the shared Ridge length within `LEN_TOL` (ridge/eave-parallel) — otherwise `contradictory_dimensions` (Needs Review), no silent swap. `width_ft` is ALWAYS the sloped eave→ridge depth (deprojected downstream via `planRunFromSlope(width_ft, pitch_rise)`). Area override (area_sqft ≠ width×length) still preserved and non-blocking.
- **Comments updated:** the stale header block (formerly "area = width×length, NOT pitch-adjusted / carry pitch") replaced with the locked semantics (length = ridge/eave-parallel plan dim; width = sloped depth deprojected; area = sloped surface area, preserved/never rewritten; pitch required to deproject).
- **Tests:** `test/dimensionalSemantics.node.test.js` now 32/32 — added: valid Ridge40/Length40/Width20 @6/12 gable still generates + round-trips to 800; swapped Width40/Length20 gable → `ok:false`, `status:needs_review`, `contradictory_dimensions`; strengthened area-override to assert `ok:true` and confirmed Area (850) preserved. Shared-core `npm test` all green (geometry 55, foundation 63, connected 41, confidence 35, compare 14, editor 128, topology 31 …). Mobile `test:sketch` all suites green.
- **E2E regression (testing_agent iteration_66.json, frontend 100%, retest_needed:false):** Office "Generate Proposed Sketch" surface unaffected by the engine change — GenRectHC high_confidence generate/cancel/use flow clean (no runtime error); GenNeedsReview valley case still surfaces needs_review + F2/F1 ambiguity with Use disabled. (Testing agent had to delete 2 persisted `measurement_sketch_documents` rows to restore the empty+unsaved generate path; GenRectHC now holds an unsaved in-editor proposal.)
- STATUS: **Final Gable Axis-Semantics Guard: COMPLETE — physical-device acceptance pending.** No Office/Field UX, persistence, offline/CAS, archetype, or Plan-2/report-import changes.



## Proposed Roof Sketch — DIMENSIONAL SEMANTICS CORRECTION (2026-06) — CORRECTED (physical-device acceptance pending). Focused fix; no redesign, no new archetypes, no Plan 2.
Root cause: the generator used slope `width_ft` directly as the plan-view Y depth, so the sketch engine's `pitchAdjustedArea` double-pitched an already-sloped dimension (40×20@6/12 → false ~894 SF).
- **Locked semantics applied:** `length_ft` = ridge/eave-parallel plan dimension (used directly); `width_ft` = SLOPED eave→ridge distance → deprojected to plan run before XY; `area_sqft` = sloped surface area (≈ width×length), preserved, never rewritten.
- **One shared helper** `geometry.js::planRunFromSlope(slopeFeet, pitchRise) = slope / sqrt(1+(rise/12)^2)` (inverse of `pitchAdjustedArea`), exported via index. Handles 0/12 (=slope), common + custom decimal pitches, and returns null for null/invalid pitch (never assumes a pitch).
- **Corrected** single-plane (Y = plan_run) and simple gable (each plane's ridge→eave depth deprojected with THAT plane's own pitch — supports different pitches). Standard HIP audited = ALREADY correct (footprint derived from PLAN eave lengths, not slope width — no change). Rake authority: a mapped sloped Rake keeps its confirmed measured LF; the drawn plan-XY segment is legitimately shorter and is NOT forced to equal it (no false rejection). Area override (area_sqft ≠ width×length) is preserved and no longer blocks generation (removed the contradictory-on-area check in single-plane + gable); only genuine dimensional/topology contradictions or insufficiency block.
- **Provenance audit:** no Office/Field persisted-sketch behavior reads `document.generated`; stale detection uses `source_fingerprint` on the proposal RESULT (already present). Retained `document.generated` as harmless provenance (removing it only churns tests; priority was the dimensional fix, per instructions not to destabilize).
- **Verified numeric (acceptance):** 40×20@6/12 → plan area **715.54**, pitchAdjusted **800.00**, confirmed Area **800** (NOT ~894); rake confirmed(sloped)=**20** preserved while drawn plan XY=**17.8885**. Test-first NEW `dimensionalSemantics.node.test.js` **26/26** (0/12, 6/12, 12/12, 7.5/12 round-trips, gable both-sides, different-pitch gable, hip no-double-count = plan 1536, rake authority, area override). Core `npm test` all green (foundation 63 / geometry 55 / connected 41 / confidence 35 / compare 14 / dimensional 26 / editor 128 …). Mobile `test:sketch` = 25 suites green (incl. Field generate 18 / regenerate+conflict 15 / cache / sync / B3A-D / Phase C reconciliation). Backend measurement/sketch/takeoff/estimate/photo/security = 113 passed, 4 skipped. Office production build compiled; Field Android JSC export exported (2.6 MB). Alembic single head — no new migration. Plan-2 guard: no aerial-import code.
- STATUS: **Proposed Roof Sketch dimensional semantics: CORRECTED — physical-device acceptance pending.** Architecture from Prompts 0–9 preserved (one shared generator, relational IDs, structure isolation, determinism, High/Needs-Review/Insufficient, partial proposals, no AI/no invented penetration XY, non-destructive Generate/Cancel/Use, explicit existing-sketch replacement, Save+CAS, Field offline durability, stale protection, Measurement authority, locked immutability).



## Proposed Roof Sketch from Measurements — FINAL LIFECYCLE + REGRESSION CLOSURE (2026-06) — COMPLETE (physical-device acceptance pending). No new code, no Plan 2.
Closure/regression pass over the fully-implemented feature. No features added. All automated evidence green:
- **Shared core `npm test`**: 26+31+10+128 (core/topology/edge-authority/editor) + 63+57+41+35+14 (foundation/geometry/connected/confidence/compare) — all pass. Covers lifecycle single-plane, simple gable, standard hip, explicit Valley (deferred+ambiguity), Dead Valley (deferred), multi-plane supported (hip) + unsupported (needs_review), ambiguous, insufficient, multiple structures; identity (facets→exact Roof Plane ids, edges→exact Roof Line ids, no fuzzy match, structure isolation); confidence high/needs_review/insufficient with diagnostics naming actual Measurement records; penetration identity retained + XY never fabricated.
- **Mobile `test:sketch`**: 24 suites all green — shared generator + FIELD GENERATE (18) + FIELD EXISTING-SKETCH PROPOSAL + CONFLICT (15) + sketch cache (15) + sync orchestration (11) + clean-timestamp/queue race (8) + editor (44) + B3A/B3B1/B3B2/B3C(23)/B3D + Phase C measurement reconciliation (12) + measurements reference (7). Covers Field offline generate/use/durability/restart/reconnect/sync + same-structure CAS conflict; Draft/Field-Complete/Office-Verified/Locked/Return-to-Field/cloned-revision immutability (B3D + backend).
- **Backend pytest** (measurement/sketch/takeoff/estimate/quote/photo/scope/security/parity): **113 passed, 4 skipped**. Measurements authority: generation never mutates Measurements (only the existing Sketch→Measurement reconciliation may propose changes). Existing-sketch safety (no silent overwrite, Keep/Cancel preserve, Use explicit, Save required, CAS authoritative) verified in Office E2E iterations 63/64/65 + Field conflict suite.
- **Office production build**: Compiled (warnings only). **Field Android JSC export**: Exported (2.6 MB). **Alembic**: single head `e0f1a2b3c4d5`, no drift — feature required NO new migration. **Plan 2 guard**: no EagleView/HOVER/GAF/aerial-report-import implementation introduced (only pre-existing measurement `provider` metadata fields appear, in test fixtures).
- **Physical-device acceptance: PENDING** (environment cannot run native Expo). Checklist provided in the closure report.
- STATUS: **Proposed Roof Sketch from Measurements: COMPLETE — physical-device acceptance pending.**



## Field: Existing-Sketch Proposal + Conflict/Offline Closure (2026-06) — DONE (mobile test:sketch 24 suites green incl. new 15-assertion Field conflict suite; Android JSC export OK). No auto-merge; no Plan 2.
Brings the Office existing-sketch safe-proposal review to Field, reusing the SAME shared generator + `compareSketchProposal` and the EXISTING durable/queue/CAS pipeline (no parallel proposal queue).
- **`/app/mobile/src/screens/RoofSketch.js`**: `canRegenerate = !editingBlocked && editor.source !== "new" && !isEmptyDoc && !regen && !proposal` → button `field-regenerate-btn`. Runs `RS.generateSketchGeometry(scope(measDetail))` (offline) + `RS.compareSketchProposal(editor.document, result)` into review panel `field-regen-panel` (readiness, identical/diff summary, manual-facet warning, ambiguity, no-geometry). Current working sketch is UNTOUCHED until explicit adopt. **Keep Current** (`field-regen-keep-btn`) clears review, no change. **Use Proposed** (`field-regen-use-btn`) requires explicit confirm (`field-regen-confirm-warning` → `field-regen-confirm-btn`) then `editor.commit(result.document)` + `settle()` → working draft via existing autosave + queue/CAS. **Stale guard:** an effect recomputes the proposal fingerprint when `measDetail` changes mid-review; if it differs, sets `regenStale` → `field-regen-stale` message + Use disabled (a stale candidate is never presentable as current; user must Regenerate).
- **Conflict safety (no last-write-wins):** adoption keeps the base `documentVersion` on the staged snapshot, so when Office advances the canonical sketch (A→B) the existing CAS rejects Field's stale save and routes to the existing conflict review — no new code, no parallel queue.
- **Verified:** NEW `/app/mobile/src/tests/roof_sketch_regenerate.node.test.js` **15/15** — existing sketch source=server + base version captured; proposal is a separate candidate (current doc untouched, no generation bump, NO mutation for an unaccepted proposal); Keep Current no-op; Use Proposed retains base version 7 on the staged snapshot (CAS applies), adopts the proposal, persists durably (restart-safe); conflict (server=8 vs staged=7) → CAS conflict not overwrite; restart restore from local draft; stale-fingerprint invalidation; no measurement mutation. Full `test:sketch` = 24 suites green (shared generator, Field sketch cache 15, clean-timestamp/queue race 8, sync orchestration 11, B3C atomic conflict 23, Phase C measurement reconciliation 12, editor 44, etc.). **Android JSC export** succeeded (2.6 MB bundle; `field-regen-panel`/`compareSketchProposal` present).
- **Physical-device acceptance: PENDING** (environment cannot run native Expo) — logic fully covered by the Node suite + JSC export. Stopped per instructions: Field existing-sketch proposal + conflict safety only, no graph auto-merge, no Plan 2.
- **NEXT (not started):** stale-`source_fingerprint` auto-prompt ("measurements changed — regenerate?"); ghost-overlay diff on canvas; complex-geometry phase (valley/dead-valley/asymmetric-hip/cross-gable).



## Office: Existing Sketch — Safe New Proposal + Review (2026-06) — DONE (E2E 8/8 PASS iteration_65; compare unit tests 14/14). Office-only; no auto-merge; Field unchanged; no Plan 2.
Safe behavior when a Structure ALREADY has a saved (manual or generated) sketch: generate a fresh proposal from the LATEST measurements as a SEPARATE candidate, review differences, and only replace on explicit confirmation — the current sketch stays canonical until a normal Save succeeds.
- **New shared diff `/app/packages/roof-sketch-core/compareSketchProposal.js`** (`compareSketchProposal(currentDoc, proposalResult)`, exported via index): pure/deterministic, RELATIONAL-only comparison (by measurement_facet_id / measurement_edge_id — never client ids/labels/lengths). Returns `{identical, readiness, proposal_has_geometry, added_planes, removed_planes, changed_planes (pitch/area/topology), added_lines, removed_lines, changed_lines (type/length/topology), unmapped_current_facets, unresolved_planes, ambiguities, differences[]}`. Never mutates either document; no graph merge.
- **Office UI `RoofSketchEditor.jsx`**: `canRegenerate = !readOnly && save.serverVersion!=null && !isEmptyDoc && !regen && !proposal` → toolbar button `regenerate-proposed-btn` ("Generate New Proposal from Measurements"). Click runs `generateSketchGeometry` + `compareSketchProposal(current, result)` into a review panel `regen-review-panel` (readiness badge + `regen-identical` or a diff summary of added/removed/changed planes & lines + `regen-manual-warning` for unmapped manual facets + `regen-ambiguity` + `regen-no-geometry`). The current sketch is NEVER auto-replaced. **Keep Current** (`regen-keep-btn`) dismisses with no change. **Use Proposed** (`regen-use-btn`) requires an EXPLICIT second confirm (`regen-confirm-warning` + `regen-confirm-btn`, with `regen-cancel-confirm-btn`) before `hist.reset(proposal.document)`+`bumpEdit()` replaces editor geometry as an UNSAVED edit. Persistence + CAS/conflict remain the existing Save Sketch flow; Measurements never touched.
- **Verified:** NEW `compareSketchProposal.node.test.js` **14/14** (identical, dimensional diff, topology diff, added plane, removed plane, ambiguous proposal, manual/unmapped warning). Core `npm test` green (+editor 128, generate suites). Office E2E iteration_65 **8/8 PASS**: regenerate visibility (only with a saved sketch), review panel, no auto-replace, Keep Current clean dismiss, Use Proposed two-step confirm gate + cancel, Confirm Replace → unsaved (no network), Save persists via existing lifecycle (PUT sketch → 200), measurements unchanged (no measurement PUT/POST during regen/compare/replace). Production build bundles `compareSketchProposal`.
- **Dev-cache gotcha (resolved):** the symlinked `@roofspan/roof-sketch-core`'s new export wasn't picked up by webpack-dev-server's babel-loader cache → runtime `compareSketchProposal is not a function`. Fixed by `rm -rf /app/frontend/node_modules/.cache && supervisorctl restart frontend`. NOTE for future export additions to the symlinked package: clear `.cache` after adding new named exports.
- **NEXT (not started):** Field existing-sketch proposal/replacement (same review, Field durability); stale-`source_fingerprint` prompt to auto-suggest regeneration when measurements changed; complex-geometry phase (valley/dead-valley/asymmetric-hip).



## Field: Generate Proposed Roof Sketch + Offline Safety (2026-06) — DONE (mobile test:sketch 22 suites green incl. new 18-assertion Field suite; Expo Android JSC export OK). Empty-sketch only; no existing-sketch replacement; no Plan 2.
Brings the Office "Generate Proposed Sketch" capability to RoofSpan Field using the SAME shared generator (no separate Field geometry logic).
- **`/app/mobile/src/sketchMeasurementsSummary.js`**: added pure `scopeStructureForGenerator(detail, structureId)` → `{structure, facets, edges, penetrations}` (relational scoping only; raw records already carry the generator's fields). Exported.
- **`/app/mobile/src/screens/RoofSketch.js`**: `RS.generateSketchGeometry(scopeStructureForGenerator(measDetail, structure_id))` runs from the OFFLINE-cached measurement detail (`cache.measurement` = SQLite; no network dependency). Gate `canGenerate = !editingBlocked && editor.source === "new" && isEmptyDoc && !proposal` (offered only on a brand-new empty sketch; hidden when locked/read-only/conflict, when a saved server sketch exists, or when a local draft exists). Button `field-generate-btn`; panel `field-generate-panel` with `field-generate-readiness` badge, `field-generate-meas-used`, `field-generate-unresolved`, `field-generate-ambiguity`, `field-generate-insufficient`, `field-generate-pen-placement`, and `field-generate-use-btn`/`field-generate-cancel-btn`.
- **Flow via existing durable pipeline (no duplication):** Generate → `editor.preview(doc)` (visual only; NO history/generation/persist — so tapping Generate never auto-saves). Cancel → `editor.restore()` (exact pre-generation empty state). Use Proposed → `editor.commit(doc)` + `settle()` → the proposal becomes the working draft handled by the existing autosave (serialized SQLite persist chain) + debounce-stage into the offline queue + CAS/sync — so navigate-away/background/restart/Relay-outage/reconnect are all covered by the already-tested B2A/B3A/B3B pipeline. No Measurement mutation; no server save on Generate; existing sketch never replaced this phase; relational facet/edge mappings preserved; Field queue/CAS untouched.
- **Verified:** NEW `/app/mobile/src/tests/roof_sketch_generate.node.test.js` **18/18** — structure isolation in scoping, Office/Field byte-identical proposal + identical `source_fingerprint` (same shared generator), offline generation (pure, no network), Generate preview persists nothing / no generation bump, Cancel exact-restore, Use→durable SQLite persist, committed generation durable, restart restore from local draft (mappings retained), existing-draft-protected (Generate not re-offered), canonical-validator validity, no measurement mutation. Wired into `test:sketch`; full `test:sketch` = 22 suites all green (foundation 63 / geometry 57 / connected 41 / confidence 35 / field-generate 18 / editor 44 / B3* etc.). **Expo Android JSC export** succeeded (`app.json` android.jsEngine='jsc'; Metro bundled all 1161 modules → 2.6 MB Android JS bundle; the field-generate code is present in the bundle). JSC is required because `hermesc` cannot execute in this container.
- **Physical-device acceptance: PENDING** (environment cannot run native Expo) — allowed by the phase; logic is fully covered by the Node suite + JSC export. `app.json` change: android.jsEngine='jsc'.
- **NEXT (not started):** existing-sketch regeneration/replacement (Office + Field) with explicit confirm + `source_fingerprint` stale detection; complex-geometry phase (valley/dead-valley/asymmetric-hip/cross-gable).



## Office: Generate Proposed Roof Sketch (2026-06) — DONE (E2E 100%: iteration_63 + iteration_64 all PASS). Office-only; Field untouched; no Plan 2.
Exposes the shared measurement→sketch generator inside the existing Office Roof Sketch editor as a local, non-destructive "Generate Proposed Sketch" action. Empty-sketch only (regeneration over an existing sketch is out of scope this phase).
- **`/app/frontend/src/components/roof-sketch/RoofSketchEditor.jsx`**: imports `generateSketchGeometry` from `@roofspan/roof-sketch-core`. Toolbar button `data-testid='generate-proposed-btn'` shown only when `canGenerate = !readOnly && save.serverVersion==null && isEmptyDoc && !proposal` (hidden on locked/read-only revisions and when a saved sketch already exists). Handlers: `generateProposed` (snapshots pre-gen doc+save, runs the shared core on the structure-scoped measurements, previews geometry on the canvas), `useProposed` (adopts proposal via `hist.reset`+`bumpEdit` as an UNSAVED edit; disabled when the proposal has no geometry), `cancelProposed` (restores the exact pre-generation doc + save state). Generation never saves and never mutates Measurements; the existing Save Sketch flow remains the only persistence.
- **Proposal panel** `data-testid='generate-proposal-panel'`: `generate-readiness` badge (High confidence / Needs review / Insufficient information), `generate-meas-used` (planes/roof lines used), `generate-unresolved`, per-ambiguity `generate-ambiguity` (names the actual planes/line, e.g. "F2 placement needs review — … Valley with F1 …"), `generate-insufficient`, `generate-pen-placement` (unpositioned penetrations), and `generate-use-btn`/`generate-cancel-btn`. Needs-review/insufficient are never silently accepted — unresolved items are shown and Use is disabled when there is no drawable geometry.
- **Packaging fix (important):** yarn v1 copies `file:` deps at install, so the frontend's `node_modules/@roofspan/roof-sketch-core` had gone stale (missing the new generator modules). Permanently fixed by symlinking `/app/frontend/node_modules/@roofspan/roof-sketch-core -> /app/packages/roof-sketch-core`; a fresh Office production build (`yarn build`) now bundles `generateSketchGeometry` (verified token in `build/static/js/main.*.js`).
- **Verified E2E on the live preview** (billing gate from the prior session is gone): iteration_63 — empty-structure generate, High Confidence, Cancel exact-restore, Use Proposed → Save via existing lifecycle, saved-sketch guard hides the button on reopen, measurement values unchanged, Office production build. iteration_64 — Needs Review display (valley ambiguity, Use disabled), Insufficient Information display (Use disabled), Locked/read-only (button hidden, read-only badge), and High-Confidence packaging regression (0 runtime errors, geometry renders). Success rate 100%, `retest_needed:false`. Seed data + IDs recorded in `/app/memory/test_credentials.md` (lead e7b41ad7; draft rev 8fa662ee; locked rev d89e4ab4). Shared-core suites remain green (foundation 63 / geometry 57 / connected 41 / confidence 35 + editor 128 etc.).
- **NEXT (not started):** regeneration over an existing sketch (with explicit replace + `source_fingerprint` stale detection); expose Generate in Field; complex-geometry phase (valley/dead-valley/asymmetric-hip/cross-gable).



## Measurements → Proposed Roof Sketch — Confidence / Ambiguity / Partial model (2026-06) — DONE (confidence tests 35/35 + full test:sketch green). No UI/Plan 2.
Phase 4: deterministic confidence + ambiguity + partial-proposal layer on the generation result (no AI/LLM). Every `generateSketchGeometry` result now carries a 3-level `readiness`, structured `ambiguities`, partial-proposal fields, and a `source_fingerprint` for later change detection.
- **`readiness`:** `high_confidence` (measurements uniquely constrain the topology/geometry → full solve) | `needs_review` (useful geometry proposable but a MATERIAL layout decision is ambiguous, incl. partial proposals, contradictions, unresolvable topology) | `insufficient_information` (should not generate — errors are all lack-of-data: missing_structure/no_roof_planes/missing_pitch/missing_area/insufficient_dimensions). Whole-roof rotation/reflection is NOT treated as ambiguity.
- **`ambiguities[]`** name the ACTUAL measurement Roof Plane/Roof Line ids, e.g. `{code:'plane_side_ambiguous', plane:'F5', related_plane:'F2', via_edge:'VAL', via_type:'valley', message:"F5 placement needs review — measurements establish a Valley with F2 but do not uniquely establish which side of F2."}`. Also `relative_placement_unknown`, `section_unresolved`.
- **Partial proposals (`generateSketchGeometry.js` `_layoutConnected`):** decomposes a structure's planes into connected components (shared-edge graph). If some components are independently solvable (single/gable/hip via recursive `generateSketchGeometry` on a relationally-scoped sub-input) and others are not, it DRAWS the deterministic-first solvable section (`_partial`, validated by canonical `validateSketch`) and lists every other plane/line in `unresolved_planes`/`unresolved_lines` with `partial:true`, `readiness:'needs_review'`, a `partial_proposal` diagnostic, and ambiguities for the unresolved sections. Multiple fully-solvable-but-unlinked sections → `disconnected_planes` needs_review (no forced assembly). Result fields added everywhere: `readiness, partial, resolved_planes, unresolved_planes, unresolved_lines, ambiguities`.
- **Penetrations:** an assigned-but-unpositioned penetration keeps its measurement relationship, stays `x/y:null` + `position_known:false` (NEVER center-of-facet), and emits a `penetration_position_unknown` placement-required diagnostic — the roof itself can still be `high_confidence`.
- **Determinism + change detection:** layouts already deterministic (stable ids, sorted inputs, fixed placement — no random flip/rotate); added `source_fingerprint` (FNV-1a over canonical, order-independent serialization of plane/line/penetration ids + measured values) on BOTH the foundation and geometry results and in `document.generated.source_fingerprint`. No new DB subsystem — a single field.
- **Verified:** NEW `packages/roof-sketch-core/test/generateSketchConfidence.node.test.js` **35/35** — high_confidence, needs_review (valley, exact F5/F2 message), insufficient_information, partial solvable+unresolved (gable drawn / valley pair unresolved, validator-valid), contradictory measurements, unpositioned penetrations, repeat-generation stability + fingerprint change detection/order-independence. Wired into core `npm test` + mobile `test:sketch`. Core `npm test` EXIT 0 and full `test:sketch` EXIT 0 — all prior suites green (editor 128, foundation 63, geometry 57, connected 41, topology 31, conflict 23, reconcile 12, etc.).
- **NOTE:** headless shared-core, verified via the repo's canonical Node contract + `validateSketch`; testing_agent not applicable (no runtime/UI surface). Stopped per instructions: no Office UI, no Field UI, no Plan 2.
- **NEXT (not started):** valley/dead-valley + asymmetric-hip + cross-gable geometry (next geometry phase); Office/Field "Generate Proposed Sketch" UI (shows readiness/ambiguities, never overwrites via `document.generated` + `source_fingerprint`).



## Measurements → Proposed Roof Sketch — Common Hip + Connected Multi-Plane (2026-06) — DONE (connected/hip tests 41/41 + canonical validator + full test:sketch green). No UI/persistence/Plan 2.
Phase 3: expands the shared generator to common connected residential roofs. Builds the facet adjacency graph from the AUTHORITATIVE Primary/Secondary Roof Plane relationships on shared roof lines and solves geometry only when the graph + dimensions uniquely determine it; otherwise returns Needs Review with the graph (never forces a connected result).
- **Extended `packages/roof-sketch-core/generateSketchGeometry.js`** (same public `generateSketchGeometry` entry). New connected path `_layoutConnected`: (1) `_adjacencyGraph` — nodes=planes, shared_edges from `constraints.adjacency` (each shared Ridge/Hip/Valley/Dead Valley counted ONCE), component count via union-find; (2) `_contradictoryAdjacency` — a shared-type line must connect exactly two DISTINCT in-scope planes (self-ref / missing-or-foreign endpoint ⇒ contradictory); (3) disconnected planes ⇒ needs_review; (4) `_tryStandardHip` recognises a STANDARD hip strictly from topology + Roof Line Types.
- **Standard hip solver `_layoutStandardHip`:** 4 planes = 2 trapezoids (on the ridge) + 2 triangles; adjacency = 1 Ridge(T1,T2) + 4 Hips forming the F-L/F-R/B-L/B-R 4-cycle; exterior eaves only; equal pitch (symmetric ⇒ uniquely determined). Footprint L×W derived deterministically from eave lengths (long eave=L on trapezoids, short eave=W on triangles) with ridge≈L−W consistency; draws 6 vertices / 9 edges / 4 facets, `feetPerUnit=1`. Each shared Ridge/Hip = ONE canonical sketch edge referenced by both facets' edgeIds (duplicate-edge prevention); eaves stay exterior (one plane). Every output re-checked with canonical `validateSketch`.
- **Deferred to next phase (Needs Review + adjacency graph, NO fabricated geometry):** any Valley / Dead Valley present, asymmetric (unequal-pitch) hip, >4-plane / non-hip connected topologies, disconnected planes, contradictory adjacency, contradictory/insufficient hip dimensions. Adjacency is NEVER inferred from matching lengths/labels; measured edge lengths kept as confirmed/locked and never written back; measurements never mutated.
- **Verified:** NEW `packages/roof-sketch-core/test/generateSketchConnected.node.test.js` **41/41** — basic hip, short-ridge hip, multi-plane shared hips, valley-connected pair, dead-valley pair, disconnected, contradictory adjacency, contradictory hip dims, asymmetric hip, duplicate/shared-edge prevention (ridge/each hip = 1 edge in exactly 2 planes; eaves exterior), relational mappings, determinism, no measurement side effects, canonical-validator validity. Wired into core `npm test` + mobile `test:sketch`. Full `test:sketch` EXIT 0 and core `npm test` EXIT 0 — all prior suites green (editor 128, foundation 63, geometry 57, topology 31, edge-authority 10, conflict 23, reconcile 12, etc.). Updated one Phase-2 assertion: a ridge line missing its secondary is now (correctly) `contradictory_adjacency`.
- **NOTE:** headless shared-core (no backend/frontend runtime, no UI); verified via the repo's canonical deterministic Node contract + `validateSketch`, not testing_agent (no runtime surface). Stopped per instructions: no ambiguity UI, no Office/Field UI, no Plan 2.
- **NEXT (not started):** valley/dead-valley + asymmetric-hip + cross-gable/L-shaped geometry (next geometry phase); then Office/Field "Generate Proposed Sketch" UI + no-overwrite persistence.



## Measurements → Proposed Roof Sketch — FIRST GEOMETRY: single plane + simple gable (2026-06) — DONE (shared-core geometry tests 57/57 + canonical validator + full test:sketch green). No UI/persistence/hip/Plan 2.
Phase 2 of "generate a Proposed Roof Sketch from measurements". Adds the first real DETERMINISTIC geometry generation, limited to the two safely-solvable roof types; everything else returns Needs Review. Layered ON TOP of the Phase-1 foundation (foundation `generateProposedSketch` + its 63 tests are UNCHANGED/green).
- **New shared module `packages/roof-sketch-core/generateSketchGeometry.js`** — `generateSketchGeometry({structure, facets, edges, penetrations})` (exported via `index.js`). Calls the foundation for constraints/mappings/diagnostics/isolation/archetype, then lays out coordinates for: (1) single simple plane (rectangle from Width×Length); (2) simple two-plane gable (two rectangles sharing one Ridge; adjacency from the Ridge roof line's Primary/Secondary Roof Plane link — 6 vertices / 7 edges / 1 shared ridge, matching the canonical fixture shape).
- **Dimension semantics (per audit):** a Roof Plane's `area_sqft == width_ft × length_ft` (the plane's own SURFACE rectangle, NOT pitch-adjusted), so flat surface rectangles are laid out directly from W×L; pitch is CARRIED as an attribute (not needed to place a flat plane). Gable: one plane dimension must match the shared Ridge length (ridge-parallel); the other is the plane depth (= the rake/slope side). Asymmetric gable (different depths/pitches, same ridge) is supported at High Confidence.
- **Rules enforced:** deterministic (stable synthetic vertex/edge ids, order-independent; whole-roof rotation/reflection acceptable). Real-world scale `feetPerUnit=1` (vertices in feet) established from measured dimensions. Generated facet→Roof Plane and edge→Roof Line by RELATIONAL id (never fuzzy — role/sort-order assignment only). Measured edge lengths kept as `confirmed_length_ft` + `locked` (authoritative) and NEVER written back to measurements. Compass orientation NOT invented. Ambiguity/contradiction/insufficient (area≠W×L, measured eave≠ridge/rake≠depth, no side matches ridge, missing shared ridge, >2 planes/hip, no dimensions) → **Needs Review with diagnostics and ZERO fabricated geometry** (returns the foundation no-XY candidate). Every completed doc is re-checked with the canonical `validateSketch` before emit (never weakens validation). Penetrations keep `x/y:null`, `position_known:false`. Never saves/queues/mutates/replaces/networks.
- **Verified:** NEW `packages/roof-sketch-core/test/generateSketchGeometry.node.test.js` **57/57** — fixtures for rectangular single-plane, symmetric gable, asymmetric-but-constrained gable, missing-ridge, contradictory dims (area & edge), insufficient measurements, plus 3-plane/hip rejection; asserts canonical-validator validity, drawn plan area == W×L (960 / 720 / 1000), relational facet+edge mappings, confirmed length preserved, and byte-identical input (no measurement side effects) + order-independent determinism. Wired into core `npm test` AND mobile `test:sketch`. Full `test:sketch` EXIT 0 and core `npm test` EXIT 0 — all prior suites green (editor engine 128, foundation 63, topology 31, conflict 23, reconcile 12, etc.).
- **NOTE:** headless shared-core (no backend/frontend runtime, no UI); verified via the repo's canonical deterministic Node contract + `validateSketch`, not testing_agent (no runtime surface). Stopped after the two high-confidence cases per instructions: NO hip roofs, no UI, no persistence, no Plan 2.
- **NEXT (not started):** hip roofs / more archetypes; then Office/Field "Generate Proposed Sketch" UI + no-overwrite persistence wiring (uses `document.generated` provenance).



## Measurements → Proposed Roof Sketch — Shared deterministic FOUNDATION (2026-06) — DONE (shared-core Node tests 63/63 + full test:sketch green). No UI/persistence/Plan 2.
Phase 1 of "generate a Proposed Roof Sketch from measurements". Adds the generation capability to the shared engine ONLY — Office/Field will later call the same implementation. Establishes the contract + measurement constraint/topology representation that later geometry phases consume. NO XY layout this phase.
- **New shared module `packages/roof-sketch-core/generateSketch.js`** — `generateProposedSketch({ structure, facets, edges, penetrations })` (structure-scoped input). Pure & deterministic (no Date/Math.random; stable ids `msf_<facetId>` / `mse_<edgeId>` / `msp_<penId>`; inputs sorted by sort-then-id). Exported via `index.js` (+ `GENERATOR_VERSION`).
- **Returns a PROPOSAL result** (never an authoritative sketch): `{ ok, status: 'generated'|'needs_review', confidence: 'high'|'medium'|'low'|'none', archetype: 'single_plane'|'symmetric_gable'|'complex'|'unknown', document (partial canonical candidate), constraints (planes/lines/penetrations/adjacency topology representation), mappings (sketch↔measurement ids for facets/edges/penetrations), diagnostics[], unresolved[] }`.
- **Business rules enforced:** identity is RELATIONAL ONLY (mappings never by label/type/length — no fuzzy match); carries label, pitch, confirmed area, confirmed edge length, edge classification, Primary/Secondary plane links + shared-edge adjacency; measured edges marked `locked` (measurement authoritative). NEVER fabricates geometry — `vertices:[]`, edge `v1/v2:null`, `scale.resolved:false`; a penetration with a plane but no XY keeps `x/y:null`, `position_known:false` (never faked). Insufficient info → diagnostics (missing_pitch/missing_area/no_roof_planes/edge_unassigned/…) + `needs_review`, not a guess. Structure isolation excludes+diagnoses foreign facet/edge/penetration. Never saves/queues/mutates/replaces/networks. Provenance `document.generated={source:'measurements',...}` for later no-overwrite enforcement.
- **Verified:** NEW `packages/roof-sketch-core/test/generateSketch.node.test.js` **63/63** (structure isolation, stable relational mappings, deterministic repeated + order-independent output, no fuzzy matching, missing-info→diagnostics, unknown penetration XY not fabricated, single_plane + symmetric_gable archetypes, area/dim mismatch = info-only w/ confirmed area kept). Wired into `packages/roof-sketch-core` `npm test` AND `mobile` `test:sketch`. Full `test:sketch` EXIT 0 — all prior suites still green (roof-sketch-core 26, topology 31, edge-authority 10, editor 44, conflict 23, reconcile Phase C 12, etc.). Module resolves via workspace symlink (`require('@roofspan/roof-sketch-core').generateProposedSketch`).
- **NOTE:** headless shared-core (no backend/frontend runtime, no UI); verified by the repo's standard deterministic Node contract, not testing_agent (no runtime surface to exercise).
- **NEXT (not started):** later geometry phase (actual XY layout for single_plane/symmetric_gable), then Office/Field "Generate" UI + no-overwrite persistence wiring.



## Office: Unlock a locked Roof Measurement (2026-06)
User: be able to unlock a Roof Measurement. State machine is draft→field_complete→office_verified→locked; once locked (is_immutable) nothing could reopen it.
- Backend: NEW `POST /api/measurements/{revision_id}/unlock` (MANAGE_ROLES) → `svc.unlock_revision` (services/measurements.py): 409 if status!='locked'; 403 if not Office/Owner/Admin; 409 if referenced by an estimate/quote (EstimateTakeoff row for the revision) — must create a new revision instead; otherwise status→'office_verified', is_immutable=False, locked_by/locked_at cleared. Audit action 'measurement.unlock'. EstimateTakeoff imported from takeoff_models (not models).
- Office UI (`MeasurementWorksheet.jsx`): `unlockRevision()` + "Unlock" button (testid `measurement-unlock-btn`) shown when rev.status==='locked' && isOffice.
- Verified (testing_agent iteration_62.json, 8/8 executed 100%, no issues): manual lock→unlock happy path (locked→office_verified, is_immutable cleared, persisted); post-unlock the revision is editable again (can return to draft); 409 guards for draft/field_complete/office_verified; 404 bogus id; 403 for non-manager (sales) role. Estimate-referenced block SKIPPED (out-of-scope estimate wiring) — logic present but not exercised. Office browser UI not e2e-tested (SPA behind subscription/billing gate); route confirmed serving via API. NEW `backend/tests/test_measurement_unlock_iter62.py`.
- Files: `backend/services/measurements.py`, `backend/routers/measurements.py`, `frontend/src/components/MeasurementWorksheet.jsx`.



## Office: Delete a roof-measurement Revision (2026-06)
User: in Office, be able to delete a Rev for the roof measurement. Choice: Draft-only (finalized/locked/immutable protected), confirm prompt, auto-select next after delete.
- Backend `DELETE /api/measurements/{revision_id}` already existed (require_roles FIELD_ROLES; 409 "Only a Draft revision can be deleted" if status!='draft' or is_immutable; writes audit log 'measurement.delete'). No backend change needed.
- Office UI (`frontend/src/components/MeasurementWorksheet.jsx`): added a "Delete revision" button (testid `measurement-delete-revision-btn`) shown only when `rev.status === 'draft' && !rev.is_immutable`; an inline confirm bar (`measurement-delete-confirm` / `-confirm-btn` / `-cancel-btn`) matching the existing confirm pattern; `deleteRevision()` calls the endpoint, reloads the list, auto-selects the most recent remaining revision (or empty state), and toasts success.
- Verified (testing_agent iteration_61.json, 6/6, no issues): draft delete → 200, gone from list + 404 on GET (lead_id & property_id scopes); non-draft delete → 409 and revision preserved; sibling revisions intact after delete; owner role authorized. Office browser UI e2e SKIPPED — SPA behind the tenant subscription/billing gate; delete verified via JSON API. Frontend compiles (HTTP 200).
- Files: `frontend/src/components/MeasurementWorksheet.jsx`; NEW `backend/tests/test_measurement_delete_revision_iter61.py`.



## BUG FIX: Field showed "Saved on device" (empty local draft) instead of Office measurements (2026-06) — VERIFIED
- Symptom: Office had roof measurements but the Field showed nothing with status "Saved on device"; user expected to see exactly what Office has.
- Root cause: in `mobile/src/screens/Measurements.js` `load()`, a persisted working draft short-circuited the load UNCONDITIONALLY (showing "Saved on device"), so the authoritative Office branch below was never reached — even when the working draft was empty/orphaned.
- Fix: the working-draft short-circuit now guards on `workingDraftHasContent(wd)` (new pure module `mobile/src/measurementDraftPriority.js`). An empty/orphaned draft is cleared via `clearMeasurementWorkingDraft(scope)` and execution falls through to the authoritative Office load (`cache.measurements` → `pickCurrent` → `cache.measurement` → `resolveMeasurementView` → `hydrate`). Real (non-empty) drafts still win — no unsaved edits lost.
- Verified (testing_agent, iteration_60.json): NEW regression `mobile/src/tests/measurement_draft_priority.node.test.js` (empty draft → Office wins; real draft → preserved); full mobile `test:measurements` + `test:sketch` green; NEW backend pytest `backend/tests/test_office_to_field_parity_iter60.py` 6/6 proving the Office copy is served through the exact Field endpoints (GET /api/mobile/measurements list + /{id} detail) and Office→Field round-trip parity (PUT /api/measurements/{id} If-Match). No issues found.
- Files: NEW `mobile/src/measurementDraftPriority.js`, `mobile/src/tests/measurement_draft_priority.node.test.js`, `backend/tests/test_office_to_field_parity_iter60.py`; MODIFIED `mobile/src/screens/Measurements.js`, `mobile/package.json` (test script).



## Roof Line Types: add Dead Valley + flashing labels for Sidewall/Headwall (Office + Field) (2026-06)
Canonical list now (both apps, identical order + wording): Eave, Rake, Ridge, Hip, Valley, Dead Valley, Sidewall (Step Flashing), Headwall (Apron Flashing), Transition.
- **Internal values:** eave, rake, ridge, hip, valley, **dead_valley** (new distinct type), sidewall (unchanged — label only), headwall (unchanged — label only), transition. No step_flashing/apron_flashing types created. Parapet intentionally omitted.
- **Backend audit/result:** `edge_type` is an unrestricted `String(24)` (no allowlist/validation) — `dead_valley` persists, syncs, clones (`services/measurements.py` clone copies `edge_type` verbatim), and round-trips with NO schema/validation change. Only change: `services/measurement_core.py` `EDGE_KEYS` gained `dead_valley` so `dead_valley_lf` is computed in `edge_totals` (participates in totals, not dropped/merged). Verified: `_edge_totals` → dead_valley_lf=12.0 stays distinct from valley_lf=26.0.
- **Takeoff:** `services/takeoff_core.py` reads specific `*_lf` keys (valley/sidewall/headwall) for material formulas; dead_valley_lf is now present in edge_totals and simply not consumed by a material formula (per spec — measure only, no new formulas). Not dropped/rejected/converted.
- **Roof Sketch:** `packages/roof-sketch-core/schema.js` EDGE_TYPES gained `dead_valley` (so normalize/validate never rejects/converts it); Office `SketchInspector.jsx` EDGE_LABEL + Field `SketchInspector.js` (EDGE_TYPES, CLASSIFIED, new EDGE_LABEL map, chip now renders label not raw type) updated with Dead Valley + flashing labels.
- **UI:** measurement `EDGE_TYPES` updated in `frontend/src/components/MeasurementWorksheet.jsx` and `mobile/src/screens/Measurements.js` (Field keeps controlled SelectField/bottom-sheet — no chip matrices).
- **Tests/results:** parity `measurement_field_parity.node.test.js` now enforces the identical 9-type contract with exact labels + dead_valley + no step_/apron_ types (18 checks). Green: full mobile `test:measurements`, full `test:sketch` (incl. roof-sketch-core 26), backend edge-total spot check. **Office production build: `yarn build` Done in 36.06s (success). Field Android JSC export: EXIT 0 (2.56 MB bundle).** app.json jsEngine used transiently for the export and reverted. Babel OK; frontend HTTP 200.
- **Not live-verified:** Office↔Field cross-app browser round-trip (the exact 9-line scenario) blocked by the tenant's in-app subscription-restricted (billing) gate; round-trip is covered by unrestricted persistence + verbatim clone + green reconcile/persistence tests. Mobile RN device acceptance pending.
- **Files:** `frontend/src/components/MeasurementWorksheet.jsx`, `mobile/src/screens/Measurements.js`, `backend/services/measurement_core.py`, `packages/roof-sketch-core/schema.js`, `frontend/src/components/roof-sketch/SketchInspector.jsx`, `mobile/src/components/SketchInspector.js`, `mobile/src/tests/measurement_field_parity.node.test.js`.



## Roof Sketch: read-only Measurements reference panel (Office + Field) (2026-06)
User: while sketching, show the measurements entered in the Measurements section so the rep knows what to draw. Choices: both apps; show Roof planes (label, pitch, area SF, W×L) + Roof lines (type + total LF) + Penetrations (type × qty) + structure total (area/squares/planes); collapsible. Scoped to the structure being sketched (relational: facet.structure_id, edge.facet_id/facet_id_secondary, penetration.facet_id — never by type/length), read-only, live.
- **Shared pure summarizer** (identical logic, one per app, both Node-tested): `summarizeScoped({facets,edges,penetrations})` groups roof lines by type (summed LF), penetrations by type (summed qty; a row with no quantity counts as 1), lists planes with pitch/area/W×L, and totals area/squares/planeCount. Mobile also has `summarizeStructureMeasurements(detail, structureId)` that scopes a full revision detail first. Added to `mobile/src/sketchMeasurementsSummary.js` and `frontend/src/components/roof-sketch/scopeMeasurements.js`.
- **Field (mobile)** `mobile/src/components/SketchMeasurementsPanel.js` — collapsible dark panel (toggle testid `sketch-meas-toggle`, body `sketch-meas-panel`, rows `sketch-meas-plane/line/pen-*`), rendered in `RoofSketch.js` above ProposalPanel using the already-loaded authoritative `measDetail` + `structure_id`. Optional `defaultOpen` prop (for render tests).
- **Office** `RoofSketchEditor.jsx` — collapsible "Measurements" block at the top of the right sidebar (testids `sketch-measurements-toggle` / `sketch-measurements-panel` / `sketch-meas-*`), open by default. Now receives `penetrations` (already scoped) from `MeasurementWorksheet.jsx`; computes `summarizeScoped` via useMemo. Type→label + pitch formatting done in the UI.
- **Verified:** mobile `sketch_measurements_summary` 7/7; Office `mapping.node.test.js` extended → 24/24 (summarizeScoped scoping/grouping/totals); full mobile `test:sketch` green (added the new test to the script); real react-native-web DOM render of the mobile panel 3/3 (scoped rows appear, other structure excluded, header total) — `mobile/scripts/render_sketch_panel.js`; babel parse OK; frontend compiles (HTTP 200). Office live screenshot BLOCKED by the tenant's in-app subscription-restricted state (billing dunning) — Office uses the same tested `summarizeScoped`. Mobile RN device acceptance pending.
- **Files:** NEW `mobile/src/sketchMeasurementsSummary.js`, `mobile/src/components/SketchMeasurementsPanel.js`, `mobile/src/tests/sketch_measurements_summary.node.test.js`, `mobile/scripts/render_sketch_panel.js`; MODIFIED `mobile/src/screens/RoofSketch.js`, `mobile/package.json` (test:sketch), `frontend/src/components/roof-sketch/scopeMeasurements.js`, `frontend/src/components/roof-sketch/RoofSketchEditor.jsx`, `frontend/src/components/MeasurementWorksheet.jsx` (pass penetrations), `frontend/src/components/roof-sketch/__tests__/mapping.node.test.js`.



## Auto-calculate Area (SF) = Width × Length in Roof planes (Office + Field) (2026-06)
User: for any square-feet value in Roof Measurements, calculate it for the user — order should be Width, Length, then Area, and the user can still override the SF. Scope = the Roof plane Area (SF), the only SF field that has Width & Length inputs (Damaged Deck SF / reported area have no dimensions).
- **Shared formula** `computeAreaSqft(width,length)` added to `mobile/src/measurementFieldControls.js` — `Math.round(w*l*100)/100` when both dimensions are finite, else `null` (so a partial/blank dimension never clobbers a manually-entered Area).
- **Field** (`mobile/src/screens/Measurements.js`): `setF` now recomputes `area_sqft` via `computeAreaSqft` whenever `width_ft`/`length_ft` change; Roof-plane fields reordered to Pitch, Plane, Structure, **Width (ft) → Length (ft) → Area (SF)** (Area placeholder "Auto = W × L (editable)"), Material, Notes. Area remains editable (override); changing a dimension recomputes it.
- **Office** (`frontend/src/components/MeasurementWorksheet.jsx`): `setRow` recomputes `area_sqft` (same formula, inline) when a facet `width_ft`/`length_ft` changes; Roof-plane row reordered to Plane, Structure, Pitch, **Width (ft) → Length (ft) → Area (SF)** (placeholder "= W × L"), Roof Material. `liveTotals`/backend totals already derive from `area_sqft`, so totals stay correct.
- **Verified:** `test:measurements` green incl. new `computeAreaSqft` unit checks (11 control-logic checks: 20×15=300, "25"×"12.5"=312.5, 10.25×4=41, partial/blank/garbage → null); parity 17/17; babel parse OK. Office live browser verification BLOCKED this session by the tenant's in-app subscription-restricted state (billing dunning gate — unrelated to this change; app loaded fine earlier). Office reorder + calc is identical inline code to the unit-tested Field path; pre-gate screenshots confirmed Office labels render. Mobile RN device acceptance pending.



## Office worksheet responsive at all widths + desktop-version gap clarified (2026-06)
User shared a photo of the packaged desktop app showing Roof planes overflowing horizontally with no field labels, asking the Office UI to look good at any computer-screen size.
- Verified the LIVE WEB Office worksheet is already responsive: at 1000px viewport `document.scrollWidth == clientWidth` (no horizontal overflow) and the Roof planes row wraps cleanly (Plane/Structure/Pitch/Area/Width on line 1; Length/Roof Material/delete on line 2; notes full width) with all persistent labels visible; also clean at 1920px. Roof lines & Penetrations rows already use the same `flex flex-wrap items-end` pattern; summary sections use responsive `sm:grid-cols-2 lg:grid-cols-4` grids.
- The photo is an OLD installed desktop build: status bar reads `RoofSpan Office v0.1.0-dev` vs current source `v0.4.5-dev` — i.e. from before the responsive/labeled worksheet existed. `windows/installer/stage.ps1` already stages a clean fresh `yarn build` of `frontend/` into the desktop shell (line 43 wipes `_stage`; react-scripts empties `build/`), so the fix propagates once the desktop app is rebuilt/reinstalled from current source on Windows. Cannot build a Windows MSI in the Linux pod — desktop rebuild is a human/Windows step.
- No code change required for responsiveness (already handled by the earlier flex-wrap label conversion). File confirmed responsive: `frontend/src/components/MeasurementWorksheet.jsx`.



## Office worksheet persistent field labels (parity with Field) (2026-06) — COMPLETE (visually verified)
User: "in office the roof measurement section we need the same box names above them like you did in the field so the user knows what goes in each box." The Office summary sections (Existing Roof & Deck / Ventilation / Gutters) already used a `Field` label wrapper; the Structures, Roof planes, Roof lines and Penetrations rows were placeholder-only. Added persistent visible labels above every editable box in those four sections, matching the Field labels (Name, Structure Type, Stories, Approx Height (ft), Attachment, Structure Notes; Plane, Structure, Pitch, Area (SF), Width (ft), Length (ft), Roof Material, Roof Plane Notes; Type, Feet, Inches, Total LF, Primary Roof Plane, Secondary Roof Plane, Label, Notes; Type, Qty, Roof Plane, Diameter (in), Width (in), Length (in), Notes). Extended the shared `Field` component to accept a `className` (column width). Converted the rigid Roof-planes 8-col grid to the same wrapping `flex flex-wrap items-end` layout as the other rows so nothing clips on the narrower Office panel. Presentation-only — no handlers, values, or data-testids changed; Field app untouched. Verified via logged-in screenshot of the Roof measurements worksheet (labels present; values Main-SAVE-TEST / 6/12 / 1551 preserved; no clipping). File: `frontend/src/components/MeasurementWorksheet.jsx`.



## Office ↔ Mobile Roof Measurements two-way live sync (auto-refresh) (2026-06) — COMPLETE (Office verified; mobile device acceptance pending)
Requirement: a mobile edit flows to Office and updates its view; an Office edit is pulled by mobile — both always display the same numbers. The two-way *plumbing* already existed (mobile offline mutation queue → PUT /api/measurements/{id} with If-Match CAS; conflict UI; mobile pulls on screen focus). The gap was auto-refresh while a screen sits OPEN. User choices: (1a) polling ~15s + window/tab focus; (2a) NEVER overwrite unsaved edits (auto-adopt only when clean, else non-destructive prompt + existing 409 review flow); (3a) scope = Office worksheet + mobile Field Measurements only (Roof Sketch keeps its own live lock).
- **Office `frontend/src/components/MeasurementWorksheet.jsx`:** added `checkRemote()` (GET the current revision, compare `updated_at`); a 15s `setInterval` + `window 'focus'` listener; if the Office user has NO unsaved edits and no active conflict → quietly adopt latest (setRev/setEd + toast "Updated with the latest changes from the field"); if dirty or already in `needsReview` → show a non-destructive sky banner `measurement-remote-update` (buttons `measurement-remote-update-load` = adopt server/discard local by explicit choice, `measurement-remote-update-dismiss` = keep editing). Uses refs (dirtyRef/busyRef/needsReviewRef/revIdRef/revUpdatedRef) to avoid stale closures. Existing save()/409 Needs-Review/Keep-mine/Use-latest flow untouched.
- **Mobile `mobile/src/screens/Measurements.js`:** added a focus-scoped 15s interval that (a) calls `syncNow()` to push any local pending edits to Office, and (b) only when the app is active AND the form is clean (`formJson() === baselineRef.current`) calls `load()` to pull the latest Office copy via the always-network-first read-through. Active typing is never interrupted (dirty form is skipped); real conflicts still surface on Save via the existing banner. No change to hydration/state/buildBody/queue/conflict logic.
- **Verified:** testing agent (frontend), iteration_59.json — 5/5 PASS @100%: clean auto-adopt within poll window (tot-area 1275→1386 SF in ~12s), dirty view shows banner in ~14s with local edit preserved, Load-latest adopts + clears dirty, window blur/focus refresh <0.5s, normal Save regression OK. Mobile: babel-parse OK + `test:measurements` green (readThrough always fetches fresh, so polling pulls latest). Mobile RN not browser-testable in-pod → device acceptance pending.
- **Files:** MODIFIED `frontend/src/components/MeasurementWorksheet.jsx`, `mobile/src/screens/Measurements.js`.
- **Note:** simulating a "field" PUT to /api/measurements/{id} requires the ref-based payload schema (`ref`, `structure_ref`/`facet_ref`), not the GET response verbatim.



## Field Roof Measurements Office-UX parity — LabeledField + SelectField conversion (2026-06) — COMPLETE, physical-device acceptance pending
Presentation/interaction-only rewrite of the Field measurement screen so it reads like a responsive mobile version of the Office Measurement Worksheet. NO change to hydration, state (setS/setF/setE/setP/summary), buildBody, optimistic cache, 700ms working-draft persistence, Save seal, queue mutations, offline, conflict handling, sync status, hidden-metadata preservation, Save/Field-Complete, Roof Sketch, photos, or Relay. Office UNCHANGED.
- **New primitives — `mobile/src/components/MeasurementFields.js`:** `LabeledField` (persistent visible label above every text/numeric input; placeholder is example-only), `SelectField` (CONTROLLED tap-to-open Modal bottom-sheet list — value in → onChange out, NO internal value copy, no native wheel; shows current value while closed, checkmarks the active option, scrollable long lists, large touch targets, Cancel closes without change, disabled style, accessibilityLabel = visible label), `PitchField` (SelectField 2/12…12/12 + Custom… that reveals a labeled "Custom Rise …/12" input; persists the same canonical pitch value), `ToggleRow` (labeled checkbox for booleans).
- **New pure logic — `mobile/src/measurementFieldControls.js` (CommonJS):** selectedOptionLabel/hasSelection/isCustomPitch/pitchOptions/pitchSelectValue/pitchFromSelection/customRiseValue — the functions that drive what the controls display (hydration + canonical pitch persistence). Frameworkless so it runs under Node.
- **`mobile/src/screens/Measurements.js` (JSX only):** every section converted — Structures (Name/Structure Type[Select]/Include toggle/Stories/Approx Height/Attachment[Select]/Notes), Roof Planes (Plane/Area/Pitch[Select+Custom]/Structure[Select]/Width/Length/Material/Notes), Roof Lines (Type[Select]/Feet/Inches/Total LF/Primary+Secondary plane[Select]/Label/Notes), Penetrations (kept +/- counter; qty>0 → Roof Plane[Select]/Diameter/Width/Length/Notes), Existing Roof & Deck, Ventilation, Access/Conditions (ToggleRows), Gutters (Optional), Measurement Photos, Save Measurements + Save & Mark Field Complete. Removed ALL legacy single-select chip matrices (`<Chip>` and `s.chips` gone). Totals now Area (SF)/Squares/Takeoff Squares/Roof Planes/Structures (wrapping, phone-friendly). Optional selects (Attachment / plane associations) use a "— None —" option → stored "" → buildBody maps to null (unchanged contract).
- **Verification:** parity guard 17/17 (upgraded: now proves LabeledField/SelectField/PitchField/ToggleRow imported+used, SelectField is a controlled Modal with no internal value copy, legacy chip matrices removed, persistent labels present, SelectField wired for all required single-selects); NEW control-logic contract 10/10 (SelectField hydration for structure/edge/attachment/plane, null→None, empty→placeholder, dangling-ref degrades safely, reopen stability, pitch 6→"6/12"/11 supported, custom 7.5→"Custom…", Custom→"" keeps input open, custom-rise normalize); NEW react-native-web RENDER smoke 5/5 + mobile-width screenshot proving persistent labels coexist with populated values, SelectField triggers show hydrated values, custom pitch reveals "Custom Rise …/12", 42ft6in→"Total LF: 42.5". Regressions green: save/autosave race 5, measurement_cache/scope/edge-identity/persistence, reconcile 15, transport 8, full test:sketch. Babel parse OK for all 3 new/edited RN files. **Expo Android export via JSC EXIT 0 (1156 modules, 2.55 MB)**; default Hermes step still blocked by aarch64-vs-x86-64 `hermesc` (environment-only, not code). `app.json` jsEngine toggle used only transiently for the export proof and reverted (no diff).
- **Limitation:** RN screen not run on a physical device in-pod (Expo native can't run here). Primitives are proven via real react-native-web DOM render + screenshot; the full screen is proven via babel-parse + logic/parity contracts + save/autosave reopen contract + clean JSC export. Physical-device acceptance pending.
- **Files:** NEW `mobile/src/components/MeasurementFields.js`, `mobile/src/measurementFieldControls.js`, `mobile/src/tests/measurement_field_controls.node.test.js`, `mobile/scripts/render_smoke.js`; MODIFIED `mobile/src/screens/Measurements.js` (JSX/styles/imports only), `mobile/src/tests/measurement_field_parity.node.test.js` (upgraded), `mobile/package.json` (test script only).
- **NEXT (not started):** Windows desktop installer stale-index.html hash mismatch (P1, pipeline); then Plan 2 aerial/report imports (P2 — gated on device acceptance).



## FINAL Plan 1 Closure Regression (Roof Measurements + Roof Sketch) — (2026-06) — COMPLETE, device acceptance pending. NO code changes required (regression-only).
Fresh full matrix run against final combined code. All product suites green; only two NON-product environment/config artifacts noted (below). No Plan 2 started.
- **PASS 1 Measurements:** JS — measurement_cache (all), edge_identity 4, scope 7, persistence+parity 9, field-parity 12, save/autosave race 5; frontend hidden-metadata rebase 7; backend 25 passed (lifecycle + pytest + cross_app_parity 4 + completion_core + validation). Covers cross-app round-trip, hidden-metadata/reported-area/orientation/geometry/secondary-plane/summary survival, Field+Office stale conflict, Needs Review/Save-blocked/Use Latest/Keep My Version rebase, second-conflict, Z vs +00:00 tolerance, genuinely-stale 409.
- **PASS 2 Shared Sketch Core:** roof-sketch-core EDITOR ENGINE 128 (mutation-validation 3/snap 7/gesture 12/dimension 8/history 7…); test:sketch core — ROOF SKETCH CORE 26, TOPOLOGY HARDENING 31, EDGE AUTHORITY+PROPOSALS 10.
- **PASS 3 Office Sketch:** frontend node — commands 18, geometryOps 39, gestureOps 36, mapping 18, proposalLifecycle 24, saveCloseLifecycle 29, saveLifecycle pass, sharedDelegation 22, topologyIntegrity 63, measurementRebase 7; backend sketch 7 passed, 1 skipped (live smoke, needs RS_TEST_EMAIL/PW — env-only).
- **PASS 4 Field Sketch B3A–D:** SKETCH CACHE 15, SYNC ORCHESTRATION 11, CLEAN-TIMESTAMP RACE 8, VIEWPORT 13, FIELD EDITOR 44, LIVE WIRING 36, B3A 16, B3B1 26, B3B2 16, B3C 23, B3D 13, Phase C 12.
- **PASS 5 Proposal Reconciliation:** roof_proposal_reconcile 12 (Field), proposalLifecycle 24 (Office), backend sketch service/concurrency (in the 7).
- **PASS 6 Lifecycle:** test_measurements_lifecycle + sketch_clone + sketch_survival (Draft→Field Complete→Verified→Locked, clone remap, locked immutability).
- **PASS 7 Photos:** test_measurement_photos direct run PASS (upload revision/facet/penetration, aggregate 'measurement photos', per-facet list, locked-revision 409, clone remap, draft-clone delete) + photo_categories 1.
- **PASS 8 Relay/Offline:** transport 8, pairing 11, sync 10 (with correct backend URL). MAP CONFIG PASS; no external-token tile test in current suite.
- **PASS 9 Takeoff:** test_takeoff_core 9 passed. **PASS 10 Estimates/Quotes:** 10 passed. **PASS 11 Scope/Authz:** test_measurement_sketch_authz 1 + Field scope.node 7.
- **PASS 12 Office build:** `yarn build` EXIT 0 (Done in 15.30s), no new errors. **PASS 13 Field export:** `npx expo export --platform android` (JSC) EXIT 0, 1156 modules, ZERO resolution errors. Hermes note: pod is aarch64 but RN ships only x86-64 `hermesc` → default Hermes-bytecode step can't exec in-pod (environment/architecture, NOT a product blocker; real EAS device build pending).
- **PASS 14 DB:** exactly ONE Alembic head `e0f1a2b3c4d5`; no Plan 2 migration `f1a2b3c4d5e6`. **PASS 15 Plan 2 guard:** no EagleView/HOVER/GAF/import files; no defusedxml/pypdf/ezdxf deps.
- **Non-product artifacts (not regressions):** (1) `sync.node.test.js` defaults to a stale preview URL when REACT_APP_BACKEND_URL isn't exported to the shell → 404; passes with the correct URL. (2) aarch64 vs x86-64 hermesc.
- **Regressions fixed:** NONE — no product code changes were required by the final regression.
- **Status:** Roof Measurement + Roof Sketch Plan 1: COMPLETE — device acceptance pending.



## Measurement UI Parity — final cleanup (Measurement Photos heading + last facet text + stronger guard) — (2026-06) — DONE (Node parity 12/12 + regression proof + builds green); STOP before full regression
Text-only + test-guard cleanup of the two remaining user-facing parity gaps a source review found.
- **Photo section heading unified to "Measurement Photos" in BOTH:** Office was "All measurement photos" → "Measurement Photos" (`MeasurementWorksheet.jsx`, card testid unchanged `measurement-allphotos-card`). Field was "General measurement photos" → "Measurement Photos" (`Measurements.js`, `<Section title>`).
- **Removed last user-facing "facet" text:** Field helper "…before attaching roof/facet photos." → "…before attaching measurement photos." Internal `facet_*` identifiers untouched.
- **Stronger parity guard (`measurement_field_parity.node.test.js`):** replaced the pattern-limited facet check with a corpus-based check — it extracts only USER-VISIBLE strings (JSX/RN text nodes `>…<` + placeholder/title/label attribute values) and whole-word matches `/\bfacets?\b/i`, so it now catches facet/Facet/facets/Facets in labels/headings/placeholders/helper text while still allowing internal `facet_id`/`facet_ref`/`facet_label`/`facets`/`measurement_facet`/testids/API. Proven: the guard flags the old "roof/facet photos" string and passes internal-only code. Also added "Measurement Photos" to the section-parity contract (now Existing Roof & Deck / Ventilation / Access / Conditions / Gutters (Optional) / Measurement Photos required in both).
- **Verification:** field parity 12/12 (incl. new corpus guard + Measurement Photos section), persistence+parity 9, edge identity 4, save/autosave race 5, reconcile 15, rebase 7, backend measurement suite 13 (serial) — all pass. Babel parse OK for both edited source files; Office webpack compiles (pre-existing warnings only). No dependency/env/lockfile changes.
- **NEXT (not started):** full closure regression (Roof Sketch/Relay/photo/takeoff/estimates), then aerial/report imports, then report-metadata UI.



## Measurement UI Parity & Simple Roofer Workflow — (2026-06) — DONE (testing_agent iteration_58 100% Office + Node parity 12/12 + builds); STOP before final regression/aerial
Presentation/parity only. Office and Field now present the same simple roofing form. All data-safety work preserved (measurementRebase, Needs Review/Use Latest/Keep My Version, If-Match, Field seal, save/autosave race) — re-verified green.
- **Canonical section order (both):** Structures → Roof Planes → Roof Lines → Penetrations → Existing Roof & Deck → Ventilation → Access / Conditions → Gutters (Optional) → Measurement Photos → Save Measurements.
- **Terminology:** removed ALL user-facing "Facet" wording (kept internal `facet_id`/`facet_ref`/`measurement_facet`/testids). Office: tot tile "Roof planes", "Roof plane notes", penetration selector "Roof plane", empty-state "roof planes/roof lines". Field: "Roof plane notes", "Roof plane photos".
- **Structure Types (Field):** full labels — Main House / Attached Garage / Detached Garage (were abbreviated). Attachment now None/Attached/Detached explicit chips.
- **Pitch x/12 (both):** Office new `PitchSelect` (2/12–12/12 dropdown + Custom… numeric rise); Field chips `${p}/12` (2..12 incl 11) + Custom chip revealing a rise input. Persists canonical integer rise (6 shown as 6/12); custom (e.g. 7.5) round-trips.
- **Field Remove:** added Remove Structure / Remove Roof Plane / Remove Roof Line (editable only). Removing a plane clears dangling `facet_ref`/`facet_ref_secondary` on Roof Lines and `facet_ref` on Penetrations, and the plane→structure link on structure removal (no auto-reassignment).
- **Summary split (both):** the old combined "Existing roof, decking & conditions" split into three separate cards — Existing Roof & Deck (+ Full Re-deck toggle), Ventilation (Drip Edge/Ridge Vent/Soffit Intake LF), Access / Conditions (toggles + Conditions notes). Gutters kept optional/collapsible; **Gutter Notes added to Office**.
- **Report metadata removed from Office normal entry:** deleted the editable "Reported Area SF" input and the "Reported report area" comparison line. Values still preserved internally (buildEditablePayload sends the loaded rev's reported_area/provider/report_id/notes; facet orientation/geometry passthrough) — verified no erasure.
- **Save wording:** primary action "Save Measurements" in both; Field keeps separate "Save & Mark Field Complete"; normal save never marks Field Complete.
- **Units:** Area = SF (Office tot "SF", Field tot "SF", area placeholder "Area SF"); roof line ft/in → calculated LF; Squares for roof total.
- **Files:** MODIFIED `frontend/src/components/MeasurementWorksheet.jsx` (+PitchSelect, 3 section cards, Gutter Notes, Save Measurements, pen labels), `mobile/src/screens/Measurements.js` (full struct labels, pitch x/12+custom, remove fns+buttons, 3 sections, terminology, units, Save Measurements), `mobile/src/tests/measurement_field_parity.node.test.js` (upgraded: full struct labels, no-user-facing-Facet, pitch x/12, 3 sections+Gutters, reported-area removed, Save Measurements, Field remove — 12 checks).
- **Verification:** testing_agent iteration_58 Office = **100%** (sections/order, no Facet, pitch 6/12 + custom 7.5 round-trip, add/remove clean, 42ft6in→42.5LF, section round-trip, no Reported Area SF, Save Measurements + status stays Draft, hidden-metadata preserved on normal save, conflict flow intact). Node: field parity 12/12, persistence+parity 9, edge identity 4, save/autosave race 5, reconcile 15, rebase 7; backend measurement suite 13 (serial). **Office production build: Done in 47.67s (EXIT 0).** **Field Expo Android export: bundles 1154 modules with ZERO resolution errors; EXIT 0 with JSC** — the default Hermes-bytecode step can't run in-pod because the container is aarch64 while RN ships only an x86-64 `hermesc` (environment/arch limitation, not code; real EAS builds use the device toolchain).
- **NEXT:** final full regression (Roof Sketch/Relay/photo/takeoff closure) then aerial/report imports — NOT started.



## Measurement Closure — Keep My Version hidden-data rebase correction — (2026-06) — DONE (testing_agent iteration_57 100% + Node/pytest); STOP before UI Parity
Fixed the last data-safety gap the review flagged in "Keep My Version". Preserved #1 (Needs Review UX, Save blocking, Use Latest, fresh-token save, tolerant Z/+00:00 compare) and #2 (Field save/autosave seal). Did NOT start UI Parity.
- **Root cause:** `buildPayload(server)` only pulled a few TOP-LEVEL fields (provider/report_id/notes/source) from the newer server revision; the rest of the replacement document (reported_area_sqft, per-facet orientation_azimuth/geometry, and the whole summary incl. hidden keys) was still built from the STALE local V1 form. So Keep My Version silently reverted non-editable/system data to V1.
- **Contract audit (Office-editable vs hidden/system):** Revision hidden → source, provider, report_id, reported_area_sqft, notes. Facet hidden → orientation_azimuth, geometry (only these two; all other FacetIn fields are form-editable). Summary hidden → tearoff_notes, decking_notes, ventilation_notes, gutter_notes, stories (everything outside the 24 form inputs). Structures/Edges/Penetrations have NO hidden technical fields.
- **Fix (`frontend/src/components/measurementRebase.js`, new pure module):** extracted `buildEditablePayload(ed, base, scope)` (normal save, unchanged behavior) and `buildRebasePayload(ed, server, scope)` (Keep My Version). Rebase = start from the newer server revision, let ONLY Office-editable values win: reported_area_sqft ← server; summary = `{...server.summary, ...pick(ed.summary, EDITABLE_SUMMARY_KEYS)}` (hidden keys auto-preserved, future-proof); each facet's orientation_azimuth+geometry ← matching server plane by **stable ref===server.id** (never fuzzy by area/pitch/label); locally-created planes (no server id) kept as-is (nothing invented). `MeasurementWorksheet.jsx` now imports these; `keepMyVersion()` calls `buildRebase(server)`, PUTs with `If-Match=server.updated_at`, and on another 409 re-enters Needs Review with the newest server copy (never force-writes).
- **Regression tests:** `frontend/src/components/__tests__/measurementRebase.node.test.js` — 7 assertions covering the exact scenario (editable wins; orientation+geometry preserved from V2; top-level report metadata from V2; summary editable-wins + hidden-preserved; local plane untouched; stable-id-only matching; normal save unchanged). Backend `test_measurement_cross_app_parity.py` still covers stale-conflict + token round-trip.
- **Exact results:** testing_agent iteration_57 = **100%** frontend e2e — (PRIMARY) after Keep My Version, GET shows facet area=555 (Office won), reported_area=3333 / orientation=300 / geometry={poly:[[9,9]]} / ventilation_notes='V2 vent' all preserved from V2; (SECOND CONFLICT) advancing to V3 mid-review → another 409, banner stays, Save blocked, V3 intact (no force-write); (REGRESSION) normal save no banner, Use Latest adopts server. Node: rebase 7/7, `test:measurements` (incl. race 5/5) + `test:reconcile` 15 pass. Backend measurement suite 13 passed (run serially with `-n0`; the xdist parallel run flakes on TestMeasurementLifecycle class-state sharing — pre-existing, not code). babel parse OK.
- **Env note:** supervisord had died (socket gone, backend 502); restarted via `supervisord -c /etc/supervisor/supervisord.conf` → backend/frontend/postgres RUNNING.
- **NEXT (not started):** #3 Office/Field UI Parity (Facet→Roof Plane user-facing text, pitch x/12, remove Reported Area SF from the editable form, split conditions into 3 sections, Field remove buttons, behavior-level semantic parity test). Review pushed code first.



## Measurement Closure #1 (Office stale-conflict UI) + #2 (Field Save/autosave race) — (2026-06) — DONE (testing_agent 100% frontend + backend curl/pytest); STOP before #3 parity
Completed the two P0 items; explicitly did NOT start #3 UI Parity (per user).
- **#1 Office 'Needs Review' stale-conflict UI (`frontend/src/components/MeasurementWorksheet.jsx`):** the 409 handler existed but had NO banner and did NOT block Save. Finished it: on 409 a `measurement-needs-review` banner renders, `save()` is guarded (`if (needsReview) return;`) and the Save button is disabled so repeated presses can't bypass the conflict. **Use Latest Version** adopts `needsReview.server` into the form + clears dirty/needsReview (discards local edits only on explicit choice). **Keep My Version** shows a confirmation warning, then rebases the user's editable fields onto the newer server revision — `buildPayload(base=server)` preserves the server's hidden/system metadata (provider/report_id/notes/source) and uses the server's fresh `updated_at` as `If-Match`; if the revision advanced AGAIN it 409s again (never force-writes) and re-enters review. testids: measurement-needs-review, conflict-use-latest-btn, conflict-keep-mine-btn, conflict-keep-mine-confirm-btn, conflict-keep-mine-cancel-btn, measurement-save-btn.
- **CRITICAL backend bug found+fixed (token format):** the Office GET serialized `updated_at` as `...Z` (Pydantic response model) but the If-Match compare used `updated_at.isoformat()` (`...+00:00`), so EVERY single-actor Office save spuriously 409'd. Added tolerant `services.measurements.token_conflict(current, if_match)` (parses both to aware-UTC, tolerant to Z vs +00:00 and naive; absent token = no conflict) and wired it into BOTH `routers/measurements.py` PUT and `routers/mobile.py` update. Verified via curl: `...Z` token → 200; genuinely stale token → 409. Regression: `backend/tests/test_measurement_cross_app_parity.py::test_office_token_round_trips_no_spurious_conflict`.
- **#2 Field Save vs. working-draft autosave race:** added serialized seal store `mobile/src/measurementWorkingDraft.js` (`createMeasurementWorkingDraftStore`): all writes on one serialized chain; `sealAndClear()` flips `sealed` synchronously then clears; `persist()` re-checks `sealed` INSIDE the serialized section so a late/in-flight autosave can never resurrect the draft in EITHER interleaving; `clearUnsealed()` = revert-to-baseline (no seal). Wired into `mobile/src/screens/Measurements.js` replacing the `savedGuard` ref (persistWorking → store.persist, save → store.sealAndClear, revert → store.clearUnsealed). Deterministic regression `mobile/src/tests/measurement_save_autosave_race.node.test.js` (5 assertions): autosave-first-then-Save clears; Save-first-then-late-autosave no-ops; hidden metadata preserved; reopen shows saved/queued via real resolveMeasurementView (480 not stale 100); revert stays unsealed. Added to `test:measurements` script.
- **Verification (exact):** frontend `testing_agent` iteration_56 = 100% (normal saves succeed with NO spurious Needs Review; consecutive saves OK; Reported Area SF summary-only save OK; genuine conflict → banner + Save disabled; Use Latest adopts server; Keep My Version → confirm → 'Your version saved over the newer copy'). Backend pytest: `test_measurements_lifecycle` + `test_measurements_pytest` + `test_measurement_cross_app_parity` = 13 passed. Mobile Node: `test:measurements` (cache/scope/edge-identity 4/persistence+parity 9/field parity 5/**save-autosave race 5**) + `test:reconcile` 15 all pass. babel-preset-expo parse OK for Measurements.js + measurementWorkingDraft.js. No dependency change; no stray lockfiles; frontend/* env untouched.
- **Env note:** a stale manual `uvicorn` (no --reload, pid killed) was holding :8001 and blocking supervisor; backend is now supervisor-managed and serving the fixed code.
- **NEXT (not started this session):** #3 Office/Field Measurement UI Parity (rename Facet→Roof Plane in user-facing text only, pitch as x/12, remove Reported Area SF from the editable form, split conditions into 3 sections, add Field remove buttons, upgrade semantic parity test to behavior). Review the pushed code first, then start #3 as its own focused increment.



## Task 6 Phase B3C FINAL ISOLATION — exclusive SQLite transaction + serialized ack cache write (2026-06) — DONE (Node contracts + clean Metro export); no git ops
Review of baseline `ef42dfa` found the conflict transition used the NON-exclusive `db.withTransactionAsync` (Expo SDK 54 docs: unrelated async queries can be absorbed into it), and the successful ack detail-cache write used a direct (unserialized) `putCache` that could race the transaction.
- **Exclusive transaction (`storage.resolveSketchConflictTransition`):** switched to `db.withExclusiveTransactionAsync(async (txn) => { decision = await applyResolutionInTx(_resolutionTxExecutor(txn, scope, now), choice, reviewed); })`. `_resolutionTxExecutor` now runs ALL reads/writes through the callback's `txn` (never the outer `d`), so no unrelated query is included. Kept the outer `_serialize` boundary, `applyResolutionInTx`, all stale/generation/queue guards, rollback-on-throw, and the guarded DELETE/UPDATE affected-row checks. Conflict semantics unchanged. Verified in installed expo-sqlite (SDK 54): `withExclusiveTransactionAsync(task)` with a `txn` callback exposing getFirstAsync/runAsync.
- **Ack cache ordering (`sync._reconcileSketchAcks`):** the authoritative Roof Sketch detail-cache write changed from direct `putCache` → `putCacheSerialized(sketchDetailKey, m.serverValue)`, so it queues on the SAME `_serialize` chain as the exclusive conflict transaction (and the existing serialized draft-ack + CAS-floor ops) — ordered, never absorbed into the transaction and never lost to a `database is locked` error. No broad cache-system rewrite; best-effort read-through cache untouched.
- **Concurrency proof:** contracts 21→**23** — (22) Structure A resolution that rolls back leaves Structure B's authoritative ack cache intact (A cannot alter B; A's own tx writes rolled back); (23) reverse order — B ack then A resolution commits — both persist, neither absorbed. A's tx structurally touches only A's client_id/draftKey/detailKey.
- **Verification:** `roof_sketch_conflict` **23** pass (incl. all prior 21: Use Office/Keep Local rollback, guarded DELETE/UPDATE rollback, stale gen/queue, restart-after-failure, Facet/Manual lock, Undo/Redo lock, stale-refresh, isolation). Full `test:sketch` (…/conflict23) PASS; `test:reconcile` 15, `test:measurements` (edge identity 4 + scope/cache), `test:transport` 8, photo 6/2/2 PASS; babel-preset-expo parse OK for storage/sync/roofSketchConflict/RoofSketch; clean `npx expo export --platform android` EXIT 0, 1154 modules, no "Unable to resolve module". Production wiring grep-confirmed: `withExclusiveTransactionAsync((txn) => …)` passes `txn` into `_resolutionTxExecutor`; ack uses `putCacheSerialized`. No dependency change; no `mobile/yarn.lock`/root `yarn.lock`/`mobile/package-lock.json`; `frontend/*` untouched. Files: MODIFIED `mobile/src/storage.js`, `mobile/src/sync.js`, `mobile/src/tests/roof_sketch_conflict.node.test.js`.
- **Limitation:** the native exclusive-transaction path can't run in-pod (Expo/SQLite native); verified via the Node contract (in-memory executor + snapshot/rollback + failpoints), production-wiring inspection, and the clean Metro export. Not device-tested.



## Monorepo publish/CI correction — root lockfile + workflow root-install + .expo untrack (2026-06) — local CI-equivalent GREEN; remote publish is the user's step
GitHub main was missing the root `/package-lock.json` (Save-to-GitHub snapshot predated its generation), so `roof-takeoff-contract › mobile-contract` failed inside `actions/setup-node` (cache-dependency-path `package-lock.json` 404) and `hosted-mobile-pairing` failed because its mobile step still ran `npm ci` in `mobile/` (whose lockfile was intentionally removed for the workspace).
- **Root lockfile:** confirmed `/package-lock.json` is NOT git-ignored; regenerated with npm 10.8.2 (lockfileVersion 3) and **staged it** (`git add package.json package-lock.json`) so the next Save publishes it. Contains workspace entries for `mobile`, `packages/roof-sketch-core`, and `node_modules/@roofspan/roof-sketch-core`. Clean `rm -rf node_modules && npm ci` from repo root → EXIT 0.
- **Workflows:** `hosted-mobile-pairing.yml` — split the mobile step into a root `npm ci` (`working-directory: ${{ github.workspace }}`) + a `working-directory: mobile` step running `npm run test:pairing` and `npx expo config`; added `package.json`/`package-lock.json` to push+pull_request path triggers. Did NOT reintroduce `mobile/package-lock.json`. `roof-takeoff-contract.yml mobile-contract` kept as designed (root `npm ci`, cache-dependency-path `package-lock.json`, `test:resolve` + measurements/sketch/reconcile + real `npx expo export --platform android`). `photo-sync-contract.yml` and `mobile-inspection-focus.yml` run pure `node` tests with no install — unaffected, left as-is.
- **.expo untracked:** `git rm --cached -r mobile/.expo` (README.md/devices.json/settings.json) staged as deletions; `.expo/` already in `mobile/.gitignore` so an `add -A` publish won't re-add them → expo-doctor now **18/18**.
- **Verification (clean, CI-equivalent):** `rm -rf node_modules && npm ci` (root) OK; resolve → `/app/packages/roof-sketch-core/index.js`; `test:resolve/pairing(11)/sketch(incl conflict 21)/measurements/transport(8)/reconcile(15)` + photo 6/2/2 all pass; `expo-doctor` 18/18; `npx expo export --platform android` EXIT 0, 1154 modules, no "Unable to resolve module". `frontend/yarn.lock` + `frontend/package.json` UNTOUCHED; no `mobile/yarn.lock`, no root `yarn.lock`, no `mobile/package-lock.json`.
- **Not verifiable in-pod:** I cannot push or read the remote GitHub SHA / live GitHub Actions results (Task 6) — the user must Save to GitHub (staged changes: `+package-lock.json`, `-mobile/.expo/*`, `M hosted-mobile-pairing.yml`) and confirm the Actions run. testing_agent is not applicable (no app-runtime surface; it cannot exercise Actions/npm-workspace/Metro).



## Task 6 Phase B3C FINAL CORRECTION — real SQLite transaction + Undo/Redo defensive lock (2026-06) — DONE (Node contracts); no git ops
Closed the last two review items on published baseline `4141d1d`: (1) the resolution was JS-serialized but its multiple SQLite writes were not one DB transaction; (2) Undo/Redo mutated the controller before `settle()`'s lock guard.
- **Real all-or-nothing transaction:** factored the resolution body into pure `roofSketchConflict.applyResolutionInTx(tx, choice, reviewed, failpoint)` driven by a small executor interface (`readConflictRow`/`readDraft`/`writeCache`/`deleteConflictRow`/`transitionConflictToPending`). `storage.resolveSketchConflictTransition` keeps the `_serialize` ordering boundary and now wraps the whole body in a REAL Expo SQLite transaction (`db.withTransactionAsync`, confirmed present in expo-sqlite SDK 54) via `_resolutionTxExecutor(d, scope, now)`. All fresh reads, the invariant decision, and every durable write run inside the transaction. A stale decision, an injected mid-transition failure, or a guarded DELETE/UPDATE that does not affect exactly one row throws → the transaction rolls back → NOTHING commits (original conflict row + draft survive). CAS floor / editor adoption / Keep-Local sync trigger happen only AFTER a successful commit (unchanged in sync.js). Use Office = {cache Office + retire exact draft + delete exact reviewed row} all-or-nothing; Keep Local = {rebase draft + conflict→pending, mutation_generation+1, expected_version=Office} all-or-nothing.
- **Undo/Redo defensive lock:** screen now routes buttons through `doUndo`/`doRedo` which check the fresh `editingBlockedRef` (same `WIRE.editingLocked` mechanism) BEFORE calling `editor.undo()`/`redo()` — not just the disabled prop.
- **Verification:** `roof_sketch_conflict.node.test.js` 13→**21** — added: Use Office/Keep Local transaction commits together; Use Office interrupted (fail after cache write) rolls back all; Keep Local interrupted (fail after draft rebase) rolls back the rebase (no fresh pending, generation not advanced); a guarded DELETE/UPDATE miss rolls back earlier cache/draft writes (no partial commit); restart after a failed resolution reconstructs the original Base/Local/Office review; Undo & Redo blocked before controller mutation (no doc change / no generation bump / no persist). Tests drive the SAME `applyResolutionInTx` via an in-memory executor + snapshot/rollback wrapper mimicking `withTransactionAsync` with a named failpoint (sanctioned seam; production visibly uses the real SQLite transaction). Full `test:sketch` (…/live-status16/**conflict21**) PASS; regressions reconcile 15, measurements (edge identity 4 + scope/cache), transport 8, photo 6/2/2, `test:resolve` PASS; babel-preset-expo parse OK for storage/roofSketchConflict/RoofSketch/sync/wiring. No dependency change; no `mobile/yarn.lock`, no root `yarn.lock`; `frontend/yarn.lock` untouched. Files: MODIFIED `mobile/src/roofSketchConflict.js`, `mobile/src/storage.js`, `mobile/src/screens/RoofSketch.js`, `mobile/src/tests/roof_sketch_conflict.node.test.js`.
- **Publication gap to fix:** root `package-lock.json` is present on disk but NOT tracked in HEAD (missed in the prior build-blocker commit); it MUST be committed or CI `npm ci` at the workspace root will fail.
- **Limitation:** RN Undo/Redo guard + transaction wiring code-reviewed + Babel-parsed, not device-tested (Expo can't run in-pod); the transactional body, rollback semantics, and lock predicate are under Node contract.



## EAS/Metro build blocker — @roofspan/roof-sketch-core resolution (monorepo workspace) (2026-06) — FIXED (clean Metro bundle proven; EAS cloud NOT runnable here); no git ops
Production EAS Android build failed at "Bundle JavaScript": `Unable to resolve module @roofspan/roof-sketch-core from mobile/src/screens/RoofSketch.js`.
- **Root cause:** no monorepo/workspace config and no `mobile/metro.config.js`. Metro's default `watchFolders` was only `mobile/`, so following the `file:../packages/roof-sketch-core` symlink out to the sibling `packages/` (outside the watched root) failed; and with no workspace root, EAS (project rooted at `mobile/`) had no signal to include `packages/` in the build archive. Node `require.resolve` worked (follows symlinks) — that's why Node tests/Babel passed while Metro/EAS failed.
- **Fix (standard Expo monorepo):** NEW root `/package.json` npm workspace (`["mobile","packages/*"]`, frontend excluded) + NEW `/package-lock.json`; DELETED `mobile/package-lock.json` (single root lockfile); NEW `mobile/metro.config.js` (`getDefaultConfig` + watchFolders extended with monorepo root + `nodeModulesPaths`=[app,root], no exports disabling, no machine paths). **Root is intentionally NON-`private`** so yarn v1 (Office/frontend only) ignores the workspace and does NOT inject entries into `frontend/yarn.lock`, while npm still hoists/symlinks `node_modules/@roofspan/roof-sketch-core -> packages/roof-sketch-core`. NEW `mobile/scripts/verify-shared-package.js` + `test:resolve` guard. CI `mobile-contract` now installs at the workspace root (`npm ci`), runs `test:resolve`, and runs a real `npx expo export --platform android`.
- **Proof:** `require.resolve('@roofspan/roof-sketch-core')` → `/app/packages/roof-sketch-core/index.js`; clean `npm ci` + `npx expo export --platform android` bundles 1150–1154 modules with NO resolution error (JS-engine export EXIT=0, ~2.5 MB, engine functions inlined; Hermes step fails only because the pod's `hermesc` linux binary can't execute — environment-only). expo-doctor 17/18 (remaining = pre-existing `.expo` git-tracking, needs `git rm -r --cached mobile/.expo`). All suites green: packages (editor 128 + core/topo/edge/mapping/merge/insert/join/…), mobile test:sketch (incl. B3C conflict 13), measurements, transport 8, reconcile 15, photo 6/2/2. No engine duplication; shared package remains the single Roof Sketch engine. No `mobile/yarn.lock`, no root `yarn.lock`, `frontend/yarn.lock` untouched.
- **EAS cloud build: NOT RUNNABLE here** (no EAS execution/credentials in-pod) — not claimed as passing; the clean production Metro bundle is the substitute proof. **Note (out of scope):** `frontend` `yarn --frozen-lockfile` fails on clean HEAD *even without this change* (pre-existing Office lockfile drift); this fix does not add to it.



## Task 6 Phase B3C CORRECTION — atomic generation-checked conflict resolution + full editing lock (2026-06) — DONE (deterministic Node contracts); no git ops
Closed one data-integrity race + two screen-state gaps found in review of the published B3C. Mobile-only; no backend change; strictly inside B3C (no B3D / Phase C / auto-merge / thumbnails / backend CAS).
- **Atomic resolution transition:** the old flow (read→plan→guarded draft write→separate remove/requeue) allowed a newer draft/queue row to land between plan and apply. Replaced with ONE serialized storage transition `storage.resolveSketchConflictTransition(choice, reviewed)` that re-reads the LIVE conflict row + durable draft inside `_serialize` and hands them to the SINGLE pure decider `roofSketchConflict.decideSketchConflictResolution` (used verbatim by production AND contracts — no mirror). Invariants checked immediately before making the change permanent: row exists, same `client_id`, still `conflict`, `local_edit_generation` == reviewed conflict gen, `mutation_generation` == reviewed queue gen, durable draft not advanced past the conflict gen. ANY drift → `{action:"stale"}`, zero writes. **Use Office**: cache Office sketch + retire ONLY the exact draft + `DELETE … WHERE client_id=? AND mutation_generation=? AND state='conflict'` (never deletes a newer row). **Keep Local**: rebase the draft to Office AND transition the EXACT conflict row → fresh pending (`expected_version`=Office version, local geometry+generation preserved, `mutation_generation` advanced +1, never regresses) in the SAME critical section (both succeed or both no-op). sync (`resolveSketchConflictUseOffice`/`KeepLocal`) now builds a `reviewed` snapshot via `buildReviewedContext` and calls the transition; sync is triggered only AFTER a successful Keep-Local transition.
- **Full editing lock:** `WIRE.editingLocked({readOnly,conflict})` is the single predicate; the screen cancels any active Facet/Manual build when a conflict arrives (useEffect on `conflictActive` + resetToken) and guards `createFacetFromSelection`/`createManualPolygon`/`doCommit`/`changeMode`/`settle`/`stageNow` defensively (via `editingBlockedRef` for the stable callbacks) — not just disabled UI. Select/Pan remain for review.
- **Stale-refresh fix (Use Office):** `useOfficeVersion` now calls `WIRE.nextRefreshSeq(syncStateRef.current)` before finalizing, so a pre-resolution refresh that began from the conflict state is superseded (latest-wins) and cannot overwrite the resolved `Synced to Office` status/document.
- **Verification:** `roof_sketch_conflict.node.test.js` 10→**13** (Use-Office/Keep-Local exact success; newer-draft→Use-Office stale; newer-queue→Use-Office stale; newer draft/queue→Keep-Local stale + old gen-5 NOT requeued; mutation_generation never regresses; Facet-build lock; Manual-build lock; stale refresh can't overwrite Synced; House↔Garage isolation via client_id; restart persistence; defensive removed/synced→stale) — all via the REAL decider + REAL `editingLocked`/controller + REAL `applySketchRefresh` (no sync mirror). Full `test:sketch` (…/live-status16/**conflict13**) PASS; regressions `test:reconcile` 15, `test:measurements`, `test:transport` 8, photo 6/2/2 PASS; babel-preset-expo parse OK for RoofSketch/roofSketchConflict/roofSketchFieldWiring/roofSketchFieldController/sync/storage/SketchConflictReview. No dependency/lockfile/backend change; no `mobile/yarn.lock`. Files: MODIFIED `mobile/src/roofSketchConflict.js` (decider + buildReviewedContext; planUseOffice/planKeepLocal removed), `mobile/src/storage.js` (atomic transition + decider import), `mobile/src/sync.js` (resolve via transition), `mobile/src/roofSketchFieldWiring.js` (`editingLocked`), `mobile/src/screens/RoofSketch.js` (lock guards + build-cancel + refresh-seq bump), `mobile/src/tests/roof_sketch_conflict.node.test.js`.
- **Limitation:** RN screen (lock guards + refresh-seq) code-reviewed + Babel-parsed, NOT device-tested (Expo can't run in-pod); the atomic transition decider, generation safety, lock predicate and latest-wins gate are under Node contract.



## Task 6 Phase B3C — Field Roof Sketch 409 conflict review + explicit resolution (2026-06) — DONE (deterministic Node contracts); no git ops
When a Field Roof Sketch save receives a real HTTP 409, the rep can now safely review Base / Your Draft / Office Version and explicitly choose which version to continue with. NO automatic graph merge; mobile-only (backend already emits the 409 with `detail.server`, unchanged).
- **Pure decision layer (`mobile/src/roofSketchConflict.js`, new, CommonJS/testable):** `conflictReview(mutation, draft)` sources **Base** = `draft.base_server_document`, **Your Draft** = current durable local `draft.document`, **Office** = `mutation.serverValue.document` (+ `document_version`); `sketchSummary(doc)` = read-only facet/edge/vertex/feature counts for each snapshot (no diff engine). `planUseOffice` / `planKeepLocal` are generation-safe (bound to `mutation.local_edit_generation`; if durable local work advanced past it → `{action:"stale"}`, a no-op).
- **Sync layer (`sync.js`):** `conflictSketchMutation`, `sketchConflictReview`, `resolveSketchConflictUseOffice` (caches the Office sketch raw, retires the local draft via GUARDED `mutateCache` — never an unguarded `clearSketchDraft` — records the CAS floor, removes the conflict row), and `resolveSketchConflictKeepLocal` (rebases the durable draft's base/version to Office keeping local geometry+generation, records the floor, re-stages the local doc as a FRESH pending mutation with `expected_version = Office version` via `queueMutation` which upserts the same deterministic client_id → conflict row atomically replaced by pending; status stays pending until Office acks).
- **Controller (`roofSketchFieldController.js`):** new `adoptOfficeDocument({document,documentVersion,editMode})` replaces the working sketch with the Office document and clears local history (Office chosen authoritative), WITHOUT persisting a new draft. Keep-Local reuses the existing monotonic `adoptServerVersion`.
- **Screen (`screens/RoofSketch.js` + new `components/SketchConflictReview.js`):** a conflict for THIS structure shows `Conflict — review required` + a Review button and LOCKS editing (canvas read-only, undo/redo/mode/Save + draw/facet/feature tools disabled; Select/Pan still allowed for viewing). The review modal shows Base/Your Draft/Office summaries with **Use Office Version** (confirmation required — discards local work) and **Keep Local Draft**. An unresolved conflict survives navigation/restart/offline reopen (durable mutation + draft).
- **Verification:** NEW `roof_sketch_conflict.node.test.js` **10** (409→review-required+editing-blocked; Base/Local/Office sourcing; summary; Use-Office plan+durable effects→Synced; Keep-Local plan+durable pending, not-synced-before-ack, expected_version=Office; stale resolution can't delete/overwrite/resolve newer local gen; House conflict can't alter Garage; restart persistence). Full `test:sketch` (core/topo/edge/cache/queue-race/view13/editor44/live-wiring36/sync-stage16/ack26/live-status16/**conflict10**) PASS; regressions `test:reconcile` 15, `test:measurements`, `test:transport` 8, photo 6/2/2 PASS; babel-preset-expo parse OK for RoofSketch/SketchConflictReview/roofSketchConflict/controller/wiring/sync. YAML valid. NO backend change, NO dependency, NO `mobile/yarn.lock`. Files: NEW `mobile/src/roofSketchConflict.js`, `mobile/src/components/SketchConflictReview.js`, `mobile/src/tests/roof_sketch_conflict.node.test.js`; MODIFIED `mobile/src/roofSketchFieldController.js`, `mobile/src/sync.js`, `mobile/src/screens/RoofSketch.js`, `mobile/package.json` (test script only), `.github/workflows/roof-takeoff-contract.yml`.
- **Boundary (NOT started):** B3D live revision locking / AppState-background recovery, Phase C measurement reconciliation, automatic graph merge, status-chip cosmetics, backend CAS redesign.
- **Limitation:** RN screen (conflict lock + review modal + resolution wiring) code-reviewed + Babel-parsed, NOT device-tested (Expo can't run in-pod); the planners, generation safety, durable effects, isolation and restart are under Node contract.



## Merge Audit Note — Office sees how a Field sync conflict was settled (2026-06) — DONE (Node contracts + backend pytest); no git ops
Completed the "Merge Audit Note" end-to-end (previous fork left the client half only, which had also broken a contract).
- **Client (`mobile/src/fieldReconcile.mergeConflictResolution`):** the plan now records `resolution: {kept_mine, took_office}` and rides it along on the re-queued PATCH **only when the rep kept at least one field** (per user decision — a pure adopt-Office resolution emits no patch and no audit note, so `requeue: null`). `optimistic`/`adoptServer` behavior unchanged; `sync.resolveFieldConflictMerge` already forwards the requeue body (with `resolution` + `expected_updated_at`) and handles the null case.
- **Backend (`routers/mobile.py`):** `MobilePropertyPatch` now accepts an optional `resolution` (`ConflictResolution{kept_mine[], took_office[]}`). When present & non-empty, `patch_property` (1) appends a human-readable line to the property notes — `"— Sync conflict resolved YYYY-MM-DD: kept <fields> (yours); took <fields> (Office)"` (visible on BOTH Office & Field Property screens) and (2) records a `property.conflict_resolved` audit-log entry `{kept_mine, took_office, via:"mobile"}`. Empty/absent resolution writes nothing extra. Optimistic-concurrency token path untouched.
- **Verification:** mobile `field_reconcile.node.test.js` 14→**15** (audit note recorded on the re-queue for kept-mine; pure adopt-Office emits none). Full `test:sketch` (…/live-status16) PASS; babel-preset-expo parse OK for fieldReconcile/sync/Property. NEW `backend/tests/test_conflict_resolution_audit.py` **1 passed** (note appended + single audit entry with kept_mine/took_office; plain patch writes nothing; empty resolution writes nothing); regressions `test_mobile_property_patch` 1 + `test_property_concurrency` 1 PASS. Backend service healthy after the router change. Files: MODIFIED `mobile/src/fieldReconcile.js`, `mobile/src/tests/field_reconcile.node.test.js`, `backend/routers/mobile.py`; NEW `backend/tests/test_conflict_resolution_audit.py`. No dependency/lockfile/migration change.
- **Limitation:** RN Field screen not device-tested (Expo can't run in-pod); the reducer, sync wiring, and backend persistence/audit are under contract + pytest.



## Diff-aware per-field conflict merge + outcome status colors (Field) (2026-06) — DONE (deterministic contracts); no git ops
Two Field UX enhancements (mobile-only; no backend change):
- **Diff-aware per-field merge:** NEW pure `fieldReconcile.mergeConflictResolution(mutation, choices)` + `sync.resolveFieldConflictMerge(client_id, choices)`. The conflict banner now shows a Mine/Office toggle per differing field (do_not_knock, DNK reason, notes, outcome) with an "Apply my choices" action. Resolution adopts the server snapshot as the base into detail + canvass caches, drops the conflicted mutation, and re-queues ONLY the fields the rep keeps ("mine") as a fresh mutation carrying the server's new `expected_updated_at` token (so it applies without re-conflicting). All-Office choices need no re-queue; the quick "Use all Office" / "Keep all mine" shortcuts remain.
- **Outcome status colors:** per-outcome color dots (`OUTCOME_COLOR`) on the visit-selection chips and in visit history so reps scan status at a glance (icon-free; no new dependency — react-native-svg is the only vector lib present).
- **Verification:** `field_reconcile.node.test.js` 13→**14** (per-field merge: keep-mine re-queued with server token, take-Office adopted, mixed + all-Office honored). Full `test:sketch` (sketch16/ack26/live-status16 + others) PASS; babel-preset-expo parse OK for Property/fieldReconcile/sync. Files: MODIFIED `mobile/src/fieldReconcile.js`, `mobile/src/sync.js`, `mobile/src/screens/Property.js`, `mobile/src/tests/field_reconcile.node.test.js`. No backend/dependency/lockfile change.
- **Limitation:** RN screen (per-field toggles + colored dots) code-reviewed + Babel-parsed, NOT device-tested (Expo can't run on a device in-pod); the merge logic is under contract.


## Outcomes caching + conflict diff preview (Field) (2026-06) — DONE (deterministic contracts); no git ops
Two Field UX enhancements (mobile-only; no backend change):
- **Outcomes caching:** NEW `cache.visitOutcomes()` read-through (`visit_outcomes` cache key) — `Property.js` renders the six visit labels instantly and keeps them correct on a cold/offline open (falls back to the durable cached list; refreshes from `GET /api/visit-outcomes` when online). Removed the ad-hoc `api.get` in the screen.
- **Conflict diff preview:** NEW pure `fieldReconcile.conflictDiff(mutation)` returns the edited fields that ACTUALLY differ between the rep's local mutation body and the authoritative server snapshot (do_not_knock, DNK reason, notes, visit outcome). The `Property.js` conflict banner now shows "Office: X · You: Y" rows so the rep chooses Use-Office / Keep-mine with full context.
- **Verification:** `field_reconcile.node.test.js` 12→**13** (conflict diff: only edited+differing fields; identical values yield no row; unedited fields hidden). Full `test:sketch` (sketch16/ack26/live-status16 + others) PASS; babel-preset-expo parse OK for Property/fieldReconcile/cache. Files: MODIFIED `mobile/src/cache.js`, `mobile/src/fieldReconcile.js`, `mobile/src/screens/Property.js`, `mobile/src/tests/field_reconcile.node.test.js`. No backend/dependency/lockfile change.
- **Limitation:** RN screen code-reviewed + Babel-parsed, NOT device-tested (Expo can't run on a device in-pod); the read-through cache and diff logic are under contract.


## Optimistic-concurrency tokens (real 409s) + Office consumes shared outcomes endpoint (2026-06) — DONE (backend pytest); no git ops
- **Server conflict tokens (real 409 → conflict banner end-to-end):** Property mutations now use `updated_at` as an optimistic-concurrency token (no schema migration). `VisitIn`/`PropertyPatch` (Office) and `MobileVisitIn`/`MobilePropertyPatch` (Field) accept optional `expected_updated_at`; shared `services.property_detail.conflict_if_stale(db, p, expected_updated_at)` raises **409** with `detail = {code:"conflict", server:<canonical PropertyDetail>}` when the token no longer matches. Wired into Office `patch_property`/`create_visit` and mobile `patch_property`/`create_visit`. Field `Property.js` sends `expected_updated_at: prop.updated_at` on DNK/visit; the queue already captures `serverValue = detail.server` on 409 → `conflictMutationForProperty` → the Use-Office/Keep-Local banner (from the previous iteration) now fires from a REAL server conflict. Token omitted → backward-compatible success.
- **Office consumes the shared outcomes endpoint:** `frontend/src/components/PropertySheet.jsx` fetches `GET /api/visit-outcomes` on open (fallback to a local list) and renders both the visit-outcome `Select` and history labels from it — Office and Field now both read the six labels from the one backend source (`visit_outcomes.py`).
- **Verification:** NEW hermetic `backend/tests/test_property_concurrency.py` **1 passed** (no-token succeeds + advances updated_at; matching-token succeeds; stale-token PATCH → 409 with authoritative `detail.server`; stale-token visit → 409; fresh-token visit created). Regressions: `test_property_parity` 1, `test_mobile_property_patch` 1, `test_field_property_live` 17, `test_mobile_api` 11, `test_mobile_salesperson_p1` 23 — all PASS. Mobile `field_reconcile.node.test.js` 12 PASS; babel-preset-expo parse OK (Property/fieldReconcile/sync). Office frontend recompiled cleanly (pre-existing warnings only). Files: MODIFIED `backend/schemas_phase2.py`, `backend/services/property_detail.py`, `backend/routers/properties.py`, `backend/routers/mobile.py`, `frontend/src/components/PropertySheet.jsx`, `mobile/src/screens/Property.js`; NEW `backend/tests/test_property_concurrency.py`. No migration, dependency, or lockfile change.
- **Limitation:** Field RN screen (token send + banner) code-reviewed + Babel-parsed, NOT device-tested (Expo can't run on a device in-pod); the 409 path, conflict-plan resolution, and Office fetch are all covered by pytest/contracts (Office verified by clean compile).


## Aliases retired + shared visit-outcomes endpoint + Property conflict resolution (2026-06) — DONE (backend pytest + deterministic contracts); no git ops
Three follow-ups delivered together (backend + Field mobile):
- **Retired temporary compat aliases:** removed `owner_name`/`owner_phone`/`existing_lead_id` from the mobile Property response — `MobilePropertyDetail` and `services.property_detail.with_field_compat_aliases` deleted; both `GET`/`PATCH /api/mobile/properties/{id}` now return the canonical `PropertyDetail` (identical to Office). Field `Property.js` reads canonical `contacts[]` (owner/renter) + `lead_id` only; `fieldReconcile` lead_create writes only `lead_id`. Backend tests updated to assert the aliases are GONE.
- **Shared visit-outcomes endpoint:** NEW `GET /api/visit-outcomes` (`routers/meta.py`, any authenticated user) returns the canonical six `{value,label}` from `visit_outcomes.py`. Field fetches it on focus (falls back to a local list offline) so Office and Field render from ONE backend source.
- **B3C-style Property conflict resolution:** `fieldReconcile.resolveConflictPlan(mutation, choice)` + `sync.conflictMutationForProperty(propertyId)` / `sync.resolveFieldConflict(client_id, choice)`. When a Property/Visit/DNK mutation is in `conflict` state, `Property.js` shows a "Sync conflict — review required" banner with **Use Office version** (drops the local mutation, adopts the server snapshot into detail + canvass caches) and **Keep my change** (re-queues the rep's exact body, re-attempts). Never deletes work without the rep's explicit choice. (Note: the backend does not currently emit 409 for Property/DNK/visit — this is the defensive client resolution path; sketches remain the live 409 source.)
- **Verification:** backend `GET /api/visit-outcomes` E2E returns the six; pytest `test_property_parity` 1 + `test_mobile_property_patch` 1 + `test_field_property_live` 17 (now assert aliases removed + parity) = 19 PASS; regressions `test_mobile_api` 11, `test_mobile_salesperson_p1` 23. Mobile `field_reconcile.node.test.js` 11→**12** (adds conflict use_server/keep_local/noop; lead_create no-alias); full `test:sketch` (sketch16/ack26/live-status16 + others) PASS; babel-preset-expo parse OK for Property/fieldReconcile/sync/cache. Files: NEW `backend/routers/meta.py`; MODIFIED `backend/routers/mobile.py`, `schemas_phase2.py`, `services/property_detail.py`, `server.py`, `tests/test_property_parity.py`, `tests/test_field_property_live.py`, `mobile/src/{fieldReconcile,sync,cache,screens/Property}.js`, `mobile/src/tests/field_reconcile.node.test.js`. No dependency/lockfile change.
- **Limitation:** RN Field screen (outcomes fetch + conflict banner) was code-reviewed + Babel-parsed but NOT device-tested (Expo cannot run on a device in this pod); reducers/endpoint/gating are under contract.


## Property & Map Cache Synchronization — Field reconciliation after acknowledgement (2026-06) — DONE (deterministic contracts); no git ops
Root synchronization issue: a successful Field mutation left PostgreSQL, the Property-detail cache and the Map/canvass Property cache showing DIFFERENT states — optimistic local values were never reconciled to the authoritative server state, and canvass caches weren't touched at all (Map needed an app restart to converge).
- **Pure reducers (`mobile/src/fieldReconcile.js`, new, CommonJS/testable):** `reconcilePropertyDetail(kind, serverValue, cur)` (property_patch → full canonical replace; visit → replace optimistic `pending-*` placeholder with authoritative visit + set last_outcome/last_visited_at + do_not_knock when applicable; lead_create → set lead_id/existing_lead_id); `reconcileCanvassFeatures(kind, serverValue, propertyId, cur)` (patch ONLY the matching GeoJSON feature: do_not_knock, owner_occupied, last_outcome, last_visited_at, has_lead); `optimisticCanvassPatch`; `propertyIdForMutation` (serverValue → path → body).
- **Acknowledgement reconciliation (`sync.js::_reconcileFieldAcks`, called after `_reconcileSketchAcks` in runSync):** for each SYNCED visit/property_patch/lead_create row only, applies authoritative server state into `property:{id}` and every cached `section:*:props` list (via new `storage.listCacheNames(prefix)` + `mutateCache`). Pending/failed/conflict + other kinds are skipped (no data loss). Generation-guarded writeback (`saveMutationIfCurrent`) + queue/idempotency/retry/conflict/scope isolation all preserved and untouched.
- **Optimistic updates (`Property.js` + `cache.patchCanvassFeature`):** visit and DNK on/off immediately patch the local Property detail AND all canvass feature caches so the screen and Map reflect the pending change before Office acknowledges; the authoritative reducer overwrites on ack.
- **Property detail refresh:** on focus, `Property.js` uses the existing read-through `cache.property(id)` — fetches canonical detail + refreshes the saved cache when Office is reachable, falls back to the saved copy + `stale` indicator when offline (no refresh loop; load only on focus).
- **Lead reconciliation:** an acknowledged offline lead sets Property `lead_id` (screen flips Create → Open lead on next focus) and canvass `has_lead=true`. Backend idempotency/duplicate prevention unchanged (no backend change this iteration).
- **Verification (deterministic Node contracts):** NEW `field_reconcile.node.test.js` **11** (optimistic visit; authoritative visit ack; optimistic+authoritative DNK ON; optimistic+authoritative DNK OFF; property cache replace; canvass patch isolation; stale/offline no-op; unrelated pending intact; reconnect convergence; lead lead_id+has_lead; propertyIdForMutation). Regressions green: mobile `test:sketch` (sketch16/ack26/live-status16 + others) + `test:reconcile` 11 + measurement_cache/transport/photo 6/2/2; babel-preset-expo parse OK for fieldReconcile/sync/storage/cache/Property. Backend unchanged, re-ran to confirm: mobile_api 11, mobile_salesperson_p1 23, canvass_sections 9, relay 15, property_parity 1, mobile_property_patch 1 — all PASS. Files: NEW `mobile/src/fieldReconcile.js`, `mobile/src/tests/field_reconcile.node.test.js`; MODIFIED `mobile/src/sync.js`, `storage.js`, `cache.js`, `screens/Property.js`, `package.json` (test script only), `.github/workflows/roof-takeoff-contract.yml`. No `mobile/yarn.lock` (stray auto-gen removed); no dependency added.
- **Limitation:** mobile pure-Node/RN logic — the RN screen wiring was code-reviewed + Babel-parsed but NOT device-tested (Expo cannot run on a device in this pod); reducers + storage enumeration + gating are fully under contract.


## Field Property Screen Parity — canonical info + full visit workflow + DNK on/off (2026-06) — DONE (testing_agent verified); no git ops
Field Property screen now exposes the same core home info and canvassing actions as Office, powered by the canonical backend contract from the previous iteration.
- **Canonical Field display (`mobile/src/screens/Property.js` rewritten):** address; property details (type, bedrooms, bathrooms, square_footage, year_built, coordinates); Owner/Renter from `contacts[]` (name, contact_type, occupancy owned/rented/unknown, mailing address, phone, email); Do Not Knock status + reason; visit history with friendly outcome labels; property photos (existing PhotoSection); lead relationship — Open existing lead when `lead_id`, else Create lead. Inspection workflow preserved. Reads canonical fields with temporary alias fallback.
- **Full canonical visit workflow:** all six outcomes (No answer / Not interested / Interested / Callback requested / Appointment set / Do Not Knock) + optional Notes + explicit Save; queues `POST /mobile/visits` with notes. Replaced the old independent 4-item list.
- **DNK on/off:** NEW authorized `PATCH /api/mobile/properties/{id}` (`MobilePropertyDetail` response) — sets do_not_knock/reason/notes; `assert_property_access` enforces property-level authz (sales scope; management broad). Same column-set behavior as Office (no divergent DNK rule). Field toggles ON/OFF via `queueMutation(kind:"property_patch", method:"patch")`.
- **Offline:** uses the existing durable mutation queue; visit (with notes) and DNK changes are queued and reflected LOCALLY immediately via optimistic `setProp` + `patchCachedDetail` (no sync-engine redesign this iteration).
- **Wire parity fix (from testing_agent iteration_53):** mobile detail now returns `MobilePropertyDetail(PropertyDetail + owner_name/owner_phone/existing_lead_id)` so Office and Field emit BYTE-IDENTICAL JSON timestamps (was Pydantic `Z` vs raw `+00:00`).
- **Verification (testing_agent iteration_54: 17/17 live + 2/2 hermetic PASS, no issues, retest_needed=false):** DNK off→on / on→off + notes for authorized caller; unauthorized sales 403 on GET+PATCH; all 6 outcomes accepted + invalid 422 on mobile AND office visit endpoints; canonical parity incl. byte-identical timestamps; lead_id null when only archived leads. Regressions (serial `-n0`): mobile_api 11, mobile_salesperson_p1 23, canvass_sections 9, property_occupancy 3, property_dedup 6 — all PASS. Babel parse of Property.js OK. Files: MODIFIED `mobile/src/screens/Property.js`, `backend/routers/mobile.py`, `backend/schemas_phase2.py`; NEW `backend/tests/test_mobile_property_patch.py` (+ testing_agent's `test_field_property_live.py`).
- **Limitation:** React Native Field UI was code-reviewed + Babel-parsed but NOT device-tested (Expo cannot run on a device in this pod); Field still carries temporary compat aliases and a local outcome list; deeper offline cache convergence deferred to next iteration.


## Unify Office & Field Property/Home Data — canonical Property detail + visit outcomes + Sales IDOR hardening (2026-06) — DONE LOCALLY; no git ops
Backend-only iteration (no Field UI / offline redesign). Root cause: Office `GET /api/properties/{id}` and Field `GET /api/mobile/properties/{id}` independently hand-built DIFFERENT Property representations (Office = full `PropertyDetail` with contacts[]/`lead_id`; Field = flattened dict with `owner_name`/`owner_phone`/`existing_lead_id` and many omitted fields); visit outcomes were hard-coded twice (Office 6, Field 4 — missing callback/appointment) with NO backend validation; and Office `/api/properties/{id}` GET/PATCH/visits/convert-to-lead accepted the Sales role WITHOUT property-level authz (salesperson IDOR by UUID).
- **Canonical Property detail:** NEW `services/property_detail.py::build_property_detail(db, p)` is the single source of truth (all attributes + contacts[] + visits[] + `lead_id` + location_diagnostics + created_at/updated_at). BOTH `routers/properties.py::get_property` (→ `PropertyDetail`) and `routers/mobile.py::get_property` now build from it. `lead_id` = most-recent NON-archived lead (archived-only → null). Added `updated_at` to `PropertyDetail` schema.
- **Field compat aliases (temporary):** mobile response adds `owner_name`/`owner_phone`/`existing_lead_id` via `with_field_compat_aliases()`, derived DIRECTLY from the canonical detail (no separate queries). Marked temporary; removed once Field UI migrates to contacts[]/lead_id.
- **Canonical visit outcomes:** NEW `visit_outcomes.py` (`no_answer/not_interested/interested/callback/appointment/do_not_knock` + labels + `validate_outcome`). Validated via Pydantic `field_validator` on both `VisitIn` (Office) and `MobileVisitIn` (Field) → unsupported values rejected 422. Office frontend already lists the 6; Field UI list migration deferred to next iteration.
- **Authorization hardening:** Office `get_property`/`patch_property`/`create_visit`/`convert_to_lead` now call `mobile_authz.assert_property_access` (Sales limited to canvass/lead/job scope; management broad). Closes the Sales direct-UUID IDOR without exposing an unrestricted endpoint to Field.
- **Verification:** NEW hermetic `tests/test_property_parity.py` (1 scenario, ~30 asserts): endpoint parity on a richly-seeded property, all attributes, non-archived `lead_id` selection (+ archived-newer must not win, archived-only→null), compat aliases match canonical, all 6 outcomes valid + invalid rejected on both schemas, authorized rep OK + unauthorized 403 on BOTH mobile and Office routes. Regressions: `test_mobile_salesperson_p1` 23, `test_mobile_api` 11, `test_canvass_sections` 9, `test_measurement_sketch_survival`+`clone`+`test_property_occupancy`+`dedup`+`parity` 12 — ALL PASS (`-n0`). E2E curl: invalid outcome→422, callback/appointment→201, Office detail returns full canonical keys incl. `updated_at`/`lead_id`. Files: NEW `backend/visit_outcomes.py`, `backend/services/property_detail.py`, `backend/tests/test_property_parity.py`; MODIFIED `backend/schemas_phase2.py`, `backend/routers/properties.py`, `backend/routers/mobile.py`. Field UI + offline/cache sync migration NOT started (next iteration).


## Task 6 Phase B3B2 CORRECTION — monotonic CAS metadata + latest-wins status refresh (2026-06) — DONE LOCALLY; no git ops
Closed the out-of-order async refresh race where overlapping `onSyncChange()` refreshes could finish in the wrong order — either a stale refresh replacing newer CAS base metadata, or the screen flickering `Synced to Office` → `Waiting to sync`.
- **Version-guarded `adoptServerVersion` (controller):** now rejects a stale metadata pair entirely — incoming version < current → ignore version AND base; incoming > current → adopt version + matching base; incoming == current → only FILL a missing base (never replace a known one). Still never touches working geometry, edit generation, history or selection.
- **Latest-wins refresh (wiring + screen):** new `WIRE.nextRefreshSeq(state)` + `WIRE.applySketchRefresh({seq, state, editor, mutation, draft, running, setStatus})`. Each `refreshSync()` claims a monotonically increasing sequence before its async durable reads; on completion it applies CAS metadata, acknowledged generation and screen status ONLY if it is still the newest (`seq === state.seq`), otherwise the whole stale result is discarded. Acknowledged generation is also kept via `Math.max`. Screen refactored to a single `syncStateRef = {seq, acked, localSave}`; no polling/timer added.
- **Critical example proven:** B pending → old refresh reads pending → B succeeds → new refresh reads synced → new completes first (`Synced to Office`, editor v7) → old completes after and is DISCARDED → final state stays `Synced to Office` / v7 (never reverts, CAS/acked not regressed).
- **Verification:** `roof_sketch_live_status.node.test.js` 13→**16** (adds: v7/S7 then stale v5/S5 stays v7/S7 + equal-version base fill/no-replace + working state untouched; latest-wins discards a late stale pending refresh for status/CAS/acked). Full mobile `test:sketch` (…/live-status16) + `test:measurements` + `test:transport` + photo 6/2/2 PASS; babel-preset-expo parse OK for controller/wiring/screen. Files: MODIFIED `mobile/src/roofSketchFieldController.js`, `roofSketchFieldWiring.js`, `screens/RoofSketch.js`, `tests/roof_sketch_live_status.node.test.js`. Mobile-only; no backend/web surface; no dependency; no `mobile/yarn.lock`. B3C/B3D/Phase C/status-chip cosmetics NOT started; no backend CAS change.


## Task 6 Phase B3B2 — truthful live Field sketch sync status + open-editor CAS adoption (2026-06) — DONE LOCALLY; no git ops
Made the open Field Roof Sketch screen reflect its authoritative, STRUCTURE-SPECIFIC sync state while the rep works, and let the open editor adopt newly acknowledged CAS metadata without disturbing the rep's work. Uses only the existing `onSyncChange()` events (no polling/timer, no new sync engine).
- **Structure-specific status (never global queue):** new `sync.currentSketchMutation(rev, struct)` reads ONLY the deterministic `measurement-sketch-update:<rev>:<struct>` row; `sync.isSyncing()` exposes the active-run flag. Pure `WIRE.fieldSketchSyncStatus({localSave, mutation, running, currentGeneration, acknowledgedGeneration})` returns exactly one of: `Saving on device…` / `Saved on device` / `Waiting to sync` / `Synchronizing…` / `Synced to Office` / `Conflict — review required` / `Sync issue — retry needed`. Device-durability wins first; then this structure's mutation: conflict→review, durable failed→`Sync issue — retry needed` (NOT "Waiting to sync"), pending→`Synchronizing…` if running else `Waiting to sync`; `Synced to Office` ONLY when the CURRENT committed generation is the acknowledged one (an older-gen ack with newer local work is never Synced). A photo/another structure can't change this sketch's status.
- **Open-editor CAS adoption:** new controller `adoptServerVersion({documentVersion, baseServerDocument})` — monotonic version raise + base update, NEVER touches working geometry, `editGeneration`, undo/redo history or selection (`documentVersion`/`baseServerDocument` made mutable; getters added).
- **Screen wiring (`RoofSketch.js`):** subscribes to `onSyncChange` (start/end toggles `running`), on each event re-reads this structure's mutation + durable draft, calls `adoptServerVersion` (from the B3B1-advanced durable draft, else the synced `serverValue`), tracks acknowledged generation, and sets the combined status. Initial label is source-aware: fresh Office load→`Synced to Office`, cache→`Offline/cached sketch`, brand-new→`New sketch`; an untouched cached/new sketch is NOT relabelled by an unrelated sync event. Retry button now also covers `Sync issue — retry needed` (re-persist + `syncNow`).
- **Critical example proven (controller+status):** server v5 → Edit A → newer Edit B → A-ack v6 (B preserved, editor adopts v6, B's document/generation unchanged, status `Waiting to sync`/`Synchronizing…`, NOT Synced) → B-ack v7 (row synced at B's generation → `Synced to Office`, editor now uses v7).
- **Verification:** NEW `roof_sketch_live_status.node.test.js` **13** (all 6→7 status rules incl. new failure state, device precedence, structure isolation via the real id fn, adopt without touching working state + monotonic, full A→B→A-ack→B-ack). Full mobile `test:sketch` (…/ack26/**live-status13**) + `test:measurements` + `test:transport` + photo 6/2/2 PASS; babel-preset-expo parse OK for controller/wiring/sync/screen. Files: MODIFIED `mobile/src/roofSketchFieldController.js`, `roofSketchFieldWiring.js`, `sync.js`, `screens/RoofSketch.js`, `package.json` (test script only — no dependency), `.github/workflows/roof-takeoff-contract.yml`; NEW `mobile/src/tests/roof_sketch_live_status.node.test.js`. No `mobile/yarn.lock` (stray auto-gen removed). Mobile-only; no backend/web surface. B3C (conflict-resolution UI: Use Server/Keep Local, Base/Local/Office panel), B3D (live locking, AppState/background), Phase C NOT started.


## Task 6 Phase B3B1 DATA CONSISTENCY — CAS version and base document stay together (2026-06) — DONE LOCALLY; no git ops
Fixed a reverse-order consistency gap: a late local draft was correctly floored v5→v6 but its `base_server_document` could remain the stale v5 document, showing the wrong Base in future conflict review.
- **Shared `reconcileDraftWrite` now aligns the base:** gained an optional 4th arg `knownServer` = the authoritative cached server sketch `{document_version, document}`. When the cached server (or an existing durable draft) raises the CAS version above incoming's own base, the matching authoritative server DOCUMENT becomes `base_server_document` (picked as the base of the highest-version candidate among incoming/existing/cachedServer). Never fabricates a base (only adopts a real document); never regresses a newer existing/incoming base; generation protection unchanged. The local sketch document is NOT replaced.
- **Wired:** `storage.saveSketchDraftIfCurrent` passes the already-read cached `server` value into `reconcileDraftWrite`. Opposite ordering (B first, then ack A) already advanced the base via `applySketchAck`'s superseded path (unchanged).
- **Required example proven:** ack v6 (cached S6) → late B(v5/base S5) ⇒ durable B = {local doc B, edit_generation B, document_version 6, base_server_document S6}. Restart restores BOTH v6 and S6.
- **Verification:** `roof_sketch_ack.node.test.js` 20→**26** (adds: forward ordering B(v6/S6) with local doc+gen unchanged; restart restores v6+S6; opposite ordering B(v6/S6); existing newer base S7 not regressed by older cached S6; no base fabricated when none available; generation protection intact). Full mobile `test:sketch` (…/ack**26**) + `test:measurements` + `test:transport` + photo 6/2/2 PASS; babel-preset-expo parse OK. Files: MODIFIED `mobile/src/roofSketchAck.js` (`reconcileDraftWrite` base alignment), `mobile/src/storage.js` (pass `server`), `tests/roof_sketch_ack.node.test.js`. Mobile-only; no backend/web surface; no new dependency. B3B2/B3C/B3D/Phase C NOT started.


## Task 6 Phase B3B1 FINAL CORRECTION — late draft write can never regress CAS (2026-06) — DONE LOCALLY; no git ops
Closed the last reverse-order race: an Office ack establishes v6, then a later local draft write created with a stale base (v5) could still regress the durable draft because `saveSketchDraftStrict` did a blind serialized write.
- **CAS-monotonic strict draft write:** new `storage.saveSketchDraftIfCurrent(draftKey, detailKey, incoming)` runs the read-modify-write in ONE `_serialize` critical section: reads the current draft AND the cached authoritative server sketch, computes `knownServerVersion = max(existing draft base, cached server version)`, then applies the shared `reconcileDraftWrite(existing, incoming, knownServerVersion)` rule — rejects an older `edit_generation` (no-op, not an error), allows a newer generation but floors its `document_version` to the highest known server version. `cache.saveSketchDraftStrict` now routes through it (storage errors still PROPAGATE for the durability contract; keys passed in so storage stays generic).
- **Required example proven:** A(v5) → Office accepts A=v6 → ack completes (A draft retired) → late B write carrying v5 ⇒ durable B = {edit_generation:B, document:B, document_version:6} (never 5). Restart: editor resolves from the durable B draft, CAS version = 6, next staged mutation uses `expected_version:6`. Opposite ordering (B first, ack A second) keeps B and advances 5→6 (via existing `applySketchAck` superseded path).
- **Verification:** `roof_sketch_ack.node.test.js` 16→**20** (adds: late-B-after-ack floored to v6; restart retains v6 + staging uses 6; opposite ordering keeps B at v6; late older generation cannot overwrite/regress). Full mobile `test:sketch` (…/ack**20**) + `test:measurements` + `test:transport` + photo 6/2/2 PASS; babel-preset-expo parse OK. Files: MODIFIED `mobile/src/storage.js` (`saveSketchDraftIfCurrent` + `reconcileDraftWrite` import), `mobile/src/cache.js` (`saveSketchDraftStrict` rewire), `tests/roof_sketch_ack.node.test.js`. Mobile-only; no backend/web surface; no new dependency. B3B2/B3C/B3D/Phase C NOT started.


## Task 6 Phase B3B1 CORRECTION — atomic acknowledgement reconciliation (2026-06) — DONE LOCALLY; no git ops
Made the successful-acknowledgement reconciliation ATOMIC against a concurrent newer local edit (C), fixing three defects in the base B3B1 `_reconcileSketchAcks`.
- **Same serialized draft boundary (user adj. 1):** new `storage.putCacheSerialized` + `storage.mutateCache` run inside the existing `_serialize` critical section; `cache.saveSketchDraftStrict`/`clearSketchDraft` now use `putCacheSerialized`, so the editor's draft write (generation C) and the ack read/retire are MUTUALLY serialized on the same scoped draft key. `mutateCache(draftKey, fn)` decides retire/preserve against the FRESHLY re-read draft → C is never deleted/clobbered, only the exact acked generation retires.
- **Durable, gen-safe expected_version floor (user adj. 2):** new `storage.floorPendingSketchExpectedVersion(clientId, serverVersion)` operates on the LIVE stored row inside `_serialize` (pure planner `roofSketchAck.planExpectedVersionFloor`): raises `body.expected_version = max(current, server)` while preserving the row's `document`, `local_edit_generation` and `mutation_generation`; never resurrects a missing row; scoped to the account. Replaces the stale load→`saveMutation` rebase (closes B→C supersession with no read/write retry loop).
- **Raw cache shape:** the acknowledged sketch is now cached RAW (`putCache(detailKey, serverValue)`) — no `{data,stale,cachedAt}` read-through envelope (was double-wrapping the slot).
- **Shared CAS floor wired cross-module:** `roofSketchSyncCoordinator` now reads/writes the module-scope `roofSketchCasFloor`; a late ack in `sync.js` calls `noteVersion`, so a freshly opened coordinator (empty own floor) is still floored (in-memory live-staging convenience; DURABLE storage floor above remains authoritative across restart).
- **Verification:** `roof_sketch_ack.node.test.js` 10→**16** (adds: newer C preserved+advanced not deleted; matched retires; cleared slot not resurrected; durable floor preserves document+both generations; monotonic/missing/synced/already-floored no-op; cross-module reverse-race floors a fresh coordinator). Full mobile `test:sketch` (core26/topo31/edge10/cache15/queue-race25+11+8/view13/editor44/live-wiring36/sync16/**ack16**) + `test:measurements` + `test:transport` PASS; babel-preset-expo parse OK for storage/sync/cache/coordinator/ack/casFloor. Files: MODIFIED `mobile/src/{storage,sync,cache,roofSketchAck,roofSketchSyncCoordinator}.js`, `tests/roof_sketch_ack.node.test.js`; NEW (already present) `mobile/src/roofSketchCasFloor.js`. No new dependency. Change is mobile-only (no backend/web-frontend surface). B3B2/B3C/B3D/Phase C NOT started.


## Task 6 Phase B3B1 — safe server acknowledgement + CAS rebase (2026-06) — DONE LOCALLY; no git ops
Generation-safe processing of successful sketch acknowledgements — advances the authoritative CAS version without ever deleting/overwriting newer local work or regressing the version.
- **New pure `mobile/src/roofSketchAck.js`:** `applySketchAck({draft, ackGeneration, serverValue})` → Case 1 (draft gen == ack) retires that exact draft + caches the Office sketch; Case 2 (draft gen > ack, newer B) preserves B's document + generation, advances ONLY B's base/`document_version` to the server version, requeues B's `expected_version`, leaves B pending (never resurrects A). Plus `guardVersionFloor` + `reconcileDraftWrite` (monotonic generation + CAS floor — a late older write can't clobber newer, and version never regresses).
- **Coordinator reverse-race guard:** `createSketchSyncCoordinator` gained `noteServerVersion(rev,struct,v)` + a per-structure floor so `stage()` can never queue an `expected_version` below a known server version (B staged with stale v5 after ack→6 is floored to 6).
- **Wired into `sync.js`:** after `processQueue`/`saveMutationIfCurrent`, `_reconcileSketchAcks(processed)` applies the decision for each synced `measurement_sketch_update` with `serverValue` (caches server detail, retires or advances the draft, and bumps the still-pending B row's `expected_version`). Superseded A's SYNCED writeback is already a no-op via existing generation supersession → B stays pending for the existing rerun.
- **Boundary (B3B2/B3C NOT started):** no 409 conflict UI, no Use-Server/Keep-Local, no live lock, no AppState/background, no Phase C, no graph merge.
- **Verification:** NEW `roof_sketch_ack.node.test.js` **10** (matched retire+cache; Save(A)+Edit(B)→A-ack preserves B/advances 5→6/keeps pending; A can't overwrite/resurrect B; reverse race B-after-ack floored 5→6; monotonic+floor draft write; B succeeds v7 retires; House/Garage independent; full release example A5→B→A6→B6→B7 zero loss). Full mobile test:sketch (…/sync16/**ack10**) + measurements + transport PASS; photo/queue/cache PASS; Expo parse OK (incl. sync.js); CI push+pull_request include ack module + test. No new dependency; `mobile/package-lock.json` unchanged; no `mobile/yarn.lock`.
- **Files:** NEW `mobile/src/roofSketchAck.js`, `mobile/src/tests/roof_sketch_ack.node.test.js`; MODIFIED `mobile/src/sync.js`, `roofSketchSyncCoordinator.js`, `package.json`, `.github/workflows/roof-takeoff-contract.yml`.


## Task 6 Phase B3A correction — stage the EXACT committed/durable CAS state (2026-06) — DONE LOCALLY; no git ops
Fixed authoritative staging that read the visual document instead of the controller's committed CAS state.
- **Controller getters:** `documentVersion` (CAS token, from initial — not the sketch JSON), `authoritativeSnapshot()` = `{document: history.present (COMMITTED, never a preview), documentVersion, editMode, editGeneration}`, `isGenerationDurable(gen)` = `persistError===null && lastPersistedGeneration>=gen`.
- **Shared adapter `WIRE.stageFromController(editor, coordinator, {revisionId, structureId})`** (used by BOTH `RoofSketch.js` and contracts): captures the authoritative snapshot, drains persistence, and stages ONLY if that exact captured generation is durable — so Save(A)+Edit(B) can't stage B until B itself is durable; body `expected_version` comes from the controller's `documentVersion` (7→7, fresh→0), not `editor.document.document_version`.
- **`RoofSketch.js`:** `stageNow()` now calls `WIRE.stageFromController` (no reads of mutable visual state).
- **Verification:** B3A sync-staging grew 11→**16** (adds: version-7→expected_version:7, fresh→0, autosave-during-drag stages committed doc not preview, non-durable B not staged, B stages once durable — all via the real controller snapshot logic). Full mobile test:sketch (editor44/live-wiring36/sync**16**/…) + measurements + transport PASS; photo 6/2/2 + queue race + sketch_cache PASS; Expo parse OK. Only `roofSketchFieldController.js`, `roofSketchFieldWiring.js`, `screens/RoofSketch.js`, `tests/roof_sketch_sync_stage.node.test.js` changed; shared/Office untouched; no new dependency; `mobile/package-lock.json` unchanged; no `mobile/yarn.lock`.
- **Boundary:** B3B+ NOT started (no ack/draft-retirement, no CAS rebase after success, no 409 UI, no live lock, no Phase C).


## Task 6 Phase B3A — connect Field Roof Sketch to the existing sync queue (2026-06) — DONE LOCALLY; no git ops
Staged committed Field sketch edits into the EXISTING durable mutation queue (no new sync/retry engine). Reuses the deterministic identity `measurement-sketch-update:<rev>:<struct>`, `PUT /api/mobile/measurements/{rev}/sketches/{struct}`, and `queueMutation()`.
- **New `mobile/src/roofSketchSyncCoordinator.js`** (`createSketchSyncCoordinator`): requires local durability first, deep-clones + **freezes** the committed document snapshot, dedupes the same `edit_generation`, builds the shared `sketchUpdateMutation`, and calls the existing `queueMutation` (coalesces by shared clientId → newest generation wins). `local_edit_generation` is queue-only metadata, never in the request body.
- **`queue.js`:** `makeMutation` now carries `local_edit_generation` (metadata, not body); `processMutation` retains the full response as `serverValue` on HTTP 200/201 (for B3B). Body still `{schema_version, edit_mode, document, expected_version}` — no edit_generation.
- **`RoofSketch.js`:** added a **Save Sketch** action + debounced (~800ms) auto-stage on committed edits only (not previews/pan/zoom/selection); staging goes through `stageNow()` which requires `editor.flush().ok` before queueing.
- **B3A boundary (intentionally deferred to B3B):** local draft is NOT cleared on server success; editor `document_version` is NOT rebased; no 409/CAS/ack-retirement/live-lock/AppState work.
- **Verification:** NEW `roof_sketch_sync_stage.node.test.js` **11** (identity/version/mode capture, no edit_generation in body, local_edit_generation metadata, frozen snapshot, durability-first, dedupe, gen-B-supersedes-A, structure independence, offline pending, HTTP200 serverValue retained, draft NOT cleared). Full mobile test:sketch (editor44/live-wiring36/**sync11**/cache15/queue-race+clean-ts) + measurements + transport PASS; photo 6/2/2 PASS; shared 26/31/10/128; Office commands18/delegation22/topology63 PASS; Expo parse OK; CI push+pull_request paths include coordinator + new test. No new dependency; `mobile/package-lock.json` unchanged; no `mobile/yarn.lock`.
- **Files:** NEW `mobile/src/roofSketchSyncCoordinator.js`, `mobile/src/tests/roof_sketch_sync_stage.node.test.js`; MODIFIED `mobile/src/queue.js`, `screens/RoofSketch.js`, `package.json`, `.github/workflows/roof-takeoff-contract.yml`.
- **Status:** B3A COMPLETE LOCALLY; B3B NOT started.


## Task 6 Phase B2A FINAL closure — truthful pending status + permanent CI triggers (2026-06) — DONE LOCALLY; no git ops
- **Truthful pending save status:** added pure `WIRE.localSaveStatus(result)` (error/!ok→"Could not save on device"; ok&&pending→"Saving on device…"; ok&&!pending→"Saved on device") and made `RoofSketch.js` `settle()` + `retrySave()` BOTH use it (no more mapping every `!ok` to failure, and never "Saved" while a newer generation drains). Updated the controller `flush()` comment to document `ok`=no-error, `pending`=still-draining.
- **CI path triggers:** added all 10 Field runtime modules (App.js, roofSketchFieldController/Wiring/View, screens/RoofSketch, components/RoofSketchCanvas+SketchInspector, tests roof_sketch_editor/view/live_wiring) to BOTH `on.push.paths` and `on.pull_request.paths` (existing paths preserved; mobile-contract job + `test:sketch` chain unchanged). YAML validated.
- **Contracts:** live-wiring grew 31→**36** — Save(A)+Edit(B) now also asserts `resA.pending===true` + `localSaveStatus(resA)==="Saving on device…"`, `resB.pending===false` + `"Saved on device"`, and failure→"Could not save on device".
- **Verification:** mobile test:sketch (…/viewport13/editor44/live-wiring36), test:measurements, test:transport PASS; photo 6/2/2 + queue race + sketch_cache PASS; Expo parse 9/9; push+pull_request paths include all Field modules (0 missing). No new dependency; `mobile/package-lock.json` unchanged; no `mobile/yarn.lock`.
- **Files:** MODIFIED `.github/workflows/roof-takeoff-contract.yml`, `mobile/src/roofSketchFieldWiring.js`, `roofSketchFieldController.js`, `screens/RoofSketch.js`, `tests/roof_sketch_live_wiring.node.test.js`.
- **Status:** B2A COMPLETE LOCALLY — awaiting published exact-SHA verification.


## Task 6 Phase B2A — 2nd correction (4 live-state defects) (2026-06) — FIXED & CONTRACT-COVERED; no git ops
Independent review found 4 additional live-state defects; all fixed with contracts that actually assert the corrected behavior.
- **1. Combined pinch+pan focal continuity:** rewrote `applyTwoTouchView` so the model point under the ORIGINAL midpoint lands under the NEW midpoint at the new scale (`ns=clamp(scale*ratio)`, `t=nowMid - modelUnderPrevMid*ns`). Contract now verifies `modelToScreen(modelUnderPrev, result)===nowMid` (not just `scale===2`).
- **2. Drag preview survival:** a second finger during a vertex/penetration drag, and `onPanResponderTerminate` (interrupted gesture), now `restore()` the uncommitted preview and clear the drag — no moved-but-unsaved geometry can leak into a later commit. Contract: preview→restore leaves committed doc identity, no generation bump, zero durable writes.
- **3. Inspector cross-object state bleed:** `EdgeBody`/`FacetBody`/`VertexBody`/`PenBody` are now keyed by the selected id (`edge-${id}` etc.), so `confirmText`/`calibText`/`joinPending`/label state resets per object (no wrong-object edit path).
- **4. False "Could not save on device":** `flush().ok` now reflects DURABILITY/error only (`persistError===null`) plus a separate `pending` flag; a newer generation still draining is no longer a failure. Contract: Save(A)+Edit(B) where A's flush resolves while B pending → `ok:true, error:null`.
- **Verification:** live-wiring suite grew 28→**31**; mobile test:sketch (core26/topo31/edge10/cache15/queue11+8/viewport13/editor44/live-wiring31) + test:measurements + test:transport PASS; shared 26/31/10/128; photo+queue+cache PASS; Expo parse 9/9. No Office/frontend source touched this pass. Package: no new dependency; `mobile/package-lock.json` unchanged; no `mobile/yarn.lock`.
- **Files:** MODIFIED `mobile/src/roofSketchFieldWiring.js`, `roofSketchFieldController.js`, `components/RoofSketchCanvas.js`, `components/SketchInspector.js`, `tests/roof_sketch_live_wiring.node.test.js`.


## Task 6 Phase B2A FINAL — Field live-wiring & data-integrity closure (2026-06) — COMPLETE & LOCALLY GREEN; no git ops
Fixed the 15 integration defects found in the B2A React Native wiring (architecture preserved; not a rewrite). Extracted pure adapters in `mobile/src/roofSketchFieldWiring.js` that BOTH the screen/canvas and contracts call, so tests exercise real integration paths.
- **Load (§1):** screen now resolves the read-through cache envelope `{data,stale,cachedAt,error}` via `WIRE.resolveFieldSketchLoad` (server=`sketchResult.data`), retaining stale/cachedAt/error for status. **Identity (§2):** `WIRE.makeFieldEditorArgs` maps `revision_id→revisionId`, `structure_id→structureId` (controller naming unchanged). **Facet label data-loss (§3):** removed `getDocSafe()`; `FacetBody` receives the real `doc` and uses `onCommit((d)=>RS.setFacetLabel(d,id,label))`. **Manual polygon (§4)/connected facet (§5,§6):** canvas emits parent-visible `manual_build`/`facet_build` state; screen renders Create Polygon/Create Facet + Cancel; finalize goes through `WIRE.commitManualCreate`/`commitFacetCreate` which reject via the `validateMutation` gate (open loop / duplicate / non-positive) and preserve the original doc; an explicit `resetToken` clears transient build/draw state on create/cancel/tool/mode change.
- **Touch (§7,§8,§9):** pointer-up uses the SYNCHRONOUS `gesture.snapCandidate` (`WIRE.pickReleaseCandidate`), never React state; tap-vs-drag uses an 8px screen threshold (`WIRE.movedBeyondThreshold`) so a tap selects without any mutation/history/generation/persist; read-only now allows Select+Inspect+Pan (mutations disabled). **Two-finger (§10):** `WIRE.applyTwoTouchView` pans by midpoint delta + zooms by distance ratio (constant separation = pure pan). **Errors (§11):** canvas emits reason codes; screen `humanReason` owns copy. **Join (§12):** `WIRE.attemptJoin` surfaces `needsType` for classified conflicts → inspector shows result-type chips; other failures show a reason.
- **Durability (§13,§14,§15):** added `saveSketchDraftStrict` (propagates storage errors) used by the screen; controller records `persistError`, keeps the in-memory doc, doesn't poison the serialized chain, exposes truthful `flush()→{ok,...}` + `retry()`. Status is honest: "Saving on device…" → "Saved on device" or "Could not save on device" + Retry. Network boundary unchanged (no PUT/ack/409 — B3).
- **Files:** NEW `mobile/src/roofSketchFieldWiring.js`, `mobile/src/tests/roof_sketch_live_wiring.node.test.js`; MODIFIED `mobile/src/cache.js`, `roofSketchFieldController.js`, `components/RoofSketchCanvas.js`, `components/SketchInspector.js`, `screens/RoofSketch.js`, `package.json`, `.github/workflows/roof-takeoff-contract.yml`.
- **Verification (all Node contracts + parse green; device walkthrough NOT runnable in-pod):** Field editor **44** + viewport **13** + NEW live-wiring **28**; mobile test:sketch/measurements/transport PASS; shared 26/31/10/128; Office 9-suite (18/18/19/29/24/39/36/63/22) + `CI=false yarn build` PASS; photo 6/2/2 + queue race + sketch_cache PASS; Expo babel parse 9/9. Package: no new dependency; `mobile/package-lock.json` unchanged; NO `mobile/yarn.lock` (`frontend/yarn.lock` change is from the earlier react-router fix).
- **Status:** Plan 1 Task 6 NOT COMPLETE. B1A COMPLETE, B1B COMPLETE, **B2A COMPLETE**. Remaining: B3 authoritative Field save/conflict/live read-only hardening; Phase C measurement mapping/proposal reconciliation.


## Task 6 Phase B2A — Field Roof Sketch live UI + touch editor + local draft (2026-06) — COMPLETE & LOCALLY GREEN; no git ops
Built the first real Field/Mobile Roof Sketch UI, consuming the authoritative `@roofspan/roof-sketch-core` directly (zero mobile geometry/topology/history algorithms). Measurements → persisted Structure → **Sketch Roof** → RoofSketch screen → RN-SVG touch editor. B2A persists to the LOCAL device draft only (no authoritative PUT / no ack-clear / no 409 — those are B3).
- **New files:** `mobile/src/roofSketchFieldController.js` (pure controller: local-draft-authoritative load resolution, ONE commit path + ONE preview path, edit-generation bookkeeping, serialized local-draft write chain — persistence injected), `mobile/src/roofSketchView.js` (pure viewport math: model↔screen, zoomAround focal, pan, clamp, midpoint/distance, fitToViewport — never mutates the doc), `mobile/src/components/RoofSketchCanvas.js` (RN + react-native-svg: tap/drag/pan/pinch via PanResponder, live snap markers green/cyan/red, draw chain, facet-edge picking, penetration place/drag, edge dimensions + locked 🔒/discrepancy, validation shading), `mobile/src/components/SketchInspector.js` (edge type/confirmed/lock/calibrate/join/delete, facet label/pitch/orientation/delete, vertex delete, penetration type/delete), `mobile/src/screens/RoofSketch.js` (orchestrator: tools Select/Draw/Facet/Roof-feature/Pan, Connected/Manual toggle, undo/redo, validation panel, on-device status, read-only gate), tests `roof_sketch_editor.node.test.js` (44) + `roof_sketch_view.node.test.js` (13).
- **Wiring:** `App.js` registers `RoofSketch` after `Measurements` in BOTH LeadStack & MapStack. `Measurements.js` shows **Sketch Roof** per structure, gated on `existing?.id && st.id` (never `st.ref`); temporary structures show the "Save the measurement first…" hint. Navigates with `{revision_id, structure_id, structure_name, editable}` only.
- **Load rule:** local draft WINS over server sketch (never auto-cleared in B2A); else normalized server/cached; else fresh `createSketchDocument`. Status label is "Saved on device" (never "Synced").
- **Verification (all green, Node contracts + parse — device walkthrough NOT runnable in-pod):** mobile `test:sketch` (core 26 / topology 31 / edge_authority 10 / sketch_cache 15 / sketch_queue_race + clean-timestamp / **roof_sketch_view 13** / **roof_sketch_editor 44**), `test:measurements`, `test:transport` PASS. Shared `npm test` 26/31/10/128. Office 9-suite parity (commands18/mapping18/saveLifecycle19/saveCloseLifecycle29/proposalLifecycle24/geometryOps39/gestureOps36/topologyIntegrity63/sharedDelegation22) + `CI=false yarn build` PASS. Photo 6/2/2 + queue race + sketch_cache PASS. Expo babel parse 7/7 (RoofSketch/Canvas/Inspector/controller/view/App/Measurements). Static no-duplication check confirms the Field files define no shared algorithm.
- **CI:** mobile-contract job runs the new tests via `test:sketch`; Expo-parse list extended with the 5 Field files + App.js.
- **Package state:** no new dependency; `mobile/package-lock.json` unchanged; NO `mobile/yarn.lock`. (`frontend/yarn.lock` was modified by the earlier react-router reinstall fix, NOT by B2A.)
- **Status:** Plan 1 Task 6 NOT COMPLETE. B1A COMPLETE, B1B COMPLETE, **B2A COMPLETE**. Remaining: B3 authoritative Field save/durability/conflict/read-only hardening; Phase C measurement mapping/proposal reconciliation. Out of scope this pass (deferred): sketch PUT lifecycle, ack-clear, 409 UI, AppState flush, mapping/proposal/pending_accept, Plan 2.


## Task 6 Phase B1B — Office migrated to the shared engine (thin wrappers) + full parity gate (2026-06) — COMPLETE & LOCALLY GREEN; no git ops
Removed the temporary B1A duplication: the five Office roof-sketch algorithm files are now **thin ESM compatibility wrappers** that re-export (reference-preserving `export … from`) the authoritative engine in `@roofspan/roof-sketch-core`. There is now ONE editor engine, consumed by Office and ready for Field.
- **Wrappers (no local algorithm; existing Office import paths unchanged):** `commands.js` (41-name command surface), `snapping.js` (modelTolerance/snapTarget), `edgeDimensions.js` (edgeDimension/formatFeet), `gestures.js` (candidateFor/drawSnap/dragSnap/applyDrawPoint/applyVertexDrop), `historyCore.js` (legacy names push/pushFrom/undo/redo/canUndo/canRedo/makeHistory/MAX_HISTORY mapped onto shared history* exports). `RoofSketchCanvas.jsx`/`RoofSketchEditor.jsx`/`SketchInspector.jsx`/`ProposalPanel.jsx` and `saveLifecycle.js`/`proposalLifecycle.js`/`keyboardGate.js`/`history.js` were NOT modified.
- **New delegation contract** `__tests__/sharedDelegation.node.test.js` (**22 assertions**): proves reference-identity of every Office export to the shared package (commands 41, snapping 2, dimensions 2, gestures 5, history 8 legacy-name aliases), complete-surface presence, and a no-local-algorithm static check (each wrapper references the package and contains no `function`/`=>`/clone/pairKey). Wired into the CI `office-build` job after `topologyIntegrity`.
- **Parity gate (all green):** Office commands 18 / mapping 18 / saveLifecycle 19 / saveCloseLifecycle 29 / proposalLifecycle 24 / geometryOps 39 / gestureOps 36 / topologyIntegrity 63 / **sharedDelegation 22**. Shared `npm test` roofSketchCore 26 / topology 31 / edge_authority 10 / editor_engine 128 (0 failed/0 skipped). Office `CI=false yarn build` **PASS** (ESM↔CJS interop proven in the CRA production build; no new warnings, no roof-sketch import warnings). Mobile `npm ci` + `test:sketch`/`test:measurements`/`test:transport` PASS; sketch_queue_race (supersession 25 + orchestration 11 + clean-timestamp 8) + photo contracts 6/2/2 PASS. Shared core imports remain one-way (no react/frontend/mobile imports).
- **Note (§23):** `yarn install --frozen-lockfile` fails with pre-existing pod resolution drift ("lockfile needs to be updated") — UNRELATED to B1B (no `package.json`/`yarn.lock` change, no dependency added); the mandated production build passes.
- **Files:** MODIFIED `frontend/src/components/roof-sketch/{commands,snapping,edgeDimensions,gestures,historyCore}.js` + `.github/workflows/roof-takeoff-contract.yml`; NEW `frontend/src/components/roof-sketch/__tests__/sharedDelegation.node.test.js`. `frontend/yarn.lock` & `mobile/package-lock.json` unchanged; NO `mobile/yarn.lock`; NO new dependency; NO git ops.
- **Status:** Plan 1 Task 6 NOT COMPLETE. B1A COMPLETE; **B1B COMPLETE** — single authoritative engine = `@roofspan/roof-sketch-core`. Remaining: B2 Field live editor UI; B3 Field durability/conflict/read-only; Phase C mapping/proposal reconciliation. **Live licensed Office UI walkthrough NOT runnable in-pod** (needs a licensed session + saved structure) — covered by the deterministic parity suites; delegation is reference-identity so runtime behavior is unchanged by construction.


## Task 6 Phase B1A — Shared Roof Sketch Editor Engine (ADDITIVE ONLY) (2026-06) — COMPLETE & LOCALLY GREEN; no git ops
Promoted the approved Office editor logic into the shared `packages/roof-sketch-core` (CommonJS) so Office and Field can consume ONE engine. **ADDITIVE ONLY**: no Office frontend file was touched; Office still runs its own copy. Office→shared migration is intentionally deferred to B1B.
- **New shared modules (CommonJS, `require`/`module.exports`):** `editorCommands.js` (all pure commands + topology-safe ops: splitEdgeSafe/mergeVertices/insertExistingVertexIntoEdge/joinEdges, validateMutation gate, mapping/proposal/penetration/scale/lock helpers), `snapping.js` (modelTolerance/snapTarget), `edgeDimensions.js` (edgeDimension/formatFeet), `gestures.js` (candidateFor/drawSnap/dragSnap/applyDrawPoint/applyVertexDrop), `history.js` (undo/redo, MAX_HISTORY=100). All ported verbatim from the approved Office source; geometry/topology/validation math is reused from schema/geometry/topology/proposals (never re-implemented). Dep direction schema→geometry→topology→proposals→editorCommands→snapping→gestures; edgeDimensions←geometry; history standalone. No module requires index.js (no circular dep).
- **index.js expanded** with the full editor API (history exported as historyPush/PushFrom/Undo/Redo/CanUndo/CanRedo to avoid name clash); existing exports/semantics unchanged.
- **New contract suite** `test/editor_engine.node.test.js` (**128 assertions**, imports ONLY from `require("..")`): editor-command 25, proposal-decisions 2, mapping 7, safe-split 8 + shared 3, merge 18 (incl. all 4 protected self-loop kinds + degenerate-triangle reject returns original doc), insert 12, join 16 (incl. cyclic last→first + type resolution), mutation-validation 3, snap 7, gesture 12, dimension 8, history 7. Wired into the package `test` script → CI `sketch-core` job (`npm test`) now runs it automatically (no workflow edit needed).
- **Verification (all green):** package `npm test` = roofSketchCore 26 / topology 31 / edge_authority 10 / **editor_engine 128**. Office smoke UNCHANGED & passing: commands 18 / geometryOps 39 / gestureOps 36 / topologyIntegrity 63; Office `CI=false yarn build` PASS. Mobile `npm ci` PASS; `test:sketch` / `test:measurements` (edge-identity 4) / `test:transport` (8) PASS; expanded package resolves all 15 editor APIs from mobile node_modules; babel-preset-expo transform OK 6/6 (Metro-compatible). Photo contracts 6/2/2 + sketch_queue_race + clean-timestamp race all green.
- **Files:** NEW `packages/roof-sketch-core/{editorCommands,snapping,edgeDimensions,gestures,history}.js` + `test/editor_engine.node.test.js`; MODIFIED `packages/roof-sketch-core/{index.js,package.json}`. Removed stray untracked `mobile/yarn.lock` (repo uses package-lock.json). `frontend/yarn.lock` & `mobile/package-lock.json` unchanged; NO new dependency; NO git ops.
- **Status:** Plan 1 Task 6 NOT COMPLETE. Phase B1A COMPLETE. Office migration NOT STARTED (deferred to B1B). Remaining: B1B Office wrapper migration + full parity; B2 Field live editor UI; B3 Field durability/conflict/read-only; Phase C mapping/proposal reconciliation.


## Task 6 Phase B — Pass 3: Clean-Timestamp Race Micro-Correction (Part 0) (2026-06) — CODE COMPLETE & GREEN; no git ops
Closed the last queue-completion race (spec §0/§41). The Field editor core (Parts 1–50) is **NOT implemented this pass** (context-budget); no partial screens/canvas/inspector or App.js edits were introduced, so the mobile bundle stays healthy. **Task 6 remains NOT COMPLETE.**
- **Atomic clean marker:** new `storage.markCleanIfNoPending(cacheKey, value)` runs the pending-count check + `last_sync_at` write inside the SAME `_serialize` critical section as `enqueue`, so a mutation B enqueued concurrently can never slip between the clean check and the marker write. `sync._markSynced` now delegates to it (returns false when work exists → no false clean; `_rerunRequested` still drives B's follow-up pass).
- **Delete paths serialized:** `removeMutation` / `removeFailedMutations` now run through `_serialize` too, so recovery/delete can't undermine the guarantee.
- **Tests:** appended a dedicated CLEAN-TIMESTAMP RACE section (8 assertions) to `mobile/src/tests/sketch_queue_race.node.test.js` (now 25 race + 11 orchestration + 8 clean-timestamp), proving B-between-check-and-marker keeps `last_sync` unchanged, B pending, follow-up requested, and no false-clean once B exists.
- **No regression:** `test:sketch` all green; `test:transport` 8; `test:measurements` green; photo contracts 10 ok/0 not-ok; Expo Babel parse OK for storage.js/sync.js. `test:sync` still needs a live Office backend (not runnable in pod).
- Files: `mobile/src/storage.js`, `mobile/src/sync.js`, `mobile/src/tests/sketch_queue_race.node.test.js`.
- **REMAINING Task 6 (Phase B core + Phase C):** shared editor-op promotion into `roof-sketch-core` (+ Office regression/build); `RoofSketch.js` + Lead/Map stack registration; Measurements "Sketch Roof" entry (persisted-id gate); `RoofSketchCanvas.js` (RN-SVG tap/drag/pan/pinch, snap, split+chain, merge, insert, join, manual, facet, penetration, undo/redo); `SketchInspector.js`; calibration/dimension/confirm-lock UI; durable autosave/crash-recovery + lifecycle flush wiring; explicit Save; conflict + read-only UI; Field editor/recovery Node contracts; Expo parse of new screens; then Phase C mapping/proposal reconciliation.


## Task 6 Phase B — Pass 2: Queue Supersession FINAL Closure (Part A) (2026-06) — CODE COMPLETE & LOCALLY GREEN; no git ops
Closed the remaining queue races found in independent review (spec §A1–A14). Self-contained, atomic, no Office/photo regression. The Field editor UI (Parts B–W) is **NOT implemented this pass** (context-budget); the mobile app bundle is unchanged (no half-wired screens/App.js).
- **Atomic result writeback (§A6/§A7):** `storage.saveMutationIfCurrent` is now a single conditional `UPDATE ... WHERE client_id=? AND COALESCE(mutation_generation,1)=?` and applies only when `changes>0`; it never inserts a missing row (a late result cannot resurrect a removed mutation). Legacy NULL generation treated as 1 (§A8).
- **Atomic same-client bump (§A9):** `enqueue` uses an `INSERT ... ON CONFLICT(client_id) DO UPDATE SET mutation_generation=COALESCE(...,1)+1` UPSERT plus a serialized write chain, so overlapping enqueues get strictly-increasing unique generations; returns the durable stamped row (§A10, `queueMutation` returns it).
- **Rerun + authoritative completion (§A1–A5):** `runSync` keeps single-flight but sets `_rerunRequested` when work is queued mid-flight and reruns in `finally`; completion (`last_sync_at`/markSynced) is decided from a fresh `loadAllMutations()` (current storage), never the stale `processed[]`. A superseded newer mutation keeps the queue non-synced and auto-sends on the next pass.
- **Tests:** `mobile/src/tests/sketch_queue_race.node.test.js` now 25 supersession/coalescing/recovery + **11 orchestration** assertions (A11–A13, W5–W7: A success/409/500 can't overwrite/downgrade B; B auto-sends; last_sync gated; concurrent enqueue generations unique/increasing). All green.
- **No regression:** `test:sketch` (core 26 / topology 31 / edge_authority 10 / sketch_cache 15 / race+orchestration 36) green; `test:transport` 8; `test:measurements` green; photo contracts 10 ok/0 not-ok. Expo Babel parse OK for queue/storage/sync/sketchCache. `test:sync` needs a live Office backend (404 here — not runnable in pod).
- Files: `mobile/src/storage.js`, `mobile/src/sync.js`, `mobile/src/queue.js` (unchanged from Pass 1 helpers), `mobile/src/sketchCache.js`, `mobile/src/tests/sketch_queue_race.node.test.js`. `mobile/yarn.lock` was auto-generated Pass 1 (no dep added).
- **REMAINING Task 6 (Phase B unfinished + Phase C):** shared editor-op promotion into `roof-sketch-core`; `RoofSketch.js` screen + LeadStack/MapStack registration; `RoofSketchCanvas.js` (RN-SVG touch: draw/pan/pinch/snap/split/merge/insert/join/manual/facet/penetration/undo-redo); `SketchInspector.js`; Measurements "Sketch Roof" entry; calibration/dimension/confirm-lock UI; structure-scoped mapping + proposal pending_accept; local autosave/crash-recovery UI wiring; conflict + read-only UI; Field editor/recovery Node contracts; Office regression after promotion; live walkthrough.


## Task 6 (Field Roof Sketch Editor) — Pass 1: Offline-Safety Foundation (Parts 18–22) (2026-06) — CODE COMPLETE & LOCALLY GREEN; no git ops
Delivered the release-blocker offline-safety core first (self-contained, headless-testable, cannot regress Office/photo). The Field editor UI (screens/canvas/inspector), shared-engine promotion, mapping/proposal UI, calibration UI and the live Expo walkthrough are **NOT yet implemented** in this pass (context-budget limit) — the mobile app still bundles unchanged (all edits are additive to non-UI modules).
- **Queue mutation-generation supersession (§20, release blocker):** `queue.js` adds `mutation_generation` (+ pure `nextGeneration`/`shouldApplyResult`/`stampGeneration`); `storage.js` adds an **additive** `mutation_generation` column, a generation-bumping `enqueue`, a plain `saveMutation`, and a generation-guarded `saveMutationIfCurrent`; `sync.js` writeback now uses `saveMutationIfCurrent`. An older in-flight result (success OR 409) can no longer overwrite a newer queued edit of the same structure; removed rows can't be resurrected.
- **Coalescing / independence (§19):** `sketchCache.sketchUpdateMutation` builds the deterministic PUT with a structure-stable `client_id`; repeated saves coalesce to one row with the latest document; different structures stay independent.
- **Crash-safe autosave ordering (§18):** draft gains `edit_generation` + pure `shouldPersistDraft` (older async write can't clobber a newer generation). Save(A)+Edit(B) keeps B local after A acks.
- **Tests:** NEW `mobile/src/tests/sketch_queue_race.node.test.js` (25 assertions) wired into `npm run test:sketch` and the CI path filter. `test:sketch` = core 26 / topology 31 / edge_authority 10 / sketch_cache 15 / **sketch_queue_race 25** all green. `test:transport` 8 green; `test:measurements` green. `test:sync` needs a live Office backend (404 here — NOT runnable in this pod; unrelated to these additive changes).
- Files: `mobile/src/queue.js`, `mobile/src/storage.js`, `mobile/src/sketchCache.js`, `mobile/src/sync.js`, `mobile/src/tests/sketch_queue_race.node.test.js`, `mobile/package.json`, `.github/workflows/roof-takeoff-contract.yml`. A `mobile/yarn.lock` was auto-generated by tooling (none existed before; no dependency added). **Remaining Task 6 parts to build next:** shared editor-op promotion into `roof-sketch-core`, `RoofSketch.js`/`RoofSketchCanvas.js`/`SketchInspector.js`, Measurements "Sketch Roof" entry + stack registration, mapping/proposal/calibration UI, conflict/read-only UI, editor & recovery Node contracts, Expo Babel parse.


## Task 4 Phase 3 FINAL Topology Integrity Closure (2026-06) — CODE COMPLETE & LOCALLY GREEN; no git ops
Closed the graph-integrity holes found in independent review of the published Phase 3. No editor redesign.
- **mergeVertices:** removed self-loop edges are now dropped from `facet.edgeIds` (cyclic consecutive-dupe collapse) → valid triangle from a rectangle, never `broken_edge_reference`; protected self-loop collapse rejected (`protected_edge_collapse`, 4 states); affected connected facets get `vertexIds: []`; stale graph decisions dropped for removed AND rewired (endpoint-changed) incident edges (relational MeasurementEdge UUIDs preserved).
- **insertExistingVertexIntoEdge:** pre-checks both child pairs against existing edges → rejects `duplicate_edge_creation` (original unchanged); invalidates decisions for the replaced target + every incident edge whose geometry moved.
- **Free vertex move commit:** `moveVertexFinal` invalidates incident graph decisions on pointer-up only (preview still silent).
- **Safety gate:** new pure `validateMutation(before, after)` (uses shared-core `validateSketch` only) gates merge/insert/split/join; a mutation that would introduce a NEW hard error is rejected and returns the original doc (`facet_would_be_invalid`). Degenerate triangle merge rejected via this gate.
- **Shared core:** `validateSketch` now hard-fails `duplicate_edge` (unordered endpoint key) in connected_graph mode (manual unchanged).
- **Canvas/Inspector:** double-click split disabled in manual_polygon; reject-reason toasts (protected / duplicate / invalid); Inspector protected wording now says "Mapped, confirmed, or locked edge — clear the confirmed length and/or unmap/unlock…". Live snap wiring + LF authority (edgeGeometryLengthFeet) + geometry−confirmed direction preserved.
- **Tests (all green):** Office commands 18 / mapping 18 / saveLifecycle 19 / saveCloseLifecycle 29 / proposalLifecycle 24 / geometryOps 39 / gestureOps 36 / **topologyIntegrity 63 (NEW)**; shared core roofSketchCore 26 / **topology 31** / edge_authority 10. `CI=false yarn build` OK; `frontend/yarn.lock` unchanged. CI office-build step now also runs topologyIntegrity. Files: `commands.js`, `gestures.js`, `RoofSketchCanvas.jsx`, `SketchInspector.jsx`, `packages/roof-sketch-core/topology.js`, `__tests__/topologyIntegrity.node.test.js`, `packages/roof-sketch-core/test/topology.node.test.js`, `.github/workflows/roof-takeoff-contract.yml`. **Live licensed Office walkthrough: NOT runnable here** (needs licensed session + saved structure).


## Marketing Website — SEO Expansion (multi-page, structured data, sitemap, analytics) (2026-06) — COMPLETE & LOCALLY GREEN; no git ops
Expanded `roofspan-website` (Next.js 14 static export) from a single page into a crawlable multi-page site.
Canonical host standardized to `https://roofspan.io` (no www). Only verified RoofSpan capabilities described.
- **New pages (App Router, each: unique title/description, canonical, OG, one H1, breadcrumbs, WebPage+BreadcrumbList JSON-LD, CTA, internal links):** /roofing-crm-software/, /roofing-canvassing-software/, /roofing-territory-management/, /roofing-field-sales-software/, /roofing-property-intelligence/, /abc-supply-integration/ (FAQPage + honest "not an official/certified ABC partner" note), /roofing-job-management-software/, /roofing-software-pricing/ (reuses seat calculator), /about/, /contact/, /resources/ + 6 articles under /resources/[slug]/.
- **Homepage:** title "Roofing CRM & Canvassing Software | RoofSpan"; required meta description; internal links from BigThree/Product/MobileArea/ABC sections to the dedicated pages (no longer anchor-only). FAQPage + WebPage JSON-LD moved to homepage; Organization/SoftwareApplication/WebSite global in layout.
- **Technical SEO:** `app/sitemap.js` + `app/robots.js` (replaced static public files; canonical host), `app/not-found.jsx` (branded 404, noindex → out/404.html served with HTTP 404), real `public/favicon.ico` (PNG-in-ICO) + icon metadata, env-driven Google/Bing verification.
- **Analytics:** env-only GA4/GTM (`NEXT_PUBLIC_GA_MEASUREMENT_ID`/`NEXT_PUBLIC_GTM_ID`, no hard-coded IDs) via `components/Analytics.jsx` + `src/analytics.trackEvent`; events wired for header/hero/pricing/product CTAs, walkthrough, resource clicks, early-access submit.
- **Perf:** hero image eager+fetchPriority, below-the-fold images lazy with width/height (no CLS), fonts already self-hosted via next/font.
- **Tests:** new `__tests__/seo.test.jsx` (metadata/canonical/uniqueness/JSON-LD/sitemap/robots/favicon/404/no-fake-review); `jest.setup.js` IntersectionObserver polyfill; e2e rewritten (nav→pages, commercial page JSON-LD, resources, sitemap/robots/favicon 200, 404). Results: lint clean, Jest **53/53**, Playwright **6/6**, build 23 pages, 601 internal links OK, 0 console errors (desktop+mobile).
- **Owner-only (not code):** Search Console/Bing account verification, directory/backlink/review/testimonial building, pasting GA4/GTM + verification env values. **Git:** user publishes via Save to GitHub (agent does not push).


## Task 4 Phase 3 Part A — Live Snap Gestures WIRED + closure corrections (2026-06) — CODE COMPLETE & LOCALLY GREEN; no git ops
Completed the previously DEFERRED live canvas pointer-gesture wiring. Topology math stays pure; the React
canvas is a thin coordinator. New pure `gestures.js` + `insertExistingVertexIntoEdge` command.

- **Live draw snap markers:** `RoofSketchCanvas` hover uses the canonical `snapTarget` (via `gestures.drawSnap`)
  with true screen-space tolerance (`modelTolerance(snapPx, view.k)`). Non-interactive markers: green ring
  = vertex candidate, cyan dot = edge candidate, red ✕ ring = protected/blocked. `data-testid="snap-marker"`.
- **Draw-to-edge split + chain:** connected-mode Draw drops onto an edge interior → `splitEdgeSafe` + chain in
  ONE `ctl.run` history entry. Direct SVG edge clicks in connected Draw route through the SAME flow (`drawAt`).
  Manual polygon draw unchanged (vertex/free only, never splits).
- **Vertex-drag gestures (pointer-up = ONE mutation):** `gestures.applyVertexDrop` → vertex→vertex `mergeVertices`,
  vertex→edge-interior `insertExistingVertexIntoEdge` (projects onto segment, REUSES the dragged vertex id,
  splits the edge, updates every facet loop, preserves shared topology), free→plain `moveVertex`. Protected
  edge proximity = blocked candidate (never a free placement); a failed op restores the original doc unchanged.
  Dragged vertex's own incident edges are ineligible targets.
- **One-history-per-gesture:** new `ctl.previewSilent` updates the visible doc during pointer-move WITHOUT
  bumping the edit generation / adding history; the single commit happens on pointer-up via `commitFrom`.
- **Closure corrections verified/fixed:** `deriveProposals` edge LF now via shared `edgeGeometryLengthFeet`
  (single source); SketchInspector already used it; locked discrepancy = geometry − confirmed (+2 for 20 vs 18);
  one-sided protected duplicate-edge collapse rejected in `mergeVertices`; cyclic last→first join collapse;
  stale edge proposal decisions dropped after split/join/merge/insert; all graph ops blocked in manual_polygon.

**Contracts (all green):** office commands 18 / mapping 18 / saveLifecycle 19 / saveCloseLifecycle 29 /
proposalLifecycle 24 / geometryOps 39 / **gestureOps 36 (NEW)**. Shared core 26 / topology 28 / edge_authority 10.
Office `CI=false yarn build` OK. `frontend/yarn.lock` unchanged. CI `office-build` now also runs gestureOps.
Files changed: `RoofSketchCanvas.jsx`, `RoofSketchEditor.jsx`, `commands.js`, `packages/roof-sketch-core/proposals.js`,
`.github/workflows/roof-takeoff-contract.yml`; NEW `gestures.js`, `__tests__/gestureOps.node.test.js`.
**NOT runnable here:** live licensed Office E2E (app root needs a licensed session; canvas needs a saved
structure) — covered by the deterministic gesture/geometry contracts. **STOP** after local green (user publishes).


## Task 4 Phase 3 FINAL Closure — Geometry Integrity Fixes (2026-06) — PARTIAL: data-integrity defects fixed & green; live-gesture wiring DEFERRED
Fixed the pure data-integrity defects flagged in review. Live canvas pointer-gesture wiring is NOT done
this pass (documented below).
- #13 connected_graph guards on `splitEdgeSafe`/`mergeVertices`/`joinEdges` (reject `connected_graph_required`); Join control hidden + double-click split no-op in manual_polygon.
- #14 SketchInspector edge LF now derives from shared `edgeGeometryLengthFeet` (canvas already did). deriveProposals uses `distance*feetPerUnit` which is numerically identical — NOT refactored to the helper (low-risk equivalence, noted).
- #15 locked-edge discrepancy direction corrected to `geometry - confirmed` (+2 for 20 vs 18).
- #16 `mergeVertices` now rejects duplicate-edge collapse if EITHER edge is protected (`protected_duplicate_collapse`) — no one-sided metadata loss.
- #17 duplicate collapse type resolution is order-independent (keeps the classification; rejects two different classifications).
- #19 `joinEdges` facet-boundary replacement is now cyclic (last→first pair collapses to ONE joined edge).
- #20 join drops stale graph decisions for BOTH source edge ids. #28 protected messages mention confirmed length.

**Contracts green:** commands 18 / mapping 18 / saveLifecycle 19 / saveCloseLifecycle 29 / proposalLifecycle
24 / geometryOps **39** (adds manual-mode guards, protected-duplicate reject, discrepancy +2). Shared core
26/28/10. Office `CI=false yarn build` OK. `frontend/yarn.lock` unchanged.

**DEFERRED (NOT done this pass, budget):** live canvas pointer-gesture wiring in RoofSketchCanvas
(#1–#12): snapping.js live draw snap markers, direct-edge-click routing, draw-to-edge interior split
gesture, vertex-drag→merge and vertex-drag→edge-insert on pointer-up, drag-preview edit-generation
suppression; the `insertExistingVertexIntoEdge` command (#7); and the live-gesture/history interaction
contracts (#22–#27 for gestures). The underlying pure engine (splitEdgeSafe/mergeVertices/joinEdges/
snapping/edgeDimensions) is complete and contract-tested. LIVE OFFICE WALKTHROUGH: NOT RUNNABLE HERE.


## Task 4 Phase 3 — Canvas Geometry Closure (2026-06) — CODE COMPLETE (engine+contracts+partial UI) & LOCALLY GREEN; no git ops
Final Office canvas geometry engine + deterministic contracts. Geometry stays authoritative in
`@roofspan/roof-sketch-core`; editor commands stay pure.

**Shared core:** `projectPointToSegment(point,a,b)` (clamped t, distance, zero-length safe) and
`edgeGeometryLengthFeet(doc,edge)` (single source for edge LF; null when unscaled) — exported from the
package.
**Pure topology commands (commands.js, all return `{ok,doc,reason?}`):** `edgeIsProtected`;
`splitEdgeSafe` (projects onto the segment, refuses protected edges + near-endpoint reuse, updates EVERY
facet loop preserving direction, strips stale edge decisions); `mergeVertices` (rewire, drop self-loops,
compatible-only duplicate collapse, reject incompatible); `joinEdges` (single shared vertex, branch/facet/
duplicate-outer/protected guards, type inheritance + explicit `resultType` on conflict).
**Pure modules:** `snapping.js` (screen-space `modelTolerance`, deterministic priority vertex>edge>free,
projection-on-segment only) and `edgeDimensions.js` (locked confirmed value wins; exposes geometry +
discrepancy; uses shared-core length).
**UI wired:** RoofSketchCanvas renders LF dimension labels (midpoint + perpendicular offset, non-scaling,
🔒 + discrepancy tooltip for locked, unscaled cue instead of fake LF) and double-click split now uses
`splitEdgeSafe` (projected + protected-block toast, atomic one-step history). SketchInspector has a Join Edge
control (adjacent-only candidates, conflict→required result-type, protected/none states). Editor `cmd.join`
commits atomically + selects the result.
**Contracts (CI office-build, 6 files):** commands 18 / mapping 18 / saveLifecycle 19 / saveCloseLifecycle
29 / proposalLifecycle 24 / **geometryOps 38** (projection matrix, shared length==proposal source, basic+
projected split, endpoint reuse, all-4 protected-split blocks, shared-facet split, merge + incompatible
reject, join simple/type-resolution/branch-reject/protected, snap priority/nearest/free, dimensions locked-
wins). Shared core 26/28/10.

**Local verification (green):** all above + office `CI=false yarn build` OK. `frontend/yarn.lock` unchanged.
Backend/mobile/photo systems untouched this pass.
**NOT wired this pass (engine-only, honest scope):** live canvas POINTER gestures for interior draw-to-edge
snap markers and vertex-drag→edge/vertex merge-on-pointer-up (the pure `snapping.js`/`mergeVertices` engine +
contracts are complete; only the RoofSketchCanvas pointer-move/up wiring is deferred). LIVE OFFICE
WALKTHROUGH: NOT RUNNABLE IN THIS ENVIRONMENT (no licensed session/browser).
**STOP** after local green (no git ops; user publishes). No Field editor / Plan 2.


## Task 4 Phase 2 FINAL Save/Close Race Closure (2026-06) — CODE COMPLETE & LOCALLY GREEN; no git ops (user publishes)
Closed the save/close concurrency defect on the approved Phase 2 editor. Architecture NOT rewritten.

- **One active sketch-save per editor:** `RoofSketchEditor` now drives all save-state transitions through a
  synchronous, ref-backed `commitSaveState` (updates `saveRef.current` AND React state in one path).
  `doSave()` opens with a HARD `SL.canBeginSave(saveRef.current)` guard → returns `{ok:false,
  reason:"already_saving"}` without preparing a second request or reusing the CAS version. `prepareSketchSave`
  (synchronous, detached `structuredClone` snapshot, real existing-sketch `expected_version`) preserved.
- **doSave returns `{ok, clean}`:** `clean = SL.isCleanState(next)` computed against the resolved ref-backed
  state — a newer edit made while Save(A) ran ⇒ `clean:false` (server version still retained,
  `lastPersistedGeneration`=A, `editGeneration`=A+B, dirty).
- **Save & Close never closes dirty:** `saveAndClose()` closes ONLY when `res.ok && res.clean`; otherwise
  keeps the editor open, preserves the newer edit, and warns "Save again before closing." Close button
  disabled while `save.saving`; modal buttons (Save & Close / Discard / Continue) disabled while `closing`.
- **True modal:** extracted pure `keyboardGate.resolveKey()` — while the unsaved-close confirmation is open,
  Ctrl+Z/Ctrl+Y/Ctrl+Shift+Z/Delete/Backspace are all swallowed (no geometry/history/selection mutation);
  Escape only dismisses the confirmation (ignored while a Save & Close is running).

**New pure helpers:** `SL.canBeginSave`, `SL.isCleanState`, `keyboardGate.js`.
**Contracts (CI office-build, now 5 files):** commands 18 / mapping 18 / saveLifecycle 19 / **saveCloseLifecycle
29** / proposalLifecycle 24. New file proves: second save rejected (no 2nd prepare, CAS used once), saveRef
saving-flag synchronous on begin/success/failure, Save(A)+Edit(B)→clean=false+open, clean Save&Close→close,
409/422/generic stay dirty, close blocked while saving, and the full modal keyboard-gate matrix.

**Local verification (all green):** office contracts 18/18/19/29/24; office `CI=false yarn build` OK.
`frontend/yarn.lock` unchanged. Files changed (5): `RoofSketchEditor.jsx`, `saveLifecycle.js`,
`keyboardGate.js` (new), `__tests__/saveCloseLifecycle.node.test.js` (new), `roof-takeoff-contract.yml`.
Backend/shared-core/mobile untouched this pass. **STOP** after local green per instruction (no git ops; user
publishes). Do NOT start Phase 3 / Field editor / Plan 2.


## Task 4 Phase 2 FINAL Closure Corrections (2026-06) — CODE COMPLETE & LOCALLY GREEN; CI push pending
Three integration defects fixed on top of the approved Phase 2 architecture (baseline main `02206393`, CI run
33204137410 green). Architecture NOT rewritten.

1. **Save-request preparation (BLOCKER):** `RoofSketchEditor.doSave()` previously captured `snapshotGeneration`/
   `expectedVersion` via side effects INSIDE a `setSave(prev=>…)` updater — unsafe React that could send
   `expected_version=undefined→null` for an existing sketch and get a false 409. Added pure
   `SL.prepareSketchSave(currentSaveState, currentDocument)` and a synced `saveRef`; `doSave` now prepares
   synchronously outside any updater and sends a `structuredClone` (detached) document snapshot.
2. **Finalization discovery failure:** `MeasurementWorksheet.finalizePending()` no longer silently returns when
   `listSketches` fails — it warns (measurement stays saved, proposals stay pending). Per-sketch CAS/422/error
   already warned via the `failed` counter.
3. **Invalid reopened pending target:** added `PL.canApplyPending(dec, validIdSet)`; the reopened-pending UI now
   disables "Apply to Worksheet Draft" and shows an invalid-mapping message for stale targets — never calls
   `onMeasurementChanged`, never dirties the Worksheet, never shows a false success, never silently redirects.

**New/extended contracts (CI office-build, all four run before Build Office UI):** saveLifecycle **19** (adds
prepareSketchSave: real CAS version for existing sketch / null for new, detached snapshot, edit-during-save
stays dirty); proposalLifecycle **24** (adds invalid pending facet+edge cannot Apply, no callback/no false
success); mapping **18**; commands **18**.

**Local verification (all green):** office contracts 18/18/19/24; office `CI=false yarn build` OK. Backend
(33) / shared core (26/28/10) / mobile (edge-identity 4, sketch-cache 15) unchanged this pass and remain
green. `frontend/yarn.lock` untouched. Files changed (6): `MeasurementWorksheet.jsx`, `RoofSketchEditor.jsx`,
`saveLifecycle.js`, `proposalLifecycle.js`, `__tests__/saveLifecycle.node.test.js`,
`__tests__/proposalLifecycle.node.test.js`. **PENDING:** user Save-to-GitHub → all 5 Roof Takeoff Contract
jobs green → STOP for independent review. Do NOT start Phase 3 / Field editor / Plan 2.


## Task 4 Closure Phase 2 — Mapping, Save Safety & Proposal Lifecycle (2026-06) — CODE COMPLETE & LOCALLY GREEN; CI push pending
Office Roof Sketch Editor state-integrity + proposal-workflow architecture. Frontend/state only (no backend
measurement-persistence redesign; Phase 1 reconciliation preserved). New deterministic pure modules are the
backbone and are wired into CI (office-build) before the build.

**New pure modules (Node-testable):**
- `scopeMeasurements.js` — structure-safe scoping: editor receives ONLY the facets/edges/penetrations owned
  by the current structure (edges via facet_id OR facet_id_secondary; never by type/length).
- `saveLifecycle.js` — generation-based dirty tracking (`editGeneration` vs `lastPersistedGeneration`), frozen
  snapshot save, 409/422/error preserve-local. Dirty is NEVER a "saved" string flag.
- `proposalLifecycle.js` — `acceptProposed` → worksheet draft change + `pending_accept` (never `accepted`);
  `finalizeAfterSave` promotes pending→accepted ONLY when the persisted authoritative value matches (tolerant
  compare); `keepCurrent`; `applyPendingToDraft`; editor-session `rollbackPlan` (restores original only when
  the field still equals the editor-applied value — later manual edits win); stale-mapping detection.
- `commands.js` — `setFacetMeasurementLink`/`setEdgeMeasurementLink` (one-to-one, no silent steal; edge keeps
  `measurement_edge_id`+`relational_edge_id` coherent), `setDecisions`.

**UI wiring:** SketchInspector gains scoped one-to-one facet & edge mapping dropdowns (Unmapped default,
used-ids disabled, invalid/stale mapping warning). ProposalPanel enforces the accept precondition (must be
mapped) and shows Pending/Accepted/Kept status. RoofSketchEditor uses the generation reducer + frozen
snapshot save, accept→pending_accept + session tracking, reopened-pending section (Apply to Worksheet Draft /
Keep Current, never auto-edits), and Discard rolls back only the editor's worksheet changes via the session.
MeasurementWorksheet scopes data into the editor, applies draft changes by relational id+metric, rolls back
on discard, and after a successful authoritative PUT finalizes pending→accepted via a second CAS sketch save
(measurement stays correct even if finalization fails).

**Contracts (CI-gated in office-build):** `mapping.node.test.js` (18), `saveLifecycle.node.test.js` (10),
`proposalLifecycle.node.test.js` (18), existing `commands.node.test.js` (18). Cover scoping, one-to-one
mapping + undo/redo, cross-structure exclusion, save-race (edit during in-flight save stays dirty), 409/422/
generic preserve-local, accept→pending, matching→accepted, mismatch/failure→pending, keep_current, reopen no
auto-edit, apply explicit, and session rollback (incl. later-manual-edit-wins + unrelated-edits-untouched).

**Local verification (all green):** shared core 26/28/10; office editor contracts 18/18/10/18; office
`CI=false yarn build` OK; backend 33 (incl. Phase 1 survival/clone/authz + measurement/takeoff/photo); mobile
edge-identity 4 + sketch-cache 15. NOT executed here: live licensed Office E2E (item 46) — covered by the
deterministic lifecycle contracts. **PENDING:** user Save-to-GitHub → all 5 Roof Takeoff Contract jobs green
on that SHA → STOP for independent review. Do NOT start Phase 3 (dimension labels/snapping/split/Join Edge)
or Field editor / Plan 2.


## Task 4 Phase 1 FINAL Closure Corrections (2026-06) — CODE COMPLETE & LOCALLY GREEN; CI push pending
Small correction pass on top of Phase 1 (baseline: GitHub main `884c414`, all 5 Roof Takeoff Contract
jobs green). Fixed one real integration defect + hardened the contract tests. Phase 1 reconciliation code
was preserved unchanged (no rewrite).

**BLOCKER fix — Field/mobile edge identity (`mobile/src/screens/Measurements.js` + new `mobile/src/measurementEdges.js`):**
Field was not sending `EdgeIn.ref`, so an ordinary Field PUT would let the backend treat an existing edge
as new (INSERT E2 + DELETE E1), defeating identity preservation. Extracted pure `edgeForEdit`/`newEdge`/
`edgeToBody` into a shared Node-testable module: existing edges now hydrate with `ref = MeasurementEdge.id`;
new edges get one stable temp key; `buildBody().edges` sends `ref = e.ref || e.id || e._k`. The ref rides
through hydrate → edit → buildBody → optimistic cache → offline queue (JSON) → PUT (verified). No Field UX,
queue, or photo behavior changed.

**Contract tests added/strengthened:**
- `mobile/src/tests/edge_identity.node.test.js` (NEW, wired into `npm run test:measurements`): existing edge
  ref survives to the queued PUT; new edge temp ref survives serialization; mixed edges keep distinct ids.
- `backend/tests/test_measurement_sketch_survival.py`: now builds a REAL connected rectangle sketch (4 graph
  edges + facet) embedding `measurement_facet_id`/`measurement_edge_id`/`measurement_penetration_id` + edge
  proposal decision; after a normal Worksheet save asserts the canonical sketch ROW is byte-for-byte
  unchanged (same id/revision_id/structure_id/document_version/document/geometry) and mappings still point to
  the surviving F1/E1/P1. Full cross-revision security matrix: foreign Structure.ref / Facet.ref / Edge.ref /
  Penetration.ref + stale UUID + foreign `structure_id`/`facet_id`/`facet_id_secondary` each → 409 (generic
  wording, no id leak), Rev A AND Rev B unmutated (savepoint atomicity).
- `backend/tests/test_measurement_sketch_clone.py`: now persists a real `MeasurementEdge`, embeds
  `measurement_edge_id`/`relational_edge_id` + `target_type:"edge"`, and asserts clone assigns a NEW edge
  UUID, remaps all edge refs to it, leaves ZERO old edge UUIDs in the cloned doc, and keeps drawing-graph
  edge ids (e1..e4) unchanged.

**Local verification (all PASS):** backend measurement/sketch/photo/takeoff regressions **38 passed** (incl.
strengthened survival + clone); node core 26 / topology 28 / edge_authority 10; office `commands` 18; mobile
`test:measurements` (incl. edge_identity 4) / `test:sketch` (sketch-cache 15 + core) / `test:sync` PASS
against the live pod backend / Expo babel-parse of Field modules OK; ruff F/E9 clean on changed tests.
**PENDING:** user Save-to-GitHub → confirm remote SHA contains all 6 files → all 5 Roof Takeoff Contract jobs
green on that SHA → STOP for independent review. (Agent cannot push / cannot read private Actions.)


## Task 4 Closure Phase 1 — Identity-Preserving Measurement Persistence (2026-06) — CODE COMPLETE & LOCALLY GREEN; CI push pending
Refactored the editable-revision save path from delete+reinsert to **identity-preserving reconciliation**
so a normal Measurement Worksheet save no longer churns child UUIDs and no longer CASCADE-wipes the
associated MeasurementSketchDocuments. Backend-only + minimal frontend edge plumbing (per user 1a-adjusted /
2a / 3a / 4b-minimal).

**Backend (`services/measurements.py`):**
- `replace_children` → new `_reconcile_children`: for structures/facets/edges/penetrations, a server-UUID
  `ref` claims an existing row owned by THIS revision → UPDATE in place (UUID kept → sketch + photos
  survive); temp/absent ref → INSERT; existing row omitted from the full PUT → DELETE (intentional; sketch
  CASCADE fires by design). Cross-links resolve against BOTH preserved and newly inserted rows.
- Ownership guard: a UUID `ref`/`structure_id`/`facet_id`/`facet_id_secondary` that belongs to another
  revision or no longer exists → **409** with a generic message (never discloses foreign data, never
  silently inserted). Non-UUID temp keys always mean NEW.
- **Summary** handled as a singleton (no ref): present+existing → UPDATE, present+none → INSERT, null →
  DELETE. `MeasurementRevisionExtension.structure_scope` rebuilt from the FINAL structure ids (deleted
  ids drop out).
- Photos: surviving children keep their UUIDs so photos are NEVER moved; only an intentionally-deleted
  child's photos are retained on the measurement revision (`_retain_deleted_child_photos`). Removed the old
  `_relink_replaced_photos` delete/reinsert relink.
- `clone_revision` now builds an old→new **edge map** and passes it to `clone_sketches`; sketch relational
  edge refs (`measurement_edge_id`/`relational_edge_id`, `target_type:"edge"`) are remapped.

**Schema:** `EdgeIn.ref` added (existing MeasurementEdge.id or temp key). No DB migration (UUID PK suffices).

**Frontend (`MeasurementWorksheet.jsx`, minimal plumbing only — NOT Phase 2 UI):** existing edges load with
`ref = MeasurementEdge.id`; new edges get a temp ref; PUT payload sends `edges[].ref = row.ref || row.id ||
row._k`. (Structures/facets/penetrations already sent refs.)

**Tests:** new `backend/tests/test_measurement_sketch_survival.py` (Postgres-backed, hermetic, flush+savepoint
isolation) proves: (1) normal save preserves every child UUID + both sketches survive + photos stay on the
same entity UUIDs (0 moved to revision); (2) omitting a structure cascade-deletes its sketch and retains its
photos on the revision; (3) mixed add/update/delete keeps survivors + sketches; (4) cross-revision ref,
stale UUID, and foreign `facet_id` fallback each → 409, and the revision is unchanged afterward.

**CI (`roof-takeoff-contract.yml`):** survival test + `services/measurements.py` / `schemas_measurements.py`
/ `routers/measurements.py` / `MeasurementWorksheet.jsx` added to BOTH path-filter blocks; the survival test
wired into the `sketch-backend-contract` pytest run.

**Local verification (all green):** sketch backend contract 38 passed (service/concurrency/clone/authz/api +
survival) incl. full measurement/takeoff/photo regressions; node core 26 / topology 28 / edge_authority 10;
frontend editor commands+history 18; Office `CI=false yarn build` succeeds; ruff F/E9 clean on changed
source. **PENDING:** user Save-to-GitHub → confirm remote commit → all 5 Roof Takeoff Contract jobs green
(agent cannot push / cannot read private Actions). STOP for independent review after that.


## Task 4 Closure Pass — PARTIAL (2026-06): CI blocker fixed; large items handed off
Branch `main`, HEAD `827f889` (== the reviewed remote main). Working tree contains verified fixes below;
Field editor / Plan 2 NOT started.

**DONE & verified this pass:**
- **Item 1 (Office CI red — root cause):** the pushed `frontend/yarn.lock` at `827f889` had NO
  `@roofspan/roof-sketch-core` entry while `package.json` requires it → `yarn install --frozen-lockfile`
  failed in `office-build`. Working-tree `yarn.lock` now includes the `file:` entry; `yarn install
  --frozen-lockfile` = PASS and `CI=false yarn build` = success locally. Needs Save-to-GitHub to land.
- **Item 18 (CI enforcement):** `office-build` job now runs `node src/components/roof-sketch/__tests__/
  commands.node.test.js` (18 assertions) before build.

**NOT YET DONE — require a dedicated session (large/interdependent, high-risk to half-ship):**
- Items 2–4: identity-preserving reconciliation for the editable MeasurementRevision whole-document
  replace (currently deletes+reinserts children → CASCADE can orphan sketches / churn mapping IDs);
  add `ref` to `EdgeIn`; sketch-survival regression tests.
- Items 5–6: async save/edit generation race + dirty-from-generation + tests.
- Items 7–9: explicit structure-safe facet mapping UI + edge mapping + edge clone remap
  (`measurement_edge_id`).
- Items 10–14: pending_accept → accepted lifecycle (only promote after authoritative measurement PUT
  succeeds+matches); discard rollback of editor-initiated worksheet changes; pending recovery on reopen.
- Items 15–17: SVG dimension labels (locked wins), real edge snapping w/ interior split, join-edge command.
- Item 19: the full new test matrix for the above.


## Plan 1 Task 4 — Office SVG Roof Sketch Editor (2026-06) — COMPLETE & locally verified
First user-visible Roof Sketch feature. Field editor (Task 6) and Plan 2 imports NOT started. Changes
staged locally on branch `main` (ahead of remote `770037d`); pending **Save to GitHub** + CI run.

**Entry point:** Property → Lead/Inspection detail → Measurements (Measurement Worksheet) → Structures →
each saved structure shows **Sketch Roof** (or **Edit Roof Sketch** if a sketch exists). Gated on a real
structure id (must Save the worksheet first). Read-only for verified/locked revisions (New Revision path
remains).

**New files (frontend/src/components/roof-sketch/):**
- `commands.js` — pure editor commands (add/move/deleteVertex, add/split/delete/setTypeEdge, create/
  delete/pitch/orientation/labelFacet, setScale, setConfirmedEdgeLength, lock/unlockEdge, place/move/
  delete/typePenetration, setProposalDecision, setEditMode). Each returns the next canonical document.
- `historyCore.js` (pure) + `history.js` (React hook) — undo/redo capped at 100, redo cleared after a new
  edit, drag commits via `pushFrom`.
- `sketchApi.js` — GET/list/PUT adapter; parses 409 (conflict+server payload), 422 (validation), locked.
- `RoofSketchCanvas.jsx` — native SVG: zoom/pan, select, connected-graph draw + closing loops, facet-from-
  edges, manual polygon, shared-vertex drag with snapping, penetration place/drag, edge-type colors,
  facet labels, validation shading. `non-scaling-stroke` keeps widths constant across zoom.
- `SketchInspector.jsx` — scale/calibrate, edge (type/confirmed/lock + discrepancy), facet (label/pitch/
  orientation), penetration controls.
- `ProposalPanel.jsx` — shared `deriveProposals`/`compareProposal`; explicit Accept Proposed / Keep Current;
  Unmapped facets cannot write to measurements (Accept disabled).
- `RoofSketchEditor.jsx` — orchestrator (full-screen modal, toolbar, history, load/init, save + dirty/
  conflict/validation states, keyboard Ctrl+Z/Y/Del/Esc, close-confirm).
- `__tests__/commands.node.test.js` — 18 pure command/state assertions.

**Modified:** `MeasurementWorksheet.jsx` (Sketch Roof button per structure; mounts editor; `applySketchProposal`
updates the in-memory worksheet draft `area_sqft`, no auto-save/verify, no takeoff recalc). `frontend/
package.json` + `yarn.lock` (`@roofspan/roof-sketch-core` file: dep). `packages/roof-sketch-core/topology.js`
+ `index.js` + `test/topology.node.test.js` (polygon-CYCLE duplicate normalization: rotation/reversal
equivalent = duplicate; same coords in a different boundary order = NOT duplicate; concave regression tests).
CI workflow path filters extended for the Office sketch files.

**Proposal safety (confirmed):** geometry only proposes; Accept Proposed is explicit and updates only the
mapped Worksheet draft fact + records `proposal_decisions`; Keep Current records rejection; locked measured
edges keep their confirmed LF (discrepancy shown, never overwritten); unscaled sketches emit NO dimensional
proposals; takeoff/estimate are never auto-recalculated.

**Verification (local, all green):** node core 26 / topology 28 / edge_authority 10; frontend editor
commands+history 18; backend sketch suite 6 passed / 0 required skips; regressions takeoff+measurement+
photos 22 passed; mobile measurements/sketch/sync green; Office `yarn build` (CI=false, as the office-build
job runs) succeeds. Testing agent: **15/15 Office UI scenarios PASSED (100%)**, no functional bugs (one
cosmetic note on initial canvas centering). Undo/redo now also flags dirty state (review nit fixed).
PENDING: Save-to-GitHub push + `Roof Takeoff Contract` Actions run (agent cannot push/read private Actions).


## Roof Sketch Foundation — Follow-up: licensing-aware API test + geometry duplicate detection (2026-06)
Two targeted fixes on top of the closure pass. Editors/Plan 2 still NOT started. Changes staged locally,
awaiting **Save to GitHub** (agent cannot push / cannot read private Actions).

- **Hermetic API test now establishes ACTIVE licensing**: `test_measurement_sketch_api.py` calls
  `licensing.service.bootstrap(db)` + `invalidate_snapshot()` before issuing requests. The app's
  `SubscriptionGuardMiddleware` (runs under httpx ASGITransport) blocks guarded `/api/measurements/...`
  routes with 403 `subscription_inactive` when the install is SUSPENDED. A fresh CI DB has no entitlement
  → previously the sketch endpoint was never reached. Dev-mode signing keys auto-generate; bootstrap
  force-refreshes an ACTIVE (`LICENSING_DEV_STATE=ACTIVE`) dev entitlement. Verified locally:
  `effective_state_cached() -> ACTIVE` (business_allowed). Idempotent (no-op when a valid row exists).
- **Duplicate-facet detection now uses CANONICAL resolved polygon geometry** (`topology.js`): keys each
  valid facet by the sorted set of its resolved boundary coordinates (edge-loop-derived for
  connected_graph, vertexIds for manual) instead of comparing raw vertex-id sets. Now catches:
  (a) identical connected edge-loop facets that have NO vertexIds, and (b) identical manual polygons built
  from DIFFERENT vertex ids at the SAME coordinates. New assertions in `topology.node.test.js`
  (now 24 assertions).
- **Local matrix**: node core 26 / topology 24 / edge_authority 10; backend sketch suite 6 passed, 0 skips.


## Roof Sketch Foundation — CLOSURE PASS (2026-06) — code complete & locally green; CI push pending
Follows the earlier hardening pass. Addresses the final GitHub-review blockers. Editors (Plan 1 Task 4/6)
and Plan 2 imports remain NOT started. Base commit `770037d` (== remote main). Changes staged locally,
awaiting **Save to GitHub** (agent cannot push; git writes go through Save-to-GitHub).

1. **CI runs on `main`**: `.github/workflows/roof-takeoff-contract.yml` push branches now include `main`
   (kept PR triggers + sketch path filters). Ensures the contract runs when sketch/measurement files land on main.
2. **connected_graph REQUIRES authoritative edgeIds**: `topology.js` — a connected facet with no/empty
   `edgeIds` is now a HARD error `facet_missing_edges` (moved out of warnings). No vertex-only fallback in
   canonical connected mode. manual_polygon still uses vertexIds.
3. **Single authoritative boundary**: new `resolveFacetBoundary(doc, facet)` in `topology.js` (exported) —
   connected derives points from the ordered edge loop, manual from vertexIds. `proposals.js` now uses it
   (was `facetPoints`→vertexIds), so a connected facet with edgeIds and no vertexIds produces a correct area
   proposal, and a facet with contradictory vertexIds is skipped (never uses the wrong boundary).
   New tests: `packages/roof-sketch-core/test/edge_authority.node.test.js` (10 assertions).
4. **Clone normalizes after remap**: `clone_sketches()` now runs the remapped document through
   `_normalize_document()` (structure/edit_mode/schema_version reconciled with the new row); fails loudly on
   an un-cloneable legacy doc. Clone test asserts row/document metadata agree.
5. **A/B PUT on the REAL route**: `test_measurement_sketch_authz.py` now calls the actual `put_sketch`
   handler (A→A/B→B allowed, cross-rep 403, owner/admin/office broad) instead of only `_scope`.
6. **Hermetic HTTP contract, 0 skips**: `test_measurement_sketch_api.py` rewritten to use httpx
   `ASGITransport` against the real FastAPI app with a `get_current_user` dependency override (generated
   principals, no live server / no password / no arbitrary property). Covers create→v1, update→v2,
   stale→409+server payload, malformed→422, locked→409, and A/B direct-UUID PUT. The old live smoke moved
   to optional `test_measurement_sketch_api_live.py` (skips without RS_TEST_* — not a CI gate).
7-11. Concurrency (2), clone remap, topology hardening, pinned field deps
   (`react-native-svg@15.12.1` + `@roofspan/roof-sketch-core` file:) and test-safety guards all preserved.

**Local verification (all green)**: node core 26 + topology 22 + edge_authority 10; mobile test:sketch (incl
sketch-cache 15) after `npm ci`; backend sketch service/concurrency(2)/clone/authz/api = 6 passed, **0 skips**
(live smoke is the only skip, in its separate optional file); regressions
takeoff/measurement/completion/lifecycle/photos/categories all pass; mobile `test:sync` green against the
pod backend URL. Single Alembic head `e0f1a2b3c4d5`. `server` imports with only DATABASE_URL (CI-safe).
**PENDING**: Save-to-GitHub push to main + actual `Roof Takeoff Contract` Actions run (agent cannot push or
read the private Actions runs).


## Roof Sketch Foundation — FINAL Hardening Pass COMPLETE & GREEN (2026-06)
Branch `agent/roof-sketch-foundation-hardening` (from remote main `7b4ddf9`). STOP condition met — the
Office/Field sketch editors (Plan 1 Task 4/6) and Plan 2 (aerial imports) are NOT started yet, per user.

- **Edge-loop topology authority (`packages/roof-sketch-core/topology.js`)**: connected_graph facets are
  validated from their ordered `edgeIds` (authoritative). Derives the vertex loop from the edge chain;
  if `vertexIds` are also present they must match the same cyclic loop (rotation/reflection) or the facet
  is rejected — two independent boundaries are never allowed. Hard errors: `broken_edge_reference`,
  `open_facet_loop`, `facet_boundary_mismatch`, `self_intersection`, `non_positive_area`, `duplicate_facet`,
  `disconnected_component` (connected mode only), `zero_length_edge`, `dangling_edge`. Warnings (recoverable):
  `possible_overlap` (interiors intersect), `possible_gap` (collinear seam without a shared edge). Manual-polygon
  mode allows independent polygons (disconnected is NOT an error there). New pure helpers exported:
  `edgeLoopVertices`, `sameCycle`, `polygonsOverlap`, `facetComponents`, `edgeMap`.
- **Overlap severity (per user)**: ordinary geometric overlap = warning; duplicate polygon / broken
  connected topology / phantom shared edge / non-positive area / self-intersection = hard error. A
  `possible_overlap` warning never hides a real topology failure (errors are computed independently).
- **Field deps**: `mobile/package.json` now pins `react-native-svg@15.12.1` and the local
  `@roofspan/roof-sketch-core` (`file:../packages/roof-sketch-core`); both resolve; `package-lock.json`
  regenerated for `npm ci` in CI.
- **Backend contracts (Postgres-backed, hermetic)** in `backend/tests/`:
  `_sketch_fixtures.py` (creates its OWN Property/User/Lead, loud teardown, wrong-DB guard, per-loop
  `engine.dispose()`); `test_measurement_sketch_service.py` (sequential CAS + normalization edge cases:
  schema_version 0/-1/"abc", empty/invalid edit_mode, malformed embedded → 422 not 500; clone + lock);
  `test_measurement_sketch_concurrency.py` (TWO real DB sessions: existing-row row-lock CAS race AND
  first-create unique-index race — the loser gets SketchConflict); `test_measurement_sketch_clone.py`
  (structure/facet/penetration/proposal target ids remapped, stable drawing-graph ids untouched);
  `test_measurement_sketch_authz.py` (two-salesperson A/B on list/GET/PUT: A→A/B→B allowed, cross-rep 403,
  owner/admin/office broad — uses fabricated principals, no real password); API test hardened with a
  same-DATABASE_URL guard + verified delete (no silent swallow).
- **CI enforcement** (`.github/workflows/roof-takeoff-contract.yml`): added branch + sketch path filters;
  fixed the stale Alembic single-head guard to `e0f1a2b3c4d5` (+ DATABASE_URL for the offline `heads` step);
  new `sketch-core` job (node `npm test`) and `sketch-backend-contract` job (postgres:16 service →
  `alembic upgrade head` → the 5 sketch pytests); mobile-contract now runs `npm run test:sketch` and
  babel-parses `sketchCache.js`.
- **Verified locally**: core 26 + topology 22 node assertions; field sketch-cache 15; backend 5 passed /
  1 skipped (API integration passes end-to-end when RS_TEST creds are supplied); full combined suite
  (sketch + takeoff + measurement) 26 passed, 1 skipped — multi-event-loop stable. NOT pushed (use Save to GitHub).


## Mobile — heartbeat + tap-to-sync chip + per-photo error detail (2026-06)
- **Keepalive heartbeat (`transport.js`):** `startTunnelHeartbeat()` (singleton, 20s) pings public `GET /api/version` through the tunnel to keep it warm and detect drops within seconds; `stopTunnelHeartbeat()` to stop. `forceReconnect()` tears down the relay socket for an immediate fresh reconnect.
- **Tap-to-sync chip (`SyncStatusChip.jsx`):** now a TouchableOpacity — tapping forces `forceReconnect()` + `runSync()` and refreshes health; shows "Syncing…" while busy; starts the heartbeat on mount. Subtext "· tap to sync".
- **Per-photo error detail (`queue.js` + `More.js`):** pending items now carry a meaningful reason — photos show "Waiting for Office — will upload when reachable" (offline) / "Office server error — will retry" (5xx); non-photos show "Waiting for Office (not reachable)" / `HTTP {s}`, with `errorCode`. Needs Attention renders `m.error` under each pending item (`att-reason-{client_id}`).
- Verified: all files babel-compile; sync lifecycle test passes; `/api/version` returns 200 unauthenticated. Needs EAS rebuild.

## Mobile — live "Connected to Office / Reconnecting…" status chip (2026-06)
- `transport.js`: module-level `_lastOkAt`/`_lastErrAt` updated on every relay response (ok), error frame, timeout, and teardown; exported `transportHealth()` → `{ online, lastOkAt, lastErrAt }` (online = a successful round-trip is more recent than the last error).
- New `components/SyncStatusChip.jsx`: polls `transportHealth()` + `lastSyncAt()` every 4s; green "Connected to Office" vs amber "Reconnecting…", with "· Last synced {relative}". testids `home-sync-chip` / `more-sync-chip` (+ `-label`, `-last`).
- Wired into `Home.js` ("My Day") and `More.js` (Sync status). Makes silent sync failures visible. Babel-compiles. Needs EAS rebuild.

## Mobile photo capture — trigger sync immediately (2026-06)
- `PhotoSection.persistAndQueue` queued the photo but never triggered a sync, so photos sat until the next trigger (and the message said "will upload when online" regardless of connectivity). Now calls `syncNow()` right after queuing (fire-and-forget) and shows an accurate "Uploading to Office now (or as soon as reachable)" message. Combined with the transport stale-socket reconnect fix, this delivers photos promptly. Babel-compiles. Needs EAS rebuild.

## Mobile sync stuck after initial connect + delete stuck items/photos (2026-06)
- **Likely root cause of "sync only works on initial connect / last_seen stops":** `RelayTransport._connect()` reused `this.ws` whenever `readyState === 1`, but a WebSocket killed by a proxy/idle-timeout keeps reporting OPEN before `onclose` fires. Requests were sent into the dead socket → 30s hang → never synced, and the socket was never torn down so every later request reused it. Fix (`transport.js`): added `_teardown()` and call it on request timeout AND send failure, so the next sync reconnects fresh (fires a new authenticated `hello`, updating last_seen).
- **Delete stuck items / photos (`More.js`, `sync.js`):** pending items (incl. photos) previously had NO remove action — only failed did. Added: per-item "Remove"/"Delete photo" button on pending items; `removeAllStuck()` (removes pending + failed) wired to a "Clear all stuck" bulk button (replaces "Remove all failed"); all with Undo. `removeMutation` already removes any state by client_id.
- Verified: all three files babel-compile; sync lifecycle node test passes. These are MOBILE changes → require an EAS/dev rebuild.
- **Still needs live diagnosis:** full sync + photo delivery + last_seen run through the live mobile→relay→Office tunnel, which can't be exercised in this preview. The transport fix is the most probable cause of the "initial-connect-only" symptom; photos also require the local-storage backend (prior fix) deployed. Ask user for relay/Office logs or the on-map error text if it persists after rebuild+deploy.

## Office — photo download + bulk geocoding backfill (2026-06)
- **Photo download:** `PhotoGallery.jsx` lightbox now has a "Download full-size" button (anchor on the auth-fetched blob URL, filename `roofspan-{category}-{id8}.jpg`). Frontend compiles clean.
- **Bulk geocoding backfill:** new `POST /api/properties/locate-unresolved?limit=N` (MANAGE_ROLES) in `routers/properties.py`. Iterates RentCast properties not yet resolved, runs `locate_property_now` (Mapbox Permanent Geocoding), skips already-resolved (saves quota). Returns categorized report: `resolved / unresolved_no_match / skipped_no_street_address / failed / skipped_already_resolved`.
- **Verified:** Mapbox geocoding token configured (len 93) and functional — "1600 Amphitheatre Parkway" → status `located`, rooftop, 37.422525/-122.0855, HTTP 200. On this pod the 156 unresolved are synthetic fixtures ("P-DNK", 2.5,2.5, no street address) → all `skipped_no_street_address` (0 real failures). Live Office has real RentCast addresses → will resolve. geojson already serves 788 placed properties.
- **Run on live:** owner/admin `POST /api/properties/locate-unresolved` once after deploy to place the real unresolved addresses. (A one-click Office admin button is a good next add.)

## Office — field photo thumbnails on property + visit history (2026-06)
- `PhotoGallery.jsx` already rendered property-level field photos (auth'd blob object URLs, lightbox with uploader/timestamp). Added a `hideWhenEmpty` prop (renders nothing while loading/empty) for quiet nested use.
- `PropertySheet.jsx`: each visit in the History list now shows a compact `PhotoGallery` (`recordType="visit"`, `hideWhenEmpty`), so roof/exterior shots taken during a specific visit appear right under that visit — in addition to the existing all-property gallery.
- Backend already supports `record_type=visit` for photo upload + list. Verified e2e on-pod: create visit → upload visit photo (201) → list returns it (count=1). Frontend compiles clean.
- Note: visually confirming the sheet requires placed property pins on the map (many are currently unresolved) — the Mapbox geocoding backfill would surface them.

## Relay device credential — one-time legacy backfill + closed fallback (2026-06)
- Added `_authorize_or_backfill_credential(db, device, credential)` in `relay/server.py`, wired into BOTH the mobile WebSocket `/mobile` `hello` (primary connection) and the tile-ticket mint (`_authenticate_relay_device`):
  - `credential_hash` present → enforce (constant-time compare) as before.
  - `credential_hash` NULL + a credential presented → ADOPT it (store sha256, commit) — one-time backfill; the device is fully enforced from then on.
  - NULL + no credential → deny (this REPLACES the prior temporary tiles-only fallback, so it's more secure).
- Effect: legacy devices quietly upgrade to a durable per-device credential on their next connect; real devices (already have `credential_hash`) are unaffected.
- Verified end-to-end on-pod (mint path): NULL→adopt (200, hash = sha256(cred)); wrong cred later → 403; correct cred → 200; NULL+empty → 403 (no adoption). Server-side only; no mobile rebuild.

## Mobile photos not syncing to Office — local filesystem storage (2026-06)
- **Root cause:** `POST /api/mobile/photos` calls `services.object_storage.put_object`, which uploaded to the **Emergent managed object-storage proxy** (`integrations.emergentagent.com`) using `EMERGENT_LLM_KEY`. On a self-hosted Windows Office that key/proxy isn't configured/reachable → `put_object` raised → endpoint returned **502** → mobile treated 5xx as transient → photos stuck **"Pending"** forever (non-photo mutations synced fine because they don't touch storage).
- **Fix (`services/object_storage.py`, server-side only):** dual backend. Uses **local filesystem** when `PHOTO_STORAGE_DIR` is set OR when `EMERGENT_LLM_KEY` is absent (self-hosted auto-fallback). Photos are written under that dir using the same relative object path stored on the `Photo` row (`roofspan/photos/{record_type}/{record_id}/{uuid}.{ext}`); `get_object` reads from there. Path-traversal components are stripped. The Emergent proxy path is preserved for the hosted/cloud preview (`EMERGENT_LLM_KEY` set + `PHOTO_STORAGE_DIR` unset).
- **Self-hosted config:** set `PHOTO_STORAGE_DIR=C:\Program Files\RoofSpan Office\Images` in the Office backend env. If unset and no cloud key, it defaults to `<backend>/data/photos`.
- **Verified end-to-end on-pod** (with `PHOTO_STORAGE_DIR` set): upload → 201, file written to the local dir with the expected folder structure, `GET /photos/{id}/content` → 200 image/jpeg, idempotency replay returns same photo (no duplicate). No mobile rebuild required — the stuck photos sync on next "Sync now" once the Office backend has this fix.

## Mobile map — ROOT CAUSE of "Imagery unavailable": legacy devices had NULL credential_hash (2026-06)
- **The real blocker:** the tile-ticket MINT (`POST /api/relay/tile-ticket`, `_authenticate_relay_device`) rejected any device whose `MobileDevice.credential_hash` was NULL with `device_auth_failed` (403) → mobile got no ticket → `satelliteUrl` null → persistent "Imagery unavailable — tap to retry". `credential_hash` is only set by `resolve_pairing`, but the column was added by a later Control-Plane migration, so **every device paired before that feature carries NULL**. The WebSocket tunnel kept working because it authenticates via the durable public-key signature, not `credential_hash` — which is why leads/area/pins loaded but satellite never did. Confirmed on-pod: all devices have `credential_hash=NULL`; mint returned `device_auth_failed`.
- **Fix (`relay/server.py` `_authenticate_relay_device`):** enforce the durable credential ONLY when `credential_hash` is present; legacy devices with NULL `credential_hash` that are still ACTIVE + paired + entitled may obtain a tile ticket (grants org-level imagery only, never user data). Verified end-to-end on-pod: mint now returns **200 + a valid ticket** for a NULL-credential ACTIVE device, and `read_ticket` decodes it.
- **Also (org-level hardening):** tile ticket no longer requires the user token — `TileTicketRequest.token` optional, `mint_ticket` uses a `-` placeholder, `read_ticket` requires only iid+did (`relay/tickets.py`). Mobile `mintTileTicket` now token-optional and returns `{ticket,status,detail}`; `MapScreen` surfaces the real failure reason ("Imagery unavailable: <detail>").
- **DEPLOY:** entirely server-side (Office backend serves `/api/relay/*`). **The user's CURRENT mobile build works once the backend is deployed — no rebuild required.** The mobile diagnostic/token-optional tweaks are optional niceties for the next build.

## Mobile map — org-level tile authorization (decouple imagery from per-user session) (2026-06)
- **User report:** on the rebuilt app the Satellite/Buildings switcher now shows (prior fix worked) but tiles fail with "Imagery unavailable — tap to retry". Root cause: the tile proxy (`/api/map/tiles/satellite`, `/api/map/tiles/buildings`) required `get_current_user`, and the relay forwarded the **individual salesperson's access token**; when it expired, org imagery broke. The MapTiler key is org-level, so tile serving must not depend on a single user.
- **Fix (server-side only — no mobile rebuild needed):**
  - `core.py`: `create_tile_token()` (short-lived, 10 min, `{"type":"tile"}`, HS256 same secret) + `require_tile_access` dependency accepting `type in {"access","tile"}`.
  - `routers/settings.py` `satellite_tile` + `routers/building_tiles.py` `buildings_tile`: now `Depends(require_tile_access)` instead of `get_current_user` (browser app still authorizes via its access token).
  - `relay/tunnel_client.py`: the Office connector swaps the forwarded token for a fresh office-signed **tile token** on `GET /api/map/tiles/*`, so tunnelled tile fetches never depend on a rep's (expiring) session. Relay can't forge tile tokens (no office JWT secret).
- **Verified (curl matrix):** tile-token & access-token → 403 (reached MapTiler w/ fake key = authorized; real key = 200 image); no-token / expired-access / refresh-token → 401; tile-token on `/api/auth/me` and `/api/mobile/leads` → 401 (type gating intact). Backend healthy.
- **Deploy note:** this is Office-backend code — the user must deploy the updated Office backend; their current rebuilt mobile app works with it unchanged.

## Mobile map — Satellite option "disappeared": robustness fix + diagnosis (2026-06)
- **Not removed:** satellite is still the 2nd basemap button; "Buildings" became a separate overlay toggle (from the prior fork's "Buildings Over Satellite" work, which was bundled into commit ae720e0). The whole `basemap-switcher` was *silently hidden* whenever `imageryReady` was false.
- **Root cause of it vanishing:** the switcher gated on `imageryReady = NATIVE_MAP_OK && maptiler_configured && satelliteUrl && buildingsUrl`. `satelliteUrl` is null until a tile ticket is minted; and `maptiler_configured` is false when the Office has no usable MapTiler key. On this pod `/api/map-config` returns `maptiler_configured:false` — the most likely reason on the user's build too.
- **Fix (`MapScreen.js`):** introduced `imageryAvailable = NATIVE_MAP_OK && cfg.maptiler_configured`; the Satellite/Buildings switcher + pin-color modes now show whenever imagery is available (never silently vanish). Tile ticket is minted **on demand** via `ensureTicket()` when Satellite/Buildings is tapped (in addition to the eager mint in `load()`), with a "Loading imagery… / tap to retry" hint overlay. Guarded the satellite raster + `mapStyle` against a null URL (no black screen). **Fixed the broken Buildings overlay** — render now keys off `overlayBuildings && buildingsUrl` instead of the impossible `activeBase === "buildings"`. `imageryReady` now only gates offline prefetch (which truly needs a ticket).
- **User action to restore Satellite:** RoofSpan Office → Settings → Integrations → MapTiler → paste + enable API key (then Settings → Maps → enable Satellite). Without a usable MapTiler key `maptiler_configured` stays false and no imagery can be shown.
- Verified: babel compiles; mapconfig/canvass/sync node tests pass. Native map needs on-device (EAS/dev build) verification — cannot render in the web harness.

## Website — Territory intelligence banner, hero map callouts, lightbox captions (2026-06)
- **Lightbox captions:** every gallery item now carries a one-line `desc`; the lightbox figcaption shows title + description (`Gallery.jsx`).
- **Hero map callouts:** subtle frosted pills ("8,029 properties", "Canvass sections") overlay the satellite AppMock, revealed with a `.callout` CSS keyframe (`Hero.jsx`, `globals.css`).
- **Territory Intelligence banner:** new full-width `TerritoryBanner.jsx` (client) — satellite map as a navy-gradient backdrop with 4 stat cards (8,029 mapped · 3,652 located · 7,529 checked · 100% coverage) that fade/rise in on scroll via IntersectionObserver (respects reduced-motion). Inserted after `BigThree` in `page.jsx`.
- Verified: `yarn build` passes; screenshots confirm hero callouts, banner stat reveal, and lightbox caption all render. Needs redeploy via Save to GitHub → Vercel.

## Website — Real RoofSpan Office map screenshots (2026-06)
- Replaced the placeholder `office-map.jpg` with three REAL Office map captures the user provided, optimized to JPEG (satellite clustered 447KB, property pins 362KB, property detail 157KB) in `public/screenshots/`.
- `Gallery.jsx` OFFICE row now shows: Satellite Territory Map, Property Pins, Property Detail (+ existing Jobs, Dashboard). `Hero.jsx` and `Sections.jsx` AppMock now use `office-map-satellite.jpg`. Old `office-map.jpg` removed (no remaining references).
- Verified: `yarn build` passes; static `out/` serves all three images (200); hero + product-tour screenshots confirm correct rendering. Needs redeploy via Save to GitHub → Vercel.

## Mobile — Silent session renewal (refresh tokens) + More page scroll fix (2026-06)
- **Root cause of "not everything syncs" (HTTP 401):** the access JWT expires after 12h (`ACCESS_TOKEN_EXPIRE_MINUTES=720`) and there was NO refresh mechanism. Once a rep's token expired, queued mutations failed with 401 while cached screens still looked fine, so the rep never realized they were silently logged out.
- **Fix — refresh tokens with rotation + reuse detection:**
  - Backend: new `refresh_tokens` table (migration `f2a3b4c5d6e7`, server-tracked jti + family). `core.py` adds `create_refresh_token`/`decode_refresh_token`/`new_token_id` (60-day default TTL, `REFRESH_TOKEN_EXPIRE_DAYS`). `auth.py`: login now returns `refresh_token`; new `POST /api/auth/refresh` (no access token required) rotates the token and detects reuse (replaying a rotated token revokes the whole family); `logout` revokes the presented family (or all of the user's tokens). `TokenResponse.refresh_token` added (optional — web ignores it).
  - Mobile: `auth.js` stores the refresh token in SecureStore (`saveTokens`/`getRefreshToken`/`clearTokens`) and exposes a module-level session-expired handler (AuthProvider clears the user → app returns to Login; offline queue preserved). Login now kicks a `syncNow`. `api.js` adds single-flight `refreshAccessToken()`; both interactive requests (`api.get`/`api.request`) and the offline queue (`send`) retry once after a silent refresh on 401. If the refresh token itself is rejected, tokens are cleared and `notifySessionExpired()` fires.
- **More page scroll:** root `View` → `ScrollView` so the full "Needs attention" list is reachable.
- Verified: backend curl covers login/refresh/rotation/reuse-detection/family-revoke/logout (all pass). New `mobile/src/tests/refresh.node.test.js` proves a queued lead stuck on 401 silently refreshes → SYNCED (no duplicate on retry) and fails cleanly with a dead session (7/7 pass). Sync lifecycle + map/canvass/pairing/transport node tests pass. All changed RN files babel-compile. Native scroll needs a dev-build glance. Not yet pushed — use Save to GitHub.


## Mobile — satellite/building tiles now load (ticket via URL) (2026-06)
- Root cause of blank satellite/building imagery on device: MapLibre-native raster/vector sources do NOT reliably send custom headers on tile requests, so the `X-RoofSpan-Tile-Ticket` header approach failed → relay returned 401 → blank (satellite showed only the bg; buildings showed no footprints while OSM/street worked because it's an unauthenticated public URL).
- Fix: `tiles.js tileTemplate(pairing, kind, ticket)` now appends the short-lived ticket as `?t=<ticket>` (the relay tile endpoint already accepts `t` as well as the header). `MapScreen.js` stores the minted ticket string and builds satellite/buildings URLs with it; `imageryReady` now requires the ticket. Header still set as a harmless secondary. Verified `?t=` auth end-to-end (returns 503 office_offline = decoded + routed, not 401).
- Combined with the prior layering fix (background-only style for satellite), satellite + building tiles should render on device like Office. Needs dev-build confirmation (live Office tunnel + MapTiler key).


- **Satellite bug fix (`MapScreen.js`):** root cause — satellite tiles rendered as a child raster ON TOP of the opaque OSM base from `mapStyle`, but child layers sit under/behind the style base, so OSM covered satellite (you saw the street map). Fix mirrors Office (which hides OSM for satellite): when `activeBase === "satellite"` the MapView now uses a background-only style (`SATELLITE_BG_STYLE`) so the satellite raster child is the visible base. Street/Buildings unchanged (OSM style + buildings overlay).
- **Undo remove (`More.js` + `sync.js`):** `removeMutation`/`removeAllFailed` now return the removed rows; new `sync.restoreMutations(list)` re-inserts them. Sync Center shows a 6s "Removed N failed upload(s) — Undo" bar (rendered outside the attention list so it persists after the list empties) for both single and bulk removes.
- Verified: files babel-compile; `photo.node.test.js` 6/6 pass. Native satellite render needs a dev-build check (MapTiler configured in Office). Not yet pushed — use Save to GitHub.


## Mobile — Sync Center bulk recovery (2026-06)
- Added "Retry all" (runs `syncNow` → revives retryable failed photos + processes pending) and "Remove all failed" (scoped bulk delete, confirmation shows the count) to the More screen's "Needs attention" section; buttons appear only when `counts.failed > 0`.
- New `storage.removeFailedMutations()` (DELETE state='failed' for active scope only) + `sync.removeAllFailed()`. Never touches pending/synced/conflict rows or other scopes.
- Verified: files babel-compile; `photo.node.test.js` 6/6 pass. Native check via dev build. Not yet pushed — use Save to GitHub.


## Mobile — Auto-retry backoff + Conflict resolver shortcut (2026-06)
- **Auto-retry backoff (`sync.js`):** while transient work remains, sync re-runs on exponential backoff (15s→30s→60s→2m→5m, capped). Retryable failed PHOTOS are quietly revived to pending each pass (capped at 6 auto-attempts) so reps rarely tap Retry. Backoff resets on reconnect, foreground, new mutation, and manual Sync. Permanent failures (`photo_file_missing`/`photo_unreadable`/`photo_unsupported_type`/413/415) are never auto-retried — classified by new pure `queue.isPermanentFailure(m)`.
- **Conflict resolver (`More.js`):** conflict items in the Sync Center now have a "Review & update" button that opens the affected record via nested navigation (`routeFor` maps lead/job/visit/inspection/photo → LeadsTab/LeadDetail, JobsTab/JobDetail, Map/Property).
- Tests: `photo.node.test.js` **6/6** (added `isPermanentFailure` classification test). All changed RN files babel-compile. Full suite: only the pre-existing unrelated `sync.node.test.js` network 404 fails. Native behavior needs a dev-build check. Not yet pushed — use Save to GitHub.


## Mobile — Replace Photo + Sync Center (2026-06)
- **Replace Photo:** failed photo items in `PhotoSection.js` now have a "Replace" action (Take photo / Library) that re-shoots without losing category/note/record — new `sync.replacePhoto(client_id, photo)` swaps the local file, keeps the SAME idempotency_key, resets to pending, and re-syncs. Refactored capture into shared `captureFrom`/`buildPhoto` helpers.
- **Sync Center:** the More screen "Needs attention" list now has per-item **Retry** and **Remove** (confirmed) on failed uploads so reps can recover any failed item in one place; removal is scoped to the single mutation (other offline work untouched).
- Verified: all touched RN files babel-compile; `photo.node.test.js` 5/5 still pass. Native interaction needs a dev-build check. Not yet pushed — use Save to GitHub.


## Mobile — photo capture crash + failed photo sync FIX (2026-06)
- **Root cause:** `queue.js makeMutation()` didn't accept/persist `photo`, so the object passed by `PhotoSection.persistAndQueue` was dropped → (1) `m.photo.uri` deref crashed the UI, (2) `api.send` `if (m.photo)` was false → photo POSTed as JSON → HTTP 422.
- **Fixes:** `queue.js` — `makeMutation` now persists `photo`; added pure helpers `isPhotoMutation/validatePhotoMeta/buildSendPlan/photoErrorLabel` + `SUPPORTED_PHOTO_TYPES`; 4xx errors enriched (errorCode + friendly message). `api.js send` uses `buildSendPlan` (photo → multipart, malformed → deterministic local_failure `photo_file_missing`, never JSON), plus lazy Expo FileSystem existence/size check. `PhotoSection.js` crash-safe render (placeholder "Photo file unavailable"/"Photo needs attention"), Retry + Remove (confirm) recovery controls, MIME/fileName from ImagePicker + local unsupported-type reject. `storage.removeMutation` (scoped single-row delete) + `sync.removeMutation`.
- Metadata survives capture→queue→SQLite→restart→retry; idempotency_key unchanged (dedup preserved). Backend `POST /api/mobile/photos` unchanged (201, multipart file/record_type/record_id, replayed dedup) — matches client.
- Tests: new `src/tests/photo.node.test.js` (5 pass) — persistence, JSON durability, send-plan, full offline lifecycle (restart→multipart→201→synced→idempotent retry, single record), malformed-legacy no-crash. Proved old makeMutation fails the regression. All RN files babel-compile. Pre-existing `sync.node.test.js` network 404 unrelated. Device/Relay/camera lifecycle needs a dev-build check (can't run here). NOT yet pushed — use Save to GitHub.


## Marketing site — differentiator & positioning upgrade (2026-06)
- Repositioned `roofspan-website` from "generic roofing CRM" to the full property→canvass→rep→lead→job→materials story. No redesign; built on existing Next.js/Tailwind/design system.
- Hero: new headline "From neighborhood to finished roof." + verified body + value-line chips ("Know the property. Assign the rep. Win the job. Order the materials. Run the roof."). Hero visual now Territory Map + Mobile My Area. Status badge/CTAs/pricing preserved.
- New sections (`Sections.jsx`): `BigThree` ("More than roofing CRM" — Property Intelligence, Territory & Canvass, ABC Supply), `MapToMaterial` (7-step lifecycle, id=how-it-works), `MobileArea` ("Give every salesperson their own area", id=sales), `AbcSupply` (dedicated, id=abc). Improved `Product` cards + 6 `Differentiators`. FAQ expanded (property/canvass/My Area/ABC/ownership) via `content.js` (also feeds FAQ schema).
- Accuracy rules honored: owner-occupied/non-owner-occupied only (no renter identity); "available info varies by source/location"; ABC Supply named (no multi-supplier claims); pricing≠availability note; offline = "locally cached + queued updates that sync"; pricing/commercial truths unchanged (config.js untouched for pricing).
- Nav (`config.js SITE_NAV`): Product / Sales & Canvassing / ABC Supply / Product Tour / Pricing / Data & Security / FAQ (anchor nav). Gallery reordered (Office: Map→Jobs→Dashboard; Field: My Area→Leads→Jobs→My Day) with updated titles/alt.
- SEO (`layout.jsx`): new title "RoofSpan — Roofing CRM, Canvassing & Operations Software", broadened description, keywords, SoftwareApplication `featureList`, FAQ schema auto-updates.
- Tests: `yarn build` static export OK; Jest **12/12**; Playwright E2E **1/1** (updated hero assertion). NOTE: not yet pushed — user must use "Save to GitHub" (agent cannot push).


## Mobile Field map — relay secret, offline prefetch, progress pins (2026-06)
- **Relay ticket secret wired:** centralized in `relay/config.py` as `TICKET_SECRET` (env `RELAY_TICKET_SECRET`); `tickets.py` now uses it so all relay nodes share one key. Added to `require_production_config()` (REQUIRED in production/multi-node). Set a stable key in `backend/.env` for local/preview. Proven: a ticket minted before a backend restart still decodes after (returns 503 office_offline, not 401) — stable across restarts/nodes.
- **Offline prefetch:** `src/offlineTiles.js` `downloadSectionArea()` builds an OSM+satellite style file and creates a MapLibre offline pack for the selected canvass section's bbox (zoom 13–18). "Download area for offline" button in the map header shows progress % / saved ✓ / retry.
- **Progress pins:** new "Occupancy | Progress" color-mode toggle. Progress mode colors pins by door-knocking status — Knocked today (green), Callback (blue), Not home (amber), Contacted (teal), Not visited (slate), Do Not Knock (red) — derived from `last_outcome`/`last_visited_at`. Legend switches with the mode.
- Tests: relay suite **25/25** (incl. cross-restart ticket stability). Mobile files babel-compile clean. Native rendering (progress pins, offline pack download/serve) needs a device dev-build check.
- Ops: for the hosted relay, set `RELAY_TICKET_SECRET` env (Fernet key) on every node; production startup now fails clearly if it's missing.


## Mobile Field map — ticket hardening, filter chips, offline cache (2026-06)
- **Tile ticket hardening (security):** replaced creds-in-URL tile auth with short-lived encrypted tickets. New `POST /api/relay/tile-ticket` (device creds + user token in BODY only) mints a Fernet-encrypted ticket (`backend/relay/tickets.py`, TTL 30m, key from `RELAY_TICKET_SECRET` or per-process). `GET /api/relay/tiles/{kind}/{z}/{x}/{y}` now reads the ticket from the `X-RoofSpan-Tile-Ticket` header, re-validates the device is still active/paired/entitled (prompt revocation), then routes with the embedded token. Tile URLs are now secret-free AND stable. Mobile: `src/tiles.js` (`mintTileTicket`, `tileTemplate`) + `MapLibre.addCustomHeader(...)` global header.
- **Filter chips:** All / Owned / Rented / Unknown chips on the mobile map header filter both pins and the list (`matchesFilter` on `owner_occupied`), mirroring Office occupancy filters.
- **Offline tile cache:** stable tile URLs let MapLibre's ambient cache serve recently viewed satellite/building tiles offline; cache raised to 120MB via `offlineManager.setMaximumAmbientCacheSize`.
- Tests: `test_relay_tiles.py` rewritten for the ticket flow — **10 pass** (mint auth 403s, mint success, unknown kind 404, missing/invalid ticket 401, offline 503, revoked-after-mint 403, full authorized route→404 w/o MapTiler, bad token→401). Full relay suite **25/25**. Mobile files babel-compile clean; native rendering still needs a dev-build check.


## Mobile Field map — Satellite/Buildings + colored pins & legend (2026-06)
- Goal: bring the RoofSpan Office map's Satellite & Buildings base views and the colored-pin legend to the RoofSpan Field (mobile) map.
- Colored pins (mobile `MapScreen.js`): data-driven `circleColor` matching Office — Owned `#16A34A`, Rented `#D97706`, Unknown `#64748B`, Do Not Knock `#DC2626` (from `theme.js` `PIN`). On-map legend overlay + colored dots in the fallback list. Uses `owner_occupied`/`do_not_knock` already present in `/api/mobile/canvass-sections/{id}/properties`.
- Base switcher (Street/Satellite/Buildings) shown only when `map-config.maptiler_configured` AND device paired + user token available. Satellite = RasterSource(512); Buildings = VectorSource `sourceLayerID:"building"` residential vs other fill/outline (mirrors Office colors).
- Satellite/Building TILE DELIVERY (chosen option a — Relay passthrough): new authed endpoint `GET /api/relay/tiles/{kind}/{z}/{x}/{y}` in `backend/relay/server.py`. Authenticates the device (installation ACTIVE + device paired + credential HMAC + entitlement, reusing the mobile-WS chain), then routes the tile request down the SAME installation tunnel to the Office's MapTiler proxy (`/api/map/tiles/...`). MapTiler key never leaves the Office. Mobile builds tile URLs via `config.js relayHttpBase()` with `iid/did/dc/tok` query params.
- Tests: `backend/tests/test_relay_tiles.py` — 6 pass (unknown kind→404, unpaired→403, bad cred→403, no tunnel→503 office_offline, full authorized passthrough routes to Office→404 w/o MapTiler, bad user token→401). Existing `test_relay.py` (15) still green. Mobile files babel-compile clean; native map rendering must be verified on a dev build (can't e2e native maps here).
- FOLLOW-UP (security hardening): tile URLs currently carry `device_credential`+user JWT as query params (HTTPS-encrypted in transit but may land in access logs). Consider short-lived signed tile tickets.


## Marketing site — real app screenshots (2026-06)
- Product tour gallery: `components/Gallery.jsx` (client) — 3 Office screens (Dashboard, Jobs, Territory Map) in browser frames + 4 Field/Mobile screens (My Day, Leads, Jobs, My Area) in a phone lineup. Click any screen → full-size LIGHTBOX (backdrop, prev/next, Esc/arrow keys, close, caption). Replaced the old static `ProductProof` block in `app/page.jsx` (ProductProof now dead code in Sections.jsx). Removed the "This website" card from DataSecurity (now 2 pieces: Office + Mobile).
- Assets in `public/screenshots/` (PIL-optimized: office pngs capped 1600w, map cropped to clean canvas as .jpg, mobile pngs capped 800w).
- Replaced the CSS-drawn `AppMock`/`PhoneMock` placeholders on `roofspan-website` with REAL captured screenshots of the running apps.
- Office (desktop, 1440x900, logged in as owner): captured Dashboard + Jobs via Playwright/Chromium against the live preview.
- Mobile (phone frame): the Expo app is native-only and crashes on web (`createPermissionHook` from expo-camera). Used a temporary `.web.js` harness (App.web.js + cache.web.js/sync.web.js shims — Metro prefers `.web` on web) to render the REAL Home/Leads/Jobs screen components with representative field data; captured, then DELETED the harness (native builds untouched).
- Assets: `roofspan-website/public/screenshots/{office-dashboard,office-jobs,mobile-home,mobile-leads}.png`. `components/ui.jsx` `AppMock`/`PhoneMock` now take `src`/`label`/`alt` props and render `<img>` inside browser/phone frames. Hero = dashboard + mobile-home; ProductProof = office-jobs + mobile-leads (copy updated: "These are real screens...").
- Build + 12/12 Jest tests green.

## Vercel deploy fix + contact email (2026-06)
- Contact email now `support@roofspan.io` everywhere (config default + `.env` + README + Jest test line 79). Site code already used `CONTACT_EMAIL`.
- Vercel 404 root cause: monorepo subdir + Next static export (`output: 'export'` → `out/`, no `routes-manifest.json`). Fix: `framework: null` (treat as static). Added root `/app/vercel.json` (builds `roofspan-website`, output `roofspan-website/out`) and `roofspan-website/vercel.json` (framework null, output `out`). Dashboard: set Framework Preset = Other, Root Directory = roofspan-website.


## RoofSpan Mobile — Salesperson App: P4–P7 DONE (2026-06)
- **P4 My Area Map:** Backend `GET /api/mobile/canvass-sections/{id}/properties` enriched with `last_outcome`, `last_visited_at`, `has_lead` (per signed-in rep) — canvass suite green. New mobile `Property.js` screen (DNK banner, owner, visit history, record-visit incl. DNK optimistic, create-lead-from-property → NewLead with preset, inspection, photos). `MapScreen.openProp` now opens Property; Map wrapped in a `MapStack` (MyArea → Property → NewLead → Inspection). No territory/RentCast/section-edit controls anywhere in mobile.
- **P5 Jobs:** Mobile `Jobs.js` (read-through cache + offline banner) and `JobDetail.js` (cache, status chips, scope/materials read-only, field-note updates, photos) drive the tested `GET/PATCH /api/mobile/jobs/{id}` with If-Match conflict + optimistic cache writes. No blank-create, no delete. Direct-UUID GET/PATCH of another rep's job = 403 (P1 tests).
- **P6 User-specific pairing:** CP migration `e1f2a3b4c5d6` adds `expected_user_id`/`expected_user_label` to `pairing_tokens` + `mobile_devices` (+index). `control_plane/service.create_pairing` binds a token to an Office user; `resolve_pairing` carries the binding onto the device and returns it; `list_devices` exposes it. CP router `/pairing/create` reads the signed body for the binding. Office `licensing/pairing_client.create_pairing(expected_user_id, label)` + new endpoints `POST /api/admin/users/{id}/mobile/pair`, `GET /api/admin/users/{id}/mobile/devices`, `POST /api/admin/mobile/devices/{id}/revoke` (SENSITIVE_ROLES). Office `Users.jsx` "Mobile" button (sales rows only) → Mobile Access dialog (Connect → numeric+token+expiry, regenerate, device list w/ status+last-seen, Revoke). Tokens are server-generated, cryptographically random, short-lived, single-use, user-bound, install-bound; QR carries no password/JWT. Tests: `test_pairing_user_binding.py` (7) + `test_pairing.py` (8) green; per-user pair verified end-to-end in preview (bound to "Sara Rep").
- **P7 My Day dashboard:** `Home.js` rebuilt — My Day stats (open leads / today's jobs / pending sync), sync status bar (label + last-sync + Sync Now + conflict/failure highlight), quick actions (New Lead / My Leads / My Area / My Jobs), assigned area card, "leads needing action" — all salesperson-scoped, no company-wide metrics.
- **Test totals (normal batched runs, all green):** backend — mobile P1/P3 25, mobile_api 11, pairing 8, pairing_user_binding 7, canvass 13-incl, assignments/photo_categories, phase3 (12) + phase4 (21). Mobile Node — scope 7, pairing 11, transport 8, live sync lifecycle. NOTE: running all network-heavy suites in one giant xdist batch causes occasional `requests` connection timeouts (shared single backend) — not regressions; they pass in normal batches/serially.
- **On-device QA still required (RN cannot run in this env):** see final report checklist (iOS+Android): QR + 6-digit pairing from Office user record, expected-user prefill at login, salesperson login, dashboard, leads CRUD + create-from-property, My Area map (MapLibre native build) + section switch + property/visit/DNK, jobs read/update, offline queue + airplane-mode + reconnect auto-sync + relay reconnect, conflict prompt, device-revoked state, cache isolation on user switch.



## RoofSpan Mobile — Salesperson Field App (P1–P3 DONE & TESTED, 2026-06)
Milestone: make Mobile a focused salesperson companion. Office PostgreSQL stays authoritative; Mobile is offline-first (SQLite cache + durable mutation queue). Decisions: Leads use soft-archive (`status='archived'`, reversible in Office, never hard-deleted); Jobs preserve the accepted-Quote→Job workflow (NO blank-create, NO delete from mobile); sequence P1→P7.

- **P1 — Security / API boundary (backend-authoritative) DONE**
  - New `services/mobile_authz.py`: `assert_lead_access`, `assert_job_access`, `property_accessible`/`assert_property_access`, `assert_inspection_access`, `assert_record_access`. Sales reach a Property only via (a) an active canvass section assigned to them, (b) a Lead assigned to them, or (c) a Job assigned to them. Management field roles keep broad access.
  - `routers/mobile.py`: full mobile Lead CRUD — `POST /api/mobile/leads` (server auto-assigns caller, ignores client `assigned_user_id`; create-from-property reuses the Property + dedupes an existing non-archived lead for that property+user; idempotent), `GET /api/mobile/leads/{id}`, `PATCH /api/mobile/leads/{id}` (If-Match 409 conflict), `DELETE /api/mobile/leads/{id}` (soft-archive). Job read/update — `GET /api/mobile/jobs/{id}`, `PATCH /api/mobile/jobs/{id}` (salesperson fields only; status transitions preserve auto-release + completion cost snapshot; no PO/costing internals exposed). `GET /api/mobile/properties/{id}` (scoped). `GET /api/mobile/inspections` + `/{id}` (scoped). Visit-create, inspection create/update, and photo upload/list/content now enforce record access for sales. Leads list excludes archived.
  - Hardened Office routers (defense in depth): `routers/leads.py` PATCH now rejects sales editing a lead not assigned to them; `routers/inspections.py` list/get/patch enforce sales scoping (no UUID enumeration).
  - Tests: `tests/test_mobile_salesperson_p1.py` (25 pass) — own-only Leads/Jobs, direct-UUID GET/PATCH/archive denials, auto-assign on create + no reassign, no blank-job-create, section/property isolation, no mobile section-edit + Office blocks sales, inspection & photo isolation, create-from-property dedupe + idempotency, If-Match conflict. Updated `tests/test_mobile_api.py` (sales visit on unauthorized property is now 403 by design). Regression: phase2/3/4 50, canvass 12, assignments, photo_categories — all green.

- **P2 — Offline data foundation (mobile client) DONE**
  - `src/scope.js` (pure): namespace cache + queue by paired installation AND user. `src/storage.js`: scoped cache keys, `pending_mutations.scope` column (additive migration), `loadPending`/`loadAllMutations` filter to active scope, `countPendingOtherScopes` (never drops other accounts' unsynced work, §29), `setInstallationScope`/`setUserScope`/`getScope`. `src/cache.js`: read-through facade (`cache.leads/lead/jobs/job/sections/sectionProperties/property/mapConfig`) → Office first, fall back to scoped cache (`stale:true`); optimistic `patchCachedList`/`patchCachedDetail`. `src/queue.js`: mutations carry `scope`. `src/sync.js`: scope-aware, single-in-flight guard, triggers on NetInfo reconnect + AppState foreground + relay-reconnect (pairingContext) + dashboard load + manual `syncNow` + on-queue; `pendingSummary` returns counts + human label + `lastSyncAt`; `onSyncChange` emitter. Scope wired in `auth.js` (login/logout) + `pairingContext.js` (installation).
  - Tests: `src/tests/scope.node.test.js` (7 pass) + existing pairing 11 / transport 8 / live-backend sync lifecycle (restart-survival, idempotent retry, conflict-preservation) all green.

- **P3 — Leads (mobile screens) DONE (backend tested; RN UI implemented, not executed here)**
  - `Leads.js` (read-through cache + offline banner + `+ New` header button + "waiting to sync" badge), `NewLead.js` (offline-queued create, optimistic list insert, accepts preset `property_id` for create-from-canvass), `LeadDetail.js` (mobile endpoints, inline Edit name/phone/email/status, field notes, visit outcomes incl. Do-Not-Knock with immediate local DNK, Archive with confirm, optimistic cache writes, offline banner), `Inspection.js` now uses scoped `/api/mobile/inspections`. `App.js` LeadStack adds NewLead + header action. Data-testids on all interactive elements.
  - Backend P3 tests added to `test_mobile_salesperson_p1.py`: lead update + If-Match conflict, mobile inspection list/detail scoping, Office inspection no-enumeration. (37 pass incl. phase3.)

- **REMAINING: P4 My Area/Map (assigned-sections UX, property statuses, offline map data, no territory/RentCast controls), P5 Jobs screens (read/update, field notes, photos, offline; no create/delete), P6 user-specific QR pairing (Office User "Mobile Access" section + single-use/expiring token + expected-user binding + revoke/re-pair; touches control_plane + relay + Office frontend), P7 salesperson Dashboard (My Day, assigned work, sync status/last-sync).**
  - NOTE: Mobile is React Native (Expo) and cannot be run/screenshotted in this environment; P2 pure cores + all backend endpoints are unit/integration-tested. RN screen UIs are validated by code review + the tested cores; on-device QA still recommended.



## Finance — Invoice View / Print / PDF / Email — DONE (2026-06)
- Finance → Invoices now has "View / Send" per invoice → `InvoiceDocumentDialog` renders a clean printable invoice (Company Profile from Settings `app_config.company_profile` + customer + property address + line items + subtotal/tax/total, records-only note).
- Backend (`routers/invoices.py`): `GET /invoices/{id}/document` (render data), `GET /invoices/{id}/pdf` (reportlab PDF via `services/invoice_pdf.py`, `%PDF` StreamingResponse), `POST /invoices/{id}/send` (emails PDF to customer via `services/email_sender.py` → Resend; sets draft→issued; logs `invoice.send`).
- Print = open server PDF and browser-print; Download PDF = blob download; Email = Resend with base64 PDF attachment + short "contact us to pay" message (RoofSpan is records-only). `tax_rate` is stored as a percent (e.g. 8.25) — displayed as-is.
- Email is a single APP-WIDE choke point (`services/email_sender.py::send_email`) — currently STUBBED (`EMAIL_PROVIDER=stub`, default): sends are logged + return a stub id, nothing is delivered; the invoice is NOT marked issued and the UI shows an honest "email delivery isn't switched on yet — use Print/PDF" message. A real transport (SMTP/Resend/SES) plugs into `_send_via_provider` behind `EMAIL_PROVIDER` later and every caller sends for free. View/Print/PDF verified E2E + tested (`tests/test_invoice_document.py`, 3 pass).


## Product
RoofSpan is a commercially distributed roofing business application:
- **RoofSpan Office**: runs locally on Windows (FastAPI backend + React browser UI + local PostgreSQL).
- **Mobile app**: React Native (Expo) companion that connects back to the local Office install via a cloud Secure Relay.
- Distribution is a deterministic Windows build pipeline: PowerShell scripts, PyInstaller (ONEDIR), WiX 5.0.2 Burn bundles, native Windows SCM services via pywin32.

## Preferred language
English.

## Architecture
- `/app/backend/`: FastAPI endpoints, Alembic migrations (`backend/alembic`, `backend/alembic.ini`, `backend/migrations_runner.py`).
- `/app/frontend/`: React browser UI.
- `/app/mobile/`: React Native Expo app.
- `/app/windows/installer/`: WiX 5.0.2 authoring (`bundle.wxs`, `RoofSpan.wxs`, PowerShell scripts).
- `/app/windows/winbuild/`: PyInstaller specs, pywin32 SCM entrypoints (`backend_entry.py`, `relay_entry.py`, `roofspan_service.py`, `db_bootstrap.py`).
- `/app/windows/tests/`: pytest regression suite (Linux-runnable static/parser guards; real MSI/exec smoke tests via GitHub Actions).
- `/app/.github/workflows/windows-build-scripts.yml`: CI proving clean Windows installs.

## Integrations
- Stripe (payments) — requires user API key.
- MapLibre GL JS / MapTiler (maps, ZIP search).
- **ABC Supply** (Desktop only) — Third-Party Aggregator OAuth 2.0 (Auth Code + PKCE). Phased build; see below and `docs/ABC_SUPPLY_INTEGRATION.md`.

## ABC Supply Integration (RoofSpan Office / Desktop only)
Goal: connect each customer's own myABCSupply account for Account/Location/Product/Pricing/Ordering/Notifications. Mobile/website/control-plane untouched. Local PostgreSQL stays authoritative; Relay is webhook transport only (Phase 4). Provider layer: `backend/integrations/abc_supply/`. Router: `backend/routers/abc_supply.py` (`/api/integrations/abc/*`). UI: `frontend/src/pages/admin/AbcSupply.jsx` (`/admin/settings/abc`). Local mock ABC server mounted at `/api/abc-mock` when `ABC_MOCK_ENABLED=true` (must be under /api/* for K8s ingress).

- **[2026-06] Phase 1 COMPLETE & TESTED** — Foundation:
  - Provider abstraction (config/auth/client/exceptions/accounts/locations/schemas), OAuth 2.0 Auth Code + PKCE (S256) connect flow, encrypted (AES-GCM) token storage + auto-refresh + rotation, reconnect_required handling.
  - Account API (search + sold/bill/ship-to + contacts; retired ship-to filtering) and Location API (search branches, get branch).
  - Settings → Integrations → ABC Supply UI: config (env/client id/secret/redirect/webhook), Connect/Reconnect/Disconnect, Test connection, Ship-To + Branch default selection.
  - DB: `abc_integrations`, `abc_account_links` (migration `a7c3f1b9d2e4`). RBAC: config/connect = owner/administrator; read = +office; sales 403. Audit actions `abc.*`.
  - Local mock ABC server (OAuth + Account + Location) for dev/test. Tests: 10 unit + 22 HTTP integration pass; in-browser OAuth round-trip validated (iteration_23). Regression (phase4 + prod_infra) green.
  - **NEEDS ABC DOC/SANDBOX VERIFICATION**: real Sandbox client_id/secret + registered redirect URI; pricing/order/notification service path prefixes (`/api/pricing/v1`,`/api/order/v1`,`/api/notification/v1`) inferred, isolated in `config.py`.
  - Remaining phases: **P3** Ordering + real-time price refresh + idempotency + history/templates; **P4** Notification webhooks via Relay (ORDER_UPDATE/ORDER_INVOICED, idempotent).

- **[2026-06] Phase 2 COMPLETE & TESTED** — Product & Pricing:
  - Product API (`products.py`): `POST /api/product/v1/search/items` (contains/equals filters, embed branches, familyItems), item details, branch availability from embedded branches (Available/Not — never quantity-on-hand). Pricing API (`pricing.py`): `POST /api/pricing/v2/prices` (user token, ≤50 lines, qty/UOM/variation); $0.00 + per-line status normalized to price_status priced|unavailable.
  - PO integration: `PurchaseOrder`/`POLineItem` extended with nullable ABC metadata (migration `b2d5e7c9a1f3`); `POOut.pricing_warning`; `POST /api/purchase-orders/{id}/refresh-price` (explicit, optional apply, recomputes total, never silently overwrites manual). Changing Ship-To/branch clears gathered ABC pricing.
  - RoofSpan API: products/search, products/{item}, products/{item}/image (lazy proxy), pricing. Audit `abc.product.search/view`, `abc.price.lookup/refresh/apply`.
  - UI: `AbcProductSearch.jsx` inside `PODialog.jsx` ABC mode (Ship-To/branch context + unresolved-pricing warning). Generic POs unaffected.
  - Tests: 9 P2 unit + 14 P2 HTTP integration; **55/55 backend + full frontend flow pass** (iteration_24). RBAC (sales 403) + generic-PO regression green.
  - **NEEDS ABC DOC/SANDBOX VERIFICATION**: order/notification path prefixes; product image URLs (future release per docs); recent/frequent/favorite endpoints not implemented (out of P2 need).

- **[2026-06] Phase 3 COMPLETE & TESTED** — Ordering & Order Tracking:
  - Order API (`orders.py`, `/api/order/v2`): `POST /orders` (array body; `requestId`=submission_key), `GET /orders/{n}` & `?confirmationNumber=`; order history/templates (paths NEEDS VERIFICATION, mocked).
  - Submit flow (`purchasing.py`): `abc-submit-review` (validate + MANDATORY fresh price), `abc-submit` (row-lock + re-price + block on change unless accepted + idempotent by submission_key + persist identifiers + PO→ordered), `abc-refresh-status`, `abc-reconcile`. Statuses: confirmed|price_changed|validation_failed|already_submitted|pending|failed|unknown.
  - Duplicate/concurrency: `abc_order_submissions` (submission_key UNIQUE), one confirmed per PO, `SELECT FOR UPDATE` (verified 4-way concurrent → 1 order). Unknown-state (transport/502-504) preserved, never auto-retried; reconcile via history. Receiving/inventory unchanged.
  - PO order fields + migration `c3f6a8b1d2e5`; POOut exposes them (fix in iteration_26). UI: `AbcOrderPanel.jsx` (review→price-change→submit→status/refresh/reconcile) + "ABC Supply Orders" history tab.
  - Tests: 8 P3 unit + 14 P3 HTTP integration; **all pass; frontend flow pass (iteration_26)**. RBAC + generic-PO/receiving regression green. 89 ABC backend tests total.
  - **NEEDS ABC DOC/SANDBOX VERIFICATION**: order-history & template endpoint paths/filters; notification path prefix; real Sandbox credentials.
  - Remaining: **P4** Notification webhooks via Relay (ORDER_UPDATE/ORDER_INVOICED, idempotent, pull-based status already done).

- **[2026-06] Phase 4 COMPLETE & TESTED (MOCK VERIFIED)** — Notifications & Relay Webhook Ingress:
  - Notification API (`notifications.py`, verified `/api/notification/v2/webhooks`): register/list/get/patch/delete; ONE integration webhook (client-credentials), reconciled, max-5 respected, secret AES-GCM encrypted.
  - Public ingress `POST /api/webhooks/abc/orders` (`routers/abc_webhooks.py`): constant-time secret auth (ORDER_UPDATE Authorization; ORDER_INVOICED Authorization OR apiKey — NEEDS SANDBOX VERIFICATION), strong-identifier routing, durable encrypted queue, ACK then deliver.
  - Tables (migration `d4a7b2c8e1f6`): `abc_webhook_registrations`, `abc_order_routes` (registered on Phase-3 submit), `abc_webhook_deliveries` (offline→reconnect deliver-once, bounded retry, dead_letter), `abc_notification_events` (local idempotency, out-of-order guard), `abc_invoice_events`.
  - No auto-receiving/inventory changes; local PG authoritative; central holds transport metadata only. UI: `AbcOrderPanel` push status + ABC Activity + Invoice + auto-update note.
  - Tests: 6 P4 unit + 16 P4 API; **74/74 full ABC+Relay regression, 6/6 UI checks (iteration_27), zero issues.**
  - **NEEDS ABC DOC/SANDBOX VERIFICATION**: ORDER_INVOICED secret transport; live payload/status variations; order-history & template paths; real Sandbox credentials + production webhook registration.
  - **ABC Supply integration (Phases 1–4) COMPLETE.**

- **[2026-06] Delivery Address Review & Editor COMPLETE & TESTED** — Enhancement:
  - ABC Order panel (`AbcOrderPanel.jsx`) shows a "Deliver To" review (`abc-delivery-review`) + edit modal (`abc-delivery-editor`, 9 fields). Physical delivery override defaults from the linked Job's Property/Customer via `_default_delivery()` (READ-ONLY — never mutates Job/Property/Customer), is snapshotted into `abc_order_submissions.delivery`, exposed on `POOut.abc_delivery`, and shown on submitted orders (`abc-submitted-delivery`).
  - **Delivery override is OPTIONAL** (`_validate_delivery`, purchasing.py): empty override → order falls back to the ABC Ship-To account's registered address (submit builder omits `ship_to.address`); a PARTIAL override requires the full street/city/state/ZIP set (else `validation_failed`). Ship-To account is never changed by editing the delivery destination.
  - Fixed regression where delivery was hard-required at submit (broke "ship to Ship-To default" orders and P3/P4 fixtures with no linked job).
  - Tests: new `tests/test_abc_supply_delivery_api.py` (7 pass + 1 env-only skip) + 31/31 ABC unit regression + 7/7 frontend UI flow (iteration_28). NOTE: ABC HTTP suites share an in-memory mock store — run one file at a time (serial), not under xdist.
  - Optional future polish (pre-existing, not a regression): auto-switch the open panel to the submitted view after a confirmed submit without close/reopen.

- **[2026-06] ABC Order Panel Auto-Refresh COMPLETE & TESTED** — Frontend-only UX:
  - `AbcOrderPanel.jsx` now keeps a local `poState` (synced from the `po` prop) and refetches `GET /api/purchase-orders/{id}` right after a confirmed/already_submitted submit, deriving `submitted` from it. The panel transitions to the submitted view IMMEDIATELY (confirmation #, order #, status badge, submitted timestamp, and the exact persisted `abc_order_submissions.delivery` snapshot) with no close/reopen.
  - No-override submissions show `abc-submitted-delivery-default` (ships to ABC Ship-To default); overrides show the exact snapshot (never reconstructed from Job/Property). Unknown → renders `abc-unknown` immediately (no transition); failed/validation_failed → stays in review/error; price_changed → accept → immediate submitted view. Duplicate protection/pricing/delivery validation unchanged.
  - Tests: iteration_29 — 6/6 frontend checks (all 5 submit outcomes + generic PO regression), backend snapshot verification 100%, 38+1skip ABC unit regression green. Zero issues.


## Backup Retention + Copy Health + Restore-From-Copy + ABC Go-Live — COMPLETE & TESTED (2026-06)
- **Local retention**: `local_retention` (schedule.json, default 0=keep all) prunes local backups in BACKUP_DIR to the newest N after each non-safety backup (`prune_local` — always preserves the newest `_safety` undo point; removes companion `.offsite` markers; only RoofSpan files). Saved via `PUT /api/admin/backups/schedule {local_retention}`; UI field "Keep only the newest N backups on this machine".
- **Copy health alert**: `run_scheduled_backup` + the manual copy endpoint record `offsite_last_ok_at`/`offsite_status` via `record_offsite_result`. `GET /api/admin/backups/health` now returns `offsite_enabled/offsite_last_ok_at/offsite_unreachable_days/copy_unreachable` and emits a `warn` badge ("Backup copy unreachable Nd" / "…never reached") when the copy location has been unreachable ≥3 days — surfaced automatically by the existing Dashboard `BackupHealthBadge`.
- **Restore from copy**: `GET /api/admin/backups/offsite-list` lists RoofSpan backups at the configured copy location; `POST /api/admin/backups/restore-from-copy {filename}` stages the file back into BACKUP_DIR (`stage_offsite_for_restore` — source restricted to the configured copy dir + SAFE_NAME, blocks traversal), takes a safety backup, then restores (mirrors `/backups/restore`). UI: "Restore from this location" list with per-file Restore buttons.
- **ABC Go-Live check**: `GET /api/integrations/abc/go-live-check` returns `{ready, is_mock, environment, checks[]}` — critical checks: environment==production, mock OFF, client_id+secret present, connected, required scopes granted (pricing.read/order.read/order.write/account.read); recommended: default Ship-To/branch. UI: "Go-Live check" button + checklist in Admin → ABC Supply (route `/admin/settings/abc`).
- **Tests**: `test_backup_pg_tools.py` (prune_local keep/protect-safety/zero, copy-then-prune, record_offsite_result last-ok preserved, stage_offsite validates), `test_abc_environment_switch.py` (go-live shape/env flag). 39 backup+ABC-switch tests + regressions green; frontend compiles; all UIs verified via screenshot (local-retention row, restore-from-copy list, go-live checklist).


## Windows Backup Hardening (PG discovery, ProgramData, S3 off-site) — COMPLETE & TESTED (2026-06)
- **PostgreSQL executable discovery** (`services/pg_tools.py`): `resolve_executable(pg_dump|pg_restore|psql)` finds the tool explicitly — per-tool env (`ROOFSPAN_PG_DUMP/…`), then `ROOFSPAN_PG_BIN`, then Windows `C:\Program Files\PostgreSQL\<major>\bin` (17→13 newest-first, 64/32-bit roots) + `HKLM\SOFTWARE\PostgreSQL\Installations` registry, then PATH (`shutil.which`, POSIX/dev). Never relies on Windows PATH. `services/backup.py` now invokes all three by resolved full path.
- **Clear error**: missing tools raise “PostgreSQL backup tools could not be located. RoofSpan expected PostgreSQL 16 at C:\Program Files\PostgreSQL\16\bin (could not find pg_dump.exe)…” instead of `[WinError 2]`.
- **Backup location**: `services/backup.py` default is OS-aware — Windows `%ProgramData%\RoofSpan\backups`, POSIX `/data/db/roofspan_backups`; `ROOFSPAN_BACKUP_DIR` override honored; `routers/admin_ops.py` reuses `backup_svc.BACKUP_DIR`. Installer template sets `ROOFSPAN_BACKUP_DIR=C:\ProgramData\RoofSpan\backups`.
- **Off-site (secondary) backup = local filesystem copy, no cloud** (`services/backup.py` + `offsite_backup.py`): after a successful local backup, RoofSpan optionally COPIES it to a customer-selected Windows-accessible directory (another/USB/external drive, NAS, UNC share, or a locally-synced OneDrive/Dropbox/Google Drive folder). Writes `<file>.partial` then atomic `os.replace`; original local backup untouched; `<file>.offsite` marker on success. No AWS/S3, pre-signed URLs, `EMERGENT_LLM_KEY`, `/api/offsite/authorize`, or embedded credentials. The prior S3/pre-signed client was removed. Emergent object storage was moved to `services/object_storage.py` and is used ONLY by unrelated mobile photo upload (left intact).
- **Destination config + validation**: stored machine-level in `schedule.json` (`offsite_dir`, not browser storage); `ROOFSPAN_OFFSITE_BACKUP_DIR` env default. Endpoints: `PUT /api/admin/backups/offsite-location` (save), `POST /api/admin/backups/offsite-location/test` (write/read/delete probe from the service context → friendly status, no raw tracebacks). Enabling secondary copy without a destination is rejected. Secondary-copy failure never marks the local backup failed (statuses tracked separately); destination-unavailable is handled cleanly with no crash/retry-loop.
- **Browse**: WebView2 native host-object bridge `roofspanShell.BrowseForFolder()` (in `windows/shell/Program.cs`, `FolderBrowserDialog`) opens a folder picker; the Backups page feature-detects it and always allows manual path entry. UI (`BackupStatus.jsx`) relabelled from "off-site/cloud" to "Backup copy location" with UNC guidance.
- **Security**: the copy source is restricted to RoofSpan-generated backups (`resolve_path` guards traversal); only the destination is user-controlled; no arbitrary-file copy API.
- **Copy retention (2026-06)**: `offsite_retention` (machine-level in `schedule.json`, default 0=keep all) prunes the copy location to the newest N `roofspan_*.dump` after each successful copy (`prune_offsite`; only RoofSpan files ever removed). Saved via `PUT /api/admin/backups/offsite-location {offsite_dir, retention}`; UI has a "Keep only the newest N backups at this location" field. Tested (prune keeps-newest / zero-keeps-all / non-RoofSpan-file-safe / copy-then-prune).
- **ABC Supply Production switch (2026-06)**: environment is per-install (`sandbox|production`) and switchable in Admin → ABC Supply. Switching environments now forces a clean reconnect — `PUT /api/integrations/abc/config` clears the environment-specific client_id/secret + tokens + identity and sets status `not_connected` (ABC registers separate Sandbox/Production apps). UI confirms the switch and shows a production warning. Real ABC vs mock is controlled by `ABC_MOCK_ENABLED` (unset in production installs → live ABC). Tested (`test_abc_environment_switch.py`: switch clears creds/forces reconnect, invalid env → 422, same-env save preserves client_id).
- **Windows env template** sets `ROOFSPAN_BACKUP_DIR`, `ROOFSPAN_PG_VERSION/PG_BIN`, and `ROOFSPAN_OFFSITE_BACKUP_DIR` (blank default).
- **Tests**: `tests/test_backup_pg_tools.py` (PG discovery, error msg, OS-aware dir, filesystem off-site validate/copy/atomic-partial/no-cloud-deps) + `test_backup_status`/`test_cron_backup`/`test_mobile_api` + `windows/tests` (98) — all green. Verified E2E in preview (save/test location, create backup, copy to location, file present, no `.partial`).


## ABC Supply Price Items v2 Completion — COMPLETE & TESTED (2026-06)
ABC-only pricing hardening against https://apidocs.abcsupply.com/price-items/. Preserved the existing user-token/`pricing.read`, `POST /api/pricing/v2/prices`, $0-rule, per-line status, and mandatory-fresh-order-pricing architecture; enhanced only what was incomplete.
- **Purpose**: validated to exactly `estimating|quoting|ordering` (`validate_purpose` in provider + `AbcPriceIn` field_validator → 422). Estimates→estimating, Quotes→quoting, PO/order review→ordering.
- **50-line batching**: `price_items` transparently splits >50 lines into ≤50 batches, prices each, and reconciles by stable line `id` (order preserved; a failing batch never hides good prices). `MAX_PRICE_LINES=50`. Distinct from the 99-line Place Order limit.
- **Integer quantity**: `_coerce_quantity` coerces whole floats (2.0→2) and rejects fractional/≤0 (route → 400; `_validate_and_price` → blocking error). Non-dimensional lines never send `length`.
- **Currency + requestId**: normalized line preserves `currency`/`currency_symbol`; `request_id` plumbed with meaningful ids (PO number for order flows; `-bN` per batch) and returned in results; never carries secrets/PII.
- **$0.00+OK = unavailable** (never free) and **pricing ≠ availability** preserved. Review payload now carries per-line `price_status`/`status_message`; UI shows "Unavailable" (not a $ figure) for unpriced lines and blocks submit.
- **Bulk refresh**: new `POST /api/purchase-orders/{id}/abc-refresh-all-prices` (batched ≤50, reconciled by id, explicit optional apply) + UI "Refresh ABC Pricing" button. Single-line `refresh-price` retained. Final `abc-submit-review`/`abc-submit` still force fresh `ordering` pricing + explicit price-change acceptance (no auto-accept/submit/receive).
- **Tests**: new `tests/test_abc_supply_pricing_v2.py` (19). Regression green: p2 9, p2_api 14, p3 7, p3_api 14, epic 6, delivery 7/1skip, catalog 13. Frontend testing_agent iteration_49 = 100%. Docs updated.
- **Estimate/Quote gap (documented, NOT scope-crept)**: Estimates/Quotes price from snapshotted cost + Price Books, not per-line live ABC Price Items; endpoint already accepts all purposes for future wiring.
- **Needs live Sandbox**: response field casing, dimensional variation catalog, per-account Ship-To pricing validated only against the mock (not Sandbox-certified).


## ABC Supply Order API v2 Epic (Templates, Place-Order, Get Order + History) — COMPLETE & TESTED (2026-06)
Scope strictly ABC Supply ordering; generic/non-ABC POs untouched; no ABC ordering on mobile. Preserved the v2 provider layer + mock, the reconcile fix, all P3 protections (mandatory fresh pricing, duplicate/idempotency/concurrency, unknown-state, no auto-retry, no auto-receive).
- **Reconcile 500 fixed**: `abc-reconcile` referenced non-existent `sub.created_at` (model uses `attempted_at`) + read camelCase `salesOrder`/`purchaseOrder` from a normalized (snake_case) `get_order_by_number` result. Now uses `attempted_at` + normalized `purchase_order`/`confirmation_number`/`order_number`.
- **Phase A — Templates**: `GET /integrations/abc/templates` + `/templates/{id}` (now returns `normalize_template()` shape: `lines[].item_number/description/uom/quantity/unit_price`). New `POST /api/purchase-orders/from-abc-template` (`AbcTemplateConvertIn`) creates a **normal draft** ABC PO (never submits); template prices are estimates, lines marked `abc_price_status=unavailable` so mandatory fresh pricing runs at submit. UI: `AbcTemplatesPanel.jsx` ("ABC Templates" tab — browse + pagination + detail dialog + Convert to PO → navigates to PO detail).
- **Phase B — Place Order**: `AbcSubmitIn` gained `order_comments`, `line_comments` (per `po_item_id`); `delivery` now carries `requested_date`, `appointment_time`, `contact_email`. Order builder sends `comments`, per-line `comments`, `dates.deliveryRequestedFor`/`deliveryAppointmentTime`. Validation in `_validate_and_price`: `MAX_ORDER_LINES=99`, `PO_FIELD_MAX=20` (no more silent PO-number truncation), dimensional length required. UI: `AbcOrderPanel.jsx` options block (delivery service selector OTG/OTB/WCL, requested date, appointment, order comments, per-line comments) + deeper submitted-view financials/branch/dates.
- **Phase C — Get Order + History**: `GET /integrations/abc/orders/history` returns `{pagination, items}` with each item enriched `roofspan_matched/roofspan_po_id/roofspan_po_number` (strong-match by `external_order_number`; never assumes ABC-origin). `GET /integrations/abc/orders/{id}` attaches the same RoofSpan match. UI: `AbcOrderHistory.jsx` ("ABC Supply Orders" tab — date filters + pagination + PO-link/"Placed directly with ABC" + order detail dialog with amounts/branch/shipments/lines). `PurchaseOrderDetail.jsx` now opens `AbcOrderPanel` directly for ABC POs (incl. jobless template-converted POs) — fixes the convert→submit journey.
- **Tests**: new `tests/test_abc_supply_epic.py` (6: template convert draft-not-submitted, converted-PO requires fresh pricing, 99-line block, comments+appointment submit, history+detail RoofSpan matching). Stale `test_abc_supply_p3.py` history/template unit tests updated to v2 shapes. Green: p3 unit 7, p3 api 14, epic 6, delivery 7+1skip, phase3 14, phase5 7, catalog 13. Frontend testing_agent iteration_48 = 100% (all new UI flows; one UX gap found — jobless converted PO couldn't open the ABC panel from PO detail — FIXED). NOTE: ABC HTTP suites share an in-memory mock store — run one file at a time; history-matching tests use `items_per_page=200` to be store-size robust.
- **Docs**: `docs/ABC_SUPPLY_INTEGRATION.md` updated to the verified v2 endpoints (`/orders/orderHistory`, `/orders/templates`), template-convert flow, place-order fields, history matching; removed obsolete "order-history/template paths inferred/NEEDS VERIFICATION" notes.



## Cloud deploy (Railway)
- **roofspan-website** (marketing site): service Root Directory `/roofspan-website`, Nixpacks. Config at `roofspan-website/railway.json` (build `yarn build`, start `yarn serve`). Config-as-code path in Railway must be `/roofspan-website/railway.json` (absolute from repo root — it does NOT follow Root Directory).
- **Control Plane** (`cp.roofspan.io`, serves `backend/cp_asgi.py:app`): Dockerfile build via root `railway.json` → `deploy/railway/Dockerfile`. **Build context = repo root** (Dockerfile `COPY backend/ /app/`), so the Railway service Root Directory MUST be empty/repo-root. Required env vars documented in `deploy/railway/README.md` (CONTROL_PLANE_DATABASE_URL, Stripe, KMS, operator issuer/audience) — startup fails-closed without them.
  - **[2026-06] Recovered lost deploy files**: a Save-to-GitHub conflict merge (PR#2 `conflict_190826_0821`) left `main` without `deploy/railway/*`, root `railway.json`, and `backend/cp_asgi.py`; the Railway build then failed with `COPY backend/ → "/backend": not found`. Restored all 4 files from PR#2 onto current `main`; verified `cp_asgi:app` imports and exposes `/health`.
  - **[2026-06] Fixed CP startup crash `ModuleNotFoundError: psycopg2`**: Railway's `DATABASE_URL` is a plain `postgresql://…`, which made `create_async_engine` pick the sync psycopg2 dialect. Added `_to_async_url()` in `backend/control_plane/config.py` to normalize any `postgres://`/`postgresql://`/`+psycopg2`/`+psycopg` URL to the canonical `postgresql+asyncpg://` (the CP sync paths already convert away from `+asyncpg` to psycopg v3). Verified `cp_asgi` imports with a Railway-style URL.
  - **Healthcheck note**: `/health` returns 200 regardless of DB, but the startup event runs first. `require_production_config()` only enforces when `CP_ENV=production` and then requires: `BILLING_MODE=stripe`+`STRIPE_SECRET_KEY`+`STRIPE_WEBHOOK_SECRET`, `CP_KMS_SIGNING_KEY_ID` (if `ENTITLEMENT_SIGNER=kms`), and `CP_OPERATOR_ISSUER`+`CP_OPERATOR_AUDIENCE`. `init_control_plane()` also needs the DB reachable (bounded retry). For a first smoke test, leave `CP_ENV` unset so only the DB is required.

## Inventory Core 2.0 (multi-slice, in progress 2026-06)
### Slice 1 — Data model foundation + SupplierMaterial + ABC backfill (COMPLETE & TESTED)
- Master fields added to `materials` (manufacturer, brand, product_family, subcategory, color, size_variant, purchase_unit, conversion_factor, coverage_amount/unit, weight, upc, manufacturer_part_number, taxable, image_url). Legacy `abc_*` columns retained for backward compat.
- New `supplier_materials` (generic supplier↔material mapping, source of truth; `is_preferred` = user-selected primary, at most one active per material). `suppliers.integration_provider` added.
- Migration `a1b2c3d4e5f6` (down_revision f1a9c4b7d3e2): additive + backfill — seeds "ABC Supply" supplier and a preferred ABC SupplierMaterial for every existing abc-linked material.
- ABC add-to-inventory now also creates/links a SupplierMaterial (new + dedupe paths). New service `services/inventory_core.py` (ensure_supplier, upsert_supplier_material, set_preferred_supplier, compute_quantities, best_known_cost, preferred_supplier_material — quantities/preferred used in later slices).
- API: `GET /api/materials/{id}/suppliers`. Tests: `tests/test_inventory_core_slice1.py` (4 pass). Regression: ABC unit 31, catalog 13, api_integration 23, p2/p3/p4_api 44, delivery 7/1skip, phase5 subset — all green.
- Remaining slices: 2) quantities+ledger types, 3) Materials list revamp+filters, 4) Material Detail page, 5) Add Material (Search/Custom/CSV)+adjustment dropdown, 6) preferred-supplier mgmt+Best Known Cost+full regression.

## Supplier Framework (Part B) — IN PROGRESS (2026-06)
- **Slice 2 backend (Supplier model + CRUD/detail) DONE & TESTED**: Supplier expanded (supplier_type, account_number, sales_rep, ordering_email, website, payment_terms, default_branch, delivery_terms, minimum_order, freight_notes, tax_notes, integration_status, updated_at). APIs: `GET/POST /suppliers` (search/active filter), `GET /suppliers/{id}` (detail+products), `PATCH /suppliers/{id}`, `POST /suppliers/{id}/active?active=`. Secrets never exposed.
- **Slice 3 (Generic connector + ABC adapter) DONE**: `integrations/supplier_connectors.py` — `SupplierConnector` w/ Capability enum, `AbcSupplyConnector` (wraps existing ABC, declares catalog_search/live_pricing/branch_availability/online_order_submission/order_status/order_cancel/account_discovery), `ManualSupplierConnector` (no live caps). Capabilities surfaced on SupplierOut + facets. ABC code unchanged (all ABC tests green).
- **Slice 6 (Manual supplier products + price history) DONE & TESTED**: `POST/PATCH /supplier-materials` (manual mappings: item#, desc, uom, conversion, mfr part#, cost, lead time, notes). Immutable `supplier_price_history` snapshots on every manual cost change. `GET /supplier-materials/{id}/price-history`. Dedup now keys on supplier_id (fixed cross-supplier reuse). Best Known Cost = lowest active cost, shown separately; Preferred never changes from price. Audit on supplier + supplier_material + price changes.
- Migration `d4e5f6a7b8c9` (down c3d4e5f6a7b8): additive suppliers columns + supplier_price_history; backfill integration_status='manual' for non-ABC, supplier_type for ABC. Applied cleanly.
- Tests: `tests/test_supplier_framework.py` (3 pass). Regression green: inventory 13, hardening 6, ABC unit 31, catalog 13, api_integration 23.
- **REMAINING**: Slice 2 frontend (Supplier management UI + detail), Slice 4 (remove PO "ABC Supply" name-magic → Supplier-record select driving connector), Slice 5 (Universal Product Catalog UI + supplier comparison + price-freshness labels), Slice 7 (full frontend regression + UX polish).

### Part B FRONTEND (Slices 2,4,5,7) — COMPLETE & TESTED (2026-06)
- **Slice 2 Supplier Management UI**: `frontend/src/pages/Suppliers.jsx` wired to top-level `/suppliers` route + new sidebar nav item (`nav-suppliers`, between Inventory & Finance). List (search, active/inactive filter), Add/Edit manual supplier, Deactivate/Reactivate. Detail dialog shows full Overview (type/account/contact/rep/phone/email/ordering email/website/terms/branch/delivery/min order/freight+tax notes/capabilities/notes), Products (material, item#, UOM, cost, price-freshness badge, preferred star), and Recent Purchase Orders. Backend `GET /suppliers/{id}` now returns `purchase_orders` + enriched products (supplier_uom, price_status, price_updated_at).
- **Slice 4 PO Supplier Selection Refactor**: `PODialog.jsx` free-text supplier replaced with a Supplier **dropdown** loaded from `/api/suppliers`. ABC behavior now driven by `supplier.integration_provider === 'abc_supply'` (NO name-magic). `POIn` gained `supplier_id`; `create_po` resolves by `supplier_id` first (persists real supplier identity), falls back to `supplier_name` for legacy compat. Manual suppliers → standard material-line flow; ABC → Ship-To/Branch + live product search. Supports `initialSupplierId`/`initialMaterialId` presets for catalog "Add to PO".
- **Slice 5 Universal Product Catalog**: `AbcCatalog.jsx` transformed into `ProductCatalog.jsx` at `/inventory/catalog` (title "Product Catalog"); `/inventory/abc-catalog` now redirects there. Source selector: "All sources (RoofSpan)" + each supplier. All-sources shows master materials comparison table (Preferred Supplier vs Best Known Cost, distinct; price-freshness badges Live/Cached/Manual/Stale/Unavailable + timestamp — no invented stale threshold). ABC source preserves full ABC experience (sync, ship-to/branch context, availability, live pricing, dimensional handling, add-to-inventory). Actions: Add to Inventory, View Material, Add to PO (no estimate/quote/job actions). Backend `GET /materials` enriched with `primary_supplier_provider/status/updated_at`, `best_supplier_name/provider/status/updated_at`, `supplier_count` (new `inventory_core.best_known_supplier_material` + `supplier_material_count`).
- **Slice 7 UX/Regression**: obsolete "Type ABC Supply" copy removed; Inventory catalog button relabeled "Product Catalog". Backend regression green: supplier_framework+inventory core+hardening 22, ABC catalog 13 (serial), phase5+p1+p3_api 31. Frontend testing_agent iteration_34 = 100% (29/29 checks, zero bugs). No name-based ABC behavior remains in PO creation. ABC is now one supplier/source inside the Product Catalog.

## Inventory Core 2.0 — Hardening (Part A) COMPLETE & TESTED (2026-06)
- **CSV parser** moved server-side to Python's standards-compliant `csv` module (`routers/operations.py::_parse_csv_text`): quoted fields, commas inside quotes, escaped `""`, CRLF/LF, UTF-8 BOM, blank optional fields, header validation (needs sku or name). `/materials/import/preview` + `/commit` now accept `csv_text` (rows still supported). Preview/confirm workflow unchanged. Frontend sends raw file text.
- **DB preferred-supplier invariant**: migration `c3d4e5f6a7b8` resolves any existing duplicates non-destructively (keep earliest created preferred, unset rest, RAISE NOTICE count) then creates PARTIAL UNIQUE INDEX `uq_supplier_materials_one_active_preferred ON supplier_materials(material_id) WHERE is_preferred AND active`. Service `set_preferred_supplier` reordered (clear others → flush → set chosen) so the index is never transiently violated.
- Tests: `tests/test_inventory_core_hardening.py` (6 pass — CSV quoted/escaped/CRLF/header-validation + DB rejects 2nd active preferred via savepoint). Regression green: inventory 13, ABC unit 31, catalog 13, api_integration 23.
- **Part B (Supplier Framework & Universal Product Catalog) — NOT STARTED** (7 slices: Supplier model+UI, connector abstraction+ABC adapter, remove supplier-name magic in PO, Universal Product Catalog+comparison, manual supplier products+price history, preferred workflow, regression).

### Slices 2–6 — COMPLETE & TESTED (2026-06)
- Slice 2 Quantities & Ledger: `services/inventory_core.compute_quantities` (On Hand/Reserved/Available=OnHand−Reserved/On Order=Σmax(qty−received,0) on open POs/Required=active-job plans/Projected=OnHand+OnOrder−Required). Structured TXN_TYPES; `job_reservation` never reduces On Hand. Migration `b2c3d4e5f6a7` adds inventory_txns.job_id+location. Endpoint `GET /materials/{id}/quantities`.
- Slice 3 Materials List 2.0: `GET /materials` returns quantities + preferred supplier + best_known_cost + status, with filters q/category/manufacturer/supplier_id/active/low_stock; `GET /materials/facets`. Frontend Inventory materials tab revamped (new columns + filter bar + row→detail).
- Slice 4 Material Detail: `GET /materials/{id}/detail` (overview, quantities, suppliers, open POs, jobs, txn history). Frontend `MaterialDetail.jsx` at /inventory/materials/:id.
- Slice 5 Add Material/CSV: 3-mode add (Create custom / Search supplier catalog / Import CSV). `POST /materials/import/preview` + `/commit` (create + update-by-SKU, preview of actions, confirm_updates required + UI checkbox — no silent overwrite).
- Slice 6 Adjustment+Preferred: adjust reason is a structured dropdown + notes (validated ∈ TXN_TYPES). `POST /materials/{id}/suppliers/{sm_id}/prefer` (exactly one active preferred/material). Best Known Cost shown separately from preferred supplier.
- Tests: `test_inventory_core_slice1.py` (4), `test_inventory_core_slice2_6.py` (9, incl. exact quantity math + reservation invariant + CSV confirm). Frontend testing_agent iteration_33 = 100% (10/10). Full ABC + business-workflow regression green.

## ABC branch selection fix (2026-06)
- **Bug (live sandbox):** after connecting real ABC and choosing a Default Ship-To (Big Pine 2010466-2), the Default Branch dropdown was empty → couldn't save a branch → ABC Catalog blocked with "Select a Branch".
- **Root cause:** `GET /branches?ship_to=` re-fetched the Ship-To DETAIL endpoint, whose response omits the branch list for some accounts (even though the account SEARCH result that populated the picker had branches).
- **Fix:** `list_branches(ship_to)` now sources branches from the account SEARCH result first (`list_ship_to_accounts` match), then falls back to Ship-To detail, then to a Location API branch search by the ship-to's state. Frontend `AbcSupply.jsx` also seeds the branch dropdown from the selected account's embedded branches while the API resolves. Mock models the real case via Ship-To `2010466-2` (search has branches; detail omits them).
- **Tests:** new `test_06b_branches_when_shipto_detail_omits_branches` + updated accounts-filter test; full ABC regression green; frontend verified 100% (iteration_32).

## ABC Supply Vendor Catalog (Inventory) — COMPLETE & TESTED (2026-06)
- **Goal:** browse/search the ABC catalog inside Inventory, see branch availability + customer pricing, and "Add to Inventory" to create a RoofSpan Material that preserves the ABC item identity for future ordering. Catalog = VENDOR data, kept separate from RoofSpan on-hand stock; branch availability is never treated as quantity-on-hand.
- **DB:** new `abc_catalog_items` (vendor cache, unique `abc_item_number`, `material_id` link, `raw_data`, `status` active/inactive, `branch_numbers`), `abc_catalog_sync` (singleton sync status). Material gained nullable `vendor`, `abc_item_number` (indexed), `abc_catalog_item_id`, `abc_uom`, `abc_metadata`. Migration `f1a9c4b7d3e2` (down_revision d4a7b2c8e1f6), additive-only.
- **API (all /api/integrations/abc, RBAC owner|administrator|office):** `GET /catalog` (q,page,page_size,category,active_only,branch,live — serves local cache, warms/queries ABC live when empty/requested), `GET /catalog/{item_number}`, `POST /catalog/{item_number}/add-to-inventory` (create OR dedupe by abc_item_number; on-hand defaults 0; never duplicates identity), `POST /catalog/sync[?full]` (background full/incremental via `sinceLastModifiedDateTime`; upsert; inactive→marked inactive, never deleted), `GET /catalog/sync/status`. Pricing reuses `POST /pricing` (batch, visible page). ABC APIs: POST /product/v1/search/items (live search), GET /product/v1/items (full sync), POST /pricing/v2/prices; availability derived from embedded branches (ABC exposes no stock qty).
- **UI:** `/inventory/abc-catalog` (`AbcCatalog.jsx`) — Ship-To/Branch context, Sync button+status, search (description or item#), paginated results with availability badges (Available/Not at branch/Unknown — never a number), batch customer pricing, Add to Inventory / In Inventory. Entry button on Inventory Materials tab. Disconnected/needs-selection banners route to Settings → ABC Supply.
- **Tests:** new `tests/test_abc_supply_catalog_api.py` (13 pass: mapping, sync, active/inactive, search by desc+item#, pagination, add+dedupe, ABC identity preserved, on-hand=0, no token leak, sales 403). Full ABC regression green (31 unit + 22 + 14 + 14 + 16 + 7/1skip). phase4/phase5 (materials/PO/receiving) 21 pass. Frontend UI 100% (iteration_31). No real ABC credentials committed (only synthetic mock values in tests).

## Live ABC Sandbox — OAuth redirect URI (2026-06)
- **User hit ABC/Okta HTTP 400 on Connect** ("'redirect_uri' must be a Login redirect URI in the client app settings") when using their REAL ABC sandbox credentials from their local Windows install. **Root cause: external ABC Developer Portal config**, NOT a RoofSpan bug — the redirect URI `http://127.0.0.1:8001/api/integrations/abc/callback` was not registered byte-for-byte in the ABC app's "OAuth 2.0 Redirect URI(s)". RoofSpan already sends the configured URI correctly (PKCE S256, Basic-auth token exchange) — confirmed via integration_expert.
- **Fix = user action:** register that exact URI (scheme `http`, host `127.0.0.1` not `localhost`, port 8001, path, no trailing slash) in the ABC portal, then retry. If 400 persists after saving, wait/retry or have ABC Support confirm portal→Okta propagation.
- **In-app aid added** (`frontend/src/pages/admin/AbcSupply.jsx`): prominent amber callout (shown when not connected & not mock) with the exact effective redirect URI + Copy button, plus an always-visible Copy affordance on the OAuth Redirect URI config field. Verified iteration_30 (100%, mock-mode gating correct, no regressions).

## Completed (this session)
- **[2026-06] Reconciled 3 stale pytest failures after upstream git pull (110 commits → aab2d95).** All were stale test assertions from legitimate upstream refactors; production behavior intact:
  - `test_spec_datas_reference_real_backend_alembic`: broadened `"migrations" not in spec` → now forbids only the removed `backend/migrations` dir, allows the `migrations_runner` hiddenimport.
  - `test_released_orphaned_revision_is_explicitly_reconciled`: split the contiguous sentinel-string assertion into two fragments (message is now spread across two string literals).
  - `test_backend_surfaces_and_logs_lifespan_startup_failure`: inject a no-op `migrations_runner` module so the test focuses on the uvicorn started=False lifespan path without a real DB call.
  - Result: **97 passed, 4 skipped, 0 failed.**
- Prior: WiX5 bootstrapper ext name; Burn PostgreSQL/PgSuperPassword wiring; SCM virtual-account names; native pywin32 SCM services; first-install DB/role bootstrap via DPAPI; ONEDIR payload validation; Burn duplicate CacheId; uvicorn no-console isatty fix; lifespan startup failure reporting.

## Backlog
- **P1 — Sign & Publish**: wire Authenticode signing + CloudFront release upload into Windows build/release scripts.
- **P2 — Core app workflows**: job/project workflows, field workflows, photos, measurements.

## Testing notes
- Windows build path is tested on Linux via pytest static/parser guards. Real MSI + execution smoke tests run only via GitHub Actions. Do NOT claim a build/installer fix "verified" unless CI or the corresponding suite confirms it.
- Credentials: `/app/memory/test_credentials.md`.

## Git workflow
User develops on remote `Asgard-Solutions/roofspan` and periodically asks to `git fetch` + `git merge --ff-only`. Cannot push back directly — use "Save to GitHub". Preserve `.git`/`.emergent`.

## Estimating Modernization — COMPLETE & TESTED (2026-06)
Goal flow: Supplier Cost → RoofSpan Material → Estimate → Waste/UOM/Assemblies → Markup/Margin → Customer Quote. Customer selling price is NEVER the same as supplier cost; historical estimates/quotes retain pricing snapshots.
- **Architecture**: `Material → SupplierMaterial → Supplier → SupplierConnector`; `Estimate → EstimateLineItem (catalog-linked, cost/waste/markup/snapshot/assembly fields)`; `Assembly → AssemblyItem`; `PriceBook → PriceBookEntry`; `Quote → QuoteLineItem (+ package_id)` and `Quote → QuotePackage` (Good/Better/Best).
- **Migration `e5f6a7b8c9d0`** (down `d4e5f6a7b8c9`): additive-only. Extends `estimate_line_items` (material_id, supplier_material_id, line_kind, base/material/labor/equipment/subcontract cost, measured_quantity, waste_percent, order_quantity, purchase_unit, conversion_factor, markup_percent, selling_unit_price, cost snapshot provenance, assembly snapshot); backfills selling_unit_price=unit_price & measured_quantity=quantity. New tables: `assemblies`, `assembly_items`, `price_books` (+partial-unique one-default index), `price_book_entries`, `quote_packages`; `quotes` gains multi_package + accepted_package_id; `quote_line_items` gains package_id + internal cost snapshot. Seeds one neutral default 'Standard' price book.
- **Calc engine** `services/estimating.py` (server-authoritative): calculated_quantity=measured*(1+waste/100) (measured NEVER overwritten); markup%=(price-cost)/cost*100 vs margin%=(price-cost)/price*100 (distinct); order_quantity=ceil(calc_qty*conversion_factor) (explicit, never guessed; validation-safe None when no conversion); summarize() → material/labor/equipment/subcontract/estimated_total_cost, selling, gross_profit, gross_margin%.
- **APIs**: estimates `GET/POST/PUT` now snapshot cost + compute lines + RBAC-gated `cost_summary`/`can_see_cost` (owner/admin/office only; sales sees selling price only); `GET /estimates/{id}/cost-refresh/preview` + `POST .../apply` (explicit, never auto-applies, optional sell recalc). `POST /quotes` snapshots SELLING prices (+internal cost hidden from output) and supports `multi_package`+`packages`; `POST /quotes/{id}/accept` records `accepted_package_id`. New router `/api/estimating`: assemblies CRUD + `/expand` (snapshots version+cost), price-books CRUD + `/entries`, one-active-default enforcement.
- **UI**: dedicated `/estimates/:id` Estimate Editor (Add Item → Search Product Catalog / Add Assembly / Add Custom Line; measured/waste/qty, cost/markup/sell with two-way calc, cost/margin summary gated, Cost Refresh dialog, Generate Quote). New top-level 'Estimating' sidebar (owner/admin/office): Assemblies + Price Books management pages. LeadDetail: New estimate → editor; multi-package quote display + package-selecting acceptance.
- **Tests**: `tests/test_estimating_modernization.py` 12 pass (calc math incl 31.5+12%→35.28, markup≠margin, ceil order qty, waste summary, default price book, assembly expand+version bump, quote cost-hidden snapshot, multi-package accept, cost-refresh no-autoapply, legacy custom line). Regression: phase3 14, phase5 7, supplier framework 3, inventory core 13+6 — all green (hardening's DB-invariant test must run in isolation due to a cross-file async event-loop teardown artifact). Frontend testing_agent iteration_35 = 100% (13/13 features), zero bugs.
- **Known limitations**: Price Book rules are managed but NOT yet auto-applied to editor lines (adding a catalog product defaults selling_unit_price=snapshot cost until markup/price set) — candidate next enhancement. Job Material Automation / Smart Purchasing NOT started (deferred per instruction).

## Advanced Inventory Completion Pass — DONE & TESTED (2026-06)
Finished deferred operational UI + the ABC integration gap; fixed an integrity gap.
- **Cycle Count UI**: guided count inside Location detail (`start-cycle-count` → editable counts + live variance → posts via `/inventory/cycle-count`, server-authoritative, refreshes balances).
- **Stock By Location** on Material Detail (`detail-by-location`): per-location on-hand + Total that equals company On Hand; existing On Hand/Reserved/Available/On Order/Required/Projected retained.
- **Inventory Transactions** page `/inventory/transactions` (filters material/location/type; clickable job/PO links) — over existing `/inventory/transactions`.
- **ABC PO from job shortage & Reorder**: proposal/reorder now pass `integration_provider="abc_supply"` + per-line ABC metadata when the chosen supplier is ABC (capability-driven, no name-matching). Resulting PO is `integration_provider=abc_supply`, stays draft (never auto-submitted); PO detail shows "Review & submit in ABC" entry to the existing ABC panel. Verified by test `test_abc_provider_po_recognized_and_draft`.
- **Integrity fix**: materials created/imported/manually-adjusted now keep `Σ(InventoryBalance) == Material.quantity_on_hand` via `inventory_ops.sync_default_balance` (called from material create, CSV import, and on-hand adjust). One-time reconcile healed 84 existing materials.
- **Tests**: Advanced Inventory 11 (incl. ABC-draft-recognition + transaction-history-capture), Inventory Core slice1 4 + hardening 6, Estimating/Supplier/Core 24 — all pass. Frontend testing_agent iteration_38 = 100% of the 6 new UI surfaces, zero UI bugs.
- **Still DEFERRED (transparent)**: PO status-history timeline table (Slice 4) and receiving photo attachments (Slice 5) were NOT implemented this pass (chose not to add the additive status-history model / attachment wiring under budget). Actual Job Costing NOT started.

## Git workflow (legacy note)
User develops on remote `Asgard-Solutions/roofspan`; use "Save to GitHub". Preserve `.git`/`.emergent`.

## Advanced Inventory Operations — CORE COMPLETE & TESTED (2026-06)
Physical lifecycle: Purchased → Received (to location) → Stored → Reserved → Issued → Consumed → Returned/Waste → Job closed.
- **Architecture**: Material → InventoryBalance → InventoryLocation → InventoryTxn (location-aware) → JobMaterial → PurchaseOrder. `Material.quantity_on_hand` is kept == Σ InventoryBalance (so Inventory Core stays intact); reservations remain location-agnostic ledger entries.
- **Migration `a7b8c9d0e1f2`** (down `f6a7b8c9d0e1`): additive — tables `inventory_locations`, `inventory_balances`; `inventory_txns` + source/destination_location_id. Seeds default 'Main Warehouse' and backfills every material's quantity_on_hand into a balance there (totals preserved).
- **Quantity rules**: On Hand = Σ balances; Available = On Hand − Reserved; reservations NEVER change On Hand; transfer nets to zero; receive/return +On Hand once; issue/waste/damage/loss −On Hand once; issue consumes reservation first; Net Used = Issued − Returned (Waste shown separately); auto-release of remaining reservations on job completed/cancelled (idempotent, no On Hand change).
- **APIs (services/inventory_ops.py, routers/inventory_ops.py `/api/inventory`)**: locations CRUD + `/locations/{id}` detail, `/balances?material_id=`, `/transfer`, `/issue`, `/return`, `/disposition` (waste/damage/loss), `/cycle-count`, `/transactions` (filters: material/location/job/po/reason). PO receive gained `location_id`. Jobs PATCH auto-releases on completed/cancelled. material-plan rows now include issued/returned/waste/net_used.
- **UI**: `/inventory/locations` (Inventory Locations page: CRUD, detail w/ balances + recent txns, Transfer dialog). Job Material Plan: Issue/Return/Waste actions + Issued & Net Used columns. PO detail Receive dialog: receive-to-location selector. Inventory toolbar: Locations button.
- **RBAC/Audit**: all mutations gated to owner/admin/office; location/transfer/issue/return/waste/loss/cycle-count/auto-release audited.
- **Tests**: `tests/test_advanced_inventory.py` 9 pass (backfill==on_hand, transfer net-zero, same/insufficient rejected, issue-consumes-reservation & reduces on_hand once, return restores, waste reduces, cycle-count adjustment, auto-release idempotent). Job automation 6, phase5 7 pass. Frontend testing_agent iteration_37 = 100% backend & frontend, zero bugs.
- **Backend-complete but UI DEFERRED (next)**: Cycle-count UI (API+tests done), Material Detail by-location breakdown (GET /balances done), Inventory Transactions history page (GET /transactions done), PO status-history timeline table (Slice 18), receiving photo attachments (Slice 17), and ABC job-shortage→ABC-submit continuation (Slice 19 — proposal currently creates manual draft POs; ABC electronic submit remains via the existing ABC order panel). Actual Job Costing NOT started (deferred).

## Job Material Automation & Smart Purchasing — COMPLETE & TESTED (2026-06)
Operational chain: Accepted Quote/Package → Job → Job Material Plan → Inventory Reservation → Shortage → Supplier Comparison → Draft PO → explicit submission. No supplier order is auto-submitted.
- **Architecture**: Quote → Job → JobMaterial → InventoryTxn (reservation ledger) → PurchaseOrder → POLineItem → Supplier. Reservations use `InventoryTxn(reason="job_reservation", job_id)` (negative delta); release nets positive. Reservation raises Reserved / lowers Available; NEVER changes physical On Hand (On Hand changes only on receive/issue).
- **Migration `f6a7b8c9d0e1`** (down `e5f6a7b8c9d0`): additive — `job_materials` + unit, source_quote_id, source_quote_line_id (idempotency key), assembly_id, assembly_name.
- **Calc (services/job_planning.py, server-authoritative)**: Required = JobMaterial.planned_quantity (snapshot from accepted quote/package; never recalculated); Reserved/Issued/Returned = |Σ ledger by reason|; Ordered/Received = Σ POLineItem qty/received for POs linked to THIS job; JobIncoming = Σ max(qty-received,0) over OPEN job-linked POs (cancelled/received excluded); Shortage = max(Required − Reserved − JobIncoming, 0); Remaining = max(Required − Issued, 0). Readiness: ready / partially_ready / waiting_on_materials / backordered (shortage alone ≠ backordered). Only job-linked POs count toward a job's incoming.
- **APIs**: `GET /jobs/{id}/material-plan`, `POST /jobs/{id}/materials/generate` (idempotent from accepted quote/accepted package only; material-linked lines only), `POST .../materials/{jm}/reserve` (caps at available & outstanding), `POST .../materials/{jm}/release`, `GET /jobs/{id}/purchase-proposal` (shortage lines + full supplier comparison: preferred/best/all active mappings w/ cost, freshness, UOM, conversion, lead time). `GET /api/inventory/reorder-suggestions` (projected<threshold, recommends replenishment, returns preferred_supplier_id — never auto-orders). PO status vocabulary normalized (draft/ready_for_review/ordered/submitted/acknowledged/scheduled/partially_received/received/backordered/cancelled); ABC raw status preserved separately in abc_order_status/abc_normalized_status. Existing PO GET/{id}, /status, /receive, ABC submit-review/submit reused unchanged.
- **UI**: JobDetail "Job materials" → `JobMaterialPlan` (plan table Required/Reserved/Available/Shortage/Ordered/Received + readiness badges, Generate from quote, Reserve/Release, Create-PO-for-shortages proposal dialog grouping by supplier and creating draft POs linked to the job). New `/purchase-orders/:id` PO detail page (header/supplier/integration/lines/receiving, Mark-ordered for manual drafts, Receive partial, Cancel). Inventory → Reorder Suggestions dialog → draft POs grouped by preferred supplier.
- **Idempotency/Audit**: generate deduped by source_quote_line_id; reservations net via ledger; receive has idempotency-key support; generate/reserve/release/PO status all audited.
- **Tests**: `tests/test_job_material_automation.py` 6 pass (idempotent generate, snapshot-waste Required, reservation-does-not-change-on-hand, proposal shortage+suppliers, reorder endpoint, unrelated-PO-not-counted). Regression: phase3 14, phase5 7 pass. Frontend testing_agent iteration_36 = 100% backend & frontend, zero bugs.
- **Known limitations / scope notes**: The job purchase-proposal and reorder create **manual-style draft POs**; ABC electronic submission remains via the existing ABC order panel (not wired into the proposal). Reservations are not auto-released on job close/cancel (manual release). Advanced inventory locations/transfers/job costing NOT started (deferred).

## Actual Job Costing — COMPLETE & TESTED (2026-06)
Connects immutable historical estimate/quote snapshots to actual operational consumption. Estimated-vs-actual cost, gross profit & margin, secured from Sales (server + UI). Decimal/NUMERIC(14,4) throughout — no float drift.
- **Cost basis**: Moving Weighted Average Cost (MWAC) on `materials.avg_cost` (NUMERIC(14,4), NULL=no basis). Recomputed only on PRICED receipts (unit_cost>0); unpriced receipts leave MWAC untouched. `inventory_txns.unit_cost`/`extended_cost` (NUMERIC) are immutable per-txn snapshots (receipt/issue/return/waste). Issue & waste snapshot current MWAC (final — never revalued when MWAC later changes). Returns reverse cost at the weighted-average of outstanding issued cost for that job+material, and fold that basis back into MWAC. Migration `b1c2d3e4f5a6` (additive).
- **Baseline** (`services/job_costing.estimated_baseline`): primary = accepted quote/package internal cost snapshot (`QuoteLineItem.total_unit_cost` × qty, per material); category detail from linked Estimate; fallback status `estimate`; `none` (No Estimate Baseline) when neither has historical cost. Never recomputed from live prices.
- **Manual actual costs** (`actual_cost_entries`): categories labor/equipment/subcontract/permits/disposal/other + description/notes/amount (NUMERIC). **Immutable completion snapshot** (`job_cost_snapshots`) auto-captured when a job → completed (also manual via API). Migration `c2d3e4f5a6b7` (additive).
- **Summary** (`job_costing.summary`): revenue=sold price; estimated vs actual by category + total; variance; estimated & actual gross_profit/margin%; costing_status = no_estimate_baseline | missing_cost_basis | complete(job completed) | partial | not_started.
- **RBAC**: `GET /api/jobs/{id}/costing`, `GET/POST/DELETE /api/jobs/{id}/actual-costs`, `GET/POST /api/jobs/{id}/cost-snapshots`, and all `/api/reports/costing/*` require owner/administrator/office. Sales → 403. `/api/inventory/transactions` hides unit_cost/extended_cost from Sales. UI: Costing section + Reports page client-gated too (defense-in-depth).
- **Reports** (`routers/reporting.py`, `/api/reports/costing/*`): profitability (per-job), material-variance (cross-job), waste (waste/damage/loss cost by material), supplier-impact (received cost by supplier).
- **UI**: `components/JobCosting.jsx` (Costing section on JobDetail: status badge, headline stats, estimated-vs-actual table, material variance, manual cost add/delete, snapshot capture, data-quality warnings). `pages/Reports.jsx` (4 tabs) wired at `/reports` (was Placeholder).
- **Tests**: `tests/test_job_costing_batch{1,2,3_rbac,4_reports}.py` — 19 pass +1 skip. Full regression (advanced inventory, job automation, estimating, phase5, inventory core) 64 pass +1 skip. Frontend testing_agent iteration_39 = 100% (7/7 flows, sales RBAC verified), zero bugs.
- **Guardrails honored**: reservations & open POs never actual cost; supplier price changes after receipt/issue never revalue basis/job cost; historical estimate/quote snapshots immutable; no accounting/payroll/QuickBooks/COGS added.

## Purchasing / Pricing / Customer-Output Completion — COMPLETE & TESTED (2026-06)
Operational gaps + customer-facing pricing/output. No payroll/timekeeping/QuickBooks/COGS added.
- **PO Status History** (`po_status_history`, migration `d3e4f5a6b7c8`): real events written only on meaningful normalized-status change (no dupes on repeated sync); raw ABC provider status stored separately; existing POs seeded ONE `imported` current-state baseline (not backdated). `record_status()` wired into create/set_status/receive/ABC submit+refresh. `GET /api/purchase-orders/{id}/status-history`. UI: real timeline on PO Detail.
- **Receiving Attachments**: reuse existing Photo infra (`/api/mobile/photos`, record_type `purchase_order` added to whitelist; categories packing_slip/receipt/delivery_photo/damage_photo/other). Optional. UI: `ReceivingAttachments` + `PhotoGallery` on PO Detail.
- **Price Book Auto-Application** (`services/pricing.py`): deterministic priority exact-material → assembly → general(no material/assembly) → manual (NO invented fallback). Rules fixed/markup/margin. New estimates default to active/default price book; explicit user pricing always wins. Applied book+rule snapshotted on line (`applied_price_book_id/type/value`, migration `d3e4f5a6b7c8`). Existing estimates never silently repriced — `POST /estimates/{id}/price-book/preview` + `/apply` with review dialog. `Estimate.price_book_id` added.
- **Customer Proposal** (`services/proposal.py`, ReportLab): `GET /api/quotes/{id}/proposal` (customer-safe JSON) + `/proposal.pdf` (real PDF). Built ONLY from stored quote/package snapshot; NEVER reads supplier/material cost, markup, margin, best-known-cost, internal notes, or live prices. Good/Better/Best packages render cleanly, selected package flagged, acceptance shown. `FIELD_ROLES` (incl. sales) may generate — output is customer-safe. UI: `ProposalPreview` page (`/quotes/:id/proposal`) + Preview/PDF buttons on Lead Detail quotes.
- **Company Branding**: extended `company_profile` config (schema-only, no migration) with `logo_url/website/proposal_footer_text/proposal_terms_text` (all optional; graceful text-only fallback). UI: Settings > Company Profile.
- **Margin Guardrails** (`margin_policy` config; `GET/PUT /api/margin-policy`, MANAGE roles): default enabled=false, target=30%. Warning-only — never blocks save/quote/accept, never on customer output. Surfaced in estimate `margin_warnings` (cost-gated) + Estimate Editor banner. UI config in Settings.
- **Cost Overrun Alerts**: `summary.alerts` (over_budget, total/material/other overrun amount+%). UI: red banner on Job Costing; negatives red on Reports.
- **Cost Snapshot History UI**: `GET /jobs/{id}/cost-snapshots/{snap_id}`; Job Costing shows immutable snapshot history table + view dialog.
- **CSV Export**: `/api/reports/costing/{profitability|cost-variance|material-variance|waste|supplier-impact}.csv` (UTF-8, quoted), MANAGE-only; Sales 403. UI: Export CSV per Reports tab.
- **RBAC**: all cost/margin/profitability/report/CSV endpoints owner/administrator/office only; Sales 403 (server-side). Customer proposal endpoints return only customer-safe data.
- **Tests**: `tests/test_purchasing_pricing_output.py` 11/11; Job Costing 4 batches 19 pass +1 skip; Estimating modernization 12/12; ABC P3 21/21 (serial); frontend testing_agent iteration_40 = 100% (9/9 flows, one Reports.jsx missing-import bug found & fixed). Known: `test_advanced_inventory::test_issue_consumes_reservation_and_reduces_onhand` flakes on the shared dev DB because repeated transfer-test runs scatter an arbitrary material's stock across accumulated QA-yard locations (env data artifact, not a code regression; passes on clean DB).

## Final UX / Security / Data-Integrity / Regression Hardening — COMPLETE (2026-06)
Pre-final-validation hardening. No new business features. Only backend TEST files changed this phase (no production code), plus doc updates.
- **Test isolation (Part 1)**: `tests/test_advanced_inventory.py` fixtures now self-own their data — `_stocked_material()` creates a brand-new material and receives stock to the DEFAULT location via a manual PO; `_accepted_job()` builds on it. No dependence on arbitrary preview-DB materials or execution order. Verified deterministic across 3 parallel + 1 serial runs (11/11 each). Assertions unchanged.
- **Legacy suite fix**: `tests/phase4_test.py` used the retired adjust reason `stock_in` (rejected since the Inventory Core refactor's `TXN_TYPES` allowlist) → changed to valid `adjustment`. Suite now 19/19 (serial + loadscope-parallel).
- **Full backend regression**: non-ABC suite **400 passed / 19 skipped**; ABC (per-file own-process, serial) **118 passed / 1 skipped**. Grand total **518 passed**. Remaining non-green are pre-existing & unrelated to this modernization: `test_location_resolution_pipeline` (3, map/geocoding structural), `test_maptiler_geocoding` (collection error: optional dep `mapbox_vector_tile` not installed), `test_inventory_core_hardening::test_db_rejects_two_active_preferred` (self-owned test; passes in isolation, intermittent only under heavy parallel asyncpg-pool contention). ABC-API suites are documented per-file-serial (shared in-process mock order store).
- **Frontend regression (Part 22)**: testing_agent iteration_41 = **100%**, zero UI/integration/design issues across Inventory, Locations, Transactions, Suppliers, Product Catalog, Estimates, Price Books, Quotes/Proposal (cost-leak scan clean), Jobs/Costing (overrun + snapshot history), Purchasing (timeline + attachments), Reports (CSV), Settings, and RBAC (Sales blocked from costing/reports; proposal customer-safe).
- **Audits confirmed via existing green suites**: RBAC (test_inventory_ops_rbac, test_job_costing_batch3_rbac, purchasing/phase4 RBAC — Sales 403 server-side on cost/margin/profitability/CSV); inventory invariants (on_hand=Σbalances, available=on_hand−reserved, transfer nets 0, single-count receive/issue/return, reservation no-op — test_advanced_inventory/test_inventory_core_*); financial integrity (Decimal/NUMERIC, immutable snapshots — costing batches/estimating); proposal data-leak (customer-safe JSON+PDF asserted, all roles); idempotency (phase4 idempotent receive, ABC duplicate-submit protection); supplier secrets (ABC OAuth encrypted, never returned — ABC suites).

## FINAL END-TO-END ACCEPTANCE — PASSED (2026-06)
Final gate. New self-owned E2E suite `tests/test_final_e2e_acceptance.py` (31 scenarios) covers Material→SupplierMaterial(ABC+manual)→Assembly→Estimate(waste/UOM 3BDL=1SQ/price-book/margin)→Quote→Proposal(HTML+PDF, zero cost-leak)→Accept→Job→Material Plan→Reserve→Shortage→PO→ABC submit(dup-protected)→partial+remainder receive(dup-protected)+attachment→Transfer→Issue(immutable unit-cost snapshot)→Return(historical basis)→Waste→Complete(immutable JobCostSnapshot)→Estimated-vs-Actual costing→Transaction history→Audit + edge cases + Sales RBAC 403.
- Result (testing_agent iteration_42): backend **100% (31/31 E2E + 60/60 regression spot-check, 1 skipped, 0 failures)**; frontend **100%** (all modernized routes load, no error boundaries).
- Backend full suite this session: non-ABC 400 passed / 19 skipped (+31 new E2E = 431 modernization/core passed, 0 failures); ABC 118 passed / 1 skipped (per-file serial). Pre-existing/env non-green (unrelated to modernization): 3 map-domain `test_location_resolution_pipeline`, `test_maptiler_geocoding` collection error (optional dep `mapbox_vector_tile`), 1 asyncpg-pool concurrency artifact in `test_inventory_core_hardening` (passes isolated).
- Confirmed invariants: on_hand=Σbalances; available=on_hand−reserved; transfers net 0; receive/issue/return move once; reservations no-op on_hand; immutable estimate/quote/issued-cost/job-cost snapshots. Security: ABC secrets encrypted & never returned/logged; Sales 403 on cost/margin/profitability/reports/CSV; proposals customer-safe; explicit ABC submission with duplicate protection. Git head d930d51.

## Original Modernization Spec Closure (Prompt 6 gaps) — COMPLETE (2026-06)
- **Purchasing/Inventory Intelligence Dashboard** (extended main Dashboard, no redundant page): `services/dashboard.py` + `GET /api/dashboard/purchasing`. Cards from REAL data: Inventory Value = Σ(on_hand × avg_cost) labeled "Operational (MWAC)" (not GAAP); Low Stock (projected < reorder threshold, honors incoming); Reserved (qty + value); Open POs (open normalized statuses, committed value); Incoming 7d (real expected_date only); Jobs Short (real Job Material Plan shortage via job_planning.rollup); Backordered (only status=='backordered'). "Action required" list (job shortage, PO partial/backordered/overdue) each linking to detail. Cost/value fields gated to owner/admin/office; Sales gets counts only.
- **Inventory On-Hand report** `GET /api/reports/inventory/on-hand[.csv]` (Material/SKU/Category/On Hand/Reserved/Available/On Order/Required/Projected/Avg Cost/Value; cost cols + CSV MANAGE-only, Sales 403).
- **Verified already-implemented (no duplication)**: Reorder Suggestions (projected-aware, reuses reorder service — Part 3 ✅); procurement readiness states ready/partially_ready/waiting_on_materials/backordered in job_planning (Part 4 ✅); Job Material Variance = /reports/costing/material-variance; Material Waste = /reports/costing/waste; Supplier Spend = /reports/costing/supplier-impact; Inventory Transactions page; PO list (open/history).
- **N/A (documented)**: Supplier Performance delivery metrics — insufficient promised/delivered timestamps in current data; surfaced as "unavailable until delivery-history captured" per the original guardrail rather than fabricated.
- Tests: `tests/test_spec_closure_dashboard.py` 4/4; modernization regression 106 passed/1 skipped; frontend iteration_43 = 100%. Git head 6e26a16.

## Emergent Runtime/Build Decoupling — COMPLETE (2026-06)
Removed all Emergent PRODUCTION dependencies so RoofSpan builds/runs on a plain Windows/PyPI machine.
- `backend/requirements.txt`: removed `emergentintegrations==0.2.0` and the private-URL `litellm @ https://customer-assets.emergentagent.com/...` wheel. Neither is imported anywhere in code (0 production/test usages).
- Verified: clean venv `pip install --no-cache-dir --index-url https://pypi.org/simple -r backend/requirements.txt` = PASS (all deps from PyPI, zero Emergent/private URLs); clean-venv `import server` = PASS; backend regression testing_agent iteration_44 = 100% (71/71), zero issues.
- Audit classification: `windows/*` → only doc/comment mentions of "Emergent" (metadata, not deps); build scripts install `-r backend/requirements.txt` (now public). `frontend/package.json @emergentbase/visual-edits` (assets.emergent.sh) → DEV-ONLY visual editor, already craco-optional (graceful MODULE_NOT_FOUND), not a RoofSpan runtime/build requirement. `.preview.emergentagent.com` in `.env`/tests/frontend → ENV/dev metadata (URL injected via env var, not packaged). `.emergent/` cron scripts → dev metadata, not packaged/executed by runtime.
- PyInstaller 6.22.2 resolves from public PyPI; no Emergent hidden imports remain. Windows freeze (build_exes.ps1) + stage.ps1 are PowerShell/Windows-only (run on the Windows build host) but have no remaining Emergent blocker.
- **RE-REMOVED 2026-08:** a `pip freeze` had silently re-added `emergentintegrations==0.2.0` and the private-URL `litellm` wheel to `backend/requirements.txt` (both still 0 imports — verified via `grep -rIn -E "^\s*(from|import)\s+(emergentintegrations|litellm)"` = 0). Removed both again; backend runs healthy without them. ⚠️ GUARD: never `pip freeze > requirements.txt` in an env where these are installed — it reintroduces the private-repo build blocker. Add/remove deps by hand.

## Mobile Expo/EAS Project Linkage Fix — DONE (2026-08)
Config-only change in `mobile/app.json` to link the local project to the existing Expo/EAS project (owner `armyjake75`, slug `roofspan`, projectId `edcd6d6d-f0e9-49a0-8fd1-0ba39ff11bef`).
- `slug`: `roofspan-field` → `roofspan`; added `"owner": "armyjake75"`; added `extra.eas.projectId`.
- `extra.apiBase`: `https://unified-mono-deploy.preview.emergentagent.com` → `https://cp.roofspan.io` (authoritative production Control Plane base per `infra/config/production.endpoints.env.example` + `mobile/src/config.js`; not invented). Build-time `EXPO_PUBLIC_CONTROL_PLANE_BASE_URL` still overrides.
- Preserved unchanged: iOS/Android identifiers `io.roofspan.field`, adaptive icon, plugins, scheme, version; `eas.json` (`appVersionSource: remote`, `production.autoIncrement: true`).
- Validation: `expo config --json` reports slug=roofspan, eas.projectId=edcd6d6d…, ios/android=io.roofspan.field. All 5 mobile test suites pass. `expo-doctor`: only pre-existing package-version advisories (expo-camera major + 3 patch) — NOT touched (task forbids dep/SDK upgrades). `eas project:info` needs Expo auth (unavailable here) → run locally.

## Mobile EAS Build Fix — Missing babel-preset-expo — DONE (2026-08)
- **Root cause:** `mobile/babel.config.js` requires `babel-preset-expo` but it was NOT a declared dependency in `mobile/package.json` (present only transitively via `expo`). Clean EAS install (no cache) couldn't guarantee resolution → `expo export:embed` Babel stage failed.
- **Fix:** `npx expo install babel-preset-expo` (npm) → added `"babel-preset-expo": "~54.0.10"` (resolves to 54.0.12, SDK-54 compatible). Removed stray `mobile/yarn.lock` and generated `mobile/package-lock.json` so there is a single npm lock file (task-mandated npm workflow; not converted to yarn/pnpm). `babel.config.js` reviewed — valid for SDK 54, unchanged.
- **Validation:** `npm ci` OK; `npm list babel-preset-expo` resolves (direct + deduped 54.0.12); `expo install --check` shows only pre-existing expo/expo-camera/expo-constants/expo-file-system advisories (babel-preset-expo NOT flagged). `expo export --platform android`: Metro/Babel bundled ALL 1008 modules successfully (the original failing stage is fixed); it then fails only at the OPTIONAL Hermes bytecode step because this sandbox is **aarch64** and RN ships x86-64 `hermesc` (`linux64-bin`) → `Exec format error`. This is an ARM64-container limitation, NOT a code/config defect; EAS Android builders are x86-64 where hermesc runs. All 5 mobile tests green. `expo-doctor`: same pre-existing version advisories only. `jsEngine` left as-is (not changed to jsc — out of scope).

## Fix: Office "Connect Mobile Device" 500 on CP /activate — DONE (2026-08)
- **Symptom:** Office Mobile Access → Connect Mobile Device → `Could not reach RoofSpan Control Plane to pair device: 500 for .../api/control-plane/activate`.
- **Root cause:** First-time CP activation issues an entitlement, which needs an ACTIVE Ed25519 signing key. In LOCAL (non-KMS) mode, key creation called `keys._mirror_to_disk()` writing to `CP_DEV_SIGNING_KEYS_DIR` (defaults to a dir *inside the code bundle*). On the packaged/frozen Windows build that dir is read-only, so `os.makedirs`/`open`/`os.chmod` threw. `init_control_plane()` runs `ensure_active_key()` at startup with no error handling → no key was ever created → the first `/activate` retried creation, hit the same disk error, and the CP router (only mapping `CPError`) returned an unhandled **500**. (Bootstrap-credential mismatch would be 401, not 500, so ruled out.)
- **Fix:** `control_plane/keys.py::_mirror_to_disk` is now best-effort (try/except + warning log) — the authoritative private key is in the isolated CP DB; the disk mirror is a dev convenience and must never break activation. `os.chmod` wrapped separately (POSIX-only). `control_plane/router.py::activate` now catches unexpected exceptions, logs a full traceback, and returns the real error message instead of a blank 500.
- **Tests:** `tests/test_cp_activation_disk_mirror.py` (2 — activation-time mirror never raises on a read-only dir + still writes when writable) + `test_pairing.py` (8) + `test_pairing_user_binding.py` (7) all green. Backend healthy.
- **Secondary note for prod:** if a local build sets `CP_ENV=production`, `ENTITLEMENT_SIGNER=kms` and activation needs `CP_KMS_SIGNING_KEY_ID` + AWS — the improved router now surfaces that clearly. The embedded co-hosted CP should run in local-signer mode for on-machine installs.

## Fix: Windows CP DB provisioning defect (roofspan_control_plane missing) — DONE (2026-08)
- **Root cause:** `windows/winbuild/db_bootstrap.py` created only the least-privilege `roofspan` role (NOCREATEDB) + the `roofspan` business DB. The embedded Control Plane uses a SEPARATE DB `roofspan_control_plane` (derived in `control_plane/config.py`), and its startup `run_cp_migrations()→ensure_database()` tried to `CREATE DATABASE` as the runtime `roofspan` role → `permission denied to create database` (swallowed non-fatally). Later `/api/control-plane/activate` hit the missing DB → `InvalidCatalogNameError` → 500 → Office pairing 502.
- **Fix (provision + repair via superuser; role stays least-privileged):**
  - `db_bootstrap.py`: superuser step now creates BOTH `roofspan` and `roofspan_control_plane`, each `OWNER roofspan` (`_create_db_if_missing` + `_own_public_schema`). Role is now explicitly `NOSUPERUSER NOCREATEDB` (revokes CREATEDB if a prior build granted it). New idempotent `_ensure_cp_db_only()` + `repair_control_plane_db()` (decrypts existing DPAPI superuser secret, waits for PG, creates CP DB if missing). `bootstrap()` early-return (already-provisioned) path now runs the repair — so EXISTING installs are fixed on next backend start. No credential/JWT/encryption-key/identity rotation; no data touched.
  - `server.py`: CP-init failure now logs the FULL traceback (was a one-line warning) while staying non-fatal.
  - `licensing/pairing_client.py`: replaced `raise_for_status()` (all 4 CP calls) with `_raise_for_cp()`/`ControlPlaneError` that surfaces a SAFE `detail` from the CP (secret-hint scrubber blocks connection strings/passwords/keys/JWTs) → Office Mobile Access shows a useful message instead of a bare 500.
- **Tests:** `tests/test_windows_cp_db_bootstrap.py` (4: fresh creates both DBs owned by roofspan + role NOSUPERUSER/NOCREATEDB via superuser only; existing role kept & forced least-privilege; repair creates missing CP DB; repair preserves existing CP DB + idempotent; asserts CREATEDB never granted). Regression: `test_pairing.py` 8, `test_pairing_user_binding.py` 7, `test_cp_activation_disk_mirror.py` 2 — all green (21 total). End-to-end: Office `POST /api/admin/users/{id}/mobile/pair` returns numeric_code + qr_payload.token + expected_user binding.

## Material cost columns migration + Receiving bug fix — DONE & VERIFIED (2026-06)
- **Root cause of "Receive doesn't update qty-on-hand / doesn't close the PO":** `models.py` declared `materials.standard_cost` + `materials.default_sell_price` (Numeric(14,4)) but no migration existed, so the DB was missing those columns. Every Material read/write — including `POST /purchase-orders/{id}/receive` (which does `select(Material)...with_for_update()`) — threw a 500 (`UndefinedColumnError: column "standard_cost" ...`). Receiving therefore never posted inventory or advanced PO status.
- **Fix:** added additive migration `e6f7a8b9c0d1` (down_revision `d3e4f5a6b7c8`) adding `standard_cost` + `default_sell_price` (NUMERIC(14,4), NULLABLE). Applied cleanly; alembic head now `e6f7a8b9c0d1`. No frontend/endpoint code changed — the receive logic was already correct.
- **Verified end-to-end (curl + preview UI):** full receive (10/10) → PO `received`, on-hand 10; partial (4/10) → `partially_received`, on-hand 4; remainder (6/10) → `received`, on-hand 10. Preview PO tab shows the `received` badge.
- **Fork env recovery:** this forked pod came up with a fresh PostgreSQL (role `roofspan` + DB missing). Bootstrapped role/DB, started postgres + supervisor, raised inotify watch limit; migrations then applied to head.
- **STILL PENDING (from prior handoff, not yet started):** the broader "Material Create Form + Full Material CRUD" work (create-form fields SKU/Purchase UOM/Conversion/Standard Cost/Default Sell Price; Material Detail Edit/Deactivate/Delete with safe-delete + edit-safety; Sales cost-gating). Migration prerequisite is now DONE.


## ABC Catalog manufacturer/brand mapping bug fix — DONE & VERIFIED (2026-06)
- **Report:** "manufacturer is not showing up on the ABC catalog after sync, and isn't set on items when adding to / updating inventory."
- **Root cause A (wrong field names):** `map_catalog_fields` read `item.get("manufacturer")` / `item.get("brand")`, but the REAL ABC Product API item payload has **no** such keys. Per ABC docs (confirmed via integration_expert): manufacturer = top-level `item.supplierName`; brand = nested `hierarchy.productGroup.category.productType.materialComposition.warranty.brandLine.label`. So on real ABC both mapped to `None` → blank in catalog.
- **Root cause B:** `catalog_add_to_inventory` stuffed manufacturer only into `abc_metadata` and **never set the top-level `Material.manufacturer`/`brand` columns** — so added materials showed no manufacturer; the existing-link path didn't update it either.
- **Fix (backend only):**
  - `integrations/abc_supply/catalog.py`: new `_manufacturer()` (`supplierName` → legacy `manufacturer` fallback), `_brand()`/`_brand_line()` (deep-guarded `brandLine.label`→description→name, fallback to `brand`/manufacturer). `map_catalog_fields` uses them.
  - `routers/abc_supply.py::catalog_add_to_inventory`: new materials now set `manufacturer=cat.manufacturer, brand=cat.brand`; existing-link path backfills `manufacturer`/`brand` only when missing (never clobbers user-curated values).
  - `integrations/abc_supply/mock_server.py`: mock items updated to the real schema (`supplierName` + a nested `brandLine` on the shingle) so the pathway is exercised.
- **Verified end-to-end (mock, curl):** catalog sync → shingle shows mfr `MockBrand` / brand `MockBrand Timberline HD`; add-to-inventory fresh create AND existing-link backfill both populate `Material.manufacturer`/`brand`; mapping unit-checked for real ABC (`supplierName=GAF`, `brandLine.label=GAF Timberline HD`), legacy fallback, and sparse/missing-hierarchy (no 500). ProductCatalog UI already has Manufacturer column + manufacturers facet → now populated automatically. No migration needed.


## Price Book targeting (Supplier/Manufacturer/Category/Item/Default) + Material effective Cost & Price — DONE & VERIFIED (2026-06)
- **Request:** Price Book entries should target Supplier / Manufacturer / Category / specific Item / Default, and the matching rule should produce the **Price** shown on each inventory material (alongside **Cost**) — which was previously not surfaced on the material.
- **Migration `f7a8b9c0d1e2`** (down `e6f7a8b9c0d1`): adds `supplier_id` (FK suppliers, CASCADE), `manufacturer`, `category` to `price_book_entries`. `target_type` now `material | supplier | manufacturer | category | default | labor | assembly`. Additive; existing entries untouched.
- **Cost basis (`services/pricing.resolve_effective_cost`)**, in order: preferred supplier cost → best known cost → `standard_cost` → MWAC `avg_cost` → none. Returns `effective_cost`, `effective_cost_source` (preferred_supplier|best_known_cost|standard_cost|mwac) + the cost-source `supplier_id`/`name`. avg_cost/standard_cost are NEVER rewritten by supplier/price changes.
- **Rule resolution (`resolve_material_rule`)**, most-specific-wins: Item → **Supplier (must equal the cost-source supplier, not any cheaper mapping)** → Manufacturer → Category → Default. **Default Price Book only** (never an implicit "only active book"); if no default, price is null (explicit missing-default). Decimal/NUMERIC math; markup `cost*(1+p/100)`, margin `cost/(1-p/100)` kept distinct. `compute_material_pricing` returns `effective_price` + `price_book_id/name` + `matched_rule_id/type/label`. Missing all cost → `effective_cost=null` & `effective_price=null` (never fabricates $0).
- **`services/pricing.find_rule` (estimates) fixed**: supplier/manufacturer/category entries are no longer mistaken for the estimate default (new `_is_default_entry`). Existing labor/assembly/material estimate behavior + historical snapshots unchanged (verified: estimating suite 12/12).
- **RBAC:** `list_materials` + `material_detail` strip ALL cost fields for Sales (`effective_cost`, source, supplier cost, best_known, standard_cost, matched_rule_label, and detail supplier `current_cost`) via `_strip_cost_for_sales`; **Price stays visible to Sales**.
- **Schemas:** `MaterialIn`/`MaterialPatch` now accept `standard_cost`/`default_sell_price`; `MaterialListItemOut` carries the effective cost/price + provenance. Estimating `PriceBookEntryIn/Out` carry supplier_id/manufacturer/category (+supplier_name).
- **UI:** PriceBooks entries editor gains the 5 material target types (supplier→/suppliers dropdown, manufacturer/category→facets, item→materials, default→fallback note) keeping labor/assembly. Inventory materials list adds a **Price** column (Cost=effective_cost, Price=effective_price, `—` when null). Material Detail shows Cost card (source, e.g. "Preferred Supplier — ABC Supply") + Price card ("Price Book: Standard · Rule: …"); Cost card hidden from Sales.
- **Tests:** `tests/test_material_pricing.py` 7/7 (priority cascade, supplier aligned to cost source, preferred-over-cheaper, best-known, standard, mwac, missing→null, default-book-only vs 999% non-default ignored, markup+margin, inventory+detail expose Cost+Price, Sales cost-gated + price-visible, labor/supplier entries persist). Estimating regression 12/12. curl + UI screenshots confirm end-to-end.
- **NOTE:** dev DB accumulated many throwaway price books from testing; harmless. Sales test user `sales@example.com` / `SalesRS#2026`.

## Material Detail full CRUD (Edit / Adjust / Deactivate / Safe-Delete) — DONE & VERIFIED (2026-06)
- **Request:** clicking a material from Inventory must allow editing its details (full CRUD).
- **Backend:** new `DELETE /api/materials/{id}` (MANAGE roles) = **safe delete** — hard-deletes only when the material has NO references and NO on-hand stock; otherwise `409` with a message listing what blocks it (supplier mappings, inventory txns, estimate/quote/PO lines, job plans, assembly items, price-book entries, ABC catalog links, on-hand stock) and tells the user to Deactivate. On delete, `inventory_balances` cascade. Edit uses existing `PATCH /materials/{id}` (now accepts standard_cost/default_sell_price/etc.); Deactivate = `PATCH active`. Editing never mutates historical estimate/quote/PO/job snapshots.
- **UI (`MaterialDetail.jsx`):** action bar (data-testid `material-actions`) with `edit-material-button`, `adjust-inventory-button`, `toggle-active-button` (Deactivate/Reactivate), `delete-material-button` (window.confirm + 409 toast → suggests Deactivate). Edit dialog (`edit-material-dialog`) fields: name, sku, category, manufacturer, brand, unit, reorder_threshold, standard_cost, default_sell_price, description. Adjust dialog reuses the structured TXN_TYPES dropdown. All gated to MANAGE roles.
- **Verified (curl + UI):** delete no-refs → 200; delete with supplier mapping → 409 ("1 supplier mappings … Deactivate instead"); delete with on-hand stock → 409; PATCH edit → 200 and fields persist (mfr=GAF, standard_cost=12.5, category=Roofing); Edit dialog opens pre-filled, Cost card shows "Source: Standard Cost".
- **NOTE (infra):** the forked pod's supervisord/postgres died mid-session twice; restarted via `supervisord -c /etc/supervisor/supervisord.conf` (it manages backend/frontend/postgres/mongo). If backend returns 000, re-run that.


## Inventory UX pack: Create-form parity, Edit-from-list, Undo-deactivate, Supplier editor — DONE & VERIFIED (2026-06)
- **Create Form Parity (Inventory.jsx "Add material"):** added SKU, Purchase UOM (`purchase_unit`), Conversion (`conversion_factor`, validated >0 when a purchase UOM is set, with helper text), Standard cost, Default sell price (+existing Category/Stock UOM/Qty/Reorder). Backend `Material(**data)` persists all (verified: detail shows standard_cost/default_sell_price/sku; create response uses leaner MaterialOut so those show null there — cosmetic only, list/detail refetch shows them).
- **Edit From List:** each Inventory materials row now has **Edit** + **Adjust** buttons (`edit-{id}` / `adjust-{id}`); Edit opens `inv-edit-dialog` (name, sku, category, manufacturer, brand, unit, standard_cost, default_sell_price, reorder) → `PATCH /materials/{id}`.
- **Undo Deactivate Toast (MaterialDetail.jsx):** deactivating shows a sonner toast with an **Undo** action that re-`PATCH`es `active:true`. Reactivate path unchanged.
- **Supplier Mapping Editor (MaterialDetail.jsx):** "Add supplier" button (`add-supplier-button`) + per-row pencil (`edit-supplier-{smId}`) open `supplier-dialog`. Add → `POST /supplier-materials` (supplier select from /suppliers, item#, UoM, cost); Edit → `PATCH /supplier-materials/{smId}` (item#, UoM, cost). Cost change re-snapshots price history + sets price_status manual (existing backend behavior) and immediately feeds the material's effective Cost/Price.
- **No new backend endpoints** — all four reuse existing routes. Verified via curl (create persistence, supplier add + cost edit 200) and preview UI screenshots (all dialogs render/pre-fill; undo toast visible; supplier editor opens on "ParitySup").


## ⚠️ INFRA — correct Postgres is the PERSISTENT cluster (read before touching DB)
- The real database is the **supervisord-managed** Postgres at data dir **`/data/db/roofspan_pgdata`** (program `[program:postgresql]` in /etc/supervisor/conf.d/postgresql.conf). It holds the user's real data and the `roofspan` role/password matching `backend/.env` DATABASE_URL.
- DO NOT run `pg_ctlcluster 15 main start` — that starts the empty Debian default cluster (`/var/lib/postgresql/15/main`) which then squats on port 5432 and blocks the real one, causing `password authentication failed for user "roofspan"` and backend 000. (I hit this early in the session and unknowingly built/tested against the ephemeral cluster for a while.)
- **If backend returns 000 / auth-fails:** `sudo pg_ctlcluster 15 main stop` (free 5432), then `sudo /usr/bin/supervisord -c /etc/supervisor/supervisord.conf` (or `sudo supervisorctl start postgresql backend frontend`). supervisord itself has died a few times in this fork — just relaunch it. Alembic auto-migrates on backend startup.

## Inventory power-tools: Delete-from-list, Bulk edit, Supplier cost history, Low-stock reorder grouping — DONE & VERIFIED (2026-06)
- **Delete From List:** each Inventory materials row has a red trash button (`delete-{id}`) → reuses `DELETE /api/materials/{id}` safe-delete (409 if referenced/on-hand stock → toast suggests Deactivate).
- **Bulk Edit:** per-row checkboxes (`bulk-select-{id}`) + select-all (`bulk-select-all`); a `bulk-action-bar` appears with count + Bulk edit + Clear. Dialog (`bulk-edit-dialog`) lets you tick Category / Standard cost / Reorder threshold to change for all selected → new backend `POST /api/materials/bulk-update` (MANAGE roles; only fields present in body are applied via `model_fields_set`; 400 if no ids/fields).
- **Supplier Cost History:** the Material-Detail supplier editor (edit pencil) fetches `GET /supplier-materials/{sm_id}/price-history` and renders a `Sparkline` SVG (needs ≥2 points) + a dated list with source. Verified: 3-point chart ($11.50/$12/$10) draws; empty state shows "No recorded cost changes yet."
- **Low-Stock Reorder:** enhanced existing `ReorderSuggestions` — rows are now grouped by preferred supplier (each group header shows "→ 1 draft PO"); a distinct amber "No preferred supplier (cannot order)" group disables those checkboxes; still creates one draft PO per supplier on submit (nothing auto-ordered). Est. cost column added.
- **Backend:** one new endpoint (`materials/bulk-update`) + schema `MaterialBulkUpdate`; everything else reused. Verified via curl (bulk-update 200 both rows; no-fields 400; delete 200; price-history 3 points) and preview-UI screenshots (470 delete buttons, bulk bar+dialog, grouped reorder, sparkline) — all on the persistent DB.


## Reorder totals, Saved filters, Bulk delete/deactivate — DONE & VERIFIED (2026-06)
- **Reorder Cost Totals (ReorderSuggestions.jsx):** each preferred-supplier group header shows a subtotal (Σ included qty × best_known_cost, `reorder-subtotal-{sid}`) with "→ 1 draft PO"; dialog footer shows a **Grand total** (`reorder-grand-total`) across all included orderable rows. Added an "Est. cost" column per row.
- **Saved Filters (Inventory.jsx):** localStorage-backed (key `roofspan.invFilters.{userId}`). "Save filter" button prompts for a name and stores the current filter combo; a "Saved filters" dropdown recalls them one-click; each entry has an inline remove (×). Verified save → clear → recall restores low-stock filter.
- **Bulk Delete / Deactivate (Inventory.jsx + backend):** selection bar now has **Deactivate** (→ `POST /materials/bulk-update {ids, active:false}`; `active` added to `MaterialBulkUpdate`) and a guarded **Delete** (→ new `POST /materials/bulk-delete`). Bulk-delete reuses the extracted `_material_delete_blockers()` helper: deletes only unreferenced/zero-stock items, returns `{deleted, blocked:[{id,name,reason}]}`; UI toasts "Deleted X; Y kept (have history/stock) — deactivate those instead". Never partially corrupts history.
- **Backend:** new `POST /materials/bulk-delete`; `bulk-update` gained `active`; delete reference-check refactored into shared `_material_delete_blockers`. Verified via curl (bulk deactivate 3→active False; bulk delete 2 deleted + 1 blocked "1 supplier mappings") and UI screenshots (bulk bar Deactivate/Delete, saved-filter save+recall, reorder grand total). Cleaned up my session's test materials on the persistent DB afterward.


## Estimate item pull-in (cost + sell price + qty) — DONE & VERIFIED (2026-06)
- **Request:** on the estimate page, selecting a catalog item should pull the item's unit cost AND sell price onto the line, with an adjustable Qty.
- **Fix (frontend only, `EstimateEditor.jsx`):** `addProduct` now sets `material_cost = effective_cost` (→ primary/best fallback) and `selling_unit_price = effective_price ?? default_sell_price ?? cost`, and computes `markup_percent` from cost→sell so the Markup column is right. Previously it set sell = cost (0% markup, no sell price). Qty (Measured) was already editable and recomputes the line/summary.
- **ProductPicker** now shows dedicated **Unit cost** (effective_cost, cost-role only) and **Sell price** (effective_price → default_sell_price) columns so the values are visible before adding.
- **Verified (UI):** picker shows Unit cost $40 / Sell price $60 for a test item; adding it created a line with cost 40, markup 50%, sell 60; setting Qty→4 gave Line Total $240 and updated the estimate summary (Est cost $160, GM 70.37%). Backend unchanged (material lines + cost snapshot already existed); historical snapshot immutability preserved.


## Manual Price override (Cost/Price relabel + Custom flag) — DONE & VERIFIED (2026-06)
- **Rule:** on material forms, `standard_cost` = **Cost** and `default_sell_price` = **Price**. If only Cost is entered → Price is auto-calculated from the Default Price Book applied to Cost. If a Price is entered → it **overrides** any Price Book rule and the item's Price is flagged **Custom**.
- **Backend (`compute_material_pricing`):** now checks `material.default_sell_price` FIRST — if set, `effective_price = default_sell_price`, `price_is_custom = True`, `matched_rule_label = "Custom price (manual override)"` (returned even when there's no cost basis, since it's deliberate). Otherwise falls through to the existing cost→Default-Price-Book computation (`price_is_custom = False`). New `price_is_custom` field added to `MaterialListItemOut` (not cost-gated — visible to Sales).
- **Frontend:** Edit (MaterialDetail + Inventory) and Create forms relabeled to **Cost** / **Price** with helper text ("Leave Price blank to auto-calculate from the Price Book. Entering a Price overrides it, flagged Custom."). Inventory list Price cell + Material-Detail Price card show an amber **Custom** badge and "Custom price — manual override (ignores Price Book)" when overridden. Estimate picker already consumes `effective_price` so overrides flow into estimates automatically.
- **Verified (curl + UI):** cost-only → auto price (custom False); add Price 99 → price 99 custom True; clear Price → back to PB auto; price-only-no-cost → price shows custom True with cost None; UI shows Cost $40 / Price $75 + Custom badge on list & detail, and relabeled Cost/Price fields in edit. Test materials cleaned up.


## Reset-to-Auto price button — DONE & VERIFIED (2026-06)
- Material Detail Price card now shows a one-tap **"Use Price Book price"** button (`reset-price-auto`, MANAGE roles) whenever the price is custom. It PATCHes `default_sell_price:null`, clearing the manual override so pricing returns to the Default-Price-Book calculation.
- Verified (UI): custom $88 → click → toast "Price reset — now calculated from the Price Book", Custom badge removed, price reverts to computed (frontend-only; reuses existing PATCH). Test material cleaned up.

## ABC Live Catalog column relabel Price -> Cost — DONE & VERIFIED by testing_agent (2026-06)
- Bug: the ABC Supply Live catalog table (Inventory -> Product Catalog -> select the "... · Live catalog" source) labeled the pricing column "Price", but ABC pricing is the supplier COST to the contractor.
- Fix (frontend-only, ProductCatalog.jsx): renamed that `<TableHead>` from "Price" to "Cost"; added data-testid `catalog-cost-{itemNumber}` to the cost cell.
- Verified (testing_agent iteration_45.json, 100%): catalog-table headers = [Product, Item #, Manufacturer, UoM, Category, Availability, Cost] — has Cost, no Price. Regression OK: Inventory Materials tab still shows BOTH Cost and Price (intentional). ABC not live-connected in env so body shows mock/—, header is the check and passes.

## Full CRUD on Estimates & Quotes (until accepted) — DONE & VERIFIED by testing_agent (2026-06)
- Request: users can Create/Read/Update/Delete estimates and quotes as long as they are NOT accepted.
- Backend: new `DELETE /api/estimates/{id}` and `DELETE /api/quotes/{id}` (FIELD_ROLES). Guards: quote delete 409 if status==accepted (edit already 400); estimate delete/edit 409 if it has an accepted quote (`_has_accepted_quote`). Line items/packages cascade; a draft quote referencing a deleted estimate survives (FK ON DELETE SET NULL -> estimate_id null).
- Frontend (LeadDetail.jsx): red trash Delete on each estimate row (`delete-estimate-{id}`) and quote row (`delete-quote-{id}`, hidden when accepted), manager roles, window.confirm + toast + reload.
- Verified: testing_agent iteration_46.json 100% (backend 6/6 pytest incl. accepted-guards return 409/400; UI delete flow + accepted-quote delete button hidden). Plus main-agent curl edge case: delete estimate with a DRAFT quote -> 200 and the draft quote survives with estimate_id=null. New test file tests/test_crud_estimates_quotes_delete.py.

## Estimate Duplicate + Undo-delete (estimate & quote) — DONE & VERIFIED (2026-06)
- Duplicate: new `POST /api/estimates/{id}/duplicate` (FIELD_ROLES) copies header + all line items (exact snapshots) into a fresh **draft** with a new number; notes get "(copy)". Verified via curl: EST-0470 (1 item, $108.25) -> EST-0472 draft, items+total copied.
- Undo delete (LeadDetail.jsx, frontend-only optimistic pattern): clicking delete on an estimate/quote row immediately hides it and shows a toast with **Undo** (5s). Undo cancels the pending API call and reloads (nothing was deleted); if the toast expires, the real DELETE fires. Replaces the old window.confirm. Verified in UI: delete hid the row (2->1), Undo restored it (->2).
- Duplicate button `duplicate-estimate-{id}` added to each estimate row. Accepted quotes still show no delete button (prior guard intact).

## BUGFIX: Quote from Estimate always $0 — FIXED & VERIFIED by testing_agent (2026-06)
- RCA: estimate line items store qty/price in variably-populated fields (quantity vs measured_quantity; selling_unit_price vs unit_price). create_quote (routers/quotes.py) read ONLY i.quantity and i.selling_unit_price when snapshotting from an estimate; when those were 0/None (value lived in measured_quantity or unit_price), quote lines saved qty*sell = 0 -> $0 quote.
- Fix: resilient mapping in create_quote -> qty = quantity OR measured_quantity; price = selling_unit_price OR unit_price OR (line_total/qty). Snapshots preserved; no schema change.
- Verified: testing_agent iteration_47.json 100% (backend 4/4 pytest incl. measured_quantity/unit_price fallbacks + multi-line + accepted-guards; full UI E2E: estimate 3 x $100 -> quote QUO-0401 subtotal/total $300, was $0). Regression test: /app/backend/tests/test_quote_from_estimate.py (run with pytest -n 0).

## App Version display + Full Backup/Restore — DONE & VERIFIED (2026-06)
- **App Version (support)**: Fixed a crash on Settings (`Settings.jsx` used `<Copy>` icon without importing it → white-screen ReferenceError). Added the missing lucide `Copy` import. Settings now shows a "Software Version" card (`about-version`/`settings-app-version`) reading `GET /api/version` (e.g. "RoofSpan Office v0.1.0-dev (dev)") with a Copy button; also in sidebar footer. Verified via screenshot.
- **Full Backup/Restore** (Backups page, admin/SENSITIVE_ROLES only): user can create a full portable DB backup, download it anywhere, import an external backup file, and restore ALL data.
  - Service `backend/services/backup.py`: `create_backup()` = `pg_dump -Fc` (atomic .partial→mv) into `ROOFSPAN_BACKUP_DIR` (/data/db/roofspan_backups); `list_backups()`; `resolve_path()` (regex `roofspan_*.dump` + realpath containment — blocks traversal); `save_upload()` validates the `PGDMP` magic header; `restore_backup()` = DROP DATABASE ... WITH (FORCE) + CREATE DATABASE + `pg_restore --no-owner --no-privileges` into the fresh DB. All data lives in PostgreSQL so one dump is a complete backup (photos are in object storage, separate).
  - Router `backend/routers/admin_ops.py`: `GET /api/admin/backups`, `POST /api/admin/backups/create`, `GET /api/admin/backups/download/{filename}` (FileResponse), `POST /api/admin/backups/upload` (multipart), `POST /api/admin/backups/restore`.
  - **KEY FIX (restore hang)**: restoring in-place with `pg_restore --clean` over the live DB hung the async pool and 500'd on dependency teardown. Root causes fixed: (1) restore now DROPs+CREATEs the DB (WITH FORCE terminates live connections) instead of --clean; (2) the restore endpoint authenticates via a SHORT-LIVED session (`_auth_admin`, not `require_roles`) so no `get_db` connection is held for the request lifetime (its teardown was the 500 after the restore killed the connection); (3) `engine.dispose()` before & after so the pool reconnects fresh. After restore the backend is immediately usable (login + queries) with NO manual restart. Audit `backup.restore` is written AFTER the restore so it persists.
  - Frontend `frontend/src/pages/admin/BackupStatus.jsx`: "Create backup now", "Import backup file", backups table (Download / Restore per row), destructive AlertDialog confirm on Restore (reloads app after), plus the existing automatic-backup health card. Test IDs: `create-backup-button`, `import-backup-button`, `backups-list-card`, `backup-item-{filename}`, `download-backup-{filename}`, `restore-backup-{filename}`, `restore-confirm-dialog`.
  - Verified (curl + UI screenshots): create (adds file), download (PGDMP, 1.1MB), upload round-trip (`_import.dump` appears), invalid upload→400, path traversal→404/400, Sales→403 on all endpoints, full restore round-trip (marker material added → restore older backup → count reverts, marker gone, backend recovers cleanly, audit persists), UI create (14→15) + restore confirm dialog.
  - NOTE: env infra hiccup during this session — the app container's supervisord died (socket gone, 502) and did NOT auto-recover; recovered manually via `sudo service supervisor start && supervisorctl reread && update`. If backend is 502 with `/var/run/supervisor.sock no such file`, run that.

## Backup Reminders + Off-site Copy Button — DONE & VERIFIED (2026-06)
- **Off-site Copy**: `POST /api/admin/backups/offsite` (SENSITIVE_ROLES) pushes a chosen local backup to off-pod object storage via the existing `offsite_backup.py put_object` (run in a worker thread), writes a local `<file>.offsite` marker, and audits `backup.offsite`. `list_backups()` now returns `offsite: bool`. UI: per-row "Copy off-site" button (→ "Re-copy off-site" once done) + green "Off-site" badge. Verified via curl (200, object_path returned, flag surfaces) + UI.
- **Backup Reminders**: `BackupStatus.jsx` shows an amber banner (`backup-stale-banner`) with a "Create backup now" CTA when the newest backup is >7 days old or none exist. Purely client-side from the backups list `created_at`; correctly hidden when backups are fresh. Test IDs: `backup-stale-banner`, `backup-stale-create`, `offsite-backup-{filename}`, `offsite-badge-{filename}`.

## Scheduled Auto-Backup + Auto Safety Backup — DONE & VERIFIED (2026-06)
- **Scheduled auto-backup** (user-configurable): file-based schedule (`schedule.json`) + status (`schedule_state.json`) in ROOFSPAN_BACKUP_DIR so they survive DB restores. In-process asyncio scheduler (`services/backup.scheduler_loop`, started in server.py startup) ticks every 60s; runs a full backup once/day at the chosen local HH:MM (catch-up if the app was off at that minute). Status persists as OK/FAIL and stays FAIL until a successful run. Endpoints: `GET/PUT /api/admin/backups/schedule`, `POST /api/admin/backups/schedule/run-now` (retry a failed one). UI (`backup-schedule-card`): On/Off Switch, daily time input, Save, Run now, and a green "succeeded"/red "FAILED (…error… please Run now until it succeeds)" status. Verified: scheduler fired within ~60s → OK; run-now → OK; invalid time → 400; Sales → 403.
- **Auto Safety Backup before restore**: restore now first creates `roofspan_<TS>_safety.dump` (via `create_backup(suffix="_safety")`); if the safety backup fails the restore is ABORTED (user never loses an undo point). Response returns `safety_backup`. The safety file lives on the persistent volume (not in the DB) so it survives the restore and is itself restorable to undo. Verified: restore returns safety_backup filename; file appears in the list.
- Note: scheduled backups are local-only (no auto off-site); users can Copy off-site per file.

## Auto Off-site for Scheduled Backups — DONE & VERIFIED (2026-06)
- Added `offsite` flag to the backup schedule config. When enabled, `run_scheduled_backup()` copies each successful daily/auto backup off-site (via existing `copy_offsite`) and records `offsite_status` OK/FAIL + `offsite_error` in schedule_state.json (separate from the local `last_status`). `ScheduleIn.offsite` + `set_schedule(..., offsite)`.
- UI: "Also copy each automatic backup off-site" Switch (`schedule-offsite-switch`) in the Automatic backups card; status box shows a green "Off-site copy succeeded" or amber "Off-site copy failed: …" line (`schedule-offsite-status`).
- Verified: enabling offsite + Run now → local OK + offsite OK, newest backup shows offsite=true in list and "Off-site" badge in UI.

## Dashboard Backup-Health Badge — DONE & VERIFIED (2026-06)
- New `GET /api/admin/backups/health` (SENSITIVE_ROLES) returns a compact summary: `level` (ok/warn/error) + `label`, newest-backup age, count, scheduled + off-site status. Logic: no backups or scheduled FAIL → error; stale (>7d) or scheduled off-site FAIL → warn; else ok ("Backed up today"/"Backed up Nd ago").
- Dashboard (`Dashboard.jsx`) shows a small color-coded pill badge in the header (owner/admin only, `dashboard-backup-badge`) that links to /admin/backups. Verified: green "Backed up today" pill renders; endpoint returns ok; Sales → 403. NOTE: Dashboard route is `/` (not `/dashboard`).

## Canvass Sections / Sales Area Assignment — COMPLETE & VERIFIED (2026-06)
Additive extension (does NOT change Territory/RentCast). Territory → Imported Properties → Canvass Sections → Assigned Rep → Mobile.
- DB migration a1c2e3d4f5b6 (down_revision f7a8b9c0d1e2): tables canvass_sections (FK territory_id CASCADE, assigned_user_id SET NULL, geometry JSONB, color, active, indexes) + canvass_section_properties (FK section/property CASCADE, unique(section_id,property_id), indexes). Upgrade+downgrade verified.
- Backend new: routers/canvass.py, services/canvass.py, schemas_canvass.py, geo.py helpers (is_valid_polygon, polygon_fully_contained, unique_ring_points). Endpoints: GET/POST/GET/PUT/DELETE /api/canvass-sections (+ filters territory_id/assigned_user_id/active), POST /preview, GET /{id}/properties. Mobile: GET /api/mobile/canvass-sections, GET /api/mobile/canvass-sections/{id}/properties (sales see ONLY own active sections; 403 on others — server-authoritative).
- Decisions: overlap = BLOCK save (409, preview lists conflicts w/ address+owning section+rep); containment = ALL vertices inside Territory (422 otherwise); polygon >=3 unique pts. RBAC: MANAGE_ROLES (owner/administrator/office) write; sales blocked. Audit: canvass_section.create/update/delete/assign. Territory delete cascades sections+membership; Properties/Visits/Leads preserved.
- Office MapView.jsx (additive): Canvass Sections sidebar + empty state, Draw Canvass Section (distinct from Draw territory), preview dialog (counts+conflicts), color+rep assign, section GeoJSON layers (canvass-section-fill/line), select→fit+filter to members (existing filters still apply via sectionPropIds), reassign/delete. WebView2 DOM-marker pins preserved.
- Mobile MapScreen.js rewritten to assignment-driven "My Area" (only assigned sections+properties, polygon render, DNK red preserved, offline cache canvass_sections + canvass_props_{id}, empty/offline states). mobile/src/canvass.js pure helpers + tests.
- Tests: backend tests/test_canvass_sections.py (9 passed); mobile canvass.node.test.js (passed). Full serial backend suite: 525 passed / 4 failed (all pre-existing & unrelated: 3 brittle source-inspection tests on untouched PropertySheet/imports/integrations; 1 inventory test that passes in isolation) / 43 skipped. test_maptiler_geocoding pre-existing broken import (missing mapbox_vector_tile). NO canvass regressions.

## Git Sync + Backup Upload Storage Fix — DONE & VERIFIED (2026-06)
- Pulled user's remote changes: merged `roofspan/main` (4 commits: Expo SDK 54 photo file read fix, Relay-safe photo size validation, Relay photo transport regression tests) with local unpushed commit (keepalive heartbeat + sync status chip). Clean auto-merge, no conflicts. Verified: all mobile node tests pass (canvass, mapconfig, pairing, photo, photo_transport_contract, refresh, scope, sync, transport); Office web app renders.
- Resolved blocking `ephemeral-upload-storage` lint on `backup.py` save_upload (uploaded DB-dump import). Root cause: it was the only spot writing uploaded bytes to local disk with no storage abstraction (unlike photos' `object_storage.put_object`). Fix: added `object_storage.put_upload(path, data, local_base=...)` dual-mode helper (self-hosted -> atomic local write into BACKUP_DIR; hosted -> Emergent managed object store), and `save_upload` now delegates to it. Self-hosted behavior fully preserved (dump lands in BACKUP_DIR, appears in list/download/restore). Verified: save_upload writes to BACKUP_DIR, atomic .partial cleanup, appears in list_backups, resolve_path ok, non-pg files rejected; backend starts clean.

## Inspection Field Parity (Office ↔ Mobile) — DONE & VERIFIED (2026-06)
- Goal: same inspection details captured AND displayed in both Office (web) and Field (mobile).
- Backend already unified (InspectionIn/Out + MobileInspectionIn share: inspector, roof_condition, findings, recommended_work, measurements, notes, inspection_date). Divergence was UI-only.
- Mobile (`mobile/src/screens/Inspection.js`): added Inspector field (prefilled from useAuth user.full_name/email); roof_condition + inspector now single-line. Full set: inspector, roof_condition, findings, recommended_work, measurements, notes (+ photos).
- Office (`frontend/src/pages/LeadDetail.jsx`): added Measurements + Notes inputs to the Record-inspection dialog (`insp` state now includes measurements); display card now shows Findings, Measurements, Notes (were hidden) + inspector (falls back to created_by) + date.
- Backend (`backend/routers/mobile.py`): mobile create_inspection auto-sets inspection_date when absent; `_insp_out` now returns inspection_date for parity.
- Test: updated `mobile/src/tests/inspection_focus_contract.node.test.js` (5→6 fields). Verified: mobile-endpoint inspection with all fields reads back identically via Office `/api/inspections`; Office lead page renders all fields (screenshot); mobile node tests pass; frontend compiles.

## Roof Measurement System — INCREMENT A: DONE & VERIFIED (2026-06)
Locked product decisions (user): snapshot-revision model; each revision an immutable snapshot once verified/locked; edits clone a NEW revision that supersedes; totals DERIVED not entered; waste is NOT stored (estimating = Increment B); status draft->field_complete->office_verified->locked + return-to-field; Field/Sales create/edit+Field Complete, Office/Owner/Admin verify/lock/return; pitch stored as decimal rise over fixed run 12; linear=decimal feet, area=sq ft (feet/inches is UI-only); edges stored as individual segments; stable facet labels.

Chain: Property -> Inspection -> MeasurementSet -> MeasurementRevision(n) -> Structures / Facets / Edges / Penetrations / Summary.

Backend (all tested, 9/9 pytest + main-agent curl):
- models.py: 7 tables (measurement_sets, measurement_revisions, measurement_structures, measurement_facets, measurement_edges, measurement_penetrations, measurement_summaries). Migration b7c8d9e0f1a2 (head).
- schemas_measurements.py: whole-document nested in/out with client 'ref' linkage; derived MeasurementTotals.
- services/measurements.py: create_revision, replace_children (draft only), clone_revision (deep copy -> new draft, supersedes), transition_status (state machine + roles), build_out (derives total area/squares/area-by-pitch/area-by-structure/edge LF totals/penetration counts/reported-delta), list_revisions_for_set.
- routers/measurements.py (Office /api/measurements): GET list, GET {id}, POST, PUT, POST {id}/status, POST {id}/new-revision, DELETE (draft only). Locked PUT/DELETE -> 409.
- routers/mobile.py (/api/mobile/measurements): POST (idempotent), PUT (If-Match), POST {id}/field-complete, GET list, GET {id}; sales scoped to own lead/property.

Frontend:
- Office: components/MeasurementWorksheet.jsx embedded in LeadDetail 'Roof measurements' section (section-measurements). Revision selector + history, status badge + workflow buttons, live totals, editable Structures/Facets/Edges/Penetrations tables + Summary/conditions; read-only when locked; New revision to edit a locked one.
- Mobile: src/screens/Measurements.js (touch-first: structure/facet add, pitch chips, ft/in edge entry, penetration +/- counters, live totals, offline save via durable queue, Save & Mark Field Complete). Registered in App.js (Leads + Map stacks); opened from Inspection screen button. Code-verified (RN not browser-testable); mobile API tested.

Regression suite: backend/tests/test_measurements_pytest.py, backend/tests/test_measurements_lifecycle.py.

NEXT: Increment B (Takeoff -> Estimate): estimates select a measurement revision; company Takeoff Templates map metrics to existing Assemblies/line items; waste as estimating assumption (company default 10%, per-template/assembly default, estimate + per-structure override); drip edge computed in takeoff (eave+rake, override). Increment C: soft validation warnings + 'measurements changed since Estimate #X' recalculation prompts + auto-immutability when a revision is referenced by an accepted quote/job.

## Increment A.1 — Measurement Photos: DONE & VERIFIED (2026-06)
- Photos attach to measurement records by stable IDs via existing durable/offline photo pipeline. record_types added: measurement_revision, measurement_structure, measurement_facet, measurement_penetration (allowlist in mobile.py upload_photo).
- Backend (all tested, tests/test_measurement_photos.py, 6/6): upload to any of the 4 levels; new GET /api/mobile/photos/measurement/{revision_id} aggregate ('All measurement photos'); new DELETE /api/mobile/photos/{id}; locked/immutable revision blocks BOTH upload and delete of its photos (409); clone_revision now deep-copies + remaps photo attachments to the new revision/structure/facet/penetration ids (services/measurements.py _copy_photos + resolve_revision_for_photo + revision_photo_records). mobile_authz.assert_record_access resolves measurement_* to the set's lead/property for sales scoping.
- Office worksheet (MeasurementWorksheet.jsx): compact thumbnails beside each saved facet & penetration (hideWhenEmpty) + 'All measurement photos' card (PhotoGallery now accepts sourceUrl/sourceParams).
- Mobile (Measurements.js): PhotoSection for general revision photos + per saved facet (offline capture via existing queue); prompts to save first before attaching. RN not browser-tested; endpoints API-tested.
- Increment A is now fully complete (original locked scope closed). NEXT: Increment B (Takeoff->Estimate) with VERSIONED Takeoff Templates (Estimate binds Measurement Revision N + Takeoff Template Revision M), then Increment C.

## Roof Sketch + Aerial Import — IN PROGRESS (branch feature/roof-sketch-import, 2026-06)
Executing approved Plan 1 (roof sketch) then Plan 2 (imports) in order, TDD, committing green milestones.
DONE & GREEN (Plan 1):
- Task 1 shared geometry core `packages/roof-sketch-core` (distance, polygonArea shoelace, pitchAdjustedArea, calibrateScale, createSketchDocument/normalize, findSharedEdges, validateSketch [zero-length/self-intersection/dangling/open-loop + gap warning], deriveProposals [unresolved-scale suppresses dimensional proposals; locked edge => discrepancy not overwrite], compareProposal). 26/26 node assertions.
- Task 2 versioned persistence: `measurement_sketch_documents` (migration e0f1a2b3c4d5, down_revision d9e0f1a2b3c4; single head). Service `measurement_sketches.py`: get/list/save (structure-level optimistic concurrency; SketchConflict carries server doc), locked-revision rejection, clone_sketches remaps to new structure ids w/ version reset. Hooked into measurements.clone_revision. Service test green.
- Task 3 APIs: Office `routers/measurement_sketches.py` (GET list/one, PUT with 409 conflict payload {message,server}); Field mirror in mobile.py under /api/mobile/measurements/{rev}/sketches/{structure} using _assert_measurement_scope. Registered in server.py. API test green (create v1, update v2, stale 409, independent per-structure, field mirror, locked 409).
- Task 5 offline sync foundation: `mobile/src/sketchCache.js` (sketchDetailKey/sketchDraftKey/sketchUpdateMutationId `measurement-sketch-update:<rev>:<structure>`, makeSketchDraft keeps local doc+version token+base server doc). queue.js identity extended for kind measurement_sketch_update (coalesces repeated same-structure edits; existing measurement/photo identities unchanged). cache.js read-through cache.sketch + save/load/clear sketch draft. 15/15 node assertions; measurement_cache + sync regressions green.
REMAINING: Task 4 (Office SVG editor UI), Task 6 (Field RN SVG touch editor UI), Task 7 (CI workflow), then ENTIRE Plan 2 (EagleView/HOVER/GAF + generic PDF/XML/JSON/CSV/DXF/ESX import, confidence scoring, reconciliation UI + 2D overlay, provenance, duplicate SHA-256, import-artifact backup/restore). Not started; not claimed complete.
Verification (green now): geometry core 26/26; sketch service; sketch API; measurement pytest 9/9; measurement photos; mobile sketch_cache 15/15 + measurement_cache; alembic single head e0f1a2b3c4d5.

## Roof Sketch FOUNDATION CORRECTIONS — partial (branch fix/roof-sketch-foundation, 2026-06)
Base: feature/roof-sketch-import (sketch commits are NOT on remote main yet — need Save to Github).
FIXED & GREEN (commit b859ea1):
- CRITICAL 1 atomic concurrency: save_sketch now uses PostgreSQL compare-and-swap (UPDATE ... WHERE document_version=:expected RETURNING). 0 rows -> reload + SketchConflict. No last-write-wins. Pytest proves two same-version writers => one wins, other 409.
- CRITICAL 2 canonical normalization: _normalize_document reconciles embedded document.{structure_id,edit_mode,schema_version} with authoritative route/DB values (route structure id wins); rejects contradictions + unsupported mode/schema (422). Tested.
- CRITICAL 3 clone id remapping: clone_sketches now takes structure/facet/penetration maps and remaps document.structure_id + proposal_decisions target ids + relational-id fields; graph client ids left stable. Tested (no old structure id remains in cloned doc).
- IMPORTANT 6 salesperson scope on Office sketch routes: routers/measurement_sketches.py `_scope()` reuses mobile_authz (lead/property) for sales; owner/office broader. (Code done; dedicated two-rep A/B denial test still TODO.)
- IMPORTANT 7 real pytest: both sketch test files converted to pytest (test_* fns), safe teardown deletes ONLY the set the test created, no destructive whole-property delete.
- SECURITY: removed hardcoded owner creds from api test (now env-gated RS_TEST_EMAIL/PW, skips without). NOTE: RoofSpan#Owner2026 was committed earlier at 4b01716 (real active owner acct) -> MUST BE ROTATED.
- Verified: sketch service pytest 1 passed; sketch api 1 skipped(no creds)/1 passed(with env); geometry core 26/26; measurement pytest 9/9; measurement photos; mobile sketch_cache 15/15; single alembic head e0f1a2b3c4d5.
STILL OUTSTANDING (must finish before Plan 2 / editors): IMPORTANT 4 edge-loop connected-graph topology validation; IMPORTANT 5 real gap/overlap/disconnected-component/duplicate/floating-facet detection (+ geometry tests); two-rep salesperson A/B API denial test; IMPORTANT 8 Field deps (@roofspan/roof-sketch-core file: dep + react-native-svg 15.12.1 in mobile/package.json + lockfile + Metro resolve); IMPORTANT 9 CI workflow roof-takeoff-contract.yml sketch coverage.

## LEARNING — Save-to-GitHub only publishes FILE-TOOL edits (2026-06)
Emergent "Save to GitHub" commits ONLY files changed via the agent's file-editing tools
(create_file/search_replace), NOT files modified by shell side-effects (e.g. `yarn install`
regenerating `frontend/yarn.lock`). Such shell-generated changes show as tracked+modified in git but
are skipped by Save. FIX: apply the needed change to the generated file via `search_replace` (byte-
identical to the tool's output). Confirmed with support@emergent.sh. This is why the corrected
`frontend/yarn.lock` (adding `@roofspan/roof-sketch-core@file:` entry) repeatedly failed to publish
until re-applied via search_replace (blob 1d4e4c1, replacing broken 2d6b580).

## MOBILE CRASH FIX — Property.js OUTCOMES ReferenceError (2026-06)
FIXED: `mobile/src/screens/Property.js` line 30 referenced undefined `OUTCOMES` in
`Object.fromEntries(OUTCOMES)` — the array had been renamed to `FALLBACK_OUTCOMES` (line 22) but this
usage was missed. Caused `ReferenceError: Property 'OUTCOMES' doesn't exist` (FATAL JavascriptException)
crashing the native Android app instantly on launch. Fix: `Object.fromEntries(FALLBACK_OUTCOMES)`.
Verified: grep confirms no other stray OUTCOMES refs (LeadDetail.js has its own local const, fine);
`npx expo export --platform android` bundles cleanly (jsc temp during hermesc pod limitation, reverted);
node contracts test:reconcile 15/15, test:sketch B3C 23/23 pass. test:sync fails w/ 404 = no live
backend in pod (pre-existing env limitation, unrelated). User must trigger fresh EAS build to test on device.

## PHASE B3D — Field Live Revision Lock + Background/Foreground Durability (2026-06) — DONE (client-only)
Goal: close the reliability gap so an open Field Roof Sketch survives backgrounding/offline/restart and
STOPS editing the instant Office locks the measurement revision, with zero silent data loss. NO backend
changes (immutability behavior byte-identical; the live pytest 502/DB-less env limits stand).
Key insight: the sketch PUT route already returns 409 for BOTH a version conflict (detail is an OBJECT
with `server`) and an immutable/locked revision (detail is a plain STRING, no `server`). B3D distinguishes
them CLIENT-side, scoped strictly to kind==="measurement_sketch_update".
Changes:
- queue.js: new durable state STATES.LOCKED + isSketchRevisionLocked(mutation, detail). A sketch 409 with
  no detail.server -> LOCKED (terminal): never auto-retried (processQueue only reprocesses pending/failed),
  local document + local_edit_generation preserved verbatim, errorCode "revision_locked". Non-sketch 409s
  untouched (scope guard — a 'locked' word in an unrelated 409 is NOT hijacked).
- roofSketchFieldWiring.js: fieldSketchSyncStatus -> "Measurement revision locked"; editingLocked() now
  also blocks on {locked}; new deriveSketchLocked(mutation).
- RoofSketch.js: AppState listener. BACKGROUND/INACTIVE -> flush latest COMMITTED gen to durable local
  persist THEN stage into durable queue (stageFromController awaits the serialized persist chain, so an
  in-flight persist lands first; queue can't capture an older gen). If blocked, still flush (preserve
  draft) but never stage a locked revision. ACTIVE -> refreshSync (gen/CAS-safe; never overwrites newer
  local work). refreshSync sets locked via deriveSketchLocked; editingBlocked includes locked; new
  "revision-locked-banner". Conflict-then-lock: a conflict row is never auto-resent/auto-resolved (only
  pending/failed are processed) so the draft + conflict info are preserved, editing stays disabled.
- sync.js: pendingSummary honestly reports locked ("N locked revision sketch(es) — new revision needed");
  locked never counted as "waiting to sync".
Test: NEW deterministic contract mobile/src/tests/roof_sketch_live_lock.node.test.js (13 assertions),
added to `npm run test:sketch`. ALL green: sketch suite (Core26/Topo31/EdgeAuth10/Cache15/SyncOrch11/
CleanRace8/Viewport13/Editor44/LiveWiring36/B3A16/B3B1-26/B3B2-16/B3C23/B3D13), reconcile15, measurements,
canvass/pairing/map/transport. Backend HERMETIC regression (started local Postgres 15 + alembic head):
test_measurement_sketch_service/api/concurrency + test_measurements_lifecycle PASS (immutability locked→409
intact); geometry core 26/31/10. Metro `expo export --platform android` bundles clean (jsc temp, reverted).
Env limits (unchanged): mobile refresh/sync node tests + backend *_pytest/photos live tests need a
running/seeded server (localhost:8001 / external preview) — not runnable in pod.
DEVICE-ONLY validation for the fresh EAS build: background/return with pending work; app restart with
pending sketch; reconnect+sync; Office locks the revision live -> banner + all edit paths (draw/move/delete/
facet/manual/feature/calibrate/dimensions/Undo/Redo/Save) disabled; unsynced work preserved after lock.

## PHASE C — Field Roof Sketch Measurement Reconciliation (2026-06) — DONE (client-only, Node-verified)
Goal: connect Field sketch calculated measurements to the authoritative Measurement Revision safely +
explicitly (Confirmed vs Proposed, Accept/Keep Current), offline-first, respecting B3D. NO backend change;
NO duplicate calculation (reuses shared @roofspan/roof-sketch-core deriveProposals verbatim).
Key architecture finding: the shared core ALREADY had deriveProposals (Confirmed/Proposed/Difference,
scale-suppression, locked-edge discrepancy), explicit one-to-one mapping (measurement_facet_id/
measurement_edge_id, never inferred) and decision storage (proposal_decisions). Office already had the
canonical accept lifecycle (frontend/src/.../proposalLifecycle.js: PENDING->ACCEPTED only after the
authoritative save matches). Field mirrors the SAME semantics.
New files:
- mobile/src/roofProposalReconcile.js (pure): buildFieldProposals (rows w/ Confirmed/Proposed/Difference,
  status, canAccept/canKeep), relationalIdForRecord, scopedMeasurementIds (structure isolation),
  isMappingValid, decisionForProposal, persistedMeasurementValue, deriveStatus (Pending sync / Accepted /
  Synced / Review required / Kept current), acceptProposalDecision (pending_accept on the doc),
  keepCurrentDecision, detailToUpdateBody + buildAcceptedMeasurementUpdate (SAFEGUARD: newest durable
  detail, ONLY mapped value changed, all else preserved, If-Match + coalescing reused), finalizeDecisions
  (pending->accepted only on authoritative match; idempotent; mismatch stays reviewable).
- mobile/src/components/ProposalPanel.js (RN): roofing-friendly UI (Confirmed/Proposed/Difference/Accept
  Proposed/Keep Current/Measured & Locked/Calibrate/Review Required), no ids/JSON shown.
- mobile/src/tests/roof_proposal_reconcile.node.test.js (12 assertions).
Wiring:
- RoofSketch.js: loads authoritative measurement detail (cache.measurement) + measurement_update mutation
  state; renders ProposalPanel; Accept -> buildAcceptedMeasurementUpdate + cacheMeasurementDetail +
  queueMutation(measurement_update, If-Match, coalesced by measurement-update:<rev>) AND commits durable
  pending_accept on the sketch; Keep Current -> provenance-only decision (no measurement mutation);
  refreshMeasurement (event-driven off onSyncChange) finalizes pending->accepted when the revision holds
  the value; ALL proposal actions gated by editingBlocked (readOnly||conflict||locked) so B3D holds
  (proposals stay VISIBLE when locked/conflicted, but Accept + Keep are disabled).
- sync.js: currentMeasurementMutation(revisionId) helper for truthful Accept status.
Crash-safety: status is DERIVED (never a premature stored "accepted"); promotion only on authoritative
match => no false Accepted across background/offline/restart. Repeated Accept idempotent (single decision,
same value). Accept never routes through the sketch PUT (sketch carries only provenance/decisions).
Tests (all green): mobile full sketch suite incl. Phase C 12/12 (Core26/Topo31/EdgeAuth10/Cache15/
SyncOrch11/CleanRace8/Viewport13/Editor44/LiveWiring36/B3A16/B3B1-26/B3B2-16/B3C23/B3D13/PhaseC12),
reconcile15, measurements/edge-identity. Backend hermetic (Postgres started): sketch service/api/
concurrency + measurements lifecycle + sketch clone = 5 passed (immutability locked->409 intact). Office
frontend shared-core/proposal tests: proposalLifecycle24/mapping18/commands18/geometryOps39/gestureOps36/
topologyIntegrity63/sharedDelegation22 (shared engine + Office unaffected). Metro expo export android
bundles clean (jsc temp, reverted; app.json byte-identical).
Env limits (unchanged): mobile refresh/sync + backend *_pytest/photos LIVE tests need running/seeded
server (localhost:8001 / external preview) — not runnable in pod. RN panel = device-validation pending.
NOT started (explicitly deferred): New-Revision Handoff, Locked Work Tray, EagleView/HOVER/GAF/aerial
imports. Plan 1 release-ready is NOT declared from Node tests — final closure/device regression is a
separate step per user.

## PLAN 1 FINAL CLOSURE REGRESSION (2026-09) — AUTOMATED PASS (device acceptance pending)
Baseline pod HEAD 1acb08b (contains Phase C fc403bd; user remote main a3143f5). NO code changes needed —
zero Plan 1 defects found; working tree clean at end. Started local Postgres 15 + backend (uvicorn 8001)
+ seeded owner (backend/.env ADMIN) + one property, enabling previously-skipped LIVE tests.
Results (exact):
- Shared core (mobile test:sketch): Core26, Topology31, EdgeAuthority+Proposals10 — PASS.
- Field Roof Sketch: Cache15, SyncOrch11, CleanRace8, Viewport13, Editor44, LiveWiring36 — PASS.
- B3A16, B3B1-26, B3B2-16, B3C23, B3D13 — PASS. Phase C reconciliation 12 — PASS.
- Field measurements: MeasurementCache(all), EdgeIdentity4, scope7, reconcile15 — PASS.
- Mobile LIVE vs localhost:8001: sync.node SYNC LIFECYCLE PASS; refresh.node SILENT SESSION RENEWAL PASS.
- Mobile other: canvass, map, pairing11, transport8, photo6, photo_display2, photo_transport2, inspection — PASS.
- Backend hermetic: sketch service/api/concurrency/clone/survival + measurements lifecycle = 6 passed.
- Backend LIVE: test_measurement_sketch_api_live 1 passed; test_measurements_pytest 9 passed (locked->409,
  delete-on-locked, new-revision-clone-from-locked, mobile idempotent).
- Photo sync (script main): ALL PASSED incl locked-revision 409 + clone remap.
- Takeoff: test_takeoff_core 11 passed (no auto-recalc from sketch edit/Accept; measurement_update never
  triggers takeoff; takeoff remains explicit).
- Office contracts: proposalLifecycle24, mapping18, commands18, geometryOps39, gestureOps36,
  topologyIntegrity63, sharedDelegation22, saveLifecycle19, saveCloseLifecycle29 — PASS.
- Office production build (yarn build): SUCCESS. Field Expo Android export: SUCCESS (shared core resolves
  as single engine, no mobile copy; jsc temp for pod hermesc, app.json reverted — no config drift).
- Alembic: exactly ONE head e0f1a2b3c4d5.
ENVIRONMENT LIMITATION (not a Roof Sketch defect): backend test_relay_tiles.py 9/10 passed; the 1 failure
test_tile_bad_user_token_propagates_401 returns 404 tile_unavailable instead of 401 because MapTiler
upstream isn't configured in the pod (the tile fetch short-circuits before the token-propagation path).
Map-tile proxy only; unrelated to Roof Sketch and to offline/queue/sync transport (all green).
STATUS: Plan 1 automated closure PASS — device acceptance PENDING (RN panel + physical device flows).

## MEASUREMENT PERSISTENCE + CROSS-APP PARITY FIX (2026-09) — DONE (Node + live-server verified)
ROOT CAUSES (both confirmed at source):
 #1 Disappearing Field measurements: Measurements.js load() calls cache.measurement() (read-through) which
    putCache-overwrites the local OPTIMISTIC detail with the OLDER server copy, then hydrates that + clears
    the draft. For an existing revision the unsynced edit lived only in the optimistic cache + a pending
    measurement_update, so a reload (online) replaced it with stale server data → work "vanished".
 #2 Cross-app field erasure: backend replace_children sets rev.provider/report_id/reported_area_sqft/notes
    and facet orientation_azimuth/geometry and edge facet_id_secondary directly from the payload (whole-doc
    replace). Field's buildBody/edgeToBody OMITTED these → every Field save ERASED them. (Office also omitted
    provider/report_id/notes.) Backend cannot distinguish omitted-vs-cleared → fix must be client passthrough.
FIXES (client-side only; no backend/schema/migration change):
 - mobile/src/measurementReconcile.js (pure) resolveMeasurementView: newest durable LOCAL unsynced work
   wins over an older/equal server copy; a fresh server whose updated_at != our base ifMatch = explicit
   CONFLICT (never silent overwrite); stale/offline read never fabricates a conflict; create → local draft.
 - Measurements.js load() rewritten to capture optimistic BEFORE read-through, consult pending
   create/update mutations, pick via resolveMeasurementView, restore optimistic to cache when local wins,
   set truthful status (Saved on device/Waiting to sync/Syncing/Synced/Needs review), and only clear the
   draft when authoritative server is shown. Conflict banner "Measurement changed in Office" + explicit
   Keep my changes (rebaseMeasurementUpdate → new If-Match) / Use Office version (discardMeasurementUpdate).
 - buildBody passthrough: provider/report_id/reported_area_sqft/notes (rev) + orientation_azimuth/geometry
   (facet). edgeForEdit/edgeToBody now carry facet_ref_secondary (both plane associations). Section labels
   → "Roof planes" / "Roof lines (ft / in)".
 - sync.js: currentMeasurementCreate, discardMeasurementUpdate, rebaseMeasurementUpdate.
 - frontend MeasurementWorksheet.jsx buildPayload: also pass through provider/report_id/notes (Office had
   orientation/geometry/secondary/reported_area_sqft already).
TESTS: mobile measurement_persistence.node.test.js 9/9; edge_identity 4; measurement_cache; full sketch
suite + Phase C 12 + B3A-D still green; reconcile 15. Backend (live localhost:8001 + Postgres): sketch
service/api/concurrency/clone/survival + measurements_lifecycle + sketch_api_live + measurements_pytest +
NEW test_measurement_cross_app_parity = 17 passed; takeoff 11; photos ALL PASSED. Office production build
SUCCESS; Field Expo Android export SUCCESS (jsc temp reverted, no app.json drift). Alembic single head
e0f1a2b3c4d5 (unchanged).
DEVICE-ONLY validation still required: enter/save on device, background+restart persistence, older-server
does-not-overwrite, reconnect sync→Synced, Office-changed→Needs review resolution, full Field↔Office round
trip. Canonical user-facing fields unchanged (Structure/Roof Planes/Roof Lines/Penetrations/Existing Roof
& Deck/Ventilation/Access + preserved system fields).

## MEASUREMENT WORKFLOW FINISH — Office/Field parity + in-progress durability + cross-app conflict (2026-09) — DONE
Prior task left incomplete: (a) Field/Office user-facing forms not actually equivalent (Field lacked edge
secondary plane + separate label/notes, deck_thickness_in, soffit intake LF, gutters; Office roof lines
were decimal-LF with combined label/notes, "facets"/"Edges" naming); (b) Field only persisted on Save
(in-progress entries lived in RAM); (c) Office save could silently overwrite newer synced Field work.
CHANGES (no new DB/migration; single head e0f1a2b3c4d5):
 - Field working draft durability: cache.js saveMeasurementWorkingDraft/load/clear; Measurements.js
   debounced (700ms) autosave of in-progress edits (local only, no per-keystroke network), AppState
   background flush, load() gives the working draft top precedence, Save clears it. Baseline-diff gate so
   autosave only fires on real edits (never persists a pristine load).
 - Field UI parity: roof lines now expose Primary + Secondary plane, separate Label + Notes; added Deck
   Thickness + Soffit Intake LF; optional collapsible Gutters section; section titles "Roof planes"/"Roof
   lines". edgeToBody/edgeForEdit carry facet_ref_secondary.
 - Office parity: MeasurementWorksheet roof lines converted to ft + in + calculated LF; Primary + Secondary
   plane selects; separate Label + Notes (removed combined row.label||row.notes); "Roof planes" title;
   added collapsible Gutters block; buildPayload passes provider/report_id/notes.
 - Cross-app conflict protection: office PUT /api/measurements/{id} now honours If-Match and returns 409
   {message, server} on a stale base (mirrors mobile). Office save() sends If-Match and surfaces an
   explicit "changed — refresh/review" on 409 (never silent overwrite). FIXED latent 500: build_out dict
   held raw datetime → HTTPException detail now jsonable_encoder(out) in BOTH office + mobile measurement
   conflict paths.
TESTS (all green): mobile measurement_field_parity 5 checks (45 canonical fields present in BOTH; ft/in;
separate label/notes; primary+secondary), measurement_persistence 9, edge_identity 4, full sketch suite +
Phase C 12 + B3A-D, reconcile 15; mobile live sync/refresh PASS. Backend (live localhost:8001 + Postgres):
18 passed incl. NEW test_measurement_cross_app_parity (no-erasure round trip + office-stale-guard 409),
sketch service/api/concurrency/clone/survival, measurements_lifecycle, sketch_api_live, measurements_pytest;
takeoff 11; photos ALL PASSED. Office production build SUCCESS; Field Expo Android export SUCCESS (jsc
temp reverted, app.json byte-identical). Alembic single head e0f1a2b3c4d5.
DEVICE-ONLY still required: enter-without-Save → background/restart persistence; Save→Waiting→Synced;
offline entry→restart→reconnect→sync; full Field↔Office field parity round trip; ft/in round trip;
primary+secondary plane; Office-changed-while-Field-unsynced conflict; multi-structure isolation; Save &
Mark Field Complete separate from Save.

## MEASUREMENT FINAL CLOSURE — PARTIAL (2026-09), status BLOCKED (context budget)
Baseline 44ecfa7. DONE + verified this increment:
 - #14 optimistic metadata hole FIXED: Field save optimistic detail now carries provider/report_id/
   reported_area_sqft/notes (+ body-shape facets/edges round-trip preserves orientation/geometry/secondary).
   Backend test_measurement_cross_app_parity now has test_two_field_saves_before_sync_preserve_hidden_metadata
   → 3 passed (no-erasure + office-stale 409 + two-saves-metadata).
 - #11 storage honesty: saveMeasurementWorkingDraft returns bool; UI shows "Saved on device" only on durable
   success, else "Local save failed — retry" (keeps screen data).
 - #12 revert: autosave clears stale working draft when edits revert to baseline (no resurrection).
 - #10 (partial) unmount flush (navigate away/Back) + existing AppState background flush.
 - #19 (partial) penetration selector "Facet"→"Roof plane".
 Verified: mobile test:measurements (cache/edge4/persistence9/parity5), backend parity 3, Field Expo export OK.
REMAINING (NOT done → BLOCKED): #1 full Field structure-type labels + Remove Structure; #2/#4 remove other
user-facing "Facet" (notes/photos/totals/empty-state) + Remove buttons for Roof Planes & Roof Lines in Field;
#3 pitch x/12 parity (Field presets→x/12+custom, Office numeric→choices+custom); #6 split summary into 3
sections (Existing Roof & Deck / Ventilation / Access) in BOTH; #7 Gutter Notes in Office + parity token;
#8 remove editable Reported Area SF from Office normal form; #9 "Save Measurements" wording both; #13
deterministic autosave-vs-Save race guard (generation token so a late persist can't recreate a post-Save
working draft); #16 Office 409 → hard "Needs Review" state that BLOCKS Save until explicit Use-Latest/Keep-Mine;
#18 strengthened semantic parity test (section contract, no-Facet, pitch x/12, ft/in, primary+secondary,
gutter_notes, reported-area-not-editable, Save Measurements).

## MEASUREMENT CLOSURE cont. (2026-09) — #13 race guard added; remainder still open
Baseline ee9d429. Added #13 Save/autosave race guard: savedGuard ref set at Save start; persistWorking()
returns early when savedGuard true, so a late autosave cannot recreate a working draft after Save (Save
also clears timer + working draft + resets baseline). Verified: mobile test:measurements green (cache/
edge4/persistence9/parity5). NOTE: #13 still needs a deterministic RN regression test (not added).
STILL OPEN (no technical blocker — just not yet implemented this session): #1 full Field structure labels
+ Remove Structure; #2/#4 remaining user-facing "Facet"→"Roof Plane" (notes/photos/totals/empty-state) +
Remove buttons for Roof Planes & Roof Lines in Field; #3 pitch x/12 parity (both); #6 split summary into
Existing Roof & Deck / Ventilation / Access (both); #7 Office Gutter Notes + parity token; #8 remove
editable Reported Area SF from Office normal form; #9 "Save Measurements" wording both; #16 Office 409 →
hard Needs-Review state blocking Save until Use-Latest/Keep-Mine; #18 semantic/render parity test. Then
full regression + Office build + Field expo export + single alembic head.

## FORK RESUME (2026-06) — P0 Field crash FIXED + P2 sync test FIXED — VERIFIED (iteration_85)
Root cause of "roofspan field crashes as soon as it opens": mobile/node_modules had been wiped down to ~3
dirs — expo, react, react-native, metro, react-native-svg, expo-sqlite all MISSING (they hoist to root
/app/node_modules in this npm-workspace monorepo). expo-tunnel supervisor was FATAL: "Cannot find module
/app/mobile/node_modules/expo/bin/cli". Fix: `npm install` at /app root (restores hoisted deps per
package-lock.json) + recreate symlink /app/mobile/node_modules/expo -> /app/node_modules/expo (supervisor
command needs bin/cli there). Metro is monorepo-rooted at /app so entry is /mobile/index.bundle. Verified:
manifest 200 + dev bundle 200 (~8.7MB, 1250+ modules incl. roof-sketch-core/expo-sqlite/react-native-svg),
test:resolve/test:sketch/test:measurements all green. Documented in roof_sketch_core_symlink_gotcha.md (GOTCHA 2).
P2 (Issue 3): mobile/src/tests/sync.node.test.js no longer hardcodes retired preview URL — reads
REACT_APP_BACKEND_URL, prints clean SKIP + exit 0 if unset; test:sync PASSES with the current backend URL.
STILL OPEN: Windows installer hash mismatch (user rebuild pending); backlog Saved Plan Status Sync,
Estimate Attachment (P2); aerial imports (P3, do-not-start).

## P0 ANDROID STARTUP CRASH — FIXED (2026-06, commit 31753dd)
Physical Android EAS build crashed immediately on launch. ROOT CAUSE: commit dc9acb2 set
mobile/app.json android.jsEngine="jsc" solely to dodge hermesc not running in the Emergent x86
container. RN 0.81 dropped the bundled JSC runtime and no @react-native-community/javascriptcore
package is installed → JSC-configured build has no JS engine → immediate device crash. FIX: removed
the `"jsEngine": "jsc"` line (single-line diff), restoring Expo SDK 54 default Hermes. No engine
substituted, no downgrade, package stays io.roofspan.field, permissions/EAS project/identity unchanged.
Startup import graph (index/App/auth/pairingContext/storage/sync + all statically-imported screens)
audited: no top-level throwing native calls (MapScreen MapLibre require is try/catch guarded; native
calls are lazy inside functions/effects). Property.js FALLBACK_OUTCOMES + Object.fromEntries fix intact.
VERIFIED IN CONTAINER: expo-doctor 18/18, npx expo config shows no jsEngine, all mobile suites green
(resolve/map/pairing/transport/reconcile/measurements/sketch). STILL REQUIRES USER: physical-device
acceptance via `npx eas-cli build --platform android --profile preview --clear-cache` (Emergent
container cannot run native Android / EAS, and cannot run hermesc — that is an env limit, NOT shipped).

## P0 LOCKED ROOF SKETCH VIEWER — FIXED + VERIFIED (2026-06, iteration_112)
Confirmed on a physical build: opening the Roof Sketch of a LOCKED measurement revision was stuck on
"Locked" and never rendered. ROOT CAUSE (mobile/src/screens/RoofSketch.js): (1) `status` state was
initialized to "Locked" and that same value was reused as the loading label (`{status}…`), and (2) the
OPTIONAL queue lookup `currentSketchMutation()` (plus cache/draft reads) could throw during the open
effect, aborting before `setReady(true)` and stranding the screen forever. FIX (implementation-only pass;
clone feature deliberately NOT started):
 - New pure, Node-testable resolver `WIRE.resolveFieldSketchViewerOpen({draft, sketchResult, mutation,
   mutationError, structureId, readOnly})` → {phase:"ready"|"empty_readonly"|"error", initial?, statusMeta,
   hasActiveMutation, diagnostics}. Optional deps fault-isolated: a queue-lookup throw forces
   hasActiveMutation=false and STILL opens the server/cached sketch; a real load failure with NO cache and
   no draft returns phase "error" (retryable) instead of a fabricated blank sketch; a locked revision with
   no draft/server/cache returns phase "empty_readonly" (never a blank editable "new" doc).
 - RoofSketch.js: status now starts "Loading roof sketch…" (never "Locked"); init effect wraps cache.sketch
   + currentSketchMutation in try/catch (records recordSketchViewerDiagnostic on queue-lookup failure);
   adds loadError + noSketch + reloadToken states with an explicit retryable error screen and an honest
   "No roof sketch has been saved for this structure." empty screen; readonly banner text updated to
   "Read only — this measurement revision is locked."; ready=true only when a usable model was created.
   Canvas already supported readOnly pan/zoom/select-without-mutation (verified).
 - Measurements.js sketch button: locked+has_sketch→"View Roof Sketch", editable+has_sketch→"Edit Roof
   Sketch", editable+no_sketch→"Sketch Roof", locked+no_sketch→no button + no-sketch hint.
 - sync.js: new export recordSketchViewerDiagnostic() (durable diagnostics ring, no secrets/PII).
 - Backend already correct: get_sketch has NO editability gate (read-only viewing allowed); save_sketch
   returns 409 "This measurement revision is locked" on a locked revision. Added an explicit
   GET-on-locked=200 assertion to test_measurement_sketch_api_live.py.
 - Tests: new mobile/src/tests/roof_sketch_locked_viewer.node.test.js (9 assertions) wired into
   `yarn test:sketch`. VERIFIED green: full test:sketch chain, test:measurements, sync_diagnostics, and
   backend pytest (sketch service + live API incl. locked-PUT 409 + locked-GET 200 + mobile sync).
   STILL REQUIRES USER: physical-device acceptance of the read-only locked viewer.

## P0 FOLLOW-UP — sketch GET 404 regression + offline read-only indicator FIXED + VERIFIED (2026-06)
Regression introduced by the first locked-viewer pass: the backend sketch GET returns HTTP 404 for a
structure that has never had a sketch, and mobile `api.get()` throws on 4xx, so `cache.sketch()` produced
`{data:null, stale:true, error:http_404}`. `resolveFieldSketchViewerOpen` treated `error && !data` as a
HARD load failure → a first-time "Sketch Roof" tap on an editable revision hit the retryable error screen
and the user could NOT create the first sketch. FIX at the SOURCE CONTRACT (not the viewer guessing):
 - New `mobile/src/sketchReadThrough.js` (dependency-injected, Node-testable): the roof-sketch GET
   read-through distinguishes an AUTHORITATIVE HTTP 404 ("no sketch yet") from a network/relay failure.
   404 → `{data:null, stale:false, notFound:true, error:null}` AND retires any obsolete cached sketch
   (so a later offline read can never resurrect a non-existent sketch). Network/relay failure → falls back
   to cache `{data:<cached|null>, stale:true, notFound:false, error}`. This 404 handling is specific to the
   sketch GET (NOT a blanket "every 404 is success"). `cache.js` `sketch()` now delegates to it.
 - `resolveFieldSketchViewerOpen`: `sketchLoadFailed = !!error && !server && !notFound`. Editable +
   authoritative 404 → phase ready / source "new" (first-sketch creation works). Locked + 404 →
   empty_readonly. Network fail + no cache → error. Network fail + cached sketch → ready (cached geometry).
 - `RoofSketch.js`: read-only status keeps offline provenance visible — "Read only · Offline/cached" when
   the locked sketch is served from cache (statusMeta.stale), else "Read only".
 - Tests: new `mobile/src/tests/sketch_read_through.node.test.js` (4 assertions) proving the REAL 404-vs-
   network semantics end-to-end into the resolver; updated `roof_sketch_locked_viewer.node.test.js` to
   model the true notFound contract. Both wired into `yarn test:sketch`. Added a live GET-on-locked=200
   assertion to `test_measurement_sketch_api_live.py`. VERIFIED: test:sketch + test:measurements green,
   backend sketch/concurrency/live suites 11/11 passed, Babel/Metro compile of all changed files OK.
 - SECURITY: sanitized the plaintext owner credential out of test_reports/iteration_112.json
   ("configured securely in test environment"); user is rotating the exposed value separately. Historical
   reports (<112) still contain the value in git history and were left untouched (user scoped this to 112).

## P0 FOLLOW-UP 2 — narrowed sketch-GET 404 contract (machine-readable) FIXED + VERIFIED (2026-06)
The 404 regression fix was too broad: sketchReadThrough treated EVERY sketch-GET 404 as notFound=true, so
a stale/deleted revision ("Measurement revision not found") could wrongly open a new blank sketch.
NARROW CORRECTION:
 - Backend: both sketch-GET endpoints (backend/routers/mobile.py mobile_get_sketch — the one the app hits —
   and backend/routers/measurement_sketches.py) now return the no-sketch 404 with a machine-readable detail
   {code:"sketch_not_found", message:"No sketch for this structure yet"}. The missing-revision 404 keeps
   its plain-string detail "Measurement revision not found".
 - mobile/src/sketchReadThrough.js: `isSketchNotFound(e)` sets notFound=true ONLY for detail.code
   ==="sketch_not_found" (or the legacy exact string / message, for rollout back-compat). ANY other
   definitive 4xx (missing-revision 404, generic 404, 401, 403) now returns {data:null, notFound:false,
   error} → the viewer surfaces a reload/error state and never opens a blank or cached sketch. Only the
   authoritative sketch_not_found retires the cached copy. Network/5xx still fall back to cache.
 - Tests: sketch_read_through.node.test.js expanded to 8 assertions (sketch_not_found code, legacy string,
   missing-revision→error, generic 404→error, 403→error, network±cache). Added live assertions to
   test_measurement_sketch_api_live.py (no-sketch 404 detail.code=="sketch_not_found" vs missing-revision
   plain-string 404). Corrected the stale GET-on-locked note in test_reports/iteration_112.json.
   VERIFIED: yarn test:sketch + test:measurements green; backend sketch/hermetic/live/mobile-sync/
   concurrency 12/12 (serial); Babel/Metro compile of all changed files OK.
 - NEXT TASK (not started): New Revision Clone.

## P0 — My Area map restored (map-only, decoupled load, unified area selector) IMPLEMENTED (2026-06)
Regression: My Area showed ~8,554 properties in a scrolling FlatList and was stuck on "Loading map…".
ROOT CAUSE (code trace): (1) the native <MapView> only mounted under `NATIVE_MAP_OK && mapStyle`, and
`mapStyle = buildMapStyle(cfg)` returns null unless `/map-config` returned a valid `osm_tile_url` — so a
slow/failed/incomplete map-config prevented the map from ever mounting; (2) the fallback rendered a
FlatList of every property; (3) "Loading map…" was the terminal branch of a single global `loaded`
boolean that was set only after unguarded `getCache/putCache` calls AFTER `setFeatures`, so any storage
hiccup left `loaded=false` permanently while the list already showed 8,554 rows; (4) camera used
`geometry.coordinates[0][0]` instead of fitBounds.
FIX (mobile + backend, no MapLibre upgrade — evidence-driven per instruction):
 - Removed the FlatList/renderFallback entirely. My Area is now MAP-ONLY with compact states:
   map-native-unavailable, map-init-error + retry, base-map retry chip, loading. Never a property list.
 - Decoupled independent states (propStatus/cfgStatus/areaStatus) each with a finite 15s timeout; the
   native <MapView> mounts as soon as native is available using a background base style
   (BASE_FALLBACK_STYLE) with the OSM raster attached as a child when config arrives — the map no longer
   depends on /map-config, /map/properties, or /map/areas completing.
 - New unified area selector from GET /api/mobile/map/areas: `canvass_section` (assigned, real polygon +
   bounds) and `zip` (Office-loaded ZIP dataset, no polygon, bounds from member property coords). Camera
   uses fitBounds (boundsToCamera → Camera bounds prop); pins scoped by zip_code (ZIP) or bbox (polygon).
 - Backend: added GET /api/mobile/map/areas (strict sales authorization: assigned sections only; ZIP areas
   scoped to properties inside assigned territories, counts/bounds from in-scope props only; management
   sees all). Added map-safe `zip_code` to /api/mobile/map/properties.
 - Diagnostics: added map_mount_attempted, map_mount_succeeded, native_available, execution_environment,
   area_count, selected_area_id, property_status; surfaced on the Diagnostics screen. No secrets logged.
 - New files: mobile/src/mapAreas.js, mobile/src/tests/map_areas.node.test.js, backend/tests/
   test_mobile_map_areas.py. Changed: MapScreen.js, mapDiagnostics.js, Diagnostics.js, mobile.py.
 - VERIFIED (automated only): yarn test:map (7) + test:canvass green; backend test_mobile_map_areas 5/5,
   test_mobile_map_properties 8/8; Babel/Metro compile of all changed screens OK.
 - REQUIRES USER: physical Android build + on-device acceptance (native MapLibre v10 render on Expo 57 /
   RN 0.86 New Arch cannot be verified in-container; diagnostics now record mount attempted/succeeded).

## 2026-06 P0 Windows installer release gate (implemented locally; Windows CI PENDING)
- Root cause: `main` unprotected (`protected:false`, no required checks); PR #122 merged 36 s after its Windows run started (clean-machine-full-install later cancelled). Reclaim test was Windows-only but ran only in the ubuntu `validate` job (always skipped) and had `... or True`.
- Changes: reclaim test rewritten (archive location + byte equality + fresh DPAPI secret/option file); runs on Windows in `burn-prep-runtime` under pwsh 7 and Windows PowerShell 5.1, plus mutation check (pre-PR-122 script, delete-instead-of-archive, reuse-stale-secret must FAIL).
- Workflow: PRs to main always run all 6 jobs; push paths cover windows/backend/frontend/roof-sketch-core/root manifests/workflows. EDB pinned by SHA-256; WebView2 signer-checked.
- build.ps1: signs MSI -> Burn engine (detach/reattach) -> bundle; writes build-metadata.json + SHA256SUMS.txt; `releasable` false if unsigned/placeholder update key.
- New `windows/installer/Test-InstallerArtifact.ps1`; single artifact `roofspan-office-installer` uploaded from clean-machine-full-install after acceptance; new `.github/workflows/release-promote.yml` (draft GitHub Release, no rebuild).
- Secrets needed: ROOFSPAN_WINDOWS_SIGNING_PFX_BASE64, ROOFSPAN_WINDOWS_SIGNING_PFX_PASSWORD, vars.ROOFSPAN_UPDATE_PUBLIC_KEY_PEM. Branch protection: MANUAL (no permission from agent).

## 2026-06 P0 Immutable build identity + config ownership (stacked on fix/windows-release-gate; Windows CI PENDING)
- Reproduced (memory/evidence/build_identity_before.txt): stale roofspan.env ROOFSPAN_VERSION=0.4.5 with a 0.4.8 build -> backend /api/version 0.4.5, licensing 0.4.5, updater 0.4.5 (0.1.0 if key absent); relay correct only by setdefault ordering.
- Root cause: db_bootstrap._load_env_file_into_process overwrote env from the saved config; updater spec lacked the build-info hook; template shipped ROOFSPAN_VERSION=0.4.5.
- Fix: windows/winbuild/build_identity.py (+ generated _roofspan_build_identity.py frozen into all 3 exes, same hook in all 3 specs); loaders skip identity keys and enforce(); `--build-info` on all 3 (service, version, build_sha, build_contract=roofspan-build-identity-v1, embedded); licensing uses backend version module; config_reconcile.py (backend start, before bootstrap; atomic/idempotent; key names only logged).
- Gates: build_exes.ps1/build.ps1/Test-InstallerArtifact.ps1 check all 3; services-install-smoke stale-0.4.5 upgrade step; full-install checks installed --build-info + /api/version.

## 2026-06 P0 Transactional upgrade (branch feat/windows-transactional-upgrade, stacked; Windows CI PENDING)
- roofspan-upgrade.exe (windows/upgrade/{coordinator,pgops,winops}.py, winbuild/upgrade_entry.py, onefile spec) owns upgrades: durable state machine PREFLIGHT..COMPLETE/RESTORING/ROLLED_BACK/FAILED, verified pg_dump -Fc backups (replay row counts + scratch restore), swap-restore (superuser) / single-tx schema replace (legacy 5442), previous-MSI reinstall, boot recovery task, resume = recover only.
- MSI: services start only when NOT ROOFSPAN_COORDINATED; bundle routes upgrades to coordinator (ProductSearch). Backend schema_guard: no migrations of existing DB at service start; --migrate / --schema-status modes.
- Tests: test_upgrade_coordinator.py (real disposable PG; 7 scenarios incl. legacy), test_schema_guard.py, test_transactional_upgrade_static.py; CI job transactional-upgrade (7th required check) + Invoke-TransactionalUpgradeAcceptance.ps1.

## 2026-06 Windows installer failure-injection + compatibility matrix (branch test/windows-upgrade-failure-matrix, stacked on the unmerged transactional-upgrade work; Windows CI NOT YET RUN)
- Dependency note: transactional upgrade (e4aef93) is NOT merged and has never run on Windows CI; user chose to build on top of it anyway.
- New workflow .github/workflows/windows-installer-matrix.yml: build ONE production RoofSpanSetup.exe (fault_injection must be false) -> plan (matrix.py + real PG16 proof of fault SQL) -> hosted scenario jobs (fresh windows-latest each, SHA-256 pinned) -> self-hosted disposable-VM jobs -> summary (step summary table; fails on FAIL; release also fails on PENDING/BLOCKED/SKIP).
- windows/tests/matrix/: scenarios.json (31), matrix.py (guard/plan/heads/finalize/classify/scrub/summarize), MatrixLib.psm1, Invoke-MatrixScenario.ps1. Faults are EXTERNAL to the product (deny ACEs on pg_dump/pg_restore/backend exe, 64 MB VHDX at upgrade-backups, port holders 5432/8001, event + alembic_version triggers armed after BACKUP_VERIFIED, relay stopped during HEALTH_CHECKING, process kill at INSTALLING).
- Inputs: vars/inputs ROOFSPAN_BASELINE_N1|N2_URL/_SHA256/_VERSION (missing -> BLOCKED_MISSING_BASELINE), vars.ROOFSPAN_DISPOSABLE_VM_ENABLED (else PENDING_VM), secrets ROOFSPAN_VM_APPROVER_USER/_PASSWORD, vars.ROOFSPAN_MATRIX_DB_GB.
- Status today (no baselines, no VM): 16 hosted RUN, 12 BLOCKED_MISSING_BASELINE, 3 PENDING_VM. Local tests: test_failure_matrix.py 56 pass, test_failure_matrix_pg.py 3 pass (PG15).
- Predicted risk: interrupted-upgrade-retry may FAIL if msiexec finishes installing N after the kill: on retry the bundle sees N installed, runs the plain MSI and skips the coordinator (InstallCondition installed < bundle), leaving the DB unmigrated until the boot recovery task runs. Needs a product decision.
- Backlog: run matrix on Windows CI; supply N-1/N-2 baselines; provision disposable VM runner; fix the retry gap if confirmed; the 3 pre-existing unrelated test failures.

## 2026-06 — Auto-update Phase 1: broker build/packaging + security hardening (DONE, Linux-verified)
- roofspan-update-broker added to winbuild/targets.py; single service list in installer/ServicesBuild.psm1 used by build_exes.ps1 + build.ps1.
- build_exes.ps1 writes services/services-build-manifest.json (SHA-256 per exe) and fails if any exe is missing; build.ps1 refuses WiX unless staged exes match; Test-InstallerArtifact.ps1 compares MSI-packaged exe hashes.
- Broker: request provenance authorization (owner/DACL via same handle; allowed SYSTEM/Admins/NT SERVICE\RoofSpanUpdateService), fixed roots (no env/roofspan.env), fixed argv checked twice, stale/missing/ambiguous coordinator evidence -> FAILED_SUPPORT_REQUIRED; fixed FAILED-coordinator StateError bug.
- Policy URL path aligned to /releases/; publish.build_manifest now emits Z timestamps, channel, expires_at.
- Legacy test fixes: website test (Next.js config), auth-secret test isolation (CP repair stub), relay test (connector gets URL from identity endpoint; default now /api/relay/installation), backend lifespan test sys.path isolation.
- Tests: test_update_broker.py, test_update_broker_packaging.py (real pwsh), test_update_broker_windows.py (Windows-only; runs in bundle-compile job, skips fail there). Full suite: 364 passed, 0 failed.
- PENDING: Windows CI run (Save to Github); Phase 2 (admin UI/API, maintenance windows, release publication).

## 2026-06 — Corrections after first Windows CI run (Linux-verified; Phase 1 NOT Windows-passing)
- authenticode.py: typed kernel32/wintrust loaders (HANDLE-sized argtypes/restype; fixes DuplicateHandle ERROR_INVALID_HANDLE); hashing rewinds the shared file pointer.
- winupdate.stage: broker dir gets the MSI SDDL as a whole protected DACL + SYSTEM owner (BROKER_SDDL), replacing icacls /grant:r.
- Windows ACL tests apply the exact SDDL parsed from RoofSpan.wxs via the product's apply_protected_acl; no runner-SID allowance.
- validate job: pip install -r backend/requirements.txt (uvicorn etc.) + setup-node; website test evaluates committed src/config.js in Node with injected NEXT_PUBLIC_* (no .env).
- Installer matrix: push to main (path-filtered) + PRs into main + v* tags + manual (+ test branch kept).
- Full Linux suite: 367 passed, 24 skipped (9 Windows-only broker tests).

## 2026-06 — Windows "Manage billing" opened a mock URL (FIXED in code)
- Root cause: BILLING_MODE defaulted to "mock" and APP_BASE_URL to http://localhost:3000; Windows installs set neither, so the Office backend built `localhost:3000/mock-portal`.
- Fix: BILLING_MODE default is now "stripe" (mock only when explicitly set). Office backends without Stripe keys (Windows) call the hosted Control Plane via signed `POST /api/control-plane/installation/billing/session` → Stripe customer portal if the company has a Stripe customer, else Stripe Checkout. Stripe redirects return to the HTTPS CP page `/api/control-plane/billing/return` (live Stripe rejects http://localhost). Office verifies the link is https checkout/billing.stripe.com.
- Tests: backend/tests/test_office_billing_link.py (8) + existing billing/licensing/pairing suites (58) pass. Real Stripe test-mode checkout session created with the CP return URL.
- Deployment requirement: hosted CP must run BILLING_MODE=stripe with live Stripe keys (claim the managed Stripe account) and an https APP_BASE_URL.
- Not yet routed through the CP for Windows: Add seats / Cancel buttons (still require local Stripe mode).
- 2026-06: Stripe Checkout now sets allow_promotion_codes=True (codes created in the Stripe dashboard; discount applies to the subscription). Verified on a real test-mode session. Live deploy still pending user confirmation (free deployment offer).
- 2026-06: Post-checkout 404 fixed: live APP_BASE_URL is the Next.js website (www.roofspan.io), which has no /api/control-plane. Return URL now uses the origin the installation reached the CP on (X-Forwarded-Proto/Host, https required), e.g. https://cp.roofspan.io/api/control-plane/billing/return; trailing-slash variant served directly. Needs a deploy to take effect.

## 2026-06 — Control Plane company name = Office setup name (FIXED, preview-verified)
- Root cause: Office registered with the CP using constant LICENSING_ACTIVATION_COMPANY ("RoofSpan Roofing Co."), and the Relay connector triggers registration at service start — before first-run setup.
- Fix: ensure_registered refuses until company_profile.name exists and sends it exactly; new signed CP endpoint POST /api/control-plane/installation/company sets the company name; Office syncs on every connection when the name differs (heals placeholder records) and in the background after Settings → Company saves. Legacy HttpControlPlaneClient.activate also uses the setup name.
- Verified: signed register + rename against preview CP Postgres (exact name stored; blank 422; unsigned 401). Backend tests: pairing/billing/setup/licensing 43 + updated pairing tests pass. Script: /app/memory/scripts/cp_company_check.py
- Needs: deploy of the CP + rebuilt Windows installer.
- 2026-06: One company per Office identity: legacy CP POST /activate now aliases /installation/register (advisory lock per public key + reuse), so retries, concurrent calls and either endpoint never create a second company. tests/test_company_created_once.py (live). No DB unique index added (would need migration + Windows schema-fallback changes).

## 2026-06 — Company recovery + duplicate rules (C6) (DONE in preview; needs deploy + new Windows build)
- CP migration f3a9c1d2b7e4: companies.phone/address/match_key/recovery_code_hash/recovery_code_enc; partial UNIQUE indexes: one ACTIVE installation per identity key (older duplicates -> REPLACED), one ACTIVE company per match_key (name+phone+address normalized).
- Register: same name+phone+address on a new key -> 409 company_exists (advisory lock per match_key + DB rule). POST /installation/precheck used by Office setup before creating anything.
- Recovery code (XXXXX-XXXXX-XXXXX-XXXXX) created per company; Office owner sees it after setup and in Settings > Company; staff: GET /api/control-plane/admin/companies/lookup?q=. Stored as sha256 hash + AES-GCM copy (SECRETS_ENCRYPTION_KEY).
- POST /installation/recover: code -> same company on the new PC's key, previous PCs REPLACED (403 on next check-in); refused if company was admin-REVOKED or license inactive; 10 wrong codes / 15 min per client -> 429; failures audited.
- Office first-run "Restore my company": /api/setup/recover/verify -> /backups (folder) -> /restore-folder or /restore-upload; after restore the backup's old CP ids are re-pointed to this PC. Only while zero users exist.
- Tests: tests/test_company_recovery.py (+testing agent's test_company_recovery_extra.py), migrations live tests (CP_RUN_INTEGRATION=1) pass. iteration_116 issues all fixed. Restore wizard UI not e2e-tested (preview has users).

## 2026-06 Test-suite baseline ACCEPTED; legacy TEST_ data kept
- Baseline: 1152 passed / 56 skipped / 1 xfailed / 0 failed. Technical backlog TB-1..TB-5 is in ROADMAP.md.
- Sales follow-up round: review only so far (no code changes). Waiting on user decisions.

## 2026-06 Sales follow-up & reminders round — IMPLEMENTED
Decisions: several follow-ups per lead; one status list New/Contacted/Qualified/Won/Lost (+archived for Field soft-archive);
inspections booked as future inspection records; proposals flagged when draft/no answer 3+ days or expiring within 3 days;
reminders = Office Home + Field My Day lists only (no email/push).
- DB (alembic b1f0c2d3e4a5): `lead_follow_ups` (open = scheduled, done = logged contact, cancelled); `inspections.status`
  (scheduled|completed|cancelled, existing rows = completed); lead statuses migrated working→contacted, interested→qualified, converted→won.
- Backend: services/follow_ups.py (single rule set: statuses, due/overdue by caller tz, next action, attention lists);
  routers/follow_ups.py: GET /api/lead-statuses, GET/POST /api/leads/{id}/follow-ups (client id = offline idempotency),
  PATCH /api/follow-ups/{id} (If-Match conflict, repeat done/cancel no-op), GET /api/mobile/my-day?tz=.
  /api/dashboard/attention?tz= now: follow_ups(overdue+today), inspections(booked), proposals(attention), no_follow_up,
  + managers: unassigned, overdue_by_rep. /api/leads and /api/mobile/leads return next_action + open_follow_ups.
  Lead status validated server-side (Office + Field). Creating a customer: new→contacted (no longer "converted");
  accepting a quote: lead→won. Emailing a proposal (when email is really on) marks a draft sent. Logging a contact on a New lead → Contacted.
  Recording results on a booked inspection completes it. Office POST /inspections now enforces sales lead ownership (was missing).
  Field "Add note" now appends server-side (append_note) instead of replacing notes.
- Office UI: Lead Detail Follow-ups panel (schedule / log contact / done / reschedule / cancel + contact history incl. door visits),
  Book inspection, status select; Leads list views (Open/Mine/Unassigned/Overdue/Due today/No follow-up/Won/Lost/All) + Next action column;
  Home cards updated.
- Field: My Day (Overdue, Due today, Inspections, Proposals, No follow-up), follow-ups + book inspection on Lead Detail (offline queue),
  callback/appointment visit outcomes prompt for a follow-up/booking, next action on Leads list. Helpers: mobile/src/followups.js
  (node src/tests/followups.node.test.js). Device testing NOT done.
- Tests: backend/tests/test_follow_ups_iter133.py.
- Also fixed (found by the suite): an expired/unconfigured MOCKED ABC Supply connection returned "Internal Server Error";
  server.py now maps AbcError -> 409 (reconnect/not connected) or 502 with the user message. test_abc_supply_pricing_v2 now always
  reconnects (mock keeps tokens in memory, lost on backend reload). test_kiss_r4_materials_quick count/list check uses a per-key window.
- Final full suite 2026-06: 1159 passed, 1 failed (test_licensing_api network connect timeout to preview URL; passes 8/8 on rerun),
  56 skipped, 1 xfailed. Working-data counts and stock (sum delta 13196.5) unchanged after cleanup.
- UI testing: iteration_134 all flows pass; follow-ups: Home "View all" now opens Due today when nothing is overdue; icon buttons labelled; cancel has Undo.

## 2026-06 Sales follow-up round — closing validation (sync, offline, permissions, dates, migration review)
- Next action is now computed only on the server (services/lead_workflow.stage_action + follow_ups.next_action) and returned by
  /api/leads, /api/leads/{id}/workflow?tz=, /api/mobile/leads, /api/mobile/leads/{id}; Office Lead Detail banner uses it (JS copy removed).
  Batched lead_workflows() verified identical to the old per-lead facts on all 543 leads. `fallback` = answer without follow-ups (Field offline).
  Won leads: open follow-ups no longer drive next action/reminders.
- Follow-up PATCH: done/cancelled are terminal (any other change -> 409 with server copy); repeat of the same terminal status = no-op.
- Field: stable client id per follow-up update (follow-up-update:<id>) so re-applying replaces the queued change; If-Match sent from cached copy;
  overlayPending() keeps queued creates visible and queued done/cancel from reappearing; conflict card on Lead Detail
  (Keep Office version / Apply mine — Apply mine only while Office still has it open); More->conflict routes to the lead;
  403/404 on lead/job/property read-through purges the cached copy ("Lead not available"). whenOf DST-safe (Office + Field).
- Office: FollowUpDialog reloads + closes on 409. Leads Overdue/Due today/No follow-up views = open leads only.
- Tests: backend/tests/test_follow_ups_sync_iter135.py (8), mobile/src/tests/followups.node.test.js (TZ=America/Chicago + Australia/Sydney).
  mobile/src/tests/refresh.node.test.js was leaking a real lead -> now gated by FIELD_RUN_OFFICE_INTEGRATION=1.
  test_kiss_r4_materials_quick::test_create_and_po now checks its own material's list membership (global count deltas raced).
- Final full suite: 1168 passed, 56 skipped, 1 xfailed, 0 failed. Counts + stock unchanged.
- Licensing timeout root cause: public preview ingress (2 Cloudflare edge IPs) intermittently stalls TCP connect 6-40s while the local
  API answers in <0.02s (probe: memory/_conn_probe.py). Not an app/licensing defect -> TB-6.
- Migration review (no data changed): 271 Won (all ex-Converted): 149 accepted proposal; 122 customer but no accepted proposal
  (115 no proposals at all, 7 with jobs on the customer but none from an accepted proposal); 0 without customer; all 122 are TEST_ named;
  all 28 real-named Won leads have an accepted proposal. Recommendation pending user decision.
- Device testing NOT performed (no emulator/simulator available). Checklist: memory/FIELD_FOLLOWUP_DEVICE_CHECKLIST.md

## 2026-06 Status correction + Won/Lost auto-cancel (approved)
- scripts/fix_converted_won_leads.py (frozen ids in scripts/data/converted_won_correction_ids.txt): 122 test-data leads Won->Contacted,
  audit action `lead.status_correction`; rerun = 0 changes. Now: won 149 (all with accepted proposal), contacted 122. Sweep of Won/Lost
  leads with open follow-ups: 0 found. Same script re-applies the sweep idempotently.
- services/follow_ups.cancel_on_close(): any transition to Won/Lost (Office PATCH /leads, Field PATCH /mobile/leads, quote acceptance incl.
  public link) cancels OPEN follow-ups with outcome "Lead marked Won/Lost" + audit `followup.auto_cancel`. Done/cancelled untouched,
  nothing deleted, jobs/schedules untouched, reopen restores nothing. Done/cancelled follow-ups are fully terminal (409 for any change,
  same-status repeat = no-op). Open follow-up created on a closed lead (e.g. offline replay) is stored as cancelled with the reason.
  Lost/archived next_action = type "closed" text (same in Office + Field). Office/Field hide "+ Follow-up" (and the "next follow-up"
  option in Log contact) on Won/Lost leads. Field applies the rule locally/offline (closeLeadLocally + overlayPending).
- Tests: test_follow_ups_autocancel_iter137.py, test_follow_ups_autocancel_gaps_iter138.py; node followups test extended.
  Full suite: 1175 passed, 56 skipped, 1 xfailed, 0 failed; counts/stock unchanged. UI: iteration_137 + 139 passed.
- Physical-device acceptance: OUTSTANDING (user). Checklist sections A–E in memory/FIELD_FOLLOWUP_DEVICE_CHECKLIST.md.

## 2026-06 Sales follow-up round ACCEPTED; Office follow-up picker consistency
- User accepted the follow-up/reminder work and the automated baseline (1175 passed / 56 skipped / 1 xfailed).
- components/lead/DateTimeField.jsx now uses the RoofSpan Popover + Calendar (single day, `required`) + 15-min time Select
  (keeps off-grid saved times) + quick picks; same local "YYYY-MM-DDTHH:mm" value as before -> storage/tz/reminders/sync unchanged.
  Used by follow-up schedule/reschedule/log-next and Book inspection. "Later today" chip hidden once it would land tomorrow;
  dialog defaults use pickDate(label) instead of array indexes. UI tests iteration_140 + 141 passed (DST, midnight, reschedule, existing dates).
- Future enhancements recorded in ROADMAP (not approved): one-tap call/text, attempted vs completed contact, Lost reason.
- Physical Android/iOS acceptance: OUTSTANDING (user, memory/FIELD_FOLLOWUP_DEVICE_CHECKLIST.md).

## 2026-06 Release-candidate validation (feature freeze; KISS redesign complete)
- Full backend suite 1175 passed / 56 skipped / 1 xfailed / 0 failed; working-data counts + stock unchanged.
- Office `yarn build` OK (bundle-size warning only). Field: 84 source files compile (JS project, no TypeScript), expo config resolves,
  shared roof-sketch package resolves, 66/67 node tests pass (roof_preview_ui needs missing devDependency react-test-renderer);
  map_data_flow stale source-scan updated to current names. expo install --check: 10 packages one patch behind (advisory).
  API compatibility: all 33 Field endpoint paths exist on Office. Old Field vs new Office: "interested" status now 422 -> ship together.
- MIGRATION FIX: b1f0c2d3e4a5 converted->won only with accepted proposal, else contacted. Upgrade rehearsal
  (scripts/upgrade_rehearsal.sh, on a DB copy, pre-redesign schema -> head): all row counts/settings/job assignments preserved.
- Windows packaging tests 286 passed / 105 skipped (Windows-only). PyInstaller spec ships alembic dir; new modules are statically imported.
- Pre-existing, not changed (freeze): /api/mobile/photos/{id}/content returns 502 when the stored object is missing (old test photo).
- Outstanding: RC-1..RC-6 in ROADMAP.md; physical device acceptance (owner).

## 2026-06 — Final release handoff (feature freeze, investigation only — no version/code changes)
- Version inventory, migration scenarios A/B, photo-404 root cause, build-source checks recorded in ROADMAP.md (RC-3, RC-5, RC-7..RC-10).
- Scenario A (pre-status-migration install -> head): passes (scripts/upgrade_rehearsal.sh). Scenario B (ran original b1f0 from
  f240635): NOT corrected by current code — corrective migration proposed (RC-7), awaiting approval.

## 2026-11-26 — RC corrections (feature freeze): Office 0.5.0 / Field 1.1.0 prerelease
- Versions set (windows/VERSION 0.5.0, mobile app.json 1.1.0, EAS preview autoIncrement on remote counter). Details: RELEASE_RC_0.5.0.md.
- Corrective migration c7e2a9b4d1f3 (positive-evidence Won->Contacted, ambiguous -> lead.status_review_needed audit). Rehearsals A/B/C pass.
- Office/Field gate: Office rejects Field < 1.1.0 (426; relayed requests without version = Field 1.0.x); Field 1.1.0 refuses Office < 0.5.0
  (mobile/src/compat.js, "RoofSpan Office needs an update" screen); queue keeps 426'd work pending; legacy "interested" -> "qualified".
- Windows: installer/build-office-frontend.js (sets aside .env*/REACT_APP_*, strips preview scripts, stamps roofspan-build.json, rejects
  preview/hosted addresses); stage.ps1 + build.ps1 use/verify it.
- CP: SECRETS_ENCRYPTION_KEY now required in production; deployment plan CONTROL_PLANE_DEPLOYMENT_RC.md (NOT deployed).
- Field test deps react-test-renderer 19.2.3 + @babel/preset-react; root package-lock.json re-synced (npm ci had been failing).
- Tests: backend 1177 passed (3 outdated expectations updated, then pass), Windows 292 passed/105 skipped, Field node 53/53,
  testing agent iteration_143 100%.

## 2026-11-26 — RoofSpan brand colors restored (RC, colors only)
- Office: navy (#0B1A33) sidebar, page headers and Sales/Materials sub-tabs; blue (#0B6BDE) primary buttons/links (--primary);
  orange highlights (active nav bar, header bottom line, "Office" label). Header actions readable via .rs-header-actions.
- Field: theme navy headers + tab bar, C.brand blue buttons, C.accent orange active tab / "+ New".
- Tested: iteration_144 (28 Office pages); 3 dark-text header items fixed after (JobDetail total, LeadDetail stage, "All settings").

## 2026-11-27 — Windows update-signing configuration (no version change)
- update_key.py resolver/validator + update-signing-trust.json (production NOT provisioned); stage/build/Test-InstallerArtifact
  gates; make_manifest key/environment checks + self-verify; CI ephemeral dev keys; BUILD.md "Windows update signing".
- Tests: Windows 369 passed / 106 skipped (Linux, simulated); testing agent iteration_146 100%. Actual Windows run outstanding.

## 2026-11-30 — P0 upgrade PREFLIGHT fix (DISP_E_MEMBERNOTFOUND)
- Native msi.dll discovery (upgrade/msiapi.py), previous MSI validation (upgrade/previous_msi.py), safe Burn rollback uninstall,
  read-only `roofspan-upgrade.exe diagnose` + installer/scripts/Get-RoofSpanUpgradeDiagnostic.ps1, broker health check.
- Tests: Linux simulated only (iterations 147/148). Real Windows upgrade outstanding (RC-14).

## 2026-11-30 — P0 "service RoofSpanBackend did not stop"
- Root cause: coordinator stopped Backend before its dependent RelayConnector (SCM 1051), sc.exe result ignored.
- Fix: upgrade/svcctl.py (SCM API), dependents-first STOP_ORDER, recorded service_control, failure-action suspend/restore,
  bounded waits, narrow lingering-process handling, diagnose service readiness. Linux simulated only; Windows outstanding.

### 2026-12-01 — P0 process-exit verification + upgrade hardening (Office 0.5.0, no version change)
- **Field root cause (build 6609eb7):**
  - After the Backend reported STOPPED, the process check called `OpenProcess` on the `NT SERVICE\RoofSpanBackend` process.
  - Access was denied to the elevated administrator, so the check failed instantly. It reported "still running" with image `null` and rolled back.
- **Fix:** a Toolhelp snapshot, which needs no access to the process. Termination is used only for a verified lingering process of the same executable after a bounded wait, with SeDebugPrivilege scoped to that call.
- **Also added:**
  - a read-only service preflight, also part of `diagnose`;
  - protected and quarantined state folders, plus validation of every path in the state file;
  - an MSI identity check in preflight;
  - `msiexec` 1618 retry and 3010 passed to Burn;
  - safer abort and recovery ordering.
- **Tests:** iterations 150–152 (Linux; Windows simulated). Real Windows 0.4.8 → 0.5.0 upgrade outstanding (RC-14).
