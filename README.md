# Bencinometro backend

Publishes the station list of Chile's CNE (Comisión Nacional de Energía) as a static snapshot. The
Bencinometro apps download the snapshot, so no app carries an account for the CNE API.

```
CNE API  ──  mirror.py, once an hour  ──  v4/estaciones.json  ──  apps
```

## What is published

| File | Content |
|---|---|
| `v4/estaciones.json` | the body of CNE's `GET /api/v4/estaciones`, byte for byte |
| `status.json` | `fetched_at` (UTC), `stations`, `bytes` and `sha256` of the snapshot |

The mirror never parses the list and writes it again: what the apps decode is what CNE sent.

An answer that is not a station list publishes nothing. That covers a failed login, a status other
than 200, a body that is not JSON or not an array (CNE answers a rejected token with a 200 and a
`{"status": …}` object), an empty array, and an array holding something other than an object. The
run exits with an error and the last good snapshot stays up.

## Running it

Python 3.9 or later, standard library only.

```bash
make test                                             # against a fake CNE on localhost
CNE_EMAIL=... CNE_PASSWORD=... make snapshot          # one live snapshot into build/site
```

The credentials are a CNE API account. They are read from the environment and never written.

## Publishing

`.github/workflows/publish.yml` runs the mirror once an hour and deploys what it wrote as this
repository's pages. It needs:

- the repository secrets `CNE_EMAIL` and `CNE_PASSWORD`;
- Pages set to deploy from GitHub Actions (Settings > Pages > Source).

A run can also be started by hand from the Actions tab.

## Operating it

- **A failed run** deploys nothing and shows as a failed run of the workflow, which GitHub reports
  through its own notifications. The apps keep reading the last good snapshot, and `status.json` says
  how old it is.
- **Scheduled runs are best effort.** GitHub delays them under load and can drop one; the next run
  catches up.
- **A public repository's schedule stops after 60 days without repository activity.** Re-enable the
  workflow from the Actions tab when that happens.
- **Rotating the CNE password** means updating the `CNE_PASSWORD` secret. No app release is needed.
