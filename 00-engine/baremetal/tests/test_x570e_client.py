"""Boot the PRO Ethernet client in OVMF without a model, GPU or external network.

Pass --intel to also test the embedded Intel driver with the NIC ROM disabled.
"""
import argparse
import os
from pathlib import Path
import shutil
import socket
import struct
import subprocess
import tempfile
from time import monotonic


ROOT = Path(__file__).resolve().parents[1]
# Start at the same point as bm_engine_fetch, skipping all GPU and disk work.
# Port E9 captures the actual command output. F4 terminates this VM only.
PROBE = """
    mov rax,[image_handle]
    mov [net_snp_image],rax
    mov rax,[bs]
    mov [net_snp_bs],rax
    call net_calibrate_tsc
%ifdef X570E_INTEL
    cmp byte [eth_intel_started],0
    jne .driver_error
%endif
    call wm_ethernet_init
    mov ebx,eax
    mov rsi,rdi
    call .write
%ifdef PROBE_RETRY
    ; The fixture ignored the entire first transaction. A timeout must
    ; release the lease state without closing or resetting the adapter.
    test ebx,ebx
    jnz .retry_error
    cmp byte [net_dhcp_ok],0
    jne .retry_error
    cmp byte [net_up],1
    jne .retry_error
    cmp byte [m3b_net_up],1
    jne .retry_error
    cmp byte [net_snp_ready],1
    jne .retry_error
    mov r12,[net_snp]
    test r12,r12
    jz .retry_error
    mov rax,[net_snp_mode]
    cmp dword [rax],2                  ; EFI_SIMPLE_NETWORK_MODE.State = Initialized
    jne .retry_error
    cmp dword [dhcp_discover_count],2
    jb .retry_error
    mov eax,[net_ip]
    or eax,[net_gw]
    or eax,[dns_server]
    or eax,[dhcp_reply_count]
    or eax,[dhcp_request_count]
    or eax,[dhcp_tx_failed]
    jnz .retry_error
    mov r13,[net_tx_pkts]
    call wm_ethernet_init
    mov ebx,eax
    mov rsi,rdi
    call .write
    cmp byte [net_dhcp_ok],1
    jne .retry_error
    cmp [net_snp],r12
    jne .retry_error
    ; net_init would have reset the TX count. The retry adds DISCOVER,
    ; REQUEST and the gratuitous ARP to the first transaction's packets.
    add r13,3
    cmp [net_tx_pkts],r13
    jb .retry_error
    cmp dword [dhcp_offer_count],1
    jne .retry_error
    cmp dword [dhcp_ack_count],1
    jne .retry_error
    cmp dword [dhcp_tx_failed],0
    jne .retry_error
    jmp .retry_ok
.retry_error:
    mov eax,21
    out 0xf4,eax
    jmp $
.retry_ok:
%endif
%ifdef X570E_INTEL
    cmp byte [eth_intel_started],1
    jne .driver_error
    cmp qword [net_snp_ipxe],0
    je .driver_error
%endif
    test ebx,ebx
    jz .stop
    cmp dword [net_gw],0x0100070a    ; only our private socketpair fixture
    jne .stop
%ifdef PROBE_KEY
%ifdef PROBE_MANUAL
    ; A manual DNS address is local to this lease and causes no outbound
    ; query. Retain the DHCP configuration and reject invalid literals.
    mov r12,[net_tx_pkts]
    lea rsi,[.manual]
    call .configure
    cmp dword [dns_manual],0x350200c0
    jne .command_error
    lea rsi,[.auto]
    call .configure
    cmp dword [dns_manual],0
    jne .command_error
    lea rsi,[.invalid]
    call .configure
    cmp dword [dns_manual],0
    jne .command_error
    lea rsi,[.manual]
    call .configure
    cmp dword [dns_manual],0x350200c0
    jne .command_error
    cmp dword [dns_server],0x3501070a
    jne .command_error
    cmp r12,[net_tx_pkts]
    jne .command_error
    mov dword [chat_log_head],0
    mov dword [chat_log_count],0
    jmp .probe
.manual: db '/net dns 192.0.2.53',0
.auto: db '/net dns auto',0
.invalid: db '/net dns 127.0.0.1',0
.configure:
    lea rdi,[agent_input_buf]
.copy:
    lodsb
    stosb
    test al,al
    jnz .copy
    call wm_net_probe
    test eax,eax
    jz .command_error
    ret
.probe:
%endif
    ; Use a temporary Simple Text Input table. The command, confirmation
    ; prompt, key drain, network stack and chat log are production code.
    sub rsp,48
    mov rax,[con_in]
    mov [rsp+24],rax
    lea rax,[.read_key]
    mov [rsp+CON_IN_READ_KEY],rax
    mov dword [rsp+16],0
    mov [con_in],rsp
    mov rax,[net_tx_pkts]
    mov [rsp+32],rax
    lea rsi,[.cmd]
    lea rdi,[agent_input_buf]
    mov ecx,.cmd_end-.cmd
    rep movsb
    call wm_net_probe
    mov ebx,eax
    cmp dword [rsp+16],3
    jne .command_error
%if PROBE_KEY == 'n'
    ; The desktop already has its lease. A decline must send no packets.
    mov rax,[net_tx_pkts]
    cmp rax,[rsp+32]
    jne .command_error
    cmp byte [web_result],0
    jne .command_error
%endif
    mov rax,[rsp+24]
    mov [con_in],rax
    add rsp,48
    cmp byte [http_token],0
    jne .command_error
    mov ecx,[chat_log_count]
    test ecx,ecx
    jz .command_error
    cmp ecx,1024
    ja .command_error
    lea rsi,[chat_log_buf]
.chat:
    lodsw                             ; low byte is the glyph, high byte its tag
    out 0xe9,al
    loop .chat
    jmp .stop
.cmd: db '/net test',0
.cmd_end:
.read_key:
    ; EFIAPI RCX = This, RDX = key. A stale Y must never grant consent.
    inc dword [rcx+16]
    mov dword [rdx],'Y' << 16
    cmp dword [rcx+16],1
    je .key_ready
    mov rax,0x8000000000000006         ; EFI_NOT_READY, queue drained
    cmp dword [rcx+16],2
    je .key_return
    cmp dword [rcx+16],3
    jne .command_error
    mov dword [rdx],PROBE_KEY << 16
.key_ready:
    xor eax,eax
.key_return:
    ret
.command_error:
    mov eax,20
    out 0xf4,eax
    jmp $
%else
    lea rdi,[.url]
    call web_fetch
    lea rdi,[web_result]
    mov ebx,eax
    mov rsi,rdi
    call .write
    jmp .stop
.url: db 'http://example.com/',0
%endif
%ifdef X570E_INTEL
.driver_error:
    mov eax,19
    out 0xf4,eax
    jmp $
%endif
.write:
    lodsb
    test al,al
    jz .done
    out 0xe9,al
    jmp .write
.done:
    ret
.stop:
    call ethernet_stop
    call ethernet_stop
    mov eax,[net_ip]
    or eax,[net_mask]
    or eax,[net_gw]
    or eax,[dns_server]
    or eax,[dns_secondary]
    or eax,[dns_manual]
    or eax,[dns_peer]
    or al,[net_up]
    or al,[net_dhcp_ok]
    or al,[m3b_net_up]
    or al,[net_snp_ready]
    or al,[wm_lan]
    or al,[dns_waiting]
    or al,[tcpc_state]
    or al,[dhcp_state]
    jz .clean
    mov ebx,2
.clean:
    lea eax,[rbx+16]
    out 0xf4,eax
    jmp $
"""


