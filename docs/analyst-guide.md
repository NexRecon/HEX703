# Analyst guide

For analysts using HEX703 day to day. Everything happens in OpenCTI
(<http://localhost:8080>) and the HEX703 settings page (<http://127.0.0.1:8090>), both signed
in with your own OpenCTI account. Ask an administrator for an account and for the groups you
need ([admin-guide.md](admin-guide.md), People and rights).

## Start the day

1. **Home dashboard:** HEX703 Threat overview. Its counts show the 24-hour change; the
   "last 3 months" panels count by when data reached OpenCTI, not when the activity happened
   ([runbooks/threat-overview.md](runbooks/threat-overview.md), Known limits).
2. **Alerts:** the bell icon in OpenCTI, through the trigger an admin set on your group
   ([setup.md](setup.md), step 11), and the Telegram channels your team receives. An alert is a
   Note labelled `hex-alert`, linked to the object that named a watched term.
3. **What to patch first:** the CVE priorities dashboard and the saved filters "CVE tier 1 -
   KEV", 2 and 3 on Arsenal > Vulnerabilities ([runbooks/cve-view.md](runbooks/cve-view.md)).

## Watch something new

On the settings page, Watchlist: add the term (a domain, e-mail, person, organization, tool,
product or keyword), then choose its alert channels, severity and minimum score. A term with
no channel is watched but alerts nobody. The same labels can be set in OpenCTI
([watchlist.md](watchlist.md)). Each term and object pair alerts once.

## Leaks (LeakRadar)

- **Leak alerts and dark web findings** are Reports in OpenCTI (Analyses > Reports, labels
  `leakradar` and `dark-web`), and the Leaks panel at the bottom of the Home dashboard.
- **A full dark web post:** the *full post* link in the Report opens it on the settings page;
  it needs the group `HEX703 Reveal`.
- **Search the dark web index** (group `HEX703 Search`): the settings page's Search tab. It
  costs no points. Save keeps each post as a Report.
- **Enrichment:** on an observable in OpenCTI, Enrichment > LeakRadar dark web lists the
  newest posts naming it. Objects marked TLP:RED, TLP:AMBER+STRICT or PAP:RED are never sent.
- **Leaked logins** (group `HEX703 Reveal`; unlocking also `HEX703 Spend`): searching is free;
  unlocking spends points, within a daily cap, after a confirm step.

Stored leak data holds real passwords. Never copy it, or screenshots of it, outside OpenCTI.

## Is it working?

The settings page's Health tab, open to everyone signed in, shows whether the containers,
connectors, queues, Elasticsearch and disk were fine at the last check. If a source looks
empty, tell an administrator ([troubleshooting.md](troubleshooting.md)).

## PDF reports

Vulnerability priority and asset reports, in English or Arabic, are made by an administrator
on the server ([services/reporting/README.md](../services/reporting/README.md)).

## Language

The settings page switches between English and Arabic at the top. OpenCTI's own language is in
your profile.
