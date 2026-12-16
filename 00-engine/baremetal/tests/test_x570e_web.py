"""Test desktop HTTP in memory using mock DNS and TCP, never a network."""
import ctypes as C
from pathlib import Path
import socket
import subprocess
import tempfile
import unittest

ROOT = Path(__file__).resolve().parents[1]
STUB = """
bits 64
default rel
global web_fetch, web_result, web_request, wire, wire_len, chunk, mode, queries
global server, addr, port, closes, request_len, opens, web_parse_ipv4
%define TCPC_EST 2
%define TCPC_PEER_FIN 3
section .text
%include "x570e/web.inc"
dns_resolve:
    inc dword [queries]
    mov eax,[addr]
    ret
tcpc_connect:
    mov [server],edi
    mov [port],esi
    mov [consumer],rdx
    inc dword [opens]
    mov dword [cursor],0
    xor eax,eax
    cmp dword [mode],1
    setne al
    ret
tcpc_send:
    mov [request_len],esi
    xor eax,eax
    cmp dword [mode],2
    setne al
    ret
tcpc_pump:
    mov eax,TCPC_EST
    cmp dword [mode],3
    je .ret
    mov eax,4
    cmp dword [mode],4
    je .ret
    mov edx,[cursor]
    mov esi,[wire_len]
    sub esi,edx
    mov eax,TCPC_PEER_FIN
    jz .ret
    cmp esi,[chunk]
    cmova esi,[chunk]
    add [cursor],esi
    lea rdi,[wire]
    add rdi,rdx
    call [consumer]
    mov eax,TCPC_EST
.ret:
    ret
tcpc_close:
    inc dword [closes]
    ret
net_now_ms:
    add dword [ticks],1
    mov eax,[ticks]
    ret
section .data
net_ip: db 42,43,44,45
net_mask: db 255,255,255,0
net_gw: db 42,43,44,1
WEB_DATA
section .bss
tcpc_place: resq 1
tcpc_skip: resq 1
consumer: resq 1
ticks: resd 1
mode: resd 1
cursor: resd 1
wire_len: resd 1
wire: resb 32768
chunk: resd 1
queries: resd 1
opens: resd 1
server: resd 1
addr: resd 1
port: resd 1
closes: resd 1
request_len: resd 1
WEB_BSS
"""


def ipv4(ip):
    return int.from_bytes(socket.inet_aton(ip), "little")


OK = b"HTTP/1.0 200 OK\r\nContent-Type: text/plain\r\n\r\nWelcome"