def build(tmp, intel=False, probe_key=None, manual=False, retry=False):
    boot = tmp / "esp/EFI/BOOT"
    boot.mkdir(parents=True)
    src = (ROOT / "drivers/nvidia_gb20x/bmb.asm").read_text()
    anchor = "    mov [bs],rax\n"
    assert src.count(anchor) == 1
    test = tmp / "client.asm"
    test.write_text(src.replace(anchor, anchor + PROBE))
    flags = ["-DX570E_INTEL"] if intel else []
    if probe_key:
        flags.append(f"-DPROBE_KEY={ord(probe_key)}")
    if manual:
        flags.append("-DPROBE_MANUAL")
    if retry:
        flags.append("-DPROBE_RETRY")
    subprocess.run(["nasm", "-Werror", "-f", "bin", "-Ibuild/bmb-fw-610/", "-Ibuild/x570e/",
                    "-I../kernels/sm86/dense/", "-DBMB_STEP=9", "-DBMB_FW=610", "-DBMB_ENGINE",
                    "-DBM_M5", "-DX570E", "-DX570E_DIRECT", "-DX570E_OS", *flags,
                    test, "-o", boot / "BOOTX64.EFI"],
                   cwd=ROOT, check=True)
    if intel:
        driver = (ROOT / "build/x570e/intel.efidrv").read_bytes()
        assert driver and (boot / "BOOTX64.EFI").read_bytes().count(driver) == 1


