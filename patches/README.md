# OAF client traffic accounting patch

`001-client-traffic-accounting.patch` adapts ArthurXi's GPL-2.0-or-later
[IPv4 TCP REDIRECT accounting change](https://github.com/ArthurXi/OpenAppFilter/commit/2cbbd3b7da8226c28af331423e89fbae0f11dffc),
discussed in [upstream issue #394](https://github.com/destan19/OpenAppFilter/issues/394).
The classification helper and its scenario tests originate from that change.

This adaptation keeps upstream 7.0.3's workqueues, reference counting, and
client teardown fixes. It additionally serializes forwarded download counter
writes with the existing client write lock, snapshots counters under the matching
read lock, requires an exact configured LAN interface match for supplemental
accounting, and increments the kernel package revision from r1 to r2.

## Behavior

- Include the first interval even when the previous counter is zero. A reset
  counts the new value instead of producing a large unsigned delta.
- Add device upload/download accounting for IPv4 TCP connections destination-NATed
  to a local socket. Uploads are associated with a validated ingress source MAC;
  replies use the original conntrack client IP.
- Require the configured LAN interface and subnet, and exclude the router's own
  address and destinations in the local subnet. The proxy's separate upstream
  connection is not counted as a second client transfer.
- Keep ordinary FORWARD accounting. Supplemental hooks always return NF_ACCEPT.

This is device accounting, not additional application recognition. IPv6, UDP,
non-DNAT TPROXY, direct connections to router services (including rtp2httpd),
multiple LAN subnets, and traffic bypassing the router remain outside this fix.
Offloaded traffic that bypasses the hooks can still be undercounted. Counts use
skb lengths, so they need not equal application payload or physical wire bytes.

## Build and traceability

The patch is applied to SDK recipes after they are copied. Failed hunks stop the
build; the pipeline does not silently fall back to unpatched code. The build
recipe and patch hash are part of the Release tag fingerprint and are recorded
in build-plan.json / BUILD-INFO.txt. Each Release includes the source patch and
its SHA-256. A source or recipe change therefore produces a new Release instead
of incorrectly skipping the already-published, unpatched build.

The patch was checked against v7.0.2 (`0814b87`) and the reported 7.0.3 source
(`282ea05`). Future upstream changes may require rebasing it.

## Test and runtime validation

Run `python3 -m unittest discover -s tests -v`. The C scenario tests compile the
actual helper extracted from the patch with strict warnings and UBSan. The build
also reruns them against the helper in the patched SDK source before compiling.
An additional userspace adapter test compiles the actual added hook and checks
MAC validation, client attribution, exact interface matching, missing clients,
allocation failure, and the runtime switch.
These tests do not emulate Netfilter, conntrack, kernel concurrency, or offload.
Successful userspace tests alone do not establish that an APK compiles or works
on a router. Test the built module against its exact firmware and kernel ABI.

For a controlled TCP REDIRECT download, record the client's totals, transfer a
known file, wait at least 65 seconds for OAF's reporting interval, and compare
the increase. Also check an ordinary forwarded download and the two read-only
supplemental byte counters (cumulative since module load):

```sh
cat /sys/module/oaf/parameters/redir_up_bytes
cat /sys/module/oaf/parameters/redir_down_bytes
```

The added accounting is enabled by default. For an A/B comparison it can be
disabled with `echo N > /sys/module/oaf/parameters/redir_accounting` and re-enabled
with `echo Y > /sys/module/oaf/parameters/redir_accounting`. This switch affects
the supplemental accounting only and does not reset those counters. Do not
compare cumulative counters across module reloads as if they were daily totals.
