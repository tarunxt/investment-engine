# Native Threat Analysis PDF parser source bundle

The recovery release deliberately preserves its existing Python virtual
environment. A normal requirements change therefore is not a production
dependency installation. The free, pure-Python pypdf 6.21.4 implementation is
shipped as a repository-versioned source ZIP instead, with its original
BSD-3-Clause license and wheel METADATA. The runtime uses only this bundle in a
bounded isolated child with site packages disabled; no runtime install,
network download, or alternative unverified parser is attempted.

Bundle SHA-256:
`839b6544a2382a03b8a5eddad590c0539209b3bea1980e8943358cfac5a05887`.

Provenance: extracted unchanged hash-checked files from the installed
`pypdf==6.21.4` distribution using its RECORD SHA-256 entries, excluding
bytecode and installer metadata. ZIP entries are sorted, fixed timestamp
1980-01-01, mode 100644 and DEFLATE level 9. Contents are the distribution's
hashed `pypdf/` files, METADATA and licenses/LICENSE. The CI test compares
every archive member byte against the independently installed requirements pin
and rejects extra/missing members. The child verifies the bundle hash and
imported version/origin; missing or altered source fails closed.

On upgrade, update the requirements pin, bundle, hash, and verify all tests
together. Keep this source bundle and the PDF parser in the same backend
release/rollback. Production verification must exercise the actual parser
rather than infer package availability from requirements.txt or green CI.
