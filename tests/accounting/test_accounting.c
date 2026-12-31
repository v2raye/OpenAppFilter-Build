/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Scenario tests for the same header included by the OAF kernel module. */
#include <inttypes.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "fwx_accounting_logic.h"

#define IP(a, b, c, d) \
	(((uint32_t)(a) << 24) | ((uint32_t)(b) << 16) | \
	 ((uint32_t)(c) << 8) | (uint32_t)(d))

static unsigned int checks;

static void expect_u64(const char *name, uint64_t actual, uint64_t expected)
{
	checks++;
	if (actual != expected) {
		fprintf(stderr, "FAIL %s: actual=%" PRIu64 " expected=%" PRIu64 "\n",
			name, actual, expected);
		exit(EXIT_FAILURE);
	}
}

static struct fwx_redir_accounting_match redir_request(void)
{
	struct fwx_redir_accounting_match m;
	memset(&m, 0, sizeof(m));
	m.src_ip = IP(192, 168, 50, 187);
	m.dst_ip = IP(198, 18, 12, 34);
	m.lan_ip = IP(192, 168, 50, 11);
	m.lan_mask = IP(255, 255, 255, 0);
	m.enabled = 1;
	m.ipv4 = 1;
	m.tcp = 1;
	m.dst_nat = 1;
	m.on_lan = 1;
	m.hook = FWX_ACCOUNTING_LOCAL_IN;
	return m;
}

static void expect_direction(const char *name,
			     const struct fwx_redir_accounting_match *m,
			     enum fwx_accounting_direction expected)
{
	expect_u64(name, fwx_redir_accounting_direction(m), expected);
}

static void test_packet_paths(void)
{
	struct fwx_redir_accounting_match m = redir_request();

	expect_direction("client TCP to Fake-IP redirected locally", &m,
			 FWX_ACCOUNTING_UP);
	m.dst_ip = IP(203, 0, 113, 80);
	expect_direction("client TCP to real public address redirected locally", &m,
			 FWX_ACCOUNTING_UP);
	m.hook = FWX_ACCOUNTING_LOCAL_OUT;
	m.is_reply = 1;
	expect_direction("proxy reply attributed by original client tuple", &m,
			 FWX_ACCOUNTING_DOWN);
	m.is_reply = 0;
	expect_direction("original direction at OUTPUT is not a client download", &m,
			 FWX_ACCOUNTING_NONE);
	m.hook = FWX_ACCOUNTING_LOCAL_IN;
	m.is_reply = 1;
	expect_direction("reply direction at INPUT is not a client upload", &m,
			 FWX_ACCOUNTING_NONE);
	m = redir_request();
	m.hook = FWX_ACCOUNTING_OTHER;
	expect_direction("ordinary FORWARD traffic not counted by extension", &m,
			 FWX_ACCOUNTING_NONE);
	m.is_reply = 1;
	expect_direction("TUN/forwarded reply not counted by extension", &m,
			 FWX_ACCOUNTING_NONE);
	m.hook = (enum fwx_accounting_hook)99;
	expect_direction("unknown hook is ignored", &m, FWX_ACCOUNTING_NONE);
	expect_direction("null descriptor is ignored", NULL, FWX_ACCOUNTING_NONE);

#define REJECT_CHANGED(field, value, label) do { \
		m = redir_request(); \
		m.field = (value); \
		expect_direction((label), &m, FWX_ACCOUNTING_NONE); \
	} while (0)
	REJECT_CHANGED(enabled, 0, "runtime disable excludes Redir traffic");
	REJECT_CHANGED(ipv4, 0, "IPv6 outside patch scope");
	REJECT_CHANGED(tcp, 0, "UDP outside patch scope");
	REJECT_CHANGED(dst_nat, 0, "non-NAT local socket traffic excluded");
	REJECT_CHANGED(on_lan, 0, "non-LAN ingress/egress excluded");
	REJECT_CHANGED(src_ip, IP(192, 168, 50, 11), "router-originated connection excluded");
	REJECT_CHANGED(src_ip, IP(192, 168, 51, 187), "neighboring subnet excluded");
	REJECT_CHANGED(src_ip, IP(8, 8, 8, 8), "unsolicited WAN source excluded");
	REJECT_CHANGED(dst_ip, IP(192, 168, 50, 11), "direct LuCI/SSH destination excluded");
	REJECT_CHANGED(dst_ip, IP(192, 168, 50, 170), "other local client destination excluded");
	REJECT_CHANGED(src_ip, IP(192, 168, 50, 0), "LAN network address cannot become client");
	REJECT_CHANGED(src_ip, IP(192, 168, 50, 255), "LAN broadcast cannot become client");
	REJECT_CHANGED(src_ip, IP(0, 1, 2, 3), "0/8 source excluded");
	REJECT_CHANGED(src_ip, IP(127, 0, 0, 1), "loopback source excluded");
	REJECT_CHANGED(src_ip, IP(224, 1, 2, 3), "multicast source excluded");
	REJECT_CHANGED(dst_ip, IP(0, 0, 0, 0), "unspecified destination excluded");
	REJECT_CHANGED(dst_ip, IP(0, 1, 2, 3), "0/8 destination excluded");
	REJECT_CHANGED(dst_ip, IP(127, 1, 2, 3), "entire loopback destination range excluded");
	REJECT_CHANGED(dst_ip, IP(224, 0, 0, 1), "multicast destination excluded");
	REJECT_CHANGED(dst_ip, IP(240, 0, 0, 1), "reserved destination excluded");
	REJECT_CHANGED(dst_ip, IP(255, 255, 255, 255), "limited broadcast excluded");
	REJECT_CHANGED(lan_ip, IP(0, 0, 0, 0), "LAN configuration not ready");
	REJECT_CHANGED(lan_ip, IP(127, 0, 0, 1), "loopback LAN configuration excluded");
	REJECT_CHANGED(lan_mask, 0, "unconfigured netmask fails closed");
	REJECT_CHANGED(lan_mask, IP(255, 0, 255, 0), "noncontiguous mask rejected");
	REJECT_CHANGED(lan_mask, IP(0, 255, 255, 255), "trailing-one mask rejected");
