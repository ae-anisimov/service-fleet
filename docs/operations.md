# Operations: errors, settings, accounts

## Error notifications

Every record logged at `ERROR` or above is also stored in the master
database. The master records its own errors directly; pod agents and pod
updaters send theirs over their Socket.IO connection, buffering up to 100
records while disconnected and sending them after reconnecting. Internal
errors of the pods' Socket.IO client library are not forwarded: the pod's own
connection error is reported instead.

Operators and admins see a bell with the number of unread errors in the
header. It updates live on every page (one shared Socket.IO connection per
page) and re-reads the counter after a reconnect, so errors that happened
while a tab was disconnected are not missed.
The **Errors** page (`/errors`) lists errors with their tracebacks; **Mark
all as read** acknowledges what the page has shown and is recorded in the
activity log. The same action is available to scripts as
`POST /api/errors/acknowledge` with `{"up_to_id": <id>}` and the
`Authorization: <DASHBOARD_TOKEN>` header.

This cannot report a master that is down; monitor the master externally
(for example, an HTTP check of `/login`).

The browser Socket.IO namespace accepts only logged-in users; pods
authenticate with `DASHBOARD_TOKEN`.

## Application settings

Settings that can change at runtime are stored in the `app_settings` table
(one row per key, with who changed it and when). Admins edit them in the
**Application** section of the Settings page; each change is recorded in the
activity log. Scripts can use `POST /api/settings/update` with
`{"key": "<key>", "value": <value>}` and the
`Authorization: <DASHBOARD_TOKEN>` header.

| Key | Type | Default | Meaning |
| --- | --- | --- | --- |
| `allow_registration` | bool | `true` | Allow new users to register |

A setting that has no row in the table uses its default; the row is written
on the first change.

Registration rules:

- `allow_registration` missing from the table means `true`.
- While the `users` table is empty, registration is always allowed, even if
  the setting is stored as `false`. The first account becomes an
  administrator.
- Otherwise, when the setting is `false`, the login page shows no
  registration form, and the server rejects registration requests.

There is no built-in account.
