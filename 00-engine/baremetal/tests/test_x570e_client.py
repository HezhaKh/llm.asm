"""Boot the PRO Ethernet client in OVMF without a model, GPU or external network."""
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
    call act_network
    mov ebx,eax
    mov rsi,rdi
    call .write
    test ebx,ebx
    jz .stop
    cmp dword [net_gw],0x0100070a    ; only our private socketpair fixture
    jne .stop
    lea rdi,[.url]
    call act_fetch
    mov ebx,eax
    mov rsi,rdi
    call .write
    jmp .stop
.url: db 'http://example.com/',0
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
    or al,[net_up]
    or al,[net_dhcp_ok]
    or al,[m3b_net_up]
    or al,[net_snp_ready]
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


def build(tmp):
    boot = tmp / "esp/EFI/BOOT"
    boot.mkdir(parents=True)
    src = (ROOT / "drivers/nvidia_gb20x/bmb.asm").read_text()
    anchor = "    mov [bs],rax\n"
    assert src.count(anchor) == 1
    test = tmp / "client.asm"
    test.write_text(src.replace(anchor, anchor + PROBE))
    subprocess.run(["nasm", "-Werror", "-f", "bin", "-Ibuild/bmb-fw-610/", "-Ibuild/x570e/",
                    "-I../kernels/sm86/dense/", "-DBMB_STEP=9", "-DBMB_FW=610", "-DBMB_ENGINE",
                    "-DBM_M5", "-DX570E", "-DX570E_DIRECT", test, "-o", boot / "BOOTX64.EFI"],
                   cwd=ROOT, check=True)


# The "Internet" is a local AF_UNIX socketpair with no IP sockets or
# forwarding. QEMU carries Ethernet frames prefixed by a four-byte length.
MAC = bytes.fromhex("020000000001")
ROUTER = socket.inet_aton("10.7.0.1")
CLIENT = socket.inet_aton("10.7.0.12")
ANSWER = socket.inet_aton("93.184.216.34")


def checksum(data):
    data += b"\0" * (len(data) % 2)
    total = sum(struct.unpack(f"!{len(data)//2}H", data))
    while total > 0xffff:
        total = (total >> 16) + (total & 0xffff)
    return struct.pack("!H", total ^ 0xffff)


def reply(frame, seen):
    guest = frame[6:12]
    if frame[12:14] == b"\x08\x06":  # ARP
        if frame[20:22] == b"\0\1" and frame[38:42] == ROUTER:
            seen.add("arp")
            return guest + MAC + frame[12:20] + b"\0\2" + MAC + ROUTER + guest + CLIENT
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
    if proto == 17:
        body = packet[8:]
        if (src, dst) == (68, 67) and b"llm-asm" in body:
            # Echo the transaction ID, hardware address and magic cookie.
            kind = body[242]
            assert kind in (1, 3)
            seen.add("discover" if kind == 1 else "request")
            options = (bytes([53, 1, 2 if kind == 1 else 5, 54, 4]) + ROUTER +
                       b"\x01\x04\xff\xff\xff\0\x03\x04" + ROUTER + b"\x06\x04" + ROUTER +
                       b"\x33\x04\0\0\x0e\x10\xff")
            answer = (b"\2" + body[1:16] + CLIENT + ROUTER + body[24:240] + options).ljust(300, b"\0")
        elif dst == 53:
            assert frame[30:34] == ROUTER and body[12:] == b"\7example\3com\0\0\1\0\1"
            seen.add("dns")
            answer = (body[:2] + bytes.fromhex("81800001000100000000") + body[12:] +
                      bytes.fromhex("c00c000100010000003c0004") + ANSWER)
        else:
            return
        segment = struct.pack("!HHHH", dst, src, 8 + len(answer), 0) + answer
        offset = 6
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
        offset = 16
    else:
        return
    pseudo = sender + CLIENT + struct.pack("!BBH", 0, proto, len(segment))
    segment = segment[:offset] + checksum(pseudo + segment) + segment[offset + 2:]
    ip = struct.pack("!BBHHHBBH", 0x45, 0, 20 + len(segment), 1, 0, 64, proto, 0) + sender + CLIENT
    return guest + MAC + b"\x08\0" + ip[:10] + checksum(ip) + ip[12:] + segment


def serve(host):
    seen = set()
    deadline = monotonic() + 40
    with host.makefile("rb") as stream:
        while True:
            host.settimeout(max(0.1, deadline - monotonic()))
            header = stream.read(4)
            if not header:
                return seen
            size, = struct.unpack("!I", header)
            assert 14 <= size <= 2048
            answer = reply(stream.read(size), seen)
            if answer:
                host.sendall(struct.pack("!I", len(answer)) + answer)


def boot(tmp, net, pair=None):
    code = os.getenv("OVMF_CODE", "/usr/share/OVMF/OVMF_CODE_4M.fd")
    variables = os.getenv("OVMF_VARS", "/usr/share/OVMF/OVMF_VARS_4M.fd")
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
                seen = serve(pair[0])
            output, errors = proc.communicate(timeout=40)
        finally:
            if proc.poll() is None:
                proc.kill()
    print(output, flush=True)
    # isa-debug-exit encodes the guest's status as (value << 1) | 1.
    assert proc.returncode == (35 if pair else 33), (proc.returncode, output, errors)
    if pair:
        assert seen == {"discover", "request", "arp", "dns", "syn", "get"}, seen
    return output


def test_client():
    with tempfile.TemporaryDirectory() as work:
        tmp = Path(work)
        build(tmp)
        host, guest = socket.socketpair()
        with host, guest:
            page = boot(tmp, ["-netdev", f"socket,id=n,fd={guest.fileno()}",
                              "-device", "e1000,netdev=n"], (host, guest))
            assert "DHCP on e1000 (SNP)" in page and "IPv4     10.7.0.12" in page
            assert "Gateway  10.7.0.1" in page and "DNS      10.7.0.1" in page
            assert "HTTP 200" in page and page.endswith("example.com\nTest page")
        restricted = boot(tmp, ["-netdev", "user,id=n,restrict=on", "-device", "e1000,netdev=n"])
        assert "IPv4     10.0.2.15" in restricted and "No default gateway" in restricted
        assert "No usable UEFI Ethernet" in boot(tmp, ["-nic", "none"])
        # A one-port hub has carrier but no DHCP server or uplink.
        silent = boot(tmp, ["-netdev", "hubport,id=n,hubid=1", "-device", "e1000,netdev=n"])
        assert "No IPv4 lease" in silent and "192.168.1.250" not in silent


if __name__ == "__main__":
    test_client()
    print("X570-E isolated Ethernet client tests passed")