# The "Internet" is a local AF_UNIX socketpair with no IP sockets or
# forwarding. QEMU carries Ethernet frames prefixed by a four-byte length.
MAC = bytes.fromhex("020000000001")
ROUTER = socket.inet_aton("10.7.0.1")
# The DHCP exchange can populate the guest's ARP cache. Use a separate
# lease server so reaching the DNS server and gateway always needs ARP.
DHCP_MAC = bytes.fromhex("020000000002")
DHCP = socket.inet_aton("10.7.0.2")
CLIENT = socket.inet_aton("10.7.0.12")
ANSWER = socket.inet_aton("93.184.216.34")
# A /23 OFFER puts PRIMARY on-link despite its different third octet.
# BACKUP is reached through the router, still inside the socketpair.
PRIMARY = socket.inet_aton("10.7.1.53")
PRIMARY_MAC = bytes.fromhex("020000000053")
BACKUP = socket.inet_aton("192.0.2.53")


def checksum(data):
    data += b"\0" * (len(data) % 2)
    total = sum(struct.unpack(f"!{len(data)//2}H", data))
    while total > 0xffff:
        total = (total >> 16) + (total & 0xffff)
    return struct.pack("!H", total ^ 0xffff)


def ipv4_frame(guest, source_mac, sender, proto, segment, destination=CLIENT):
    pseudo = sender + destination + struct.pack("!BBH", 0, proto, len(segment))
    offset = 6 if proto == 17 else 16
    value = checksum(pseudo + segment)
    if proto == 17 and value == b"\0\0":
        value = b"\xff\xff"
    segment = segment[:offset] + value + segment[offset + 2:]
    ip = struct.pack("!BBHHHBBH", 0x45, 0, 20 + len(segment), 1, 0, 64, proto, 0) + sender + destination
    return guest + source_mac + b"\x08\0" + ip[:10] + checksum(ip) + ip[12:] + segment


def unrelated_discover():
    # A different device joins the LAN. Its 0.0.0.0 broadcast must never
    # teach our guest to send off-subnet traffic to that device's MAC.
    mac = bytes.fromhex("020000000099")
    body = bytearray(300)
    body[:8] = bytes.fromhex("0101060011223344")
    body[10:12] = b"\x80\0"
    body[28:34] = mac
    body[236:244] = bytes.fromhex("63825363350101ff")
    segment = struct.pack("!HHHH", 68, 67, 8 + len(body), 0) + body
    return ipv4_frame(b"\xff" * 6, mac, bytes(4), 17, segment, b"\xff" * 4)


