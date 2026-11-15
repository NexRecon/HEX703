# Decisions

Short records of choices that shape the code. Newest last. To change one, open an
issue labelled `needs-decision`; the owner adds a new entry that supersedes the old.

## D1 — Official OpenCTI, unmodified, as the core (2026-11-15)
**Decision:** run the official OpenCTI images without any change; build our features as
add-ons through the API and connector SDK. **Why:** OpenCTI releases weekly; a modified
core turns every release into a merge. The previous project (HEX-PLATFORM-703) froze on
6.2.18 because of one core patch. **Consequence:** features that need OpenCTI's internals
are redesigned as connectors/services or dropped.

## D2 — Python 3.12 + pycti for every add-on (2026-11-15)
**Decision:** connectors and services are Python 3.12 using `pycti`, OpenCTI's official
SDK. **Why:** every official connector uses it; proven code from the previous project
(LeakRadar client, scoring, redaction, tests) is Python and can be ported.

## D3 — Start lean: OpenCTI's own stack only (2026-11-15)
**Decision:** the stack starts as OpenCTI + its dependencies (Elasticsearch, Redis,
RabbitMQ, S3 storage) + our add-ons. MISP, NiFi, Kibana, Wazuh and MongoDB are not
included. **Why:** OpenCTI already stores, searches and visualises intelligence; each
extra system costs memory, upgrades and attack surface. A component comes back only
through a roadmap issue that shows the need.

## D4 — Prod on OpenCTI LTS; CI also tests the newest release (2026-11-15)
**Why:** LTS gives stable official updates; testing the newest release shows breaking
changes early.

## D5 — Community Edition only (2026-11-15)
**Why:** OpenCTI Community Edition is Apache-2.0; Enterprise Edition features use a
separate commercial license.

## D6 — English code, bilingual product (2026-11-15)
**Decision:** code and docs in English; user-facing text in `locales/en.json` and
`locales/ar.json`, English default. **Why:** one codebase readable by the whole team, with
Arabic delivered as a language, not as code.

## D7 — Private repo, private deployment, Ubuntu only (2026-11-15)

## D8 — Previous repos are read-only references (2026-11-15)
`HEX-TEAM703/hex-platform` and `HEX-TEAM703/HEX-PLATFORM-703` are not developed further.
Proven pieces are ported one at a time, each through its own issue and review.