class Web(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        with tempfile.TemporaryDirectory() as tmp:
            src, obj, lib = [Path(tmp) / ("web." + ext) for ext in ("asm", "o", "so")]
            src.write_text(STUB)
            subprocess.run(["nasm", "-Werror", "-f", "elf64", src, "-o", obj], cwd=ROOT, check=True)
            subprocess.run(["ld", "-shared", "-Bsymbolic", "-z", "noexecstack", obj, "-o", lib], check=True)
            cls.asm = C.CDLL(str(lib))
            cls.asm.web_fetch.argtypes = [C.c_char_p]
            for name in "wire_len chunk queries opens addr server port closes mode request_len".split():
                setattr(cls, name, C.c_uint32.in_dll(cls.asm, name))
            cls.wire = (C.c_char * 32768).in_dll(cls.asm, "wire")
            cls.result = (C.c_char * 3000).in_dll(cls.asm, "web_result")
            cls.request = (C.c_char * 560).in_dll(cls.asm, "web_request")

    def fetch(self, url=b"http://Example.ORG", wire=OK, ip="93.184.216.34", mode=0, chunk=31, success=True):
        self.wire.raw = wire
        self.wire_len.value = len(wire)
        self.addr.value = ipv4(ip)
        self.mode.value = mode
        self.chunk.value = chunk
        self.queries.value = self.opens.value = self.closes.value = 0
        self.assertEqual(self.asm.web_fetch(url), int(success), (url, self.result.value))
        self.assertEqual(self.opens.value, self.closes.value)
        self.assertIn(b"\0", self.result.raw)
        self.assertTrue(self.result.value)
        return self.result.value

    def test_dns_literal(self):
        parse = self.asm.web_parse_ipv4
        parse.argtypes = [C.c_char_p]
        parse.restype = C.c_uint32
        for text in ("10.0.0.1", "192.168.100.254", "1.1.1.1"):
            self.assertEqual(parse(text.encode()), ipv4(text))
        for invalid in (b"", b"1.2.3", b"1.2.3.4.", b"1..3.4", b"001.2.3.4",
                        b"one.example", b"1.2.3.4:53", b"1.2.3.4.5", b"1.2.3.256",
                        b" 1.2.3.4", b"1.2.3.4 ", b"1.2.3.4/"):
            self.assertEqual(parse(invalid), 0, invalid)

    def test_request(self):
        self.assertIn(b"Welcome", self.fetch())
        self.assertEqual(self.queries.value, 1)
        self.assertEqual(self.server.value, self.addr.value)
        self.assertEqual(self.port.value, 80)
        self.assertTrue(self.request.value.startswith(b"GET / HTTP/1.0\r\nHost: example.org\r\n"))
        self.assertTrue(self.request.value.endswith(b"Connection: close\r\n\r\n"))
        self.assertEqual(self.request_len.value, len(self.request.value))
        self.fetch(b"http://8.8.4.4/Some_Name-1.2~", chunk=1)
        self.assertEqual(self.queries.value, 0)
        self.assertEqual(self.server.value, ipv4("8.8.4.4"))
        self.assertTrue(self.request.value.startswith(b"GET /Some_Name-1.2~ HTTP/1.0\r\nHost: 8.8.4.4\r\n"))
        self.fetch(b"http://a.b/" + b"x" * 389)
        self.assertLess(self.request_len.value, len(self.request))

    def test_bad_urls_do_not_send(self):
        for url in [b"", b"https://example.org/", b"http://user:pass@a.b", b"http://a.b/?secret",
                    b"http://a.b:80/", b"http://a.b/#foo", b"http://a.b/%0d", b"http://a.b//x",
                    b"http://a.b/d\r\nX: test", b"http://a.b/a b", b"http://a.b/a\\b",
                    b"http://localhost", b"http://a..b", b"http://a-.b", b"http://a.-b",
                    b"http://a.b/" + b"x" * 390, b"http://" + b"x" * 64 + b".org",
                    b"http://127.1", b"http://256.1.2.3", b"http://010.0.1.1", b"http://[::1]"]:
            with self.subTest(url=url):
                self.fetch(url, success=False)
                self.assertEqual((self.opens.value, self.queries.value), (0, 0))

    def test_local_and_reserved_addresses(self):
        for ip in ["0.0.0.0", "10.1.2.3", "100.64.0.1", "127.0.0.1", "169.254.169.254",
                   "172.31.0.1", "192.0.0.8", "192.0.2.1", "192.88.99.1", "192.168.1.1",
                   "198.19.1.5", "198.51.100.1", "203.0.113.1", "224.0.0.1", "255.255.255.255",
                   "42.43.44.77"]:
            with self.subTest(ip=ip):
                self.fetch(("http://" + ip).encode(), success=False)
                self.assertEqual(self.opens.value, 0)
                self.fetch(ip=ip, success=False)
                self.assertEqual(self.opens.value, 0)

    def test_response(self):
        header = b"HTTP/1.1 200 OK\r\ncOnTenT-TyPe:\tTEXT/HTML; charset=utf-8\r\n"
        body = b"<p>Text</p><p>only\x1b\x00!</p>"
        wire = header + b"Content-length: " + str(len(body)).encode() + b"\r\n\r\n" + body
        self.assertTrue(self.fetch(wire=wire, chunk=1).endswith(b"Text only !"))
        out = self.fetch(wire=OK + b"x" * 24000, chunk=1460)
        self.assertTrue(out.endswith(b"[truncated]"))
        self.assertLess(len(out), 3000)
        self.assertTrue(self.fetch(wire=OK.replace(b"text/plain", b"application/json")).endswith(b"Welcome"))

    def test_incomplete_and_unsupported(self):
        for mode in (1, 2, 3, 4):
            self.fetch(mode=mode, success=False)
        for wire in [b"", OK[:-1].split(b"\r\n\r\n")[0], OK.replace(b"200", b"302"),
                     OK.replace(b"plain", b"plainX"), OK.replace(b"text/plain", b"image/png"),
                     OK.replace(b"Type", b"Encoding"), OK.replace(b"Content-Type", b"Transfer-Encoding"),
                     OK.replace(b"Welcome", b""), OK.replace(b"Welcome", b"\r\n"),
                     OK.replace(b"\r\n\r\n", b"\r\nContent-Length: 8\r\n\r\n"),
                     OK.replace(b"\r\n\r\n", b"\r\nContent-Length: 6\r\n\r\n"),
                     OK.replace(b"\r\n\r\n", b"\r\nContent-Length: 7\r\nContent-Length: 7\r\n\r\n"),
                     OK.replace(b"\r\n\r\n", b"\r\nX: " + b"x"*4096 + b"\r\n\r\n")]:
            with self.subTest(wire=wire[:90]):
                self.fetch(wire=wire, success=False)


if __name__ == "__main__":
    unittest.main()
