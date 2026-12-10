# Security policy

## Reporting a vulnerability

Please report security problems privately, through GitHub's private
vulnerability reporting: open the repository's [**Security and quality** tab](https://github.com/thetangstr/act-toolkit/security) and choose
**Report a vulnerability**. The report is private: the repository's owner,
administrators and security managers can see it, and so can anyone they
invite to work on it.

Do not open a public issue or pull request for a security problem, and do not
post keys, tokens or customer data anywhere in this repository. Issues and
pull requests are public.

We reply in the report's thread.

## What is in scope

- **The desk** (`desk/`): the server an assistant talks to, including its
  approval check (quote, yes, book at most once), guest identity, Poppy
  session checks, `/webmcp.js` and the state it keeps.
- **The front door** (`toolkit/front-door/`): sign-in and the signed calls it
  forwards to desks.
- **The adapters** (Easy!Appointments and Shopmonkey, in
  `desk/actdesk/adapters/`): how they talk to the booking system and handle
  its credentials.

The demo's fake shop and test assistant, and the builder checks, are test
tools. A report about them is welcome but is not a vulnerability in ACT.

## What to expect

ACT is pre-1.0. It has been tested only on fakes and test systems: a fake
Shopmonkey API and test copies of Easy!Appointments, used by test assistants
and, on Dec 4, 2026 with an earlier build, by real assistants (see the
README). It has not run on a real shop, it takes no payments, and no version
is supported for production use yet. Fixes go into the latest version only.
