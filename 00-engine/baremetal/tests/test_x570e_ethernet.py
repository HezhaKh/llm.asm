"""Native X570-E desktop client tests. All UEFI, SNP and DHCP peers are local fixtures."""
import ctypes as c
from pathlib import Path
import re
import subprocess
import tempfile


ROOT = Path(__file__).resolve().parents[1]
HARNESS = """
bits 64
default rel
%define X570E 1
%define X570E_DIRECT 1
%define X570E_TRACE 1
%define NET_SNP_DRIVER 1
%define NET_TCP_CLIENT 1
%define NET_TSC_STALL 1
%define TCPC_CLOSED 0
%define CHAT_TEMP 8192
%define HTTP_MSG_TEXT_CAP 16384
%define reserve_align alignb
%macro boot_call 1
    ud2                         ; existing desktop timebase must be preserved
%endmacro
global status, ethernet_stop, deliver, chat_temp, result, starts, stops, leases
global intel, realtek, intel_link, realtek_link, lease, gw, dns, received, init_fail
global net_ip, net_gw, net_mask, dns_server, net_up, net_dhcp_ok, tcpc_state
global m3b_net_up, net_snp_ready, dns_waiting
global wm_port_command, wm_lan, agent_input_buf, net_snp_preferred, transcript
section .text
%include "net/tcp_layout.inc"
%include "hal/net_ops.inc"
%include "drivers/net_snp/snp.inc"
%include "net/eth_arp.inc"
%include "net/ipv4_icmp.inc"
; HELPERS
%include "x570e/ethernet.inc"

wm_chat_puts:
    ret
trace_puts:
    mov rsi,rdi
    lea rdi,[transcript]
    add rdi,[trace_used]
.next:
    lodsb
    stosb
    test al,al
    jz .done
    inc qword [trace_used]
    cmp qword [trace_used],8191
    jb .next
    ud2
.done:
    ret
wm_net_status:
status:
    lea rax,[services]
    mov [net_snp_bs],rax
    mov qword [net_tsc_per_ms],3000000
    call ethernet_status
    mov [result],eax
    mov rax,rdi
    ret

; EFI calls use the Microsoft ABI. Device paths and SNP interfaces are
; identified by the same fake handle. The shared PCI interface exposes
; only its ID read and GetLocation.
locate:
    mov qword [r9],2
    lea rax,[handles]
    mov rdx,[rsp+40]
    mov [rdx],rax
    jmp ok
protocol:
    mov [r8],rcx
    lea rax,[ns_pci_io_guid]
    cmp rdx,rax
    jne ok
    mov [pci],rcx
    lea rax,[pci]
    mov [r8],rax
    jmp ok
locate_path:
    mov rax,[rdx]
    mov [r8],rax
    jmp ok
read_id:
    mov rax,[rcx]
    mov eax,[rax]
    mov rdx,[rsp+40]
    mov [rdx],eax
    jmp ok
start:
    inc byte [starts]
    mov rax,[rcx+NS_SNP_MODE]
    mov dword [rax],1
    jmp ok
initialize:
    cmp byte [init_fail],0
    je .go
    mov rax,-1
    ret
.go:
    mov rax,[rcx+NS_SNP_MODE]
    mov dword [rax],2
    jmp ok
shutdown:
    mov rax,[rcx+NS_SNP_MODE]
    mov dword [rax],1
    jmp ok
stop:
    inc byte [stops]
    mov rax,[rcx+NS_SNP_MODE]
    mov dword [rax],0
ok:
    xor eax,eax
    ret
net_dhcp_acquire:
    inc byte [leases]
    mov dword [dhcp_discover_count],1
    mov dword [dhcp_ack_count],0
    cmp byte [lease],0
    je ok
    inc dword [dhcp_ack_count]
    mov dword [net_ip],0x0f02000a
    mov dword [net_mask],0x00ffffff
    mov eax,[gw]
    mov [net_gw],eax
    mov eax,[dns]
    mov [dns_server],eax
    mov byte [net_dhcp_ok],1
    mov eax,1
    ret

; Exercise actual IPv4 checksum, ARP learning, TCP receive and client hook.
deliver:
    mov [ip+12],edi
    mov word [ip+10],0
    lea rdi,[ip]
    mov esi,20
    call net_cksum
    mov [ip+10],ax
    lea rdi,[ether]
    lea rsi,[ip]
    mov edx,40
    jmp net_ipv4_rx
tcpc_rx:
    inc byte [received]
    ret
net_udp_rx:
    ud2

section .data
%include "drivers/net_snp/snp_data.inc"
ETHERNET_DATA
WM_NETWORK_DATA
k_eth_bcast: times 6 db 0xff
%macro slot 3
    times %2-($-%1) db 0
    dq %3
%endmacro
services:
    slot services,NS_BS_FREE_POOL,ok
    slot services,NS_BS_HANDLE_PROTOCOL,protocol
    slot services,NS_BS_LOCATE_DEVICE_PATH,locate_path
    slot services,NS_BS_STALL,ok
    slot services,NS_BS_CONNECT_CONTROLLER,ok
    slot services,NS_BS_LOCATE_HANDLE_BUFFER,locate
pci: dq 0
    slot pci,NS_PCI_IO_PCI_READ,read_id
    slot pci,NS_PCI_IO_GET_LOCATION,ok
handles: dq realtek,intel
%macro nic 2
%1: dq %2
    slot %1,NS_SNP_START,start
    slot %1,NS_SNP_STOP,stop
    slot %1,NS_SNP_INITIALIZE,initialize
    slot %1,NS_SNP_SHUTDOWN,shutdown
    slot %1,NS_SNP_RECEIVE_FILTERS,ok
    slot %1,NS_SNP_GET_STATUS,ok
    slot %1,NS_SNP_MODE,%%mode
%%mode: times NS_MODE_MEDIA_PRESENT_SUPPORTED db 0
    db 1
%1 %+ _link: db 1
%endmacro
nic intel,0x15398086
nic realtek,0x812510ec
lease: db 1
gw: dd 0x0202000a
dns: dd 0x0302000a
tcpc_rip: dd 0x120200c0  ; 192.0.2.18
tcpc_rport: dw 80
ether: times 14 db 0
ip: db 0x45,0,0,40,0,0,0,0,64,6,0,0,0,0,0,0,10,0,2,15
    db 0,80,0x1f,0x90   ; dst 8080
    times 16 db 0
section .bss
%include "net/net_state.inc"
%include "drivers/net_snp/snp_state.inc"
ETHERNET_BSS
chat_temp: resb CHAT_TEMP
chat_decimal: resb 22
agent_input_buf: resb 128
wm_lan: resb 1
transcript: resb 8192
trace_used: resq 1
dns_server: resd 1
dns_secondary: resd 1
dns_manual: resd 1
dns_peer: resd 1
result: resd 1
m3b_net_up: resb 1
tcpc_state: resb 1
dns_waiting: resb 1
received: resb 1
starts: resb 1
stops: resb 1
leases: resb 1
init_fail: resb 1
"""


