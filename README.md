# A home assistant for your own Mac

It's being built. There's nothing to install yet.

It will run on a Mac you own, with your own Claude plan, and keep its notes and
settings there. The code is under the GNU Affero General Public License,
version 3 or later (`LICENSE`); whose code is whose is in `AUTHORS` and at the
top of each file.

## For anyone changing this repo

Every commit and every push goes through the checks in `tools/release_gate`.
They refuse private details, passwords and keys, unexpected copyright notices
and commits made under a real name or time zone. To turn them on in your own
copy, read the top of `tools/release_gate/install.py`; then commit with
`TZ=UTC git commit`.

The checks can't catch a description of a real family, a nickname nobody
listed, a misspelled name, or a place given only roughly. A person reads every
release for those.
