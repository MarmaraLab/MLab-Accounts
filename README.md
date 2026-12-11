# MLab Accounts

Self-hosted student accounts and single sign-on for schools. One account per student,
used by every system the school runs.

> **Status: design phase.** There is no runnable code yet. Design decisions are recorded in
> [`docs/decisions/`](docs/decisions/).

## Goals

- One login per student for every connected school system.
- Bulk-create accounts from the school's student list (number, name, class) and hand out
  initial passwords safely.
- Runs on a small Linux server, set up with one script and one config file, and is easy to
  move between machines.
- Student data stays on the school's own infrastructure.

## License

[GNU Affero General Public License v3.0](LICENSE). If you run a modified version as a service,
you must offer its source to the service's users.
