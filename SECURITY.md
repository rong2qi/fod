# Security and privacy boundary

This public repository contains application and deployment code only. Do not
commit production endpoints, customer exports, database dumps, `.env` files,
Basic Auth files, SSH keys, access tokens, or screenshots containing customer
data.

## Prototype deployment

For a prototype using synthetic or transitional data, the supplied controls
provide a reasonable minimum baseline:

- HTTPS and Caddy Basic Auth in front of `/fod/`;
- an API bound only to host loopback and a database without a host port;
- interactive password entry with no terminal echo or plaintext command-line
  argument;
- root-owned secret files with mode `0600`;
- authenticated deployment checks, audit records, backups and restore drills.

Run `sudo bash deploy/scripts/configure-private-access.sh` on the server to
configure deployment metadata and credentials. The repository never needs the
plaintext password.

## Before real customer data

Basic Auth is not an identity or authorization system. Before importing
personal, contractual, payment, or otherwise sensitive customer data, add an
identity provider with MFA, per-user authorization, accountable actor identity,
session expiry, rate limiting, centralized security logs, encrypted off-host
backups, secret-manager integration, and a documented incident-response path.

If a secret is ever committed, rotate it immediately and remove it from all
reachable Git history. Deleting it only from the latest commit is insufficient.