def test_ethernet():
    def source(path, pattern):
        return re.search(pattern, (ROOT / path).read_text(), re.M | re.S)[0]

    helpers = [
        source("x570e/tools.inc", r"^%macro chat_add .*?^%endmacro"),
        source("x570e/tools.inc", r"^chat_append:.*?^    ret"),
        source("x570e/tools.inc", r"^chat_uint:.*?^    jmp chat_append"),
        source("os/tiny_c.inc", r"^tc_streq:.*?^\.ne:.*?^    ret"),
        source("x570e/network.inc", r"^wm_port_command:.*?^\.other:.*?^    ret"),
        source("x570e/network.inc", r"^%macro WM_NETWORK_DATA .*?^%endmacro"),
        source("drivers/nvidia_gb20x/gb20x_m3_bmb.inc", r"^m3b_net_stop:.*?^    ret"),
        source("net/tcp_client.inc", r"^%macro TCPC_HOOK .*?^%endmacro"),
        source("net/tcp.inc", r"^net_tcp_rx:.*?^\.ret:\n    ret"),
    ]
    with tempfile.TemporaryDirectory() as tmp:
        src, obj, lib = (Path(tmp) / name for name in ("mock.asm", "mock.o", "mock.so"))
        src.write_text(HARNESS.replace("; HELPERS", "\n".join(helpers)))
        subprocess.run(["nasm", "-Werror", "-f", "elf64", src, "-o", obj], cwd=ROOT, check=True)
        subprocess.run(["ld", "-shared", "-Bsymbolic", "-z", "noexecstack", obj, "-o", lib], check=True)
        net = c.CDLL(str(lib))
        net.status.restype = c.c_void_p

        def byte(name):
            return c.c_uint8.in_dll(net, name)

        def word(name):
            return c.c_uint32.in_dll(net, name)

        def report(up, initialized=True, cmd=None):
            if cmd:
                (c.c_char * 128).in_dll(net, "agent_input_buf").value = cmd.encode()
                assert net.wm_port_command() == 1
                ptr = c.addressof(byte("chat_temp"))
            else:
                ptr = net.status()
            assert ptr == c.addressof(byte("chat_temp")) and word("result").value == up
            assert byte("net_dhcp_ok").value == up
            assert all(byte(key).value == initialized for key in
                       ("net_up", "m3b_net_up", "net_snp_ready"))
            if not up:
                assert not any(word(key).value for key in ("net_ip", "net_mask", "net_gw", "dns_server"))
            return " ".join(c.string_at(ptr).decode("ascii").split())

        online = report(1)
        assert "I211-AT" in online and "IPv4 10.0.2.15 Gateway 10.0.2.2 DNS 10.0.2.3" in online
        assert report(1) == online and byte("leases").value == byte("starts").value == 1
        net.deliver(0x120200c0)  # unsolicited
        byte("tcpc_state").value = 1
        net.deliver(0x130200c0)  # wrong peer
        assert byte("received").value == 0
        for _ in range(2):
            net.deliver(0x120200c0)  # same gateway ARP entry reused
        assert byte("received").value == 2
        byte("intel_link").value = 0
        byte("dns_waiting").value = 1
        byte("lease").value = 0
        assert "No Ethernet link" in report(0)
        assert not byte("tcpc_state").value and not byte("dns_waiting").value
        assert byte("starts").value == 1 and byte("stops").value == 0
        # A fresh valid ACK wins over a stale "down" indication.
        byte("lease").value = 1
        assert "despite" in report(1)
        assert "I211-AT" in report(1) and byte("leases").value == 3
        assert "RTL8125" in report(1, cmd="/net realtek")
        assert word("net_snp_preferred").value == 0x812510ec
        assert byte("starts").value == 2 and byte("stops").value == 1
        # Auto tries the down preferred I211 once then returns to Realtek.
        assert "RTL8125" in report(1, cmd="/net auto")
        assert word("net_snp_preferred").value == 0
        assert byte("starts").value == 4 and byte("stops").value == 3
        net.ethernet_stop()
        net.ethernet_stop()
        assert byte("stops").value == 4
        byte("realtek_link").value = 0
        byte("lease").value = 0
        assert "No Ethernet link" in report(0, cmd="/net intel")
        assert word("net_snp_preferred").value == 0x15398086
        byte("intel_link").value = 1
        failure = report(0)
        assert "No IPv4 lease" in failure and "No matching offer" in failure
        assert byte("starts").value == 5 and byte("stops").value == 4
        byte("lease").value = 1
        word("gw").value = 0
        assert "No default gateway" in report(0)
        word("gw").value = 0x0202000a
        word("dns").value = 0
        assert "DNS none" in report(1)
        assert "DNS none" in report(1, cmd="/net intel")
        assert byte("starts").value == 5 and byte("stops").value == 4
        log = (c.c_char * 8192).in_dll(net, "transcript").value
        assert b"Ethernet selected I211-AT (SNP) | SNP I211=1 RTL8125=1" in log
        assert b"Ethernet selected RTL8125 (SNP)" in log
        assert b"DHCP carrier=0->0" in log and b" ack=1 " in log and b" ack=0 " in log
        assert b"10.0.2." not in log
        net.ethernet_stop()
        word("intel").value = word("realtek").value = 0
        assert "no usable firmware SNP" in report(0, False, "/net realtek")
        assert "No usable UEFI Ethernet" in report(0, False, "/net auto")
        word("intel").value = 0x100e8086
        byte("init_fail").value = 1
        assert "No usable UEFI Ethernet" in report(0, False)
        assert byte("starts").value == byte("stops").value
        byte("init_fail").value = 0
        assert "e1000 " in report(1)
        net.ethernet_stop()
        assert byte("starts").value == byte("stops").value


if __name__ == "__main__":
    test_ethernet()
    print("PASS Ethernet startup, dual NIC, lease status, retry, shutdown and TCP peer filtering")
