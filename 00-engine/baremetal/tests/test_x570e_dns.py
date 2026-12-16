"""Host tests for X570-E DHCP and DNS, with no NIC or live servers."""

import ctypes as c
from pathlib import Path
from struct import pack, unpack
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
ASM = """
bits 64
default rel
global net_dhcp_acquire, net_dhcp_rx, net_udp_rx, dhcp_state, dhcp_xid
global net_up, net_dhcp_ok, net_ip, net_mask, net_gw, net_udp_tx_buf
global tx_count, announces, reply, reply_len, src_ip, dst_ip
%define ETH_TYPE_IPV4 0x0800
%include "net/tcp_layout.inc"
section .text
%include "net/ipv4_icmp.inc"
%include "net/udp_dhcp.inc"
%ifdef X570E_DIRECT
global dns_resolve, dns_server, dns_waiting, dns_answer
global dns_secondary, dns_manual, dns_detail, attempts, invalidations, fail_first
global dhcp_discover_count, dhcp_request_count, dhcp_offer_count, dhcp_nak_count
global dhcp_ack_count, dhcp_tx_failed, dhcp_reply_count, poll_fn, mock_ms
; Deterministic transaction ID and port, independent of the host's CPU.
%macro cpuid 0
    mov ecx,1<<30
%endmacro
%macro rdrand 1
    mov %1,0x11223412
    stc
%endmacro
%include "x570e/dns.inc"
%endif
net_eth_send:
    inc dword [tx_count]
net_arp_resolve:
    inc dword [attempts]
    cmp dword [fail_first],0
    je .ok
    dec dword [fail_first]
    xor eax,eax
    ret
.ok:
    mov eax,1
    ret
net_arp_invalidate:
    inc dword [invalidations]
    ret
net_arp_announce:
    inc dword [announces]
net_arp_update:
net_tcp_rx:
    ret
net_now_ms:
    add qword [mock_ms],500
    mov rax,[mock_ms]
    ret
net_poll_rx_only:
%ifdef X570E_DIRECT
    cmp qword [poll_fn],0
    je .packet
    push rbp
    mov rbp,rsp
    and rsp,-16
    call [poll_fn]
    leave
    ret
.packet:
%endif
    xor ecx,ecx
    xchg ecx,[reply_len]
    test ecx,ecx
    jz .ret
    mov edi,[src_ip]
    mov esi,[dst_ip]
    lea rdx,[reply]
    jmp net_udp_rx
.ret:
    ret
section .data
k_eth_bcast: times 6 db 255
%ifdef X570E_DIRECT
DNS_DATA
%endif
section .bss
%define reserve_align alignb
%include "net/net_state.inc"
%ifdef X570E_DIRECT
DNS_BSS
%endif
poll_fn: resq 1
mock_ms: resq 1
tx_count: resd 1
attempts: resd 1
invalidations: resd 1
fail_first: resd 1
announces: resd 1
reply_len: resd 1
src_ip: resd 1
dst_ip: resd 1
reply: resb 2048
"""


def build(folder, direct):
    asm = Path(folder) / ("direct.asm" if direct else "generic.asm")
    asm.write_text(ASM)
    obj, lib = asm.with_suffix(".o"), asm.with_suffix(".so")
    flags = ["-DX570E_DIRECT"] if direct else []
    subprocess.run(["nasm", "-Werror", "-f", "elf64", *flags, asm, "-o", obj],
                   cwd=ROOT, check=True)
    subprocess.run(["ld", "-shared", "-Bsymbolic", "-z", "noexecstack", "-o", lib, obj],
                   check=True)
    return c.CDLL(str(lib))


def nbo(addr):
    return int.from_bytes(addr, "little")


def name(host):
    return b"".join(bytes([len(s)]) + s for s in host.split(b".")) + b"\0"


HOST = b"www.example.org"
CLIENT = bytes([192, 168, 5, 42])
DNS = bytes([192, 168, 5, 1])
IP = bytes([93, 184, 216, 34])
OWNER = b"\xc0\x0c"
QUESTION = name(HOST) + pack("!HH", 1, 1)


def rr(owner=OWNER, kind=1, data=IP, cls=1):
    return owner + pack("!HHIH", kind, cls, 60, len(data)) + data


def packet(answers=None, *, ident=0x1234, flags=0x8180, questions=1, count=1,
           question=QUESTION, src=53, dst=0xd122, checksum=False):
    payload = (pack("!6H", ident, flags, questions, count, 0, 0) + question +
               (rr() if answers is None else answers))
    segment = pack("!4H", src, dst, len(payload)+8, 0) + payload
    if checksum:
        data = DNS + CLIENT + pack("!HH", 17, len(segment)) + segment
        data += bytes(len(data) % 2)
        total = sum(unpack(f"!{len(data)//2}H", data))
        while total > 65535:
            total = (total >> 16) + (total & 65535)
        segment = segment[:6] + pack("!H", 65535-total or 65535) + segment[8:]
    return segment