def reply(frame, seen, primary_failure=None, retry_ids=None):
    guest = frame[6:12]
    if frame[12:14] == b"\x08\x06":  # ARP
        if frame[20:22] == b"\0\1" and frame[38:42] == ROUTER:
            seen.add("arp")
            return guest + MAC + frame[12:20] + b"\0\2" + MAC + ROUTER + guest + CLIENT
        if primary_failure and frame[20:22] == b"\0\1" and frame[38:42] == PRIMARY:
            seen.add("primary arp")
            return guest + PRIMARY_MAC + frame[12:20] + b"\0\2" + PRIMARY_MAC + PRIMARY + guest + CLIENT
        return
    if frame[12:14] != b"\x08\0":
        return
    proto = frame[23]
    packet = frame[34:14 + int.from_bytes(frame[16:18], "big")]
    src, dst = struct.unpack_from("!HH", packet)
    if proto in (6, 17) and dst in (67, 53, 80):
        assert checksum(frame[14:34]) == b"\0\0", "IPv4 checksum"
        pseudo = frame[26:34] + struct.pack("!BBH", 0, proto, len(packet))
        assert checksum(pseudo + packet) == b"\0\0", f"Checksum to port {dst}"
    sender = ROUTER
    source_mac = MAC
    if proto == 17:
        body = packet[8:]
        if (src, dst) == (68, 67) and b"llm-asm" in body:
            # Echo the transaction ID, hardware address and magic cookie.
            sender = DHCP
            source_mac = DHCP_MAC
            kind = body[242]
            assert kind in (1, 3)
            if retry_ids is not None:
                # Use the XID rather than host wall time to distinguish a
                # nine-second guest timeout from a DISCOVER retransmission.
                xid = body[4:8]
                if not retry_ids or xid != retry_ids[-1]:
                    assert kind == 1 and len(retry_ids) < 2
                    assert body[8:12] == b"\0\0\x80\0", "expected initial broadcast, secs=0"
                    retry_ids.append(xid)
                if len(retry_ids) == 1:
                    assert kind == 1
                    if body[8:10] != b"\0\0":
                        seen.add("unanswered retry")
                    return
                seen.add("fresh lease")
            seen.add("discover" if kind == 1 else "request")
            mask = b"\x01\x04\xff\xff\xff\0"
            servers = ROUTER
            if primary_failure:
                # The ACK omits option 1. Retain the OFFER's /23 mask.
                mask = b"\x01\x04\xff\xff\xfe\0" if kind == 1 else b""
                servers = PRIMARY if primary_failure == "manual" else PRIMARY + BACKUP
            options = (bytes([53, 1, 2 if kind == 1 else 5, 54, 4]) + DHCP +
                       mask + b"\x03\x04" + ROUTER + bytes([6, len(servers)]) + servers +
                       b"\x33\x04\0\0\x0e\x10\xff")
            answer = (b"\2" + body[1:16] + CLIENT + DHCP + body[24:240] + options).ljust(300, b"\0")
        elif dst == 53:
            assert body[12:] == b"\7example\3com\0\0\1\0\1"
            sender = frame[30:34]
            if primary_failure and sender == PRIMARY:
                assert "primary arp" in seen and frame[:6] == PRIMARY_MAC, "lost the OFFER subnet mask"
                seen.add("primary query")
                if primary_failure == "silent":
                    if "broadcast" not in seen:
                        seen.add("broadcast")
                        return unrelated_discover()
                    return
                assert primary_failure == "servfail"
                source_mac = PRIMARY_MAC
                answer = body[:2] + bytes.fromhex("81820001000000000000") + body[12:]
            else:
                assert sender == (BACKUP if primary_failure else ROUTER), socket.inet_ntoa(sender)
                if primary_failure:
                    if primary_failure == "manual":
                        assert "primary query" not in seen
                    else:
                        assert "primary query" in seen, "skipped the first DHCP resolver"
                    assert "arp" in seen and frame[:6] == MAC, "incorrect gateway MAC for the second resolver"
                seen.add("dns")
                answer = (body[:2] + bytes.fromhex("81800001000100000000") + body[12:] +
                          bytes.fromhex("c00c000100010000003c0004") + ANSWER)
        else:
            return
        segment = struct.pack("!HHHH", dst, src, 8 + len(answer), 0) + answer
        if retry_ids is not None and dst == 67 and body[10] & 0x80:
            return ipv4_frame(b"\xff" * 6, source_mac, sender, proto, segment, b"\xff" * 4)
    elif proto == 6 and dst == 80:
        assert frame[30:34] == ANSWER and frame[:6] == MAC
        sender = ANSWER
        seq, ack = struct.unpack_from("!II", packet, 4)
        request = packet[(packet[12] >> 4) * 4:]
        if packet[13] & 2:
            seen.add("syn")
            flags, server_seq, advance, body = 0x12, 500, 1, b""
        elif request:
            assert ack == 501 and request.startswith(b"GET / HTTP/1.0\r\nHost: example.com\r\n")
            assert request.endswith(b"\r\n\r\n")
            seen.add("get")
            flags, server_seq, advance = 0x19, ack, len(request)
            body = b"HTTP/1.0 200 OK\r\nContent-Type: text/html\r\n\r\n<p>Test <b>page</b></p>"
        else:
            return
        segment = struct.pack("!HHIIBBHHH", 80, src, server_seq, (seq + advance) & 0xffffffff,
                              0x50, flags, 4096, 0, 0) + body
    else:
        return
    return ipv4_frame(guest, source_mac, sender, proto, segment)


def serve(host, primary_failure=None, retry=False):
    seen = set()
    retry_ids = [] if retry else None
    deadline = monotonic() + 40
    with host.makefile("rb") as stream:
        while True:
            host.settimeout(max(0.1, deadline - monotonic()))
            header = stream.read(4)
            if not header:
                return seen
            size, = struct.unpack("!I", header)
            assert 14 <= size <= 2048
            answer = reply(stream.read(size), seen, primary_failure, retry_ids)
            if answer:
                host.sendall(struct.pack("!I", len(answer)) + answer)