#undef REJECT_CHANGED

	m = redir_request();
	m.dst_ip = IP(223, 255, 255, 255);
	expect_direction("unicast upper boundary remains eligible", &m,
			 FWX_ACCOUNTING_UP);
	m.dst_ip = IP(198, 19, 255, 254);
	expect_direction("second half of configured Fake-IP /15 remains eligible", &m,
			 FWX_ACCOUNTING_UP);
	m.dst_ip = IP(10, 20, 0, 25);
	expect_direction("outside-LAN private target is not confused with local LAN", &m,
			 FWX_ACCOUNTING_UP);

	m = redir_request();
	m.lan_ip = IP(192, 168, 50, 10);
	m.src_ip = IP(192, 168, 50, 11);
	m.lan_mask = IP(255, 255, 255, 254);
	expect_direction("/31 high host valid on point-to-point LAN", &m,
			 FWX_ACCOUNTING_UP);
	m.lan_ip = IP(192, 168, 50, 11);
	m.src_ip = IP(192, 168, 50, 10);
	expect_direction("/31 low host valid on point-to-point LAN", &m,
			 FWX_ACCOUNTING_UP);
	m.lan_mask = UINT32_MAX;
	expect_direction("/32 has no distinct client in same subnet", &m,
			 FWX_ACCOUNTING_NONE);
	m = redir_request();
	m.lan_ip = IP(203, 0, 113, 11);
	m.src_ip = IP(203, 0, 113, 187);
	expect_direction("configured LAN need not use RFC1918 addresses", &m,
			 FWX_ACCOUNTING_UP);
}

struct ledger {
	uint64_t up;
	uint64_t down;
};