def test_dhcp():
    with tempfile.TemporaryDirectory() as folder:
        lib = build(folder, True)

        def field(key, typ=c.c_uint32):
            return typ.in_dll(lib, key)

        def counts():
            return tuple(field(key).value for key in (
                "dhcp_discover_count", "dhcp_offer_count", "dhcp_request_count",
                "dhcp_ack_count", "dhcp_nak_count", "dhcp_tx_failed", "dhcp_reply_count"))

        def exchange(schedule, *, fail=0):
            # Each poll sees the most recent transmitted UDP packet. The
            # server echoes xid and chaddr. A NAK has zero yiaddr.
            history = []

            @c.CFUNCTYPE(None)
            def poll():
                msg = field("net_udp_tx_buf", c.c_char * 308).raw[8:]
                event = schedule.get(len(history))
                history.append((field("tx_count").value, msg[242], msg[4:8],
                                *unpack("!HH", msg[8:12])))
                if event is None:
                    return
                kind, server = event
                body = bytearray(msg[:240])
                body[0] = 2
                if kind != 6:
                    body[16:20] = CLIENT
                body += bytes([53, 1, kind])
                if server:
                    body += bytes([54, 4]) + server
                body += b"\xff"
                udp = pack("!4H", 67, 68, 8 + len(body), 0) + body
                lib.net_udp_rx(nbo(DNS), 0xffffffff, udp, len(udp))

            field("tx_count").value = 0
            field("fail_first").value = fail
            field("mock_ms", c.c_uint64).value = 0
            field("poll_fn", c.c_void_p).value = c.cast(poll, c.c_void_p).value
            try:
                result = lib.net_dhcp_acquire()
            finally:
                field("poll_fn", c.c_void_p).value = None
            assert field("mock_ms", c.c_uint64).value <= 9500
            return result, history

        offer, nak, ack = (2, DNS), (6, DNS), (5, DNS)
        # The first send fails. The OFFER comes one second after the
        # retransmit. No duplicate REQUEST is due on that same tick.
        ok, hist = exchange({6: offer, 7: nak, 8: offer, 9: ack}, fail=1)
        assert ok and counts() == (3, 2, 2, 1, 1, 1, 4), (hist, counts())
        xid = hist[0][2]
        assert hist[0] == (1, 1, xid, 0, 0x8000)
        assert hist[4] == (2, 1, xid, 2, 0)
        assert hist[7] == (3, 3, xid, 2, 0)
        assert hist[8][2] != xid and hist[8][2] == hist[9][2]
        assert hist[8][3:] == hist[9][3:] == (0, 0x8000)
        assert field("net_ip").value == nbo(CLIENT)

        # Reject an unselected server's NAK/ACK and an unidentified NAK.
        ok, _ = exchange({0: offer, 1: (6, IP), 2: (6, None), 3: (5, IP), 4: ack})
        assert ok and counts()[3:] == (1, 0, 0, 5)
        ok, _ = exchange({0: offer, 1: nak, 2: offer, 3: nak})
        assert not ok and counts() == (2, 2, 2, 0, 2, 0, 4)
        assert not field("net_ip").value and not field("net_dhcp_ok", c.c_uint8).value
        # Late NAK must not reset the overall deadline.
        ok, _ = exchange({10: offer, 11: nak})
        assert not ok and counts()[3:] == (0, 1, 0, 2)