def boot(tmp, net, pair=None, decline=False, primary_failure=None, retry=False):
    suffix = "_4M.fd" if Path("/usr/share/OVMF/OVMF_CODE_4M.fd").exists() else ".fd"
    code = os.getenv("OVMF_CODE", "/usr/share/OVMF/OVMF_CODE" + suffix)
    variables = os.getenv("OVMF_VARS", "/usr/share/OVMF/OVMF_VARS" + suffix)
    nvram = shutil.copyfile(variables, tmp / "vars.fd")
    args = ["qemu-system-x86_64", "-machine", "q35,accel=tcg", "-cpu", "max", "-m", "1024",
            "-display", "none", "-serial", "none", "-monitor", "none", "-no-reboot",
            "-debugcon", "stdio", "-device", "isa-debug-exit,iobase=0xf4,iosize=4",
            "-drive", f"if=pflash,unit=0,format=raw,readonly=on,file={code}",
            "-drive", f"if=pflash,unit=1,format=raw,file={nvram}",
            "-drive", f"format=raw,snapshot=on,file=fat:ro:{tmp}/esp", *net]
    fds = [pair[1].fileno()] if pair else []
    with subprocess.Popen(args, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          text=True, pass_fds=fds) as proc:
        try:
            if pair:
                pair[1].close()
                seen = serve(pair[0], primary_failure, retry)
            output, errors = proc.communicate(timeout=40)
        finally:
            if proc.poll() is None:
                proc.kill()
    print(output, flush=True)
    # isa-debug-exit encodes the guest's status as (value << 1) | 1.
    assert proc.returncode == (35 if pair else 33), (proc.returncode, output, errors)
    if pair:
        expected = {"discover", "request"}
        if retry:
            expected.update(("unanswered retry", "fresh lease"))
        if not decline:
            expected.update(("arp", "dns", "syn", "get"))
        if primary_failure and primary_failure != "manual":
            expected.update(("primary arp", "primary query"))
            if primary_failure == "silent":
                expected.add("broadcast")
        assert seen == expected, seen
    return output


def fetch_page(tmp, intel=False, probe_key=None, primary_failure=None, retry=False):
    nic = "e1000,netdev=n" + (",romfile=" if intel else "")
    host, guest = socket.socketpair()
    with host, guest:
        page = boot(tmp, ["-netdev", f"socket,id=n,fd={guest.fileno()}",
                          "-device", nic], (host, guest), decline=probe_key == "n",
                    primary_failure=primary_failure, retry=retry)
    assert "DHCP on e1000 (SNP)" in page and "IPv4     10.7.0.12" in page
    if retry:
        assert 0 <= page.find("No IPv4 lease") < page.index("DHCP on e1000 (SNP)"), page
    dns = "10.7.1.53" if primary_failure else "10.7.0.1"
    assert "Gateway  10.7.0.1" in page and f"DNS      {dns}" in page
    if probe_key:
        assert page.count("Send unencrypted HTTP GET to http://example.com/") == 1, page
        assert "Y to allow, any other key to cancel." in page, page
        assert "Test page" not in page, page  # the diagnostic reports only status
        result = "Action declined." if probe_key == "n" else "Public HTTP check returned 200 from example.com."
        assert page.endswith(result + "\n"), page
    else:
        assert "HTTP 200" in page and page.endswith("example.com\nTest page")
    if intel:
        assert "Embedded Intel driver started.\n" in page


def test_client(intel=False):
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)
        build(tmp)
        fetch_page(tmp)
        restricted = boot(tmp, ["-netdev", "user,id=n,restrict=on", "-device", "e1000,netdev=n"])
        assert "IPv4     10.0.2.15" in restricted and "No default gateway" in restricted
        assert "No usable UEFI Ethernet" in boot(tmp, ["-nic", "none"])
        # A one-port hub has carrier but no DHCP server or uplink.
        silent = boot(tmp, ["-netdev", "hubport,id=n,hubid=1", "-device", "e1000,netdev=n"])
        assert "No IPv4 lease" in silent and "192.168.1.250" not in silent
        if intel:
            # Establish that firmware alone cannot supply SNP on this card.
            control = boot(tmp, ["-netdev", "hubport,id=n,hubid=1", "-device", "e1000,netdev=n,romfile="])
            assert "No usable UEFI Ethernet" in control, control
            build(tmp / "intel", intel=True)
            fetch_page(tmp / "intel", intel=True)
        for key in ("n", "Y"):
            case = tmp / f"probe-{key}"
            build(case, intel=intel, probe_key=key)
            fetch_page(case, intel=intel, probe_key=key)
        for failure in ("silent", "servfail"):
            fetch_page(tmp / "probe-Y", intel=intel, probe_key="Y", primary_failure=failure)
        build(tmp / "manual", intel=intel, probe_key="Y", manual=True)
        fetch_page(tmp / "manual", intel=intel, probe_key="Y", primary_failure="manual")
        build(tmp / "retry", intel=intel, probe_key="Y", retry=True)
        fetch_page(tmp / "retry", intel=intel, probe_key="Y", retry=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--intel", action="store_true", help="also require the embedded Intel iPXE fallback")
    test_client(parser.parse_args().intel)
    print("X570-E isolated Ethernet client tests passed")
