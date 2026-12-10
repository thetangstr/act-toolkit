# Contributing

Thanks for helping. ACT is pre-1.0 and small, so keep changes small too.

## Before you start

- **Issues and pull requests are public.** Never post keys, tokens,
  passwords, booking-system logins or customer data in them, not even test
  values copied from a real system.
- **Security problems** go through private reporting, not issues: see
  [SECURITY.md](SECURITY.md).
- **To run a pilot at your shop**, use the
  [pilot request form](https://github.com/thetangstr/act-toolkit/issues/new?template=pilot.yml),
  not a pull request.

## Run the demo and the tests

You need Git, Bash, Python 3.11 or later and Node 24. The export step also
needs rsync, tar and shasum, and the front-door tests need the OpenSSL
command-line tool (`openssl`), which they use to make test certificates. On a
minimal Linux install, also install `tzdata` (time-zone data): without it the
demo stops with "Unknown business time zone". From the repository's top
folder:

```sh
scripts/demo.sh

node scripts/check-kit.mjs
node --test scripts/kit.test.mjs scripts/demo.test.mjs

(cd desk && python3 -B -m unittest discover -s actdesk/tests -t .)
python3 -B -m unittest discover -s toolkit/survey/tests
(cd toolkit/office-hours && python3 -B -m unittest discover -s tests)

(cd toolkit/front-door && npm ci && npm test)

out=$(mktemp -d)/export
scripts/export-toolkit.sh "$out" && python3 scripts/reading-budget.py "$out/agents-welcomed"
```

Only `npm ci` needs the network. CI runs the same commands on pushes and
pull requests to `main` (`.github/workflows/ci.yml`). It skips
`toolkit/check/reach/test_reach.py`, which can hang.

## Making a change

- **Tests first.** Add or change a test that fails without your change, then
  make it pass. Say in the pull request how it failed before.
- **Small, focused pull requests.** One change per pull request, with only
  the files it needs. Open an issue first for anything large.

By taking part you agree to the [Code of Conduct](CODE_OF_CONDUCT.md).