def test_dns():
    with tempfile.TemporaryDirectory() as folder:
        old = build(folder, False)
        assert old.net_dhcp_acquire() == 0
        assert c.c_uint32.in_dll(old, "net_ip").value == 0xfa01a8c0
        assert c.c_uint32.in_dll(old, "announces").value == 1

        lib = build(folder, True)
        lib.dns_resolve.restype = c.c_uint32

        def field(key, typ=c.c_uint32):
            return typ.in_dll(lib, key)

        def dhcp(kind, option, *, xid=42):
            header = bytearray(240)
            header[0] = 2
            header[4:8] = pack("<I", xid)
            header[16:20] = CLIENT
            header[236:] = bytes.fromhex("63825363")
            body = bytes(header) + bytes([53, 1, kind]) + option + b"\xff"
            lib.net_dhcp_rx(nbo(DNS), body, len(body))

        field("net_up", c.c_uint8).value = 1
        field("dhcp_xid").value = 42
        field("dhcp_state", c.c_uint8).value = 1
        dhcp(2, b"\x06\x08" + DNS + IP)
        assert field("dns_server").value == 0
        dhcp(5, b"\x06\x04" + IP, xid=43)
        assert field("dns_server").value == 0
        dhcp(5, b"")
        assert field("dns_server").value == nbo(DNS)
        assert field("dns_secondary").value == nbo(IP)
        field("dhcp_state", c.c_uint8).value = 1
        dhcp(2, b"\x06\x04" + IP)
        dhcp(5, b"\x06\x04" + DNS)
        assert field("dns_server").value == nbo(DNS)
        assert field("dns_secondary").value == 0

        def resolve(data, host=HOST, sender=DNS, target=CLIENT):
            field("tx_count").value = 0
            field("src_ip").value = nbo(sender)
            field("dst_ip").value = nbo(target)
            field("reply_len").value = len(data)
            field("reply", c.c_char * 2048).raw = data
            address = lib.dns_resolve(host)
            assert field("dns_waiting", c.c_uint8).value == 0
            return address, field("tx_count").value

        assert resolve(packet(checksum=True), HOST.upper()) == (nbo(IP), 1)
        sent = field("net_udp_tx_buf", c.c_char * 2048).raw
        assert sent[:6] == pack("!HHH", 0xd122, 53, 20+len(QUESTION))
        assert sent[8:20+len(QUESTION)] == pack("!6H", 0x1234, 256, 1, 0, 0, 0) + QUESTION
        assert resolve(packet(rr(name(HOST.upper())))) == (nbo(IP), 1)
        alias = b"\x05alias\xc0\x10"
        cname = rr(kind=5, data=alias)
        assert resolve(packet(cname + rr(alias), count=2)) == (nbo(IP), 1)
        assert resolve(packet(rr(alias) + cname, count=2)) == (nbo(IP), 1)
        assert resolve(packet(rr(name(b"wrong.org")))) == (0, 1)
        assert resolve(packet(rr(kind=5, data=OWNER)))[0] == 0
        assert resolve(packet(b"", flags=0x8183, count=0)) == (0, 1)
        assert b'NXDOMAIN' in field("dns_detail", c.c_char_p).value
        assert resolve(packet(rr(data=bytes(4)))) == (0, 1)
        assert b'0.0.0.0' in field("dns_detail", c.c_char_p).value
        field("fail_first").value = 1
        before = field("invalidations").value
        assert resolve(packet(checksum=True)) == (nbo(IP), 1)
        assert field("invalidations").value == before+1
        assert b'answer received' in field("dns_detail", c.c_char_p).value
        field("fail_first").value = 2
        assert resolve(packet()) == (0, 0)
        assert b'send failed' in field("dns_detail", c.c_char_p).value
        assert resolve(packet(b"", flags=0x8182, count=0)) == (0, 2)
        assert resolve(packet(), sender=IP) == (0, 2)
        assert resolve(packet(), target=b"\xff"*4) == (0, 2)
        assert resolve(b"") == (0, 2)
        assert b'timed out' in field("dns_detail", c.c_char_p).value
        field("net_gw").value = nbo(DNS)
        field("dns_manual").value = nbo(IP)
        assert resolve(packet(), sender=IP) == (nbo(IP), 1)
        assert resolve(packet(), sender=DNS) == (0, 2)
        field("dns_manual").value = 0
        for bad in (packet(ident=1), packet(flags=0x8380), packet(flags=0x0100),
                    packet(questions=2), packet(question=name(b"bad.org")+pack("!HH", 1, 1)),
                    packet(src=54), packet(dst=53), packet(rr(b"\xc0\x21")),
                    packet(rr(b"\xc0\xff")), packet(rr(b"\xc0\x00")), packet(rr(b"\x40")),
                    packet(rr(data=b"123")), packet(rr(cls=3)), packet()[:-1],
                    packet(checksum=True)[:-1]+b"\x00", packet(b"x"*512),
                    packet(rr(kind=5, data=alias+b"\x00")+rr(alias), count=2)):
            assert resolve(bad)[0] == 0
        longest = b".".join([b"a"*63]*3+[b"d"*61])
        q = name(longest)+pack("!HH", 1, 1)
        assert resolve(packet(question=q), longest) == (nbo(IP), 1)
        for invalid in (b"", b"a", b"http://x.org", b"a.b.", b"-a.b", b"a-.b",
                        b"a..b", b"127.0.0.1", b"x.y/z", b"a"*64+b".b", longest+b"d"):
            assert resolve(packet(), invalid) == (0, 0)
        for invalid in (0, 127, 224, nbo(CLIENT), 0xffffffff, nbo(CLIENT[:3]+b"\xff")):
            field("dns_server").value = invalid
            assert resolve(packet()) == (0, 0)

        field("dhcp_state", c.c_uint8).value = 1
        dhcp(2, b"\x06\x05"+DNS+b"x")
        dhcp(5, b"\x06\x08"+DNS)
        assert resolve(packet()) == (0, 0)
        field("dns_server").value = nbo(DNS)
        assert lib.net_dhcp_acquire() == 0
        for key in ("net_ip", "net_mask", "net_gw", "dns_server", "announces"):
            assert field(key).value == 0
        assert field("net_dhcp_ok", c.c_uint8).value == 0


if __name__ == "__main__":
    test_dhcp()
    test_dns()
    print("PASS X570-E DHCP retries, NAK recovery, outbound DNS, name compression and response bounds")
