# Watchlist — what HEX703 watches (D9)

The watchlist is not a file or a settings page. It lives in OpenCTI itself: any object
of a watched type that carries the label **`hex-watch`** is a term. Connectors score
incoming data against it; alerting uses its rule labels. Changes apply on the next read,
with no deploy.

## Term kinds

| Watch a… | Create it in OpenCTI as | Menu |
|---|---|---|
| domain | Observable **Domain-Name** | Observations → Observables |
| email address | Observable **Email-Addr** | Observations → Observables |
| product or software | Observable **Software** | Observations → Observables |
| free-text keyword | Observable **Text** | Observations → Observables |
| person | **Individual** | Entities → Individuals |
| organization | **Organization** | Entities → Organizations |
| tool | **Tool** | Arsenal → Tools |

Other types labelled `hex-watch` are kept from retention (docs/runbook.md, Retention)
but are not watchlist terms.

## Add a term

1. Open the menu from the table and press **+** (create).
2. Fill in the value or name, for example `example.com`.
3. In **Labels**, add `hex-watch` and any rule labels below.
4. Create. To stop watching, remove the `hex-watch` label (or delete the object).

An object that already exists (for example a domain a feed created) only needs the
label: open it, edit **Labels**, add `hex-watch`.

## Rule labels

| Label | Meaning |
|---|---|
| `alert:<channel>` | send alerts for this term to that channel, e.g. `alert:soc` (several allowed); who a channel reaches is set in `deploy/alerts/alert-channels.env` (`services/alerting/README.md`) |
| `min-score:<0-100>` | alert only on matches scoring at least this, e.g. `min-score:70`; with several, the lowest wins |
| `severity:<critical\|high\|medium>` | the alert's severity and code letter (`C-17`, `H-18`, `M-19`, #17); default `medium`; with several, the highest wins; a ransomware victim post naming the term is always critical (#70) |

Labels are case-insensitive. A `min-score` label that is not a whole number from 0 to
100 is ignored and logged. Other labels (TLP, analyst tags) are ignored by the watchlist.

A label that does not exist yet can be created under Settings → Taxonomies → Labels,
or typed straight into the Labels field if your account may create labels.

## For developers

```python
from hex_common import watchlist

for term in watchlist.read(helper.api):  # helper.api: pycti OpenCTIApiClient
    term.kind, term.value, term.alerts, term.min_score
```

The same labels can be set on a page instead of by hand: `services/settings` (#34), signed in
with your own OpenCTI API token.
