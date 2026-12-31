/* SPDX-License-Identifier: GPL-2.0-or-later */
/* Compile the actual hook added by the patch against minimal kernel adapters.
 * This checks attribution and guard wiring, not real Netfilter traversal.
 */
#include <arpa/inet.h>
#include <assert.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>
#include "fwx_accounting_logic.h"

#define ETH_ALEN 6
#define ETH_HLEN 14
#define NF_ACCEPT 1
#define NF_INET_LOCAL_IN 1
#define NF_INET_LOCAL_OUT 3
#define IP_CT_DIR_ORIGINAL 0
#define IP_CT_DIR_REPLY 1
#define IPS_DST_NAT (1UL << 5)
#define READ_ONCE(value) (value)
#define CTINFO2DIR(info) ((info) == IP_CT_ESTABLISHED_REPLY)
#define AF_CLIENT_LOCK_W() do { assert(!locked); locked = 1; } while (0)
#define AF_CLIENT_UNLOCK_W() do { assert(locked); locked = 0; } while (0)
typedef uint32_t __be32;
typedef uint64_t atomic64_t;
struct net_device { char name[32]; };
struct ethhdr { unsigned char h_dest[6], h_source[6]; uint16_t protocol; };
struct nf_conntrack_tuple {
    struct { int l3num; union { __be32 ip; } u3; } src;
    struct { unsigned int protonum; union { __be32 ip; } u3; } dst;
};
struct nf_conn { struct { struct nf_conntrack_tuple tuple; } tuplehash[2]; unsigned long status; };
enum ip_conntrack_info { IP_CT_ESTABLISHED, IP_CT_ESTABLISHED_REPLY };
struct sk_buff {
    unsigned char *head, *mac, *tail;
    unsigned int len;
    struct nf_conn *ct;
    enum ip_conntrack_info info;
};
struct nf_hook_state { unsigned int hook; const struct net_device *in, *out; };
typedef struct {
    unsigned char mac[6];
    __be32 ip;
    struct { uint64_t up_bytes, down_bytes, up_pkts, down_pkts; } flow;
    unsigned long update_jiffies;
} af_client_info_t;
static af_client_info_t entry;
static bool exists, allocation_fails, redir_accounting = true;
static unsigned long jiffies = 100;
static int locked;
static atomic64_t redir_up_bytes, redir_down_bytes;
static char g_lan_ifname[] = "br-lan";
static __be32 fwx_lan_ip, fwx_lan_mask;
static struct nf_conn *nf_ct_get(struct sk_buff *skb, enum ip_conntrack_info *info)
{ *info = skb->info; return skb->ct; }
static int skb_mac_header_was_set(struct sk_buff *skb) { return skb->mac != NULL; }
static unsigned char *skb_mac_header(struct sk_buff *skb) { return skb->mac; }
static unsigned char *skb_tail_pointer(struct sk_buff *skb) { return skb->tail; }
static struct ethhdr *eth_hdr(struct sk_buff *skb) { return (struct ethhdr *)skb->mac; }
static int is_valid_ether_addr(const unsigned char *mac)
{ static const unsigned char zero[6]; return !(mac[0] & 1) && memcmp(mac, zero, 6); }
static void ether_addr_copy(unsigned char *dst, const unsigned char *src) { memcpy(dst, src, 6); }
static void atomic64_add(unsigned int n, atomic64_t *counter) { *counter += n; }
static af_client_info_t *find_af_client(unsigned char *mac)
{ assert(locked); return exists && !memcmp(entry.mac, mac, 6) ? &entry : NULL; }
static af_client_info_t *nf_client_add(unsigned char *mac)
{
    assert(locked);
    if (allocation_fails) return NULL;
    memset(&entry, 0, sizeof(entry)); memcpy(entry.mac, mac, 6); exists = true;
    return &entry;
}
static af_client_info_t *find_af_client_by_ip(__be32 ip)
{ assert(locked); return exists && entry.ip == ip ? &entry : NULL; }

#include "redir_hook.inc"

int main(void)
{
    struct ethhdr ethernet = { .h_source = {2, 0, 0, 0, 0, 1} };
    struct net_device lan = { "br-lan" }, other = { "br-lan2" };
    struct nf_conn ct = { .status = IPS_DST_NAT };
    struct nf_conntrack_tuple *tuple = &ct.tuplehash[0].tuple;
    struct sk_buff skb = { .head = (unsigned char *)&ethernet,
        .mac = (unsigned char *)&ethernet, .tail = (unsigned char *)&ethernet + sizeof(ethernet),
        .len = 1200, .ct = &ct, .info = IP_CT_ESTABLISHED };
    struct nf_hook_state state = { .hook = NF_INET_LOCAL_IN, .in = &lan, .out = &lan };
    tuple->src.l3num = AF_INET; tuple->src.u3.ip = inet_addr("192.168.1.100");
    tuple->dst.protonum = IPPROTO_TCP; tuple->dst.u3.ip = inet_addr("198.18.0.1");
    fwx_lan_ip = inet_addr("192.168.1.1"); fwx_lan_mask = inet_addr("255.255.255.0");
    assert(af_client_redir_hook(NULL, NULL, &state) == NF_ACCEPT);
    assert(af_client_redir_hook(NULL, &skb, NULL) == NF_ACCEPT);
    allocation_fails = true;
    assert(af_client_redir_hook(NULL, &skb, &state) == NF_ACCEPT && !exists);
    allocation_fails = false;
    state.in = &other;
    assert(af_client_redir_hook(NULL, &skb, &state) == NF_ACCEPT && !exists);
    state.in = &lan;
    skb.tail = skb.mac + 5;
    assert(af_client_redir_hook(NULL, &skb, &state) == NF_ACCEPT && !exists);
    skb.tail = skb.mac + sizeof(ethernet);
    ethernet.h_source[0] = 1;
    assert(af_client_redir_hook(NULL, &skb, &state) == NF_ACCEPT && !exists);
    ethernet.h_source[0] = 2;
    assert(af_client_redir_hook(NULL, &skb, &state) == NF_ACCEPT && exists);
    assert(entry.ip == tuple->src.u3.ip && entry.flow.up_bytes == 1200 && entry.flow.up_pkts == 1);
    assert(redir_up_bytes == 1200 && entry.update_jiffies == jiffies && !locked);
    state.hook = NF_INET_LOCAL_OUT; skb.info = IP_CT_ESTABLISHED_REPLY; skb.len = 4096;
    assert(af_client_redir_hook(NULL, &skb, &state) == NF_ACCEPT);
    assert(entry.flow.down_bytes == 4096 && entry.flow.down_pkts == 1 && redir_down_bytes == 4096);
    entry.ip = inet_addr("192.168.1.101");
    assert(af_client_redir_hook(NULL, &skb, &state) == NF_ACCEPT && redir_down_bytes == 4096);
    entry.ip = tuple->src.u3.ip;
    redir_accounting = false;
    assert(af_client_redir_hook(NULL, &skb, &state) == NF_ACCEPT && redir_down_bytes == 4096);
    redir_accounting = true; ct.status = 0;
    assert(af_client_redir_hook(NULL, &skb, &state) == NF_ACCEPT && redir_down_bytes == 4096);
    ct.status = IPS_DST_NAT; tuple->src.u3.ip = fwx_lan_ip;
    assert(af_client_redir_hook(NULL, &skb, &state) == NF_ACCEPT && redir_down_bytes == 4096);
    assert(!locked);
    puts("PASS: production REDIRECT hook adapter scenarios");
    return 0;
}