/* Feed packet scenarios through the production classification helper.  This
 * models its consumer; it does not emulate Linux hook traversal/conntrack.
 */
static void account(struct ledger *l, const struct fwx_redir_accounting_match *m,
		    uint64_t bytes)
{
	switch (fwx_redir_accounting_direction(m)) {
	case FWX_ACCOUNTING_UP:
		l->up += bytes;
		break;
	case FWX_ACCOUNTING_DOWN:
		l->down += bytes;
		break;
	default:
		break;
	}
}

static void test_transfer_sequence(void)
{
	struct ledger l = {0, 0};
	struct fwx_redir_accounting_match m = redir_request();
	unsigned int i;

	account(&l, &m, 60);       /* Client SYN. */
	account(&l, &m, 1200);     /* Client request. */
	account(&l, &m, 52);       /* Client ACK. */
	m.hook = FWX_ACCOUNTING_LOCAL_OUT;
	m.is_reply = 1;
	for (i = 0; i < 20; i++)
		account(&l, &m, 1024 * 1024);
	expect_u64("transfer client upload", l.up, 1312);
	expect_u64("transfer client download", l.down, 20 * UINT64_C(1024) * 1024);

	/* The proxy's independent upstream connection must not be counted as a
	 * second client transfer, even though it carries the same payload.
	 */
	m = redir_request();
	m.src_ip = m.lan_ip;
	m.hook = FWX_ACCOUNTING_LOCAL_OUT;
	account(&l, &m, 20 * UINT64_C(1024) * 1024);
	m.is_reply = 1;
	m.hook = FWX_ACCOUNTING_LOCAL_IN;
	account(&l, &m, 20 * UINT64_C(1024) * 1024);
	expect_u64("proxy upstream adds no duplicate upload", l.up, 1312);
	expect_u64("proxy upstream adds no duplicate download", l.down,
		   20 * UINT64_C(1024) * 1024);

	m = redir_request();
	m.hook = FWX_ACCOUNTING_OTHER;
	account(&l, &m, 4096);
	m.is_reply = 1;
	account(&l, &m, 8192);
	expect_u64("extension leaves FORWARD upload untouched", l.up, 1312);
	expect_u64("extension leaves FORWARD download untouched", l.down,
		   20 * UINT64_C(1024) * 1024);
}

static void test_reporting_intervals(void)
{
	const uint64_t burst = 20 * UINT64_C(1024) * 1024;
	uint64_t reported = 0;
	uint64_t previous = 0;
	uint64_t current = burst;

	/* A whole video buffer may arrive before the first two-second timer. */
	reported += fwx_accounting_delta(current, previous);
	previous = current;
	expect_u64("first buffered download not discarded", reported, burst);
	reported += fwx_accounting_delta(current, previous);
	expect_u64("unchanged next timer adds nothing", reported, burst);
	current += 4096;
	reported += fwx_accounting_delta(current, previous);
	previous = current;
	expect_u64("later timer adds only new bytes", reported, burst + 4096);
	current = 512; /* A counter was reset and then saw 512 bytes. */
	reported += fwx_accounting_delta(current, previous);
	expect_u64("reset accounts new value without unsigned spike", reported,
		   burst + 4096 + 512);
	expect_u64("zero counters", fwx_accounting_delta(0, 0), 0);
	expect_u64("reset to zero", fwx_accounting_delta(0, 1000), 0);
	expect_u64("counter wider than 32 bits",
		   fwx_accounting_delta(UINT64_C(0x100001000), UINT64_C(0x100000000)),
		   4096);
	expect_u64("near uint64 maximum",
		   fwx_accounting_delta(UINT64_MAX, UINT64_MAX - 9), 9);
	expect_u64("reset after very large counter",
		   fwx_accounting_delta(100, UINT64_MAX - 9), 100);
}

int main(void)
{
	test_packet_paths();
	test_transfer_sequence();
	test_reporting_intervals();
	printf("PASS: %u accounting scenario assertions\n", checks);
	return EXIT_SUCCESS;
}
