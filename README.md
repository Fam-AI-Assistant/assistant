# A home assistant for your own Mac

It's being built. There's nothing to install yet.

It will run on a Mac you own, with your own Claude plan, and keep its notes and
settings there.

It's open source, under the GNU Affero General Public License, version 3 or
later (`LICENSE`): use it, change it and share it. A changed copy you share,
or let others use over a network, stays under that license, with its source. Its voice at the Mac grew out of backtalk, by Jared Rhodenizer, the
original author of that part, whose notice stays on each of his files. Whose
code is whose is in `AUTHORS` and at the top of each file, and the other
projects it uses are in `THIRD-PARTY-NOTICES.md`.

## For anyone changing this repo

Every commit and every push goes through the checks in `tools/release_gate`.
They refuse private details, passwords and keys, unexpected copyright notices
and commits made under a real name or time zone. To turn them on in your own
copy, read the top of `tools/release_gate/install.py`; then commit with
`TZ=UTC git commit`.

The checks can't catch a description of a real family, a nickname nobody
listed, a misspelled name, or a place given only roughly. A person reads every
release for those.
