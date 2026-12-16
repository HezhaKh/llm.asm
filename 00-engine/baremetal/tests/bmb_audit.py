"""Binary audit of a BM-B image (09-bmb-design 2.3), extending the BM-A nvprobe audit.

usage: bmb_audit.py STEP EFI [--fw 610|570] [--probe] [--engine MANIFEST_DIR]
       [--x570e [--direct --os [--intel [--intel-sha256 SHA256]]]] [--blob BIN ELF ENTRY_SYM]

Re-assembles the image with a NASM symbol map (same bytes, checked), then
disassembles .text with two disassemblers and checks:
  - no port I/O and no privileged instructions;
  - the only indirect call is efi_call's `call rax`, and there are no indirect jumps;
  - every efi_call site, by object and slot, against the per-object allow-list
    (PciIo Mem.Write only inside gpu_wr32 and only from S4; no Pci.Write, Io.*,
    CopyMem, SetBarAttributes; Attributes only in bm_save (Get), bm_enable
    (Enable BUS_MASTER), bm_restore (Disable BUS_MASTER); firmware and model
    files opened read-only; no ExitBootServices; RuntimeServices only ResetSystem,
    only from S4);
  - --x570e with --engine only: the separate diagnostic handle opens the
    existing PRO5000.LOG at the boot volume root, seeks to EOF and writes
    from the trace buffer. Display discovery resolves the GOP path to its
    PCI parent. Display discovery and device inventory each read only the
    first three configuration dwords through their own PCI handles. USB
    inventory uses only the device descriptor getter.
    The file browser uses the Simple File System protocol and read-only
    files. A separate save handle can create a new TXT document in the
    boot USB root. Tiny C dispatches only through its bounded, fixed opcode table.
  - every gpu_wr32 call site with its offset and value against this step's
    allow-list, and the allow-list table bytes against the step inventory and
    the design 2.2 deny ranges;
  - the sysmem flush entries (W10 HI 0x8A1D5C, W11 LO 0x8A1D58, S4+) carry no
    fixed value: gpu_wr32 must compare them against the D11 device address
    (buf_dev + 8*D11), and only flush_program may write them, with a computed
    (never a constant) value;
  - no test seam (SIM banner, edu id, DUMP strings) in the image;
  - protocol GUIDs present and absent;
  - --probe (BMB_PROBE=1 S6 or S7 image), against the plain image of the same
    step re-assembled from the same source: the same gpu_rd32 and gpu_wr32
    call sites (function, offset, value) and PciIo call sites, so no new GPU
    access; init_fail_report without dump_gsp_state; probe_* functions call no
    GPU path and no firmware service but SetWatchdogTimer; ConOut only in
    entry, status, cls, puts and puts16, and status, cls, puts, puts16 and hold
    start with the quiet test (S7: x0 too, sending a silent X2 to x1); no 120 s
    watchdog re-arm from any function that runs after the marker; watchdog at
    the marker and at the exit screen (S6 240 s and outcome + 100 s, S7 180 s
    and outcome + 160 s); S7: the B10 polls count turns (probe_chk,
    probe_tick); the code key in the image. Without --probe: no probe code in
    the image.
  - --engine (S9 + M3, bmb.asm -DBMB_ENGINE, drivers/nvidia_gb20x/gb20x_m3_bmb.inc):
    re-assembled with the M3 manifest; the plain S9 image of the same source is
    the reference. Each exception the engine needs is pinned to one function:
    CR4 |= OSFXSR|OSXMMEXCPT|OSXSAVE and XCR0 |= 7 in eh_cpu_avx; indirect calls
    in net_snp_efi (the SNP driver gateway), eh_guard, the TCP client's
    consumer pointers and http_handle_chat's engine pointer; indirect jumps in
    m3_enter (blob entry) and m3_gen (blob generate); AllocatePages/FreePages in
    load_one and the M3 blob loader; firmware through net_snp_efi only from
    net_snp_* (no external driver loading or DisconnectController in --direct
    images). --intel permits a single embedded EFI driver loaded from memory.
    --intel-sha256 additionally pins a reproducible release driver's digest.
    --os checks the eight model operations and the agent's output callbacks.
    Beyond the plain image: gpu_rd32/gpu_wr32 sites and PciIo Mem.Read/Write sites
    unchanged; m2_submit gains only eh_submit; fb_page gains only eh_fb_page;
    the embedded blob equals build/m3blob/m3_blob.bin and its code has no
    syscall, int, port I/O or privileged instruction.
  - plain S7 (the RAM log image, BMB_LOG): the marker and code key in the
    image; status, cls, puts, puts16, hold and x0 start with the quiet test,
    x0 sends a silent X2 to x1 and x1 calls log_exit; in run every way out of
    b8_init_done reaches b10_unload and bm_off (no jump to x0/x1 between them);
    B8 and B10 poll through probe_chk/probe_tick; no 120 s watchdog re-arm
    after the marker; the log and shared probe functions call no GPU path and
    no firmware service but SetWatchdogTimer (probe_watchdog) and ConIn
    ReadKey (log_wait, log_exit); watchdog 180 s at the marker and outcome +
    160 s at the replay; ConOut only in entry, status, cls, puts and puts16;
    no probe-only function in the image.
Prints every finding; exit status 0 only if all checks pass.
"""
import hashlib
import re
import struct
import subprocess
import sys
import tempfile
from bisect import bisect_right
from collections import Counter
from pathlib import Path

BASE = 0x180000000
step = int(sys.argv[1])
efi = Path(sys.argv[2])
fw = sys.argv[sys.argv.index("--fw") + 1] if "--fw" in sys.argv else re.search(r"bmb-(\d+)-", str(efi))[1]
probe = "--probe" in sys.argv
x570e = "--x570e" in sys.argv
profile = ["-DX570E"] if x570e else []
direct = x570e and "--direct" in sys.argv
os_session = "--os" in sys.argv
intel = "--intel" in sys.argv
intel_sha = None
if "--intel-sha256" in sys.argv:
    idx = sys.argv.index("--intel-sha256") + 1
    if not intel or idx >= len(sys.argv) or not re.fullmatch(r"[a-fA-F0-9]{64}", sys.argv[idx]):
        sys.exit("--intel-sha256 requires --intel and a 64-digit hexadecimal SHA256")
    intel_sha = sys.argv[idx].lower()
if (os_session or intel) and not (direct and "--engine" in sys.argv and step == 9):
    sys.exit("--os and --intel require the X570-E S9 engine with --direct")
if direct:
    profile.append("-DX570E_DIRECT")
# --engine DIR: an M3/M5 image (bmb.asm -DBMB_ENGINE, gb20x_m3_bmb.inc); DIR holds
# its manifest (make m3hw: build/bmload-m3hw; make m5hw: build/bmload-m5hw).
# --blob BIN ELF ENTRY_SYM: override embedded engine blob (defaults to M3's dense blob).
if "--blob" in sys.argv:
    bi = sys.argv.index("--blob")
    blob_bin, blob_elf, blob_entry = sys.argv[bi + 1], sys.argv[bi + 2], sys.argv[bi + 3]
else:
    blob_bin, blob_elf, blob_entry = "build/m3blob/m3_blob.bin", "build/m3blob/m3_blob.elf", "bm_dense_entry"
m5_def = ["-DBM_M5"] if blob_entry == "bm_qwen35_entry" else []
serve_s = [f"-DM3_SERVE_S={sys.argv[sys.argv.index('--serve-s') + 1]}"] if "--serve-s" in sys.argv else []
engine = ["-DBMB_ENGINE", *m5_def, f"-I{Path(sys.argv[sys.argv.index('--engine') + 1]).resolve()}/", *serve_s] if "--engine" in sys.argv else []
if x570e and engine and not (os_session and m5_def):
    sys.exit("The X570-E engine requires --direct --os and the BM_M5 blob")
if os_session:
    engine.append("-DX570E_OS")
if intel:
    engine.append("-DX570E_INTEL")
root = Path(__file__).resolve().parent.parent
fails = []


def check(ok, what):
    print(("PASS " if ok else "FAIL ") + what)
    if not ok:
        fails.append(what)


img = efi.read_bytes()
print(f"$ shasum -a 256 {efi}\n{hashlib.sha256(img).hexdigest()}  {efi}  ({len(img)} bytes)")
for extra in ("bmb.iso", "bmb.img"):
    p = efi.parent / extra
    if p.exists():
        h = hashlib.sha256(p.read_bytes()).hexdigest()
        print(f"{h}  {p}  ({p.stat().st_size} bytes)")
print("$ nasm -v\n" + subprocess.run(["nasm", "-v"], capture_output=True, text=True).stdout.strip())

def assemble(tmp, defs):
    """Assemble bmb.asm with a symbol map: (image bytes or None, {symbol: address})."""
    out, mapf = Path(tmp) / "m.efi", Path(tmp) / "m.map"
    r = subprocess.run(["nasm", "-Werror", f"-Ibuild/bmb-fw-{fw}/", f"-DBMB_STEP={step}",
                        f"-DBMB_FW={fw}", *profile, *engine, *defs, f"-DBMB_MAP={mapf}", "-f", "bin",
                        "drivers/nvidia_gb20x/bmb.asm", "-o", str(out)], cwd=root, capture_output=True, text=True)
    if r.returncode:
        return None, {}
    sym = {}
    for line in mapf.read_text().split("-- Symbols")[1].splitlines():
        m = re.fullmatch(r"\s*([0-9A-F]+)\s+([0-9A-F]+)\s+(\S+)", line)
        if m:
            sym[m[3]] = BASE + int(m[1], 16)
    return out.read_bytes(), sym


def make_func_of(addr):
    funcs = sorted((v, k) for k, v in addr.items() if "." not in k and addr["efi_call"] <= v < addr["reloc_page"])
    starts = [v for v, k in funcs]

    def func_of(a):
        i = bisect_right(starts, a)
        return funcs[i - 1][1] if i else None
    return func_of


with tempfile.TemporaryDirectory() as tmp:
    mapped, addr = assemble(tmp, ["-DBMB_PROBE=1"] if probe else [])
    check(mapped == img, f"image re-assembles byte-identical from source at BMB_STEP={step} BMB_FW={fw}"
          + (" X570E" if x570e else "") + (" BMB_PROBE=1" if probe else "") + " (no test seams)")
    if probe:
        plain_img, plain_addr = assemble(tmp, [])
    if engine:
        eng_flags, engine[:] = engine[:], []
        plain_img, plain_addr = assemble(tmp, [])   # the plain S9 image, same source
        engine[:] = eng_flags
        check(plain_img is not None, "plain S9 image re-assembles from the same source (engine reference)")
func_of = make_func_of(addr)


print("$ objdump -p (header)")
hdr = subprocess.run(["objdump", "-p", str(efi)], capture_output=True, text=True).stdout
for line in hdr.splitlines():
    if re.search(r"AddressOfEntryPoint|ImageBase|SizeOfImage|^Subsystem|DllCharacteristics", line):
        print("  " + line.strip())


def disasm(path):
    _ov = subprocess.run(["objdump", "--version"], capture_output=True, text=True).stdout
    _llvm = "LLVM" in _ov or "Apple" in _ov
    _intel = ["--x86-asm-syntax=intel"] if _llvm else ["-M", "intel"]
    dis = subprocess.run(["objdump", "-d", *_intel, str(path)], capture_output=True, text=True).stdout
    out = []
    for line in dis.splitlines():
        m = re.match(r"\s*([0-9a-f]+):\s+(?:[0-9a-f]{2} )+\s*\t?(.*)$", line)
        if m:
            t = re.sub(r"\s+", " ", m[2].strip())
            if not _llvm:
                t = re.sub(r"\b(BYTE|WORD|DWORD|QWORD|XMMWORD|YMMWORD) PTR\b", lambda k: k[0].lower(), t)
                t = re.sub(r",(?=\S)", ", ", t)
                t = re.sub(r"([+-])(?=0x)", r" \1 ", t)
                t = re.sub(r"\s*<[^>]+>$", "", t)
                t = re.sub(r"^(call|jmp|je|jne|ja|jb|jae|jbe|jg|jl|jge|jle|js|jns) ([0-9a-f]{6,})$", r"\1 0x\2", t)
            out.append((int(m[1], 16), t))
    return out


ins = disasm(efi)
print(f"{len(ins)} instructions in .text")
code = [(a, t) for a, t in ins if a < addr["reloc_page"]]

pio = re.compile(r"^(?:(?:rep|repe|repne|repz|repnz|o16|a32|data16|addr32) )*(in|out|insb|insw|insd|outsb|outsw|outsd)\b")
priv = re.compile(r"^(cli|sti|hlt|wrmsr|rdmsr|int|int3|into|lgdt|lidt|lldt|ltr|invlpg|wbinvd|invd|clts|sysret|iretq?|swapgs|"
                  r"xsetbv|rdpmc|wrfsbase|wrgsbase)\b|^mov (cr|dr)[0-9]")
# Data (tables, strings) shares .text; only flag instructions that execution can reach: anything
# objdump decodes between efi_call and the first data label (allow_list) is code.
code_end = min(addr[k] for k in ("allow_list",))
# radix3.asm keeps its section-name strings (fw_names) between two functions.
data_in_text = [(addr["fw_names"], addr["radix3_build"])]
reach = [(a, t) for a, t in code if a < code_end and not any(lo <= a < hi for lo, hi in data_in_text)]
check(not [t for a, t in reach if pio.match(t)], "no IN/OUT/INS/OUTS in code (objdump)")
nd_ins = []
for lo, hi in [(BASE + 0x1000, data_in_text[0][0]), (data_in_text[0][1], code_end)]:
    nd = subprocess.run(["ndisasm", "-b", "64", "-o", hex(lo), "-"], input=img[lo - BASE:hi - BASE],
                        capture_output=True).stdout.decode()
    nd_ins += [re.sub(r"\s+", " ", l.split(None, 2)[2]) for l in nd.splitlines() if len(l.split(None, 2)) == 3]
check(not [t for t in nd_ins if pio.match(t)], f"no IN/OUT/INS/OUTS in code (ndisasm, {len(nd_ins)} instructions)")
bad_priv = [(hex(a), t) for a, t in reach if priv.match(t)]
if engine:
    avx = [(func_of(int(a, 16)), t) for a, t in bad_priv]
    bad_priv = [(a, t) for a, t in bad_priv if (func_of(int(a, 16)), t) not in (("eh_cpu_avx", "mov cr4, rax"),
                                                                              ("eh_cpu_avx", "xsetbv"))]
    av = [t for a, t in reach if func_of(a) == "eh_cpu_avx"]
    check(avx == [("eh_cpu_avx", "mov cr4, rax"), ("eh_cpu_avx", "xsetbv")]
          and "or eax, 0x40600" in av and "or eax, 0x7" in av,
          f"engine: CR4 |= 0x40600 (OSFXSR, OSXMMEXCPT, OSXSAVE) and XCR0 |= 7 (x87, SSE, AVX), in eh_cpu_avx only {avx}")
check(not bad_priv, f"no privileged instructions in code {bad_priv[:4]}")
ind = [(hex(a), t) for a, t in reach if re.match(r"^call (r\w+|qword ptr)", t)]
ijmp = [(hex(a), t) for a, t in reach if re.match(r"^jmp (r\w+|qword ptr)", t)]


def audit_vm_dispatch():
    """Return the one allowed VM jump site after checking its guards and targets."""
    ops = ("halt imm lea_g lea_l push li lc lbu si sc jmp jz jnz ent pop_arg call ret sys "
           "or xor and eq ne lt gt le ge shl shr add sub mul div mod neg not bnot "
           "pre_add_i post_add_i pre_add_c post_add_c").split()
    table = addr["vm_jt_base"]
    targets = [addr["tiny_c_exec.op_" + op] for op in ops]
    data = struct.pack(f"<{len(ops)}i", *(target - table for target in targets))
    start = addr["tiny_c_exec"]
    stop = min(a for name, a in addr.items() if "." not in name and a > start)
    vm = {a for a, _ in reach if start <= a < stop}
    check(addr["allow_end"] <= table and table + len(data) == addr["tc_kw_table"] <= addr["reloc_page"]
          and img[table - BASE:table - BASE + len(data)] == data
          and all(t in vm and t >= targets[0] for t in targets),
          "X570-E: all 41 signed entries in the read-only Tiny C table select their VM handlers")

    loop, end = addr["tiny_c_exec.vm_loop"], targets[0]
    code = [(a, t) for a, t in reach if loop <= a < end]
    ins = [t for _, t in code]
    bad_pc = f"jae 0x{addr['tiny_c_exec.fault_badpc']:x}"
    check(len(ins) == 13 and ins[:2] == ["dec r11d", f"js 0x{addr['tiny_c_exec.fault_steps']:x}"]
          and rip_arg(ins[2], "cmp ebx, dword ptr", "tc_vm_code_len") and ins[3] == bad_pc
          and ins[4] == "mov ecx, dword ptr [r12+rbx*8]"
          and ins[5] == "movsxd rdx, dword ptr [r12+rbx*8 + 0x4]"
          and ins[6:9] == ["inc ebx", f"cmp ecx, {len(ops):#x}", bad_pc]
          and rip_arg(ins[9], "lea r10,", "vm_jt_base")
          and ins[10] == "movsxd r9, dword ptr [r10+rcx*4]"
          and ins[11:] == ["add r9, r10", "jmp r9"],
          "X570-E: Tiny C checks its step budget, PC and opcode before the signed table lookup")
    branches = [(a, t, int(m[1], 16)) for a, t in reach
                if (m := re.match(r"(?:call|j\w+|loop\w*) 0x([0-9a-f]+)\b", t))]
    bypass = [(hex(a), t) for a, t, target in branches if loop < target < end]
    check(not bypass, f"X570-E: no branches enter the middle of the Tiny C dispatch loop {bypass}")
    outside = [t for a, t, target in branches if a in vm and target not in vm]
    check(sorted(outside) == sorted(f"call 0x{addr[k]:x}" for k in ("tc_os_call", "tc_append_z")),
          f"X570-E: Tiny C jumps stay in the VM, calls only the app service and error formatter {outside}")
    return (hex(code[-1][0]), "jmp r9") if code else None


model_ops = ("reset", "encode", "decode_piece", "prefill", "greedy_head", "decode_step", "commit_last", "get_info")


def audit_os_dispatch():
    """Check each model thunk and output callback before accounting for those indirect sites."""
    jumps = set()
    targets = {int(m[1], 16) for _, t in reach if (m := re.match(r"(?:call|j\w+|loop\w*) 0x([0-9a-f]+)$", t))}
    for i, op in enumerate(model_ops):
        fn = "llm_hal_" + op
        end = addr[fn + (".ret" if i in (0, 3, 6, 7) else ".zero")]
        body = [(a, t) for a, t in reach if addr[fn] <= a < end]
        w = [t for _, t in body]
        if (len(w) == 4 and w[0].startswith("mov rax, qword ptr [rip ")
                and ptr(w[0]) == addr["llm_ops_table"] + 8 * i
                and w[1:] == ["test rax, rax", f"je 0x{end:x}", "jmp rax"]
                and not any(addr[fn] < target < end for target in targets)):
            jumps.add((hex(body[-1][0]), "jmp rax"))
    check(len(jumps) == len(model_ops) and jumps <= set(ijmp),
          "X570-E OS: eight null-checked HAL jumps, each restricted to its own model operation")
    env = [(112, "llm_ops_table"), (104, "q35_hud_metrics"), (120, "x570e_os_run"), (128, "net_poll_rx_only")]
    if "x570e_upload" in addr:
        env.append((136, "x570e_upload"))
    init = [t for a, t in reach if func_of(a) == "m3_run" and t]
    check(all(sum(rip_arg(prev, "lea rax,", name) and t == f"mov qword ptr [rdi + {slot:#x}], rax"
                  for prev, t in zip(init, init[1:])) == 1 for slot, name in env),
          "X570-E OS: M5 environment points at the HAL table, metrics, local OS and host callbacks")

    refs = [(func_of(a), t.split(" #")[0]) for a, t in reach if ptr(t) == addr["ag_out_cb"]]
    callbacks = {(a, t) for a, t in ind if ptr(t) == addr["ag_out_cb"]}
    check(Counter(func_of(int(a, 16)) for a, t in callbacks) == {"ag_flush_tag": 1, "ag_stream_feed": 3}
          and len(refs) == 7
          and any(f == "agent_run_steps" and re.fullmatch(r"mov qword ptr \[rip [^]]+\], rdx", t) for f, t in refs)
          and sorted(f for f, t in refs if re.fullmatch(r"cmp qword ptr \[rip [^]]+\], rax", t))
          == ["agent_exec_tool", "x570e_log_tool"],
          "X570-E OS: only agent_run_steps installs the output callback, used at four stream sites")
    callers = [(func_of(a), [v for _, v in reach[i-4:i]]) for i, (a, t) in enumerate(reach)
               if re.fullmatch(rf"(?:call|j\w+) 0x{addr['agent_run_steps']:x}", t)]
    local = next((w for f, w in callers if f == "agent_run_tui_turn"), [])
    http = next((w for f, w in callers if f == "agent_http_generate"), [])
    setters = [reach[i-1][1] for i, (a, t) in enumerate(reach)
               if func_of(a) == "http_handle_chat" and t.startswith("mov qword ptr [r12 + 0x18],")]
    check(len(callers) == 2 and len(local) == 4 and rip_arg(local[0], "lea rdx,", "agent_tui_out_cb")
          and local[1:] == ["xor ecx, ecx", "mov r8d, r14d", "xor r9d, r9d"]
          and http == ["mov rdx, qword ptr [rax + 0x18]", "mov rcx, qword ptr [rax + 0x20]",
                       "mov r8d, dword ptr [rsp + 0x10]", "mov r9d, 0x1"]
          and len(setters) == 2 and rip_arg(setters[0], "lea rax,", "http_sse_token_cb")
          and rip_arg(setters[1], "lea rax,", "http_buf_token_cb"),
          "X570-E OS: agent output is the TUI or one of the two HTTP token callbacks")
    if "x570e_upload" in addr:
        stream = [(a, t) for a, t in reach if func_of(a) == "x570e_upload" and t]
        upload = [(hex(a), t) for a, t in stream if t == "call r15"]
        copy = [t for a, t in stream if a >= addr["x570e_upload.copy"]]
        check(len(upload) == 1 and [t for _, t in stream if re.search(r"\br15[bdw]?\b", t)] ==
              ["push r15", "mov r15, rcx", "call r15", "pop r15"]
              and copy[:4] == ["mov rdi, r12", "add r12, rdx", f"jb 0x{addr['x570e_upload.fail']:x}", "call r15"]
              and not any(addr["x570e_upload.copy"] < target <= int(upload[0][0], 16) for target in targets),
              "X570-E OS: streamed upload uses only the M5-supplied callback after a destination overflow check")
        callbacks.update(upload)
    return jumps, callbacks


def audit_m5_bindings(btxt):
    """Verify the other end of the OS/model interface in the ELF that repacks to the embedded M5."""
    def normalize(t):
        t = t.lower().replace("qword ptr ", "").replace(" ", "")
        t = re.sub(r"\[rip[+-]0x[0-9a-f]+\]#(?:0x)?[0-9a-f]+<([^>]+)>$", r"[\1]", t)
        return re.sub(r"^(call|je)(?:0x)?[0-9a-f]+<([^>]+)>$", r"\1 \2", t)

    reg = [normalize(t) for f, _, t in btxt if f == "bm_register_llm_ops" and t]
    expected = ["movrax,[env]", "movrbx,[rax+0x70]", "testrbx,rbx", "je bm_register_llm_ops.skip_ops"]
    for i, op in enumerate(model_ops):
        dest = f"rbx+{8*i:#x}" if i else "rbx"
        expected += [f"learcx,[bm_llm_{op}]", f"mov[{dest}],rcx"]
    expected += ["poprbx", "ret"]
    check(reg[-len(expected):] == expected, "X570-E OS: M5 installs all eight matching HAL targets in slot order")
    entry = [normalize(t) for f, _, t in btxt if f == blob_entry and t]
    call = entry.index("call[rax+0x78]") if "call[rax+0x78]" in entry else -1
    check(blob_entry == "bm_qwen35_entry" and call >= 3 and entry.count("call[rax+0x78]") == 1
          and entry[call-3:call] == ["call bm_register_llm_ops", "movrax,[env]", "andrsp,0xfffffffffffffff0"],
          "X570-E OS: M5 registers the model operations before entering the local OS")
    if "x570e_upload" in addr:
        init = [normalize(t) for f, _, t in btxt if f == "device_init" and t]
        call = init.index("callr8") if "callr8" in init else -1
        check(call >= 11 and init.count("callr8") == 1 and init[call-11:call] ==
              ["movr8,[env]", "movr8,[r8+0x88]", "testr8,r8", "je device_init.resident", "movrdi,rax",
               "movrsi,[data_base]", "subrsi,[file_base]", "movrdx,[data_bytes]", "learcx,[stream_to_gpu]",
               "movrbx,rsp", "andrsp,0xfffffffffffffff0"],
              "X570-E OS: M5 device_init supplies stream_to_gpu to the host upload slot")


if engine:
    def ptr(t):
        m = re.search(r"# 0x([0-9a-f]+)$", t)
        return int(m[1], 16) if m else None

    def rip_arg(insn, op, sym):
        return insn.startswith(op + " [rip ") and ptr(insn) == addr[sym]

    if x570e:
        vm_jump = audit_vm_dispatch()
        check(ijmp.count(vm_jump) == 1, "X570-E: exactly one bounded Tiny C indirect jump")
        ijmp = [site for site in ijmp if site != vm_jump]
    if os_session:
        hal_jumps, ag_calls = audit_os_dispatch()
        ijmp = [site for site in ijmp if site not in hal_jumps]
        ind = [site for site in ind if site not in ag_calls]
    gen = addr["m3_env"] + 96                       # m3/m3_env.inc M3E_GENERATE
    ok_call = lambda f, t: ((f in ("efi_call", "net_snp_efi", "eh_guard") and t == "call rax")
                            or ptr(t) in (addr["tcpc_place"], addr["tcpc_consumer"], addr["tcpc_skip"])
                            or (f == "http_handle_chat" and ptr(t) == addr["http_gen_fn"]))
    ok_jmp = lambda f, t: (f == "m3_enter" and t == "jmp rax") or (f == "m3_gen" and ptr(t) == gen)
    eind = sorted({(func_of(int(a, 16)), t.split(" #")[0]) for a, t in ind})
    check(all(ok_call(func_of(int(a, 16)), t) for a, t in ind),
          f"engine: indirect calls only in efi_call, net_snp_efi, eh_guard, the TCP consumer and engine pointers {eind}")
    ejmp = [(func_of(int(a, 16)), t) for a, t in ijmp]
    check(all(ok_jmp(func_of(int(a, 16)), t) for a, t in ijmp) and len(ijmp) == 2,
          f"engine: indirect jumps only into the blob (m3_enter, m3_gen) {ejmp}")
else:
    check(ind == [(hex(addr["efi_call"] + 0x1e), "call rax")] or (len(ind) == 1 and func_of(int(ind[0][0], 16)) == "efi_call"),
          f"single indirect call, inside efi_call: {ind}")
    check(not ijmp, f"no indirect jumps {ijmp}")

# efi_call slot map.
def efi_sites(reach, addr, func_of, trace=False):
    glob = {addr[k]: n for k, n in [("bs", "BootServices"), ("pci_io", "PciIo"), ("con_out", "ConOut"),
                                    ("con_in", "ConIn"), ("text_ex", "TextInputEx"), ("sfs", "SFS"),
                                    ("root_dir", "File"), ("file", "File"), ("sys_table", "SystemTable")]}
    if trace:
        glob[addr["trace_root"]] = "LogRoot"
        glob[addr["trace_file"]] = "LogFile"
        glob[addr["desk_pci_io"]] = "DeskPci"
        glob[addr["env_pci_io"]] = "EnvPci"
        glob[addr["peripheral_io"]] = "UsbDescriptor"
        glob[addr["files_sfs"]] = "BrowserSFS"
        glob[addr["save_fs"]] = "SaveSFS"
        glob[addr["save_root"]] = "SaveRoot"
        glob[addr["save_file"]] = "SaveFile"
    regsrc, sites = {}, []
    for i, (a, t) in enumerate(reach):
        m = re.match(r"mov (rdi|rax), qword ptr \[rip \+ 0x[0-9a-f]+\] # 0x([0-9a-f]+)", t)
        if m:
            regsrc[m[1]] = glob.get(int(m[2], 16), "?" + m[2])
            continue
        m = re.match(r"mov rax, qword ptr \[(rdi|rax) \+ 0x([0-9a-f]+)\]", t)
        if m:
            base, slot = regsrc.get(m[1], "?"), int(m[2], 16)
            if base == "SystemTable" and slot == 0x58:
                regsrc["rax"] = "RuntimeServices"
                continue
            regsrc["rax"] = f"{base}+{slot}"
            continue
        if re.match(rf"(call|jmp) 0x{addr['efi_call']:x}\b", t):
            target = regsrc.get("rax", "?")
            window = [x for _, x in reach[max(0, i - 12):i]]
            sites.append((a, func_of(a), target, window))
    return sites


def audit_chat_actions():
    """Only the local desktop may run physical tools. Read, save and web calls require confirmation."""
    branches = [(i, a, m[1], int(m[2], 16)) for i, (a, t) in enumerate(reach)
                if (m := re.match(r"(call|j\w+|loop\w*) 0x([0-9a-f]+)$", t))]

    def callers(name):
        start = addr[name]
        stop = min(a for k, a in addr.items() if "." not in k and a > start)
        bypass = [(hex(a), op) for _, a, op, target in branches
                  if not start <= a < stop and start < target < stop]
        check(not bypass, f"X570-E: no branches into the middle of {name} {bypass}")
        return [(func_of(a), op, i) for i, a, op, target in branches if target == start]

    calls = callers("x570e_exec_tool")
    w = [t for _, t in reach[calls[0][2]-3:calls[0][2]]] if len(calls) == 1 else []
    check(len(w) == 3 and calls[0][:2] == ("agent_exec_tool", "call")
          and rip_arg(w[0], "lea rax,", "agent_tui_out_cb")
          and w[1].startswith("cmp qword ptr [rip ") and "], rax #" in w[1] and ptr(w[1]) == addr["ag_out_cb"]
          and w[2] == f"jne 0x{addr['agent_exec_tool.unknown']:x}"
          and not any(reach[calls[0][2]-3][0] < target <= reach[calls[0][2]][0] for _, _, _, target in branches),
          "X570-E OS: only local display requests may dispatch hardware, file or web tools")
    symbols = {v: k for k, v in addr.items()}
    confirm = function_body("tool_confirm", symbols)
    check(confirm[:17] == ["push rbx", "mov rbx, rsi", "cmp byte ptr [rbx], 0x0", "je no",
                          "lods al, byte ptr ds:[rsi]", "test al, al", "je show", "cmp al, 0x20", "jb no",
                          "cmp al, 0x7e", "jbe scan", "jmp no", "call wm_chat_puts", "mov rdi, rbx",
                          "call wm_chat_puts", "lea rdi, [tool_ask]", "call wm_chat_puts"]
          and confirm[17:22] == ["mov qword ptr [hud_deadline], 0x0", "call hud_present",
                                 "call try_read_key_dual", "test eax, eax", "jne drain"]
          and confirm[23:] == ["call m3_wd", "mov edi, 0x14", "call stall_ms", "call try_read_key_dual",
                              "test eax, eax", "je wait", "or al, 0x20", "cmp al, 0x79", "sete al",
                              "movzx eax, al", "pop rbx", "ret", "xor eax, eax", "pop rbx", "ret"]
          and confirm[22].startswith("mov edi, "),
          "X570-E OS: confirmation shows the printable target and accepts only a local Y or y key")
    for name, prompt, args in (("save_text", "tool_save_q", ("ag_arg_name", "ag_arg_code")),
                               ("files_read", "tool_read_q", ("ag_arg_val",)),
                               ("web_fetch", "tool_http_q", ("ag_arg_val",))):
        calls = callers(name)
        if name == "web_fetch":
            probe = function_body("wm_net_probe", symbols)
            check([(f, op) for f, op, _ in callers("wm_net_probe")] == [("os_main_run", "call")]
                  and [(f, op) for f, op, _ in calls if f == "wm_net_probe"] == [("wm_net_probe", "call")]
                  and img.startswith(b"/net test\0", addr["wm_test_cmd"] - BASE)
                  and img.startswith(b"http://example.com/\0", addr["wm_test_url"] - BASE)
                  and probe[:15] == ["lea rdi, [agent_input_buf]", "lea rsi, [wm_test_cmd]", "call tc_streq",
                                     "test eax, eax", "je wm_dns_command", "call wm_ethernet_init", "test eax, eax",
                                     "je show", "lea rdi, [tool_http_q]", "lea rsi, [wm_test_url]",
                                     "call tool_confirm", "test eax, eax", "je cancel", "lea rdi, [wm_test_url]",
                                     "call web_fetch"],
                  "X570-E OS: public connectivity test requires local command and Y for the fixed URL")
            dns = function_body("wm_dns_command", symbols)
            check([(f, op) for f, op, _ in callers("wm_dns_command")] == [("wm_net_probe", "je")]
                  and img.startswith(b"/net dns\0", addr["wm_dns_prefix"] - BASE)
                  and dns[:4] == ["lea rdi, [agent_input_buf]", "lea rsi, [wm_dns_prefix]",
                                  "call web_prefix", "jne other"]
                  and [op for op in dns if op.startswith("call ")] ==
                  ["call web_prefix", "call wm_ethernet_init", "call web_parse_ipv4",
                   "call dns_check_peer", "call wm_net_status", "call wm_chat_puts"],
                  "X570-E OS: resolver selection is local only and does not trigger a DNS request")
            calls = [x for x in calls if x[0] != "wm_net_probe"]
        ok = len(calls) == 1 and calls[0][:2] == ("x570e_exec_tool", "call")
        if ok:
            end = calls[0][2]
            start = end - 5 - len(args)
            w = [t for _, t in reach[start:end]]
            ok = (rip_arg(w[0], "lea rdi,", prompt) and rip_arg(w[1], "lea rsi,", args[0])
                  and w[2:5] == [f"call 0x{addr['tool_confirm']:x}", "test eax, eax",
                                 f"je 0x{addr['x570e_exec_tool.cancel']:x}"]
                  and all(rip_arg(ins, op, arg) for ins, op, arg in zip(w[5:], ("lea rdi,", "lea rsi,"), args))
                  and not any(reach[start][0] < target <= reach[end][0] for _, _, _, target in branches))
        check(ok, f"X570-E OS: local tool confirmation required before {name}")

    lan = function_body("wm_lan_command", symbols)
    writes = [(func_of(a), t.split("], ")[-1].split(" #")[0]) for a, t in reach
              if ptr(t) == addr["wm_lan"] and not t.startswith("cmp byte ptr [rip ")]
    check([(f, op) for f, op, _ in callers("wm_lan_command")] == [("os_main_run", "call")]
          and addr["wm_lan"] - BASE >= len(img)
          and writes == [("wm_ethernet_init", "0x0"), ("wm_lan_command", "0x1"), ("wm_lan_command", "0x0")]
          and all(img.startswith(cmd, addr[sym] - BASE) for sym, cmd in
                  (("wm_lan_on", b"/lan on\0"), ("wm_lan_off", b"/lan off\0")))
          and lan[:20] == ["lea rdi, [agent_input_buf]", "lea rsi, [wm_lan_off]", "call tc_streq", "test eax, eax",
                           "jne disable", "lea rdi, [agent_input_buf]", "lea rsi, [wm_lan_on]", "call tc_streq",
                           "test eax, eax", "je out", "call wm_ethernet_init", "test eax, eax", "je report",
                           "cmp byte ptr [wm_lan], 0x0", "jne report", "call http_init_token",
                           "cmp byte ptr [http_token], 0x0", "je no_token", "call net_tcp_init", "mov byte ptr [wm_lan], 0x1"]
          and lan[23:25] == ["mov byte ptr [wm_lan], 0x0", "mov byte ptr [http_token], 0x0"],
          "X570-E OS: LAN server starts off and requires a local /lan on command and a nonempty token")
    check([(f, op) for f, op, _ in callers("net_tcp_dispatch_http")] == [("net_poll", "call")]
          and function_body("net_tcp_rx", symbols)[9:12] == ["je tcpc_rx", "cmp byte ptr [wm_lan], 0x0", "je ret"]
          and function_body("net_poll", symbols)[8:15] ==
          ["call net_poll_rx_only", "cmp byte ptr [wm_lan], 0x0", "je done", "call net_tcp_tick",
           "cmp byte ptr [net_in_infer], 0x0", "jne done", "call net_tcp_dispatch_http"],
          "X570-E OS: both inbound TCP and HTTP dispatch require an enabled LAN server")

    web = [t for a, t in reach if addr["web_fetch"] <= a < addr["web_drop"] and t]
    url = f"call 0x{addr['web_url']:x}"
    use = f"call 0x{addr['tcpc_connect']:x}"
    start = web.index(url) if url in web else -1
    end = web.index(use) if use in web else -1
    check(0 <= start < end and web.count(use) == 1
          and web[start:start+7] == [url, "test eax, eax", f"je 0x{addr['web_fetch.out']:x}", "mov edi, eax",
                                      f"call 0x{addr['web_public_ip']:x}", "test eax, eax",
                                      f"je 0x{addr['web_fetch.blocked']:x}"]
          and web[end-2] == "mov esi, 0x50" and rip_arg(web[end-1], "lea rdx,", "web_consume"),
          "X570-E: web_fetch checks the URL and public address before connecting on HTTP port 80")


def function_body(fn, names):
    # Resolve image-relative addresses back to named operands. Ignore empty
    # continuation lines from objdump's wrapping of long instructions.
    start = addr[fn]
    stop = min(a for k, a in addr.items() if "." not in k and a > start)
    code = []
    for a, t in reach:
        if not start <= a < stop or not t:
            continue
        branch = re.match(r"(call|j\w+|loop\w*) 0x([0-9a-f]+)$", t)
        if branch:
            target = names.get(int(branch[2], 16), "?")
            t = branch[1] + " " + target.removeprefix(fn + ".")
        elif ptr(t) in names:
            t = re.sub(r"\[rip \+ 0x[0-9a-f]+\]", "[" + names[ptr(t)] + "]", t.split(" #")[0])
        code.append(t)
    return code


def audit_intel_driver(ns):
    """Check the embedded AMD64 EFI driver, its selected NIC and its one restricted load path."""
    driver = Path(sys.argv[sys.argv.index("--engine") + 1]) / "intel.efidrv"
    data = driver.read_bytes()
    lo, hi = addr["eth_intel_driver"] - BASE, addr["eth_intel_driver_end"] - BASE
    pe = int.from_bytes(data[60:64], "little")
    digest = hashlib.sha256(data).hexdigest()
    if intel_sha:
        check(digest == intel_sha, "X570-E: Intel driver matches the pinned release digest")
    check(data.startswith(b"MZ") and data[pe:pe+6] == b"PE\0\0d\x86"
          and data[pe+24:pe+26] == b"\x0b\x02" and data[pe+92:pe+94] == b"\x0b\x00"
          and lo >= addr["reloc_page"] - BASE and img[lo:hi] == data and img.count(data) == 1,
          f"X570-E: one embedded x64 EFI Boot Services driver matches {driver}, SHA256 {digest}")
    instructions = disasm(driver)
    bad = [(hex(a), t) for a, t in instructions if pio.match(t) or priv.match(t)
           or re.match(r"^(syscall|sysenter)\b", t)]
    check(instructions and not bad, f"X570-E: no port I/O or privileged instructions in Intel driver {bad[:4]}")

    fn = "net_snp_load_intel"
    calls = [(f, t) for _, f, t in ns if t in ("BootServices+200", "BootServices+208", "BootServices+224")]
    connects = [f for _, f, t in ns if t == "BootServices+264"]
    check(calls == [(fn, f"BootServices+{n}") for n in (200, 208, 224)]
          and sorted(connects) == ["net_snp_connect_fw", fn] and "net_snp_load_ipxe" not in addr,
          "X570-E: only the embedded NIC loader may load, start and unload a driver, no disconnects")
    names = {a: k for k, a in addr.items() if k.startswith(("net_snp_", "eth_intel_", "ns_"))}
    names[addr["net_snp_ipxe"] + 8] = "driver_end"
    code = function_body(fn, names)

    def ns_boot(n):
        return ("mov rax, qword ptr [net_snp_bs]", f"mov rax, qword ptr [rax + {n:#x}]", "call net_snp_efi")

    def has(*sequence):
        return any(code[i:i + len(sequence)] == list(sequence) for i, t in enumerate(code) if t == sequence[0])

    check(has("mov rax, qword ptr [net_snp_buf]", "mov r12, qword ptr [rax+rbx*8]", "mov rdi, r12",
              "call net_snp_pci_id", "cmp eax, 0x15398086", "je intel", "test r13d, r13d", "jne next",
              "cmp eax, 0x100e8086", "je intel", "cmp eax, 0x10d38086", "je intel", "inc rbx", "jmp pci")
          and has("mov rdi, qword ptr [net_snp_buf]", *ns_boot(72), "cmp byte ptr [eth_intel_started], 0x1",
                  "je connect") and sum(t.startswith("mov r12, ") for t in code) == 1,
          "X570-E: embedded driver binding restricted to I211-AT and QEMU e1000/e1000e PCI identities")
    status = ("mov qword ptr [eth_intel_status], rax", "test rax, rax")
    check(has("mov qword ptr [net_snp_ipxe], 0x0", "xor edi, edi", "mov rsi, qword ptr [net_snp_image]",
              "lea rdx, [net_snp_path]", "lea rcx, [eth_intel_driver]", f"mov r8d, {len(data):#x}",
              "lea r9, [net_snp_ipxe]", *ns_boot(200), *status, "jne load_error",
              "mov rdi, qword ptr [net_snp_ipxe]", "test rdi, rdi", "je ret",
              "mov byte ptr [eth_intel_stage], 0x4", "xor esi, esi", "xor edx, edx", *ns_boot(208),
              *status, "jne clear", "mov byte ptr [eth_intel_started], 0x1",
              "mov byte ptr [eth_intel_stage], 0x5", "mov qword ptr [driver_end], 0x0",
              "mov rdi, r12", "lea rsi, [net_snp_ipxe]", "xor edx, edx", "xor ecx, ecx", *ns_boot(264),
              *status, "jne ret", "mov byte ptr [eth_intel_stage], 0x6", "jmp ret",
              "movabs rdx, 0x800000000000001a", "cmp rax, rdx", "jne clear", "mov rdi, qword ptr [net_snp_ipxe]",
              "test rdi, rdi", "je clear", *ns_boot(224), "mov qword ptr [net_snp_ipxe], 0x0"),
          "X570-E: start only a successfully loaded in-memory image, unload a rejected handle on security violation")
    start, end = addr[fn], addr[fn + ".ret"]
    branches = [(a, int(m[1], 16)) for a, t in reach if (m := re.match(r"(?:call|j\w+) 0x([0-9a-f]+)$", t))]
    entries = Counter(target for a, target in branches if addr[fn + ".intel"] <= target < end)
    check(not any(start < target <= end and not start <= a <= end for a, target in branches)
          and entries == {addr[fn + "." + name]: n for name, n in
                          (("intel", 3), ("connect", 1), ("append", 1), ("node", 1), ("load_error", 1), ("clear", 3))},
          "X570-E: no branch into the middle of the Intel load or security checks")


def audit_save_text():
    """Pin the boot USB writer separately from the browser and diagnostic log."""
    ops = [(f, t) for _, f, t, _ in sites if f.startswith("save_") or t.startswith("Save")]
    expected = ["SaveSFS+8", "SaveRoot+8", "SaveRoot+8", "SaveFile+64", "SaveFile+40",
                "SaveFile+80", "SaveFile+16", "SaveRoot+16"]
    check(ops == [("save_text", t) for t in expected], f"X570-E: document firmware calls {ops}")

    names = {a: k for k, a in addr.items() if k.startswith("save_") or k in
             ("sfs", "loaded_image", "files_sfs", "files_usb_node", "files_get_usb", "efi_call", "file_info_guid")}
    names.update({addr["save_info"] + 8: "size", addr["save_info"] + 72: "attributes",
                  addr["save_info"] + 80: "filename", addr["save_path"] + 2: "basename"})
    code = function_body("save_text", names)

    def has(*sequence):
        return any(code[i:i + len(sequence)] == list(sequence) for i, t in enumerate(code) if t == sequence[0])

    check(has("lea rdi, [save_path]", "mov ax, 0x5c", "stos word ptr es:[rdi], ax")
          and has("cmp al, 0x2e", "je extension", "cmp ecx, 0x8", "jae result",
                  "cmp al, 0x5f", "je put", "cmp al, 0x2d", "je put",
                  "cmp al, 0x30", "jb result", "cmp al, 0x39", "jbe put", "and al, 0xdf",
                  "cmp al, 0x41", "jb result", "cmp al, 0x5a", "ja result")
          and has("jmp stem", "test ecx, ecx", "je result")
          and has("cmp byte ptr [rsi], 0x0", "jne result", "movabs rax, 0x5400580054002e",
                  "stos qword ptr es:[rdi], rax", "xor eax, eax", "stos word ptr es:[rdi], ax"),
          "X570-E: save path has a root slash, a 1-8 character stem and a fixed UTF-16 .TXT suffix")
    check(has("lea rdx, [save_buf]", "xor r13d, r13d", "mov al, byte ptr [r12+r13*1]",
              "test al, al", "je checked", "cmp r13d, 0x4000", "jae result",
              "cmp al, 0x9", "je copy", "cmp al, 0xa", "je copy", "cmp al, 0x20", "jb result",
              "cmp al, 0x7e", "ja result", "mov byte ptr [rdx+r13*1], al", "inc r13d", "jmp body",
              "test r13d, r13d", "je result"),
          "X570-E: save snapshots 1-16384 printable bytes, tabs or line feeds")
    check(has("mov rax, qword ptr [loaded_image]", "test rax, rax", "je result",
              "mov rdi, qword ptr [rax + 0x18]", "call files_get_usb",
              "mov rax, qword ptr [files_sfs]", "test rax, rax", "je result",
              "cmp rax, qword ptr [sfs]", "jne result", "cmp byte ptr [files_usb_node], 0x1", "jne result",
              "mov qword ptr [save_fs], rax", "mov qword ptr [save_root], 0x0",
              "mov rdi, qword ptr [save_fs]", "lea rsi, [save_root]", "mov rax, qword ptr [rdi + 0x8]",
              "call efi_call", "test rax, rax", "jne result", "cmp qword ptr [save_root], 0x0", "je result"),
          "X570-E: save resolves the boot device again and requires both original SFS and USB path")
    handle = ("mov rdi, qword ptr [save_root]", "lea rsi, [save_file]", "lea rdx, [save_path]")
    open_call = ("xor r8d, r8d", "mov rax, qword ptr [rdi + 0x8]", "call efi_call", "test rax, rax")
    check(has("mov qword ptr [save_file], 0x0", *handle, "mov ecx, 0x1", *open_call,
              "jne lookup", "cmp qword ptr [save_file], 0x0", "je close_root",
              "lea rbx, [save_k_exists]", "jmp close_file", "movabs rdx, 0x800000000000000e",
              "cmp rax, rdx", "jne close_root", "cmp qword ptr [save_file], 0x0", "jne close_root",
              "lea rbx, [save_k_error]", *handle, "movabs rcx, 0x8000000000000003", *open_call,
              "jne close_root", "cmp qword ptr [save_file], 0x0", "je close_root"),
          "X570-E: CREATE requires EFI_NOT_FOUND on the same root and path after a read-only lookup")
    check(has("lea rdi, [save_info]", "mov rax, 0xffffffffffffffff", "mov ecx, 0x200",
              "rep stos qword ptr es:[rdi], rax", "mov qword ptr [save_bytes], 0x1000",
              "mov rdi, qword ptr [save_file]", "lea rsi, [file_info_guid]", "lea rdx, [save_bytes]",
              "lea rcx, [save_info]", "mov rax, qword ptr [rdi + 0x40]", "call efi_call",
              "test rax, rax", "jne close_file", "mov rax, qword ptr [save_bytes]",
              "cmp rax, 0x1000", "ja close_file", "lea rdx, [r15 + 0x50]", "cmp rax, rdx", "jb close_file",
              "cmp qword ptr [save_info], rax", "ja close_file", "cmp qword ptr [save_info], rdx", "jb close_file",
              "cmp qword ptr [size], 0x0", "jne close_file", "test qword ptr [attributes], 0xffffffffffffffdf",
              "jne close_file", "lea rsi, [basename]", "lea rdi, [filename]", "mov rcx, r15",
              "repz cmps byte ptr ds:[rsi], byte ptr es:[rdi]", "jne close_file", "xor r14d, r14d"),
          "X570-E: save checks GetInfo length, zero size, regular attributes and exact name before Write")
    check(has("xor r14d, r14d", "mov rax, r13", "sub rax, r14", "mov qword ptr [save_bytes], rax",
              "mov rdi, qword ptr [save_file]", "lea rsi, [save_bytes]", "lea rdx, [save_buf]", "add rdx, r14",
              "mov rax, qword ptr [rdi + 0x28]", "call efi_call", "test rax, rax", "jne close_file",
              "mov rax, qword ptr [save_bytes]", "test rax, rax", "je close_file", "add r14, rax",
              "jb close_file", "cmp r14, r13", "jb write", "ja close_file",
              "mov rdi, qword ptr [save_file]", "mov rax, qword ptr [rdi + 0x50]", "call efi_call",
              "test rax, rax", "jne close_file"),
          "X570-E: document writes use only the remaining snapshot bytes and require progress and flush")


trace = x570e and bool(engine)
sites = efi_sites(reach, addr, func_of, trace=trace)
print("efi_call sites by object+slot (count):")
for k, v in sorted(Counter(s[2] for s in sites).items()):
    print(f"  {v:3d} {k}")
allowed = {
    "BootServices": {64, 72, 152, 248, 256, 312},       # pools, HandleProtocol, Stall, watchdog, LocateHandleBuffer
    # Mem.Read, Pci.Read, Map, Unmap, Alloc/FreeBuffer, GetLocation, Attributes, GetBarAttributes;
    # Mem.Write (24) from S4, checked below to sit in gpu_wr32 alone.
    "PciIo": {16, 48, 72, 80, 88, 96, 112, 120, 128} | ({24} if step >= 4 else set()),
    "ConOut": {8, 48, 56}, "ConIn": {8}, "TextInputEx": {24}, "SFS": {8}, "File": {8, 16, 32, 64},
    "RuntimeServices": {104} if step >= 4 else set(),
}
if trace:
    allowed["LogRoot"] = {8, 16}                  # Open, Close
    allowed["LogFile"] = {16, 40, 48, 56, 80}    # Close, Write, GetPosition, SetPosition, Flush
    allowed["DeskPci"] = {48}                     # Pci.Read only
    allowed["EnvPci"] = {48}                      # Pci.Read only
    allowed["UsbDescriptor"] = {48}               # EFI_USB_IO_PROTOCOL.GetDeviceDescriptor only
    allowed["BrowserSFS"] = {8}                   # OpenVolume only
    allowed["SaveSFS"] = {8}                      # OpenVolume only
    allowed["SaveRoot"] = {8, 16}                 # Open, Close
    allowed["SaveFile"] = {16, 40, 64, 80}        # Close, Write, GetInfo, Flush
    allowed["BootServices"].add(184)              # LocateDevicePath, pinned below to desk_find_display
if engine:
    pages = sorted({(f, t) for _, f, t, _ in sites if t in ("BootServices+40", "BootServices+48")})
    check(pages and {f for f, _ in pages} <= {"load_one", "m3_blob_load", "m3_env_pages", "m3_env_free"},
          f"engine: AllocatePages/FreePages only in load_one and the M3 blob loader {pages}")
    sites = [x for x in sites if x[2] not in ("BootServices+40", "BootServices+48")]
unknown = [(hex(a), f, t) for a, f, t, _ in sites if "+" not in t or t.split("+")[0] not in allowed]
check(not unknown, f"every efi_call resolves to a known object {unknown}")
bad = [(hex(a), f, t) for a, f, t, _ in sites if "+" in t and int(t.split("+")[1]) not in allowed.get(t.split("+")[0], set())]
check(not bad, f"no efi_call outside the slot allow-list {bad}")
memw = [(hex(a), f) for a, f, t, _ in sites if t == "PciIo+24"]
want_memw = [] if step < 4 else ["gpu_wr32"] + (["fb_page"] if step >= 9 else [])
check(sorted(f for _, f in memw) == sorted(want_memw),
      f"PciIo Mem.Write sites: {memw} (S2/S3: none; S4+: one, in gpu_wr32; S9: and one in fb_page, BAR1)")
attr = [(f, w) for a, f, t, w in sites if t == "PciIo+120"]
want_attr = {"bm_save": "mov esi, 0x0", "bm_enable": "mov esi, 0x2", "bm_restore": "mov esi, 0x3"}
attr_ok = all(f in want_attr and any(x.replace("xor esi, esi", "mov esi, 0x0") == want_attr[f] for x in w) for f, w in attr)
check(attr_ok and Counter(f for f, _ in attr) == Counter(["bm_save"] + (["bm_enable", "bm_restore"] if step >= 3 else [])),
      f"Attributes only in {sorted(Counter(f for f, _ in attr))} with Get/Enable/Disable")
bm = [w for a, f, t, w in sites if f == "bm_enable"]
check(all(any("mov edx, 0x400" == x for x in w) for w in bm), "bm_enable enables EFI_PCI_IO_ATTRIBUTE_BUS_MASTER (0x400) only")
bmr = [w for a, f, t, w in sites if f == "bm_restore"]
check(all(any("mov edx, 0x400" == x for x in w) for w in bmr), "bm_restore disables EFI_PCI_IO_ATTRIBUTE_BUS_MASTER (0x400) only")
opens = [w for a, f, t, w in sites if t == "File+8"]
check(opens and all(any(x == "mov ecx, 0x1" for x in w) for w in opens), f"File.Open read-only ({len(opens)} sites)")
if trace:
    audit_chat_actions()
    audit_save_text()
    # Check exact sites and adjacent argument setup, including the file handle
    # returned by Open. Plain S9 and other engines have no log protocol slots.
    log_sites = [(f, t, w) for _, f, t, w in sites if t.startswith(("LogRoot+", "LogFile+"))]
    expected = [("trace_open", "LogRoot+8"), ("trace_open", "LogRoot+16"),
                ("trace_open", "LogFile+56"), ("trace_open", "LogFile+48"),
                ("trace_flush", "LogFile+40"), ("trace_flush", "LogFile+80"),
                ("trace_close", "LogFile+16")]
    actual = [(f, t) for f, t, _ in log_sites]
    check(Counter(actual) == Counter(expected), f"X570-E: dedicated diagnostic file operations {actual}")
    windows = {t: w for _, t, w in log_sites}

    path = "\\PRO5000.LOG\0".encode("utf-16le")
    offset = addr["trace_path"] - BASE
    w = windows.get("LogRoot+8", [])
    check(img[offset:offset + len(path)] == path and len(w) >= 6
          and rip_arg(w[-6], "mov rdi, qword ptr", "trace_root")
          and rip_arg(w[-5], "lea rsi,", "trace_file")
          and rip_arg(w[-4], "lea rdx,", "trace_path")
          and w[-3:] == ["mov ecx, 0x3", "xor r8d, r8d", "mov rax, qword ptr [rdi + 0x8]"],
          "X570-E: only the existing PRO5000.LOG is opened read/write without CREATE")
    w = windows.get("LogFile+56", [])
    check(len(w) >= 3 and rip_arg(w[-3], "mov rdi, qword ptr", "trace_file")
          and w[-2] in ("mov rsi, 0xffffffffffffffff", "mov rsi, -0x1", "mov rsi, -1")
          and w[-1] == "mov rax, qword ptr [rdi + 0x38]",
          "X570-E: the only diagnostic seek is to EOF")
    w = windows.get("LogFile+40", [])
    check(len(w) >= 4 and rip_arg(w[-4], "mov rdi, qword ptr", "trace_file")
          and rip_arg(w[-3], "lea rsi,", "trace_bytes")
          and rip_arg(w[-2], "lea rdx,", "trace_buf")
          and w[-1] == "mov rax, qword ptr [rdi + 0x28]",
          "X570-E: only trace_flush writes trace_buf with the trace_bytes count")

    # The GOP's PCI parent can differ from the compute GPU. Keep the display
    # protocol separate from the PciIo handle used for GPU initialization.
    locate = [(f, w) for _, f, t, w in sites if t == "BootServices+184"]
    w = locate[0][1] if locate else []
    check(len(locate) == 1 and locate[0][0] == "desk_find_display" and len(w) >= 5
          and rip_arg(w[-5], "lea rdi,", "pci_io_guid")
          and rip_arg(w[-4], "lea rsi,", "desk_path")
          and rip_arg(w[-3], "lea rdx,", "desk_parent")
          and rip_arg(w[-2], "mov rax, qword ptr", "bs")
          and w[-1] == "mov rax, qword ptr [rax + 0xb8]",
          "X570-E: only desk_find_display uses LocateDevicePath to resolve the GOP's PCI parent")
    for protocol, caller, prefix in (("DeskPci", "desk_find_display", "desk"), ("EnvPci", "env_devices", "env")):
        reads = [(f, w) for _, f, t, w in sites if t == protocol + "+48"]
        w = reads[0][1] if reads else []
        check(len(reads) == 1 and reads[0][0] == caller and len(w) >= 8
              and rip_arg(w[-8], "mov rdi, qword ptr", prefix + "_pci_io")
              and w[-7] == "test rdi, rdi" and w[-6].startswith(("je ", "jz "))
              and w[-5:-2] == ["mov esi, 0x2", "xor edx, edx", "mov ecx, 0x3"]
              and rip_arg(w[-2], "lea r8,", prefix + "_cfg")
              and w[-1] == "mov rax, qword ptr [rdi + 0x30]",
              f"X570-E: {caller} reads only PCI configuration bytes 0-11 into {prefix}_cfg")

    # Pci.Read and UsbGetDeviceDescriptor happen to share a slot number.
    # Verify the protocol that supplied each interface and the output buffer.
    for caller, prefix, guid, guid_bytes, handle, slot in (
        ("env_devices", "env", "pci_io_guid", "00b2f54cb868a54c9eecb23e3f50029a", "env_pci_io", "EnvPci+48"),
        ("peripheral_report", "peripheral", "peripheral_guid", "d6682f2bd20ccf448e8bbba20b1b5b75",
         "peripheral_io", "UsbDescriptor+48"),
    ):
        ops = [(t, w) for _, f, t, w in sites if f == caller or t == slot]
        check([t for t, _ in ops] == ["BootServices+312", "BootServices+152", slot, "BootServices+72"]
              and all(f == caller for _, f, t, _ in sites if t == slot),
              f"X570-E: {caller} only locates, queries, reads and releases the handle list")
        offset = addr[guid] - BASE
        scan = next((w for t, w in ops if t == "BootServices+312"), [])
        get = next((w for t, w in ops if t == "BootServices+152"), [])
        check(img[offset:offset + 16] == bytes.fromhex(guid_bytes)
              and len(scan) >= 7 and scan[-7] == "mov edi, 0x2"
              and rip_arg(scan[-6], "lea rsi,", guid) and scan[-5] == "xor edx, edx"
              and rip_arg(scan[-4], "lea rcx,", prefix + "_count")
              and rip_arg(scan[-3], "lea r8,", prefix + "_handles")
              and len(get) >= 4 and rip_arg(get[-4], "lea rsi,", guid)
              and rip_arg(get[-3], "lea rdx,", handle),
              f"X570-E: {caller} uses {guid} for both LocateHandleBuffer and HandleProtocol")
    w = next((w for _, _, t, w in sites if t == "UsbDescriptor+48"), [])
    check(len(w) >= 5 and rip_arg(w[-5], "mov rdi, qword ptr", "peripheral_io")
          and rip_arg(w[-4], "lea rsi,", "peripheral_desc")
          and w[-3:-1] == ["mov rax, qword ptr [rdi + 0x30]", "test rax, rax"]
          and w[-1].startswith(("je ", "jz ")),
          "X570-E: USB inventory reads only a device descriptor into peripheral_desc")

    browser = [(f, t, w) for _, f, t, w in sites if f.startswith("files_") or t.startswith("BrowserSFS+")]
    expected = [("files_scan", "BootServices+312"), ("files_scan", "BootServices+72"),
                ("files_get_usb", "BootServices+152"), ("files_get_usb", "BootServices+152"),
                ("files_select", "BootServices+152"),
                ("files_access", "BrowserSFS+8"), ("files_access", "File+8"),
                ("files_access", "File+64"), ("files_access", "File+32"), ("files_access", "File+32")]
    actual = [(f, t) for f, t, _ in browser]
    check(Counter(actual) == Counter(expected), f"X570-E: browser filesystem and protocol operations {actual}")
    handles = [w for f, t, w in browser if f == "files_get_usb" and t == "BootServices+152"]
    scan = next((w for _, t, w in browser if t == "BootServices+312"), [])
    check(len(scan) >= 7 and rip_arg(scan[-6], "lea rsi,", "sfs_guid")
          and len(handles) == 2 and all(len(w) >= 4 for w in handles)
          and rip_arg(handles[0][-4], "lea rsi,", "files_dp_guid")
          and rip_arg(handles[0][-3], "lea rdx,", "files_dp")
          and rip_arg(handles[1][-4], "lea rsi,", "sfs_guid")
          and rip_arg(handles[1][-3], "lea rdx,", "files_sfs"),
          "X570-E: browser enumerates filesystems and queries DevicePath then SimpleFileSystem")
    w = next((w for f, t, w in browser if f == "files_select" and t == "BootServices+152"), [])
    boot = [t for a, t in reach if addr["files_select"] <= a < addr["files_select.unavailable"]]
    reject = [t for a, t in reach if addr["files_select.unavailable"] <= a < addr["files_select.other"]]
    fail = f"0x{addr['files_select.unavailable']:x}"
    check(len(w) >= 10 and rip_arg(w[-10], "mov rax, qword ptr", "loaded_image")
          and w[-9:-5] == ["test rax, rax", f"je {fail}", "mov rdi, qword ptr [rax + 0x18]", "test rdi, rdi"]
          and w[-5] == f"je {fail}"
          and rip_arg(w[-4], "lea rsi,", "sfs_guid")
          and rip_arg(w[-3], "lea rdx,", "files_sfs")
          and len(boot) >= 7 and boot[-7:-4] == [f"call 0x{addr['efi_call']:x}", "test rax, rax", f"jne {fail}"]
          and rip_arg(boot[-4], "mov rax, qword ptr", "files_sfs")
          and rip_arg(boot[-3], "cmp rax, qword ptr", "sfs")
          and boot[-2:] == [f"jne {fail}", "ret"]
          and len(reject) == 3 and reject[0] == "xor eax, eax"
          and rip_arg(reject[1], "mov qword ptr", "files_sfs") and "], rax" in reject[1]
          and reject[2] == "ret",
          "X570-E: boot SFS is reacquired on LoadedImage.DeviceHandle and compared to the original")
    w = next((w for _, t, w in browser if t == "BrowserSFS+8"), [])
    check(len(w) >= 6 and w[-6] == f"call 0x{addr['files_select']:x}"
          and rip_arg(w[-5], "mov rdi, qword ptr", "files_sfs")
          and rip_arg(w[-2], "lea rsi,", "root_dir"),
          "X570-E: browser opens the selected filesystem into the read-only root handle")
    w = next((w for _, t, w in browser if t == "File+8"), [])
    check(len(w) >= 5 and rip_arg(w[-5], "lea rsi,", "file")
          and rip_arg(w[-4], "lea rdx,", "files_path")
          and w[-3:] == ["mov ecx, 0x1", "xor r8d, r8d", "mov rax, qword ptr [rdi + 0x8]"],
          "X570-E: browser opens the requested path read-only without CREATE")
rt = [(hex(a), f) for a, f, t, _ in sites if t.startswith("RuntimeServices")]
check(len(rt) == (1 if step >= 4 else 0) and all(f == "x1" for _, f in rt), f"RuntimeServices sites {rt} (ResetSystem in x1, S4+)")
stores_rt = [(hex(a), t) for a, t in reach if "ptr [rdx + 0x58]" in t or "ptr [rcx + 0x58]" in t]
check(not stores_rt, f"no other RuntimeServices access {stores_rt}")
eb = [s for s in sites if s[2] in ("BootServices+232", "BootServices+200", "BootServices+208", "BootServices+216")]
check(not eb, "no ExitBootServices, LoadImage, StartImage or Exit")

# Allow-list table and gpu_wr32 call sites.
# Flags: 1 = any value, 2 = D11 device address bits 63:32 only, 4 = bits 31:0 only.
FLUSH = {0x8A1D58: 4, 0x8A1D5C: 2}      # W11 LO, W10 HI (OG610 gb10b/dev_fbhub.h:27,31)
INV = {
    4: [(0x8A1D58, 0, 4), (0x8A1D5C, 0, 2),
        (0x8F2AC0, 0x01000000, 0), (0x8F2AC0, 0x02000000, 0), (0x8F2AC4, 0, 1), (0x8F2C00, 0, 0),
        (0x8F2C04, 0x360, 0), (0x8F2C80, 0, 0), (0x8F2C84, 0, 0)],
}
INV[6] = [(0x110080, 0, 0), (0x110C00, 0, 0)] + INV[4]
INV[7] = INV[6]
INV[8] = INV[7]   # M1: RM objects ride the W8 doorbell, no new BAR0 write
DOORBELL = 0xBB0090   # W12 usermode work-submit doorbell (OG610 gb100/dev_vm.h:39 + gb202/dev_vm.h:27)
BAR1_BLOCK = 0xB80F60   # W13 PRIV_FUNC_BAR1_BLOCK_LOW_ADDR (OG610 gb100/dev_vm.h:39 + gh100/dev_vm.h:68)
# M2: W13 = 0 (BAR1 physical, VID_MEM: kern_bus_gh100.c:81-105), W12 = a work-submit token GSP returned
INV[9] = INV[8] + [(BAR1_BLOCK, 0, 0), (DOORBELL, 0, 8)]
tab = img[addr["allow_list"] - BASE:addr["allow_end"] - BASE]
entries = [struct.unpack_from("<III", tab, i) for i in range(0, len(tab), 12)]
print("allow-list table (.text, read-only):", [(hex(o), hex(v), f) for o, v, f in entries] or "empty")
check(entries == INV.get(step, []), f"allow-list equals the S{step} inventory ({len(entries)} entries)")
check(entries == sorted(entries), "allow-list sorted by offset")
deny = [(0x300000, 0x3FFFFF), (0x823800, 0x823FFF), (0xAD0000, 0xAD0FFF), (0x118000, 0x118FFF),
        (0x840000, 0x843FFF), (0x001400, 0x0015FF), (0x880000, 0x88FFFF)]
ok = all(not (lo <= o <= hi) for o, _, _ in entries for lo, hi in deny)
ok &= all(o in (0x110080, 0x110C00) for o, _, _ in entries if 0x110000 <= o <= 0x113FFF)
ok &= all(o in (0x8F2AC0, 0x8F2AC4, 0x8F2C00, 0x8F2C04, 0x8F2C80, 0x8F2C84) for o, _, _ in entries if 0x8F0000 <= o <= 0x8F3FFF)
check(ok, "no allow-list entry in a design 2.2 deny range")
for o, f in FLUSH.items():
    if step >= 4:
        hits = [(hex(lo), hex(hi)) for lo, hi in deny + [(0x110000, 0x113FFF), (0x8F0000, 0x8F3FFF)] if lo <= o <= hi]
        check(not hits, f"flush register {o:#x} outside every design 2.2 deny range {hits}")
check(all(FLUSH.get(o) == f for o, _, f in entries if f & 6) and all(f == FLUSH[o] for o, _, f in entries if o in FLUSH),
      "flush flags (2 HI, 4 LO) only on 0x8A1D5C / 0x8A1D58, and those offsets only with them")
check(all(o == DOORBELL and f == 8 for o, _, f in entries if f & 8) and all(f == 8 for o, _, f in entries if o == DOORBELL),
      "token flag (8) only on the W12 doorbell 0xBB0090, and that offset only with it")
gw = [t for a, t in reach if func_of(a) == "gpu_wr32"]
d11 = addr["buf_dev"] + 8 * 10
check(step < 4 or any(re.search(rf"# 0x{d11:x}$", t) for t in gw),
      f"gpu_wr32 reads the D11 device address (buf_dev+8*D11 = {d11:#x}) for the flush entries")
if step >= 9:
    tok = [k for k in ("m2_tok_c", "m2_tok_e") if not any(re.search(rf"^cmp esi, dword ptr .*# 0x{addr[k]:x}$", t) for t in gw)]
    check(not tok, f"gpu_wr32 compares the W12 value with both GSP work-submit tokens (m2_tok_c, m2_tok_e) {tok}")
def gpu_sites(reach, addr, func_of, target):
    """Call sites of gpu_rd32/gpu_wr32: (address, function, offset, value)."""
    out = []
    for i, (a, t) in enumerate(reach):
        if re.match(rf"(call|jmp) 0x{addr[target]:x}\b", t):
            off = val = None
            for _, x in reversed(reach[max(0, i - 8):i]):
                m = re.match(r"mov edi, 0x([0-9a-f]+)$", x)
                if off is None and m:
                    off = int(m[1], 16)
                m = re.match(r"mov esi, 0x([0-9a-f]+)$", x)
                if val is None and m:
                    val = int(m[1], 16)
                if val is None and x == "xor esi, esi":
                    val = 0
                if val is None and re.match(r"mov esi, dword ptr", x):
                    val = "data"
            out.append((hex(a), func_of(a), off, val))
    return out


wr_sites = gpu_sites(reach, addr, func_of, "gpu_wr32")
print("gpu_wr32 call sites (address, function, offset, value):")
for s in wr_sites:
    print("  ", s[0], s[1], hex(s[2]) if s[2] is not None else None, hex(s[3]) if isinstance(s[3], int) else s[3])


def allowed_write(o, v):
    return any(o == eo and (ef & 1 or (not ef & 6 and v == ev)) for eo, ev, ef in entries)


def allowed_site(f, o, v):
    if o in FLUSH:   # value computed from buf_dev at run time; gpu_wr32 refuses anything else
        return f in ("flush_program", "sim_flush_hook") and not isinstance(v, int) and any(o == eo for eo, _, _ in entries)
    if o == DOORBELL:   # value = a token GSP returned at run time; gpu_wr32 refuses anything else
        return f == "m2_submit" and not isinstance(v, int) and any(o == eo and ef & 8 for eo, _, ef in entries)
    return allowed_write(o, v) if isinstance(v, int) else any(o == eo and ef & 1 for eo, _, ef in entries)


site_ok = all(o is not None and allowed_site(f, o, v) for _, f, o, v in wr_sites)
check(site_ok, f"every gpu_wr32 call site is on the S{step} allow-list ({len(wr_sites)} sites)")
w13 = [(f, v) for _, f, o, v in wr_sites if o == BAR1_BLOCK]
check(w13 == ([("bar1_phys", 0)] if step >= 9 else []), f"W13 BAR1 block written once, value 0, in bar1_phys (S9) {w13}")
b1ref = sorted({func_of(a) for a, t in reach if re.search(rf"\b0x{BAR1_BLOCK:x}\b", t)})
check(b1ref == (["bar1_phys", "fb_page"] if step >= 9 else []),
      f"BAR1 block offset used only in bar1_phys (write) and fb_page (read) {b1ref}")
check(step >= 4 or not wr_sites, "S2/S3: no gpu_wr32 call sites")

# Test seams and GUIDs.
for needle, what in [(b"TEST BUILD", "SIM banner"), (b"DUMPB", "DUMP strings"), (b"SIM:", "SIM messages"),
                     (struct.pack("<I", 0x11e81234), "edu device id")]:
    check(needle not in img, f"no {what} in the image")
hexs = img.hex()
for name, g, want in [("EFI_PCI_IO_PROTOCOL", "00b2f54cb868a54c9eecb23e3f50029a", True),
                      ("EFI_LOADED_IMAGE_PROTOCOL", "a1311b5b6295d2118e3f00a0c969723b", True),
                      ("EFI_SIMPLE_FILE_SYSTEM_PROTOCOL", "225b4e965964d2118e3900a0c969723b", True),
                      ("EFI_FILE_INFO", "926e57093f6dd2118e3900a0c969723b", True),
                      ("EFI_SIMPLE_TEXT_INPUT_EX_PROTOCOL", "34759edd62779846 8c14f58517a625aa".replace(" ", ""), True),
                      ("EFI_BLOCK_IO_PROTOCOL", "215b4e965964d2118e3900a0c969723b", False),
                      ("EFI_DISK_IO_PROTOCOL", "715134ce0bbad2118e4f00a0c969723b", False),
                      ("EFI_GLOBAL_VARIABLE", "61dfe48bca93d211aa0d00e098032b8c", False)]:
    check((g in hexs) == want, f"{name} {'present' if want else 'absent'}")

# BMB_PROBE: no new GPU access, silent from the B8 marker, watchdog values.
check(probe or b"B8 PROBE:" not in img, "no probe code in the image" if not probe else "probe image (--probe)")
log = step >= 7 and not probe
check(log == (b"B8 LOG: console unused" in img), "RAM log marker in the image iff plain S7+")


def call_graph():
    targets = {v: k for k, v in addr.items() if "." not in k}
    out = {}
    for a, t in reach:
        m = re.match(r"(call|jmp) 0x([0-9a-f]+)\b", t)
        if m and int(m[2], 16) in targets and func_of(int(m[2], 16)) != func_of(a):
            out.setdefault(func_of(a), set()).add(targets[int(m[2], 16)])
    return out


callees = call_graph()


def calls_in(fname):
    return callees.get(fname, set())


def before_call(fname, callee, n=6):
    for i, (a, t) in enumerate(reach):
        if func_of(a) == fname and re.match(rf"call 0x{addr[callee]:x}\b", t):
            return [x for _, x in reach[max(0, i - n):i]]
    return []


if x570e:
    # Reject a generic GB20x image even if its only installed GPU happens
    # to be a PRO 5000. Both IDs must gate the first BAR0 read in discovery.
    scan = before_call("find_gpu", "gpu_rd32", 24)
    gates = [i for i, t in enumerate(scan) if t in ("cmp eax, 0x2bb310de", "cmp eax, 0x204d")]
    check([scan[i] for i in gates] == ["cmp eax, 0x2bb310de", "cmp eax, 0x204d"]
          and all(scan[i + 1].startswith("jne ") for i in gates)
          and scan[gates[0] + 1] == scan[gates[1] + 1]
          and "mov edx, 0x2c" in scan[gates[0]:gates[1]],
          "X570-E: nonmatching PCI ID and subsystem device skip to the next handle before BAR0")
    b0 = [t for a, t in reach if func_of(a) == "b0_preflight"]
    check("cmp ebx, 0xb000" in b0 and "cmp ebx, 0xc000" in b0,
          "X570-E: B0 checks usable memory on the 48 GiB board")
    check(any(t == "mov qword ptr [rdi + 0x80], 0x8900000" for a, t in reach if func_of(a) == "build_wpr_meta"),
          "X570-E: GSP heap request is 137 MiB for 48 GiB GB202")
    if step >= 9:
        check(any("0x20000000" in t and t.startswith("cmp qword ptr") for t in b0)
              and not any(t in ("add edi, 0x502c90", "add edi, 0x502c98")
                          for a, t in reach if func_of(a) == "gr_regs"),
              "X570-E: B0 checks the BAR1 aperture and diagnostics skip the 5090-specific GPC probes")


GPU_PATHS = {"gpu_rd32", "gpu_wr32", "dump_gsp_state", "b9_report", "bm_off", "bm_enable", "bm_restore",
             "print_wpr2", "dump_fsp_scratch", "print_flush", "doorbell", "chk_unloaded", "chk_halted",
             "b10_unload", "b11_reads", "queue_unload", "fb_page"}
# Everything that can run between the marker and the exit screen or replay.
AFTER = ["b8_init_done", "chk_statq", "event_detail", "print_bytes", "print_text", "sequencer_log",
         "init_fail_report", "dump_queues", "dump_logs", "dump_full_logs", "dump_gsp_state", "b9_report",
         "b10_unload", "chk_unloaded", "chk_halted", "b11_reads", "bm_off", "bm_restore", "free_all", "x0", "x1",
         "probe_chk", "probe_tick", "led_show", "status"]


def quiet_gates(gated):
    gate = rf"cmp byte ptr \[rip \+ 0x[0-9a-f]+\], 0x0 # 0x{addr['quiet']:x}$"
    first = {f: [t for a, t in reach if func_of(a) == f][:2] for f in gated}
    ungated = [f for f, t in first.items() if not (re.match(gate, t[0]) and t[1].startswith("jne"))]
    check(not ungated, f"{', '.join(gated)} start with the quiet test {ungated}")
    return first


if probe:
    def code_of(image, a):
        lo, hi = a["efi_call"], min(a["allow_list"], a["reloc_page"])
        skip = (a["fw_names"], a["radix3_build"])
        return [(x, t) for x, t in disasm_bytes(image) if lo <= x < hi and not skip[0] <= x < skip[1]]

    def disasm_bytes(image):
        with tempfile.NamedTemporaryFile(suffix=".efi") as f:
            f.write(image)
            f.flush()
            return disasm(f.name)

    p_func = make_func_of(plain_addr)
    p_reach = code_of(plain_img, plain_addr)
    for target in ("gpu_rd32", "gpu_wr32"):
        mine = Counter((f, o, v) for _, f, o, v in gpu_sites(reach, addr, func_of, target))
        plain = Counter((f, o, v) for _, f, o, v in gpu_sites(p_reach, plain_addr, p_func, target))
        check(mine == plain, f"{target} call sites equal the plain S{step} image's ({sum(mine.values())} sites)"
              + ("" if mine == plain else f" extra {mine - plain} missing {plain - mine}"))
    mine = Counter((f, t) for _, f, t, _ in sites if t.startswith("PciIo"))
    plain = Counter((f, t) for _, f, t, _ in efi_sites(p_reach, plain_addr, p_func) if t.startswith("PciIo"))
    check(mine == plain, f"PciIo call sites equal the plain S{step} image's ({sum(mine.values())} sites)")

    check("dump_gsp_state" not in calls_in("init_fail_report"), "init_fail_report does not call dump_gsp_state")
    gpu_paths = GPU_PATHS
    pfuncs = sorted(k for k, v in addr.items() if k.startswith("probe_") and "." not in k
                    and addr["efi_call"] <= v < addr["allow_list"])
    bad = {f: sorted(calls_in(f) & gpu_paths) for f in pfuncs if calls_in(f) & gpu_paths}
    check(pfuncs and not bad, f"probe functions {pfuncs} call no GPU path {bad}")
    print("  probe_exit calls:", sorted(calls_in("probe_exit")), "probe_chk calls:", sorted(calls_in("probe_chk")))
    pe = [(f, t) for _, f, t, _ in sites if f in pfuncs]
    check(pe == [("probe_watchdog", "BootServices+256")], f"probe functions call firmware only for SetWatchdogTimer {pe}")
    con = sorted({f for _, f, t, _ in sites if t.startswith("ConOut")})
    check(set(con) <= {"entry", "status", "cls", "puts", "puts16"}, f"ConOut call sites only in {con}")
    first = quiet_gates(("status", "cls", "puts", "puts16", "hold") + (("x0",) if step == 7 else ()))
    if step == 7:
        check(re.match(rf"jne 0x{addr['x1']:x}\b", first["x0"][1]) is not None, f"x0 sends a silent X2 to x1 {first['x0']}")
    # Everything that can run between the marker and probe_exit: none may re-arm the 120 s watchdog
    # (hold does, but returns at once while silent: the quiet test above).
    rearm = sorted(f for f in AFTER if f in addr and "watchdog" in calls_in(f))
    check(not rearm, f"no 120 s watchdog re-arm after the marker {rearm}")
    if step == 7:
        polls = {"b10_unload": "probe_chk", "chk_unloaded": "probe_tick", "chk_halted": "probe_tick"}
        miss = [f for f, c in polls.items() if c not in calls_in(f)]
        check(not miss, f"B10 polls count turns and keep the heartbeat (b10_unload -> probe_chk, chk_* -> probe_tick) {miss}")
        check("chk_statq" not in calls_in("b10_unload"), "b10_unload polls through probe_chk only")

    wd_mark, wd_hang = (240, 100) if step == 6 else (180, 160)
    check(f"mov edi, {wd_mark:#x}" in before_call("probe_b8_start", "probe_watchdog"),
          f"watchdog {wd_mark} s at the B8 marker")
    check(f"add edi, {wd_hang:#x}" in before_call("probe_exit", "probe_watchdog", 4),
          f"exit-screen watchdog = outcome + {wd_hang} s, less the counted wait")
    key = {6: b"   20 GSP_INIT_DONE result 0         40 GSP_INIT_DONE result nonzero",
           7: b"  120 unload reply result nonzero    140 no unload reply in 10 s"}.get(step)
    check(key is not None and key in img, "code key in the image")

if log:
    hang = b"  460-600 watchdog" if step >= 8 else b"  460-580 watchdog"
    check(b"  360 unload ok, GSP halted, BM off" in img and hang + b": stuck in the replay" in img,
          "RAM log code key in the image (LOG_BASE_S 260)")
    if step >= 9:
        check(b"  440 M1 or M2 failed" in img, "S9 code key names 440 = M1 or M2 failed, unload ok")
    elif step >= 8:
        check(b"  440 M1 RM objects failed" in img, "S8 code key names 440 = M1 failed, unload ok")
    absent = [f for f in ("probe_exit", "probe_b8_start", "probe_key") if f in addr]
    check(not absent, f"no probe-only function in the log image {absent}")
    first = quiet_gates(("status", "cls", "puts", "puts16", "hold", "x0"))
    check(re.match(rf"jne 0x{addr['x1']:x}\b", first["x0"][1]) is not None, f"x0 sends a silent X2 to x1 {first['x0']}")
    check("log_exit" in calls_in("x1"), "x1 calls log_exit while silent")
    # run: from the call to b8_init_done to the call to bm_off, no way out but through B10 and B12.
    run_ins = [(a, t) for a, t in reach if func_of(a) == "run"]
    idx = {k: next((i for i, (a, t) in enumerate(run_ins) if re.match(rf"call 0x{addr[k]:x}\b", t)), None)
           for k in ("b8_init_done", "log_b10_start", "b10_unload", "b11_reads", "bm_off")
           + (("b9_report", "m1_rm", "m1_summary") if step >= 8 else ()) + (("m2_summary",) if step >= 9 else ())}
    exits = {addr[k]: k for k in ("x0", "x1", "x0_free", "x0_flush") if k in addr}
    leave = [(hex(a), t) for a, t in run_ins[idx["b8_init_done"]:idx["bm_off"]]
             if (m := re.match(r"j\w+ 0x([0-9a-f]+)\b", t)) and int(m[1], 16) in exits] \
        if None not in idx.values() else ["missing call"]
    check(None not in idx.values() and idx["b8_init_done"] < idx["log_b10_start"] < idx["b10_unload"]
          < idx["b11_reads"] < idx["bm_off"] and not leave,
          f"run: every way out of b8_init_done reaches b10_unload and bm_off {idx} {leave}")
    if step >= 8:
        check(None not in idx.values() and idx["b9_report"] < idx["m1_rm"] < idx["log_b10_start"]
              < idx["m1_summary"] < idx["b10_unload"],
              f"run: m1_rm after B9, before log_b10_start; m1_summary on the final screen {idx}")
        mfuncs = sorted(k for k, v in addr.items() if (k.startswith("m_") or k.startswith("m1_")) and "." not in k
                        and addr["efi_call"] <= v < addr["allow_list"])
        gpu = {f: sorted(calls_in(f) & (GPU_PATHS - {"doorbell"})) for f in mfuncs if calls_in(f) & (GPU_PATHS - {"doorbell"})}
        check(mfuncs and not gpu and "doorbell" in calls_in("m_rpc"),
              f"M1 functions {mfuncs} reach the GPU only through the W8 doorbell {gpu}")
        check("probe_chk" in calls_in("m_rpc") and "chk_statq" not in calls_in("m_rpc"),
              "M1 replies polled through probe_chk (turn count, heartbeat)")
        mfw = sorted({(f, t) for _, f, t, _ in sites if f in mfuncs})
        check(all(t == "BootServices+248" for _, t in mfw), f"M1 functions call firmware only for Stall {mfw}")
        AFTER = AFTER + mfuncs
    if step >= 9:
        check(None not in idx.values() and idx["m1_summary"] < idx["m2_summary"] < idx["b10_unload"],
              f"run: m2_summary after m1_summary, before b10_unload {idx}")
        # S9c: bar1_phys after B9 (edi 1: may go live) and in x1 before log_exit (edi 0); nowhere else.
        callers = sorted(func_of(a) for a, t in reach if re.match(rf"call 0x{addr['bar1_phys']:x}\b", t))
        check(callers == ["run", "x1"], f"bar1_phys called once from run and once from x1 {callers}")
        b1 = [i for i, (a, t) in enumerate(run_ins) if re.match(rf"call 0x{addr['bar1_phys']:x}\b", t)]
        check(b1 and idx["b9_report"] < b1[0] < idx["m1_rm"] and run_ins[b1[0] - 1][1] == "mov edi, 0x1",
              f"run: bar1_phys(1) after b9_report, before m1_rm {b1}")
        x1_ins = [t for a, t in reach if func_of(a) == "x1"]
        xb = [i for i, t in enumerate(x1_ins) if re.match(rf"call 0x{addr['bar1_phys']:x}\b", t)]
        xl = [i for i, t in enumerate(x1_ins) if re.match(rf"call 0x{addr['log_exit']:x}\b", t)]
        check(xb and xl and xb[0] + 1 == xl[0] and x1_ins[xb[0] - 1] == "xor edi, edi",
              f"x1: bar1_phys(0) right before log_exit {xb} {xl}")
        bp = [t for a, t in reach if func_of(a) == "bar1_phys"]
        gp = sorted(calls_in("bar1_phys") & GPU_PATHS)
        check(gp == ["gpu_rd32", "gpu_wr32"], f"bar1_phys reaches the GPU only through gpu_rd32/gpu_wr32 {gp}")
        live = addr["lg_live"]
        sets = [(func_of(a), t.split(", ")[-1].split(" #")[0]) for a, t in reach
                if re.search(rf"# 0x{live:x}$", t) and t.startswith("mov byte ptr")]
        gate = next((i for i, t in enumerate(bp) if t == "test eax, 0xe00"), None)
        lset = next((i for i, t in enumerate(bp) if re.search(rf"# 0x{live:x}$", t)), None)
        check(sets == [("bar1_phys", "0x1")], f"lg_live set (to 1) only in bar1_phys {sets}")
        check(gate is not None and lset is not None and gate < lset and bp[gate + 1].startswith("jne"),
              "bar1_phys sets lg_live only past the read-back test (MODE and TARGET bits 0xE00 clear)")
        pt = [t for a, t in reach if func_of(a) == "puts"]
        tee = [i for i, t in enumerate(pt) if re.search(rf"# 0x{live:x}$", t)]
        check(len(tee) == 1 and pt[tee[0] - 1].startswith(f"call 0x{addr['probe_append']:x}")
              and pt[tee[0] + 1].startswith("jne") and pt[tee[0] + 2] == "ret",
              f"puts while quiet: probe_append always, ConOut only when lg_live {tee}")
        check({"m2_run", "m2_release"} <= calls_in("m1_rm"), "m1_rm calls m2_run (client up) and m2_release")
        m2funcs = sorted(k for k, v in addr.items() if k.startswith("m2_") and "." not in k
                         and addr["efi_call"] <= v < addr["allow_list"])
        gpu = {f: sorted(calls_in(f) & GPU_PATHS) for f in m2funcs if calls_in(f) & GPU_PATHS}
        check(m2funcs and gpu == {"m2_submit": ["gpu_wr32"], "m2_vram": ["fb_page"]},
              f"M2 functions {len(m2funcs)} reach BAR0 only through m2_submit's W12 write, BAR1 only through "
              f"m2_vram's fb_page {gpu}")
        # S9l: fb_page, the one BAR1 access (ledger 08:12Z: VRAM RM gave our client only). Every bound and
        # guard sits before its first firmware call; both PciIo calls take BarIndex 1 and the checked address.
        fbp = [t for a, t in reach if func_of(a) == "fb_page"]
        fcall = next((i for i, t in enumerate(fbp) if re.match(rf"call 0x{addr['efi_call']:x}\b", t)), len(fbp))
        pre = fbp[:fcall]
        def ref(sym, off=0):
            return any(re.search(rf"# 0x{addr[sym] + off:x}$", t) for t in pre)
        rd = [o for _, f, o, _ in gpu_sites(reach, addr, func_of, "gpu_rd32") if f == "fb_page"]
        gate = next((i for i, t in enumerate(pre) if t == "test eax, 0xe00"), None)
        # X570-E: 6 upper pages, 64 PTs (128 MiB arena) and 96 PD0s (48 GiB FB).
        twin = 0xa6000 if x570e else 0x85000
        guards = {"4 KB aligned": "test ebx, 0xfff" in pre, "m2_fb": ref("m2_fb"), "m2_tbase": ref("m2_tbase"),
                  "m2_tbytes": ref("m2_tbytes"), "F_PT 0x100000": "add rax, 0x100000" in pre,
                  f"M2_TWIN {twin:#x}": f"cmp rcx, {twin:#x}" in pre, "FB BAR length (bar_len+8)": ref("bar_len", 8),
                  "WPR2 LO/HI then BAR1 block read": rd == [0x1fa824, 0x1fa828, BAR1_BLOCK],
                  "BAR1 physical gate": gate is not None and pre[gate + 1].startswith("jne")}
        check(all(guards.values()), f"fb_page checks bounds, WPR2 and BAR1 physical before any BAR1 access "
              f"{[k for k, v in guards.items() if not v]}")
        check(0x100000 + twin <= 0x200000, "fb_page table window [F_PT, F_PT + M2_TWIN) below A_CTX")
        fsites = [(t, w) for _, f, t, w in sites if f == "fb_page"]
        check(sorted(t for t, _ in fsites) == ["PciIo+16", "PciIo+24"]
              and all("mov edx, 0x1" in w and "mov rcx, rbx" in w for _, w in fsites),
              f"fb_page: one Mem.Write and one Mem.Read, BarIndex 1, offset the checked FB address {fsites}")
        check(calls_in("fb_page") == {"gpu_rd32", "efi_call"}, f"fb_page calls only gpu_rd32 and efi_call "
              f"{sorted(calls_in('fb_page'))}")
        fcallers = sorted({func_of(a) for a, t in reach if re.match(rf"(call|jmp) 0x{addr['fb_page']:x}\b", t)})
        vcallers = sorted({func_of(a) for a, t in reach if re.match(rf"(call|jmp) 0x{addr['m2_vram']:x}\b", t)})
        want_fb = ["eh_fb_page", "m2_vram"] if engine else ["m2_vram"]
        check(fcallers == want_fb and vcallers == ["m2_check", "m2_tables"],
              f"fb_page called only from {want_fb}, m2_vram only from m2_tables and m2_check {fcallers} {vcallers}")
        rpc = sorted(f for f in m2funcs if calls_in(f) & {"m_rpc", "m_alloc", "m_ctl"})
        check(rpc, f"M2 RPCs ride M1's m_rpc/m_alloc/m_ctl (W8 doorbell, probe_chk polls) {rpc}")
        m2fw = sorted({(f, t) for _, f, t, _ in sites if f in m2funcs})
        okfw = {"BootServices+248", "PciIo+72", "PciIo+80", "PciIo+88", "PciIo+96"}
        check(m2fw and all(t in okfw for _, t in m2fw),
              f"M2 functions call firmware only for Stall and PciIo Map/Unmap/AllocateBuffer/FreeBuffer {m2fw}")
        AFTER = AFTER + m2funcs
        # S9d: gsp_stuck (m_rpc timeout path, once per boot) only reads.
        seen, todo = set(), ["gsp_stuck"]
        while todo:
            f = todo.pop()
            if f not in seen:
                seen.add(f)
                todo += sorted(calls_in(f) - {"gpu_rd32", "gpu_wr32"})
        wr = sorted(f for f in seen if "gpu_wr32" in calls_in(f))
        check("gsp_stuck" in addr and "gsp_stuck" in calls_in("m_rpc") and not wr,
              f"gsp_stuck: called from m_rpc, no gpu_wr32 anywhere below it ({len(seen)} functions) {wr}")
        AFTER = AFTER + ["gsp_stuck"]
        # S9g: gsp_log_mark (every m_rpc send) reads host memory only: no calls, so no GPU access.
        check("gsp_log_mark" in addr and "gsp_log_mark" in calls_in("m_rpc") and not calls_in("gsp_log_mark"),
              f"gsp_log_mark: called from m_rpc, calls nothing {sorted(calls_in('gsp_log_mark'))}")
        AFTER = AFTER + ["gsp_log_mark"]
        # S9t: gr_regs (after the golden object in m2_run, and in gsp_stuck) only reads.
        seen, todo = set(), ["gr_regs"]
        while todo:
            f = todo.pop()
            if f not in seen:
                seen.add(f)
                todo += sorted(calls_in(f) - {"gpu_rd32", "gpu_wr32"})
        wr = sorted(f for f in seen if "gpu_wr32" in calls_in(f))
        gcallers = sorted({func_of(a) for a, t in reach
                           if "gr_regs" in addr and re.match(rf"(call|jmp) 0x{addr['gr_regs']:x}\b", t)})
        check("gr_regs" in addr and "gpu_rd32" in calls_in("gr_regs") and not wr
              and gcallers == ["gsp_stuck", "m2_run"],
              f"gr_regs: called from gsp_stuck and m2_run only, no gpu_wr32 anywhere below it {gcallers} {wr}")
        AFTER = AFTER + ["gr_regs"]
    check("probe_chk" in calls_in("b8_init_done") and "chk_statq" not in calls_in("b8_init_done"),
          "B8 polls through probe_chk (turn count, heartbeat)")
    polls = {"b10_unload": "probe_chk", "chk_unloaded": "probe_tick", "chk_halted": "probe_tick"}
    miss = [f for f, c in polls.items() if c not in calls_in(f)]
    check(not miss and "chk_statq" not in calls_in("b10_unload"), f"B10 polls count turns {miss}")
    lfuncs = sorted(k for k, v in addr.items() if (k.startswith("log_") or k.startswith("probe_")) and "." not in k
                    and addr["efi_call"] <= v < addr["allow_list"])
    rearm = sorted(f for f in AFTER + lfuncs if f in addr and "watchdog" in calls_in(f))
    check(not rearm, f"no 120 s watchdog re-arm after the marker {rearm}")
    bad = {f: sorted(calls_in(f) & GPU_PATHS) for f in lfuncs if calls_in(f) & GPU_PATHS}
    check(lfuncs and not bad, f"log functions {lfuncs} call no GPU path {bad}")
    fw_calls = sorted({(f, t) for _, f, t, _ in sites if f in lfuncs})
    check(fw_calls == [("log_exit", "ConIn+8"), ("log_wait", "ConIn+8"), ("probe_watchdog", "BootServices+256")],
          f"log functions call firmware only for SetWatchdogTimer and ReadKey {fw_calls}")
    con = sorted({f for _, f, t, _ in sites if t.startswith("ConOut")})
    check(set(con) <= {"entry", "status", "cls", "puts", "puts16"}, f"ConOut call sites only in {con}")
    check("mov edi, 0xb4" in before_call("log_b8_start", "probe_watchdog"), "watchdog 180 s at the B8 marker")
    check("add edi, 0xa0" in before_call("log_exit", "probe_watchdog", 4),
          "replay watchdog = outcome + 160 s, less the counted wait")
    check("add eax, 0x104" in [t for a, t in reach if func_of(a) == "log_exit"][:8],
          "reset at LOG_BASE_S 260 + 20 s * code")
if engine:
    # Firmware through the SNP driver gateway (drivers/net_snp/snp.inc ns_boot/ns_snp -> net_snp_efi).
    nglob = {addr["net_snp_bs"]: "BootServices", addr["net_snp"]: "SNP"}
    regsrc, ns = {}, []
    for a, t in reach:
        m = re.match(r"mov (rdi|rax), qword ptr \[rip \+ 0x[0-9a-f]+\] # 0x([0-9a-f]+)", t)
        if m:
            regsrc[m[1]] = nglob.get(int(m[2], 16), "?")
            continue
        m = re.match(r"mov rax, qword ptr \[(rdi|rax) \+ 0x([0-9a-f]+)\]", t)
        if m:
            regsrc["rax"] = f"{regsrc.get(m[1], '?')}+{int(m[2], 16)}"
            continue
        if re.match(rf"(call|jmp) 0x{addr['net_snp_efi']:x}\b", t):
            ns.append((hex(a), func_of(a), regsrc.get("rax", "?")))
    print("engine: net_snp_efi sites by object+slot (count):")
    for k, v in sorted(Counter(x[2] for x in ns).items()):
        print(f"  {v:3d} {k}")
    # FreePool, HandleProtocol, LocateDevicePath, LoadImage, StartImage, Stall, Connect/DisconnectController,
    # LocateHandleBuffer; SNP Start, Stop, Initialize, Shutdown, ReceiveFilters, GetStatus, Transmit, Receive.
    ok_ns = {"BootServices": {72, 152, 184, 200, 208, 248, 264, 272, 312}, "SNP": {8, 16, 24, 40, 48, 88, 96, 104}}
    if direct:
        ok_ns["BootServices"] -= {200, 208, 272}
        if intel:
            ok_ns["BootServices"] |= {200, 208, 224}
    # The NIC's own PciIo (a HandleProtocol result, not [pci_io]): Pci.Read and GetLocation in net_snp_pci_id.
    nic_pci = {("net_snp_pci_id", "?+48"), ("net_snp_pci_id", "?+112")}
    snp_funcs = set(re.findall(r"^([A-Za-z_]\w*):", (root / "drivers/net_snp/snp.inc").read_text(), re.M))
    bad_ns = [x for x in ns if x[1] not in snp_funcs or not ((x[1], x[2]) in nic_pci or ("+" in x[2]
              and int(x[2].split("+")[1]) in ok_ns.get(x[2].split("+")[0], set())))]
    check(ns and not bad_ns, f"engine: net_snp_efi only from drivers/net_snp/snp.inc, BootServices/SNP slots in its "
          f"allow-list, NIC PciIo Pci.Read/GetLocation only in net_snp_pci_id {bad_ns}")
    li = sorted({x[1] for x in ns if x[2] in ("BootServices+200", "BootServices+208")})
    if intel:
        audit_intel_driver(ns)
    elif direct:
        connect = [f for _, f, t in ns if t == "BootServices+264"]
        check(not li and "net_snp_load_ipxe" not in addr and connect == ["net_snp_connect_fw"],
              "X570-E: only net_snp_connect_fw can bind a NIC, without loading an external driver")
    else:
        check(li == ["net_snp_load_ipxe"], f"engine: LoadImage/StartImage only in net_snp_load_ipxe (iPXE NIC driver) {li}")
    # GPU access against the plain S9 image of the same source.
    with tempfile.NamedTemporaryFile(suffix=".efi") as f:
        f.write(plain_img)
        f.flush()
        pins = disasm(f.name)
    pfunc = make_func_of(plain_addr)
    preach = [(a, t) for a, t in pins if a < plain_addr["allow_list"]
              and not plain_addr["fw_names"] <= a < plain_addr["radix3_build"]]
    for tgt in ("gpu_wr32", "gpu_rd32"):
        e = Counter(x[1:] for x in gpu_sites(reach, addr, func_of, tgt))
        p = Counter(x[1:] for x in gpu_sites(preach, plain_addr, pfunc, tgt))
        check(e == p, f"engine: {tgt} call sites equal the plain S9 image's ({sum(p.values())}) {sorted((e - p).items())}")
    callers = lambda rch, ad, fo: Counter(fo(a) for a, t in rch if re.match(rf"(call|jmp) 0x{ad['m2_submit']:x}\b", t))
    extra = callers(reach, addr, func_of) - callers(preach, plain_addr, pfunc)
    check(set(extra) == {"eh_submit"}, f"engine: m2_submit (the only W12 writer) gains callers only in eh_submit {dict(extra)}")
    mem = lambda ss: Counter((f, t) for _, f, t, _ in ss if t in ("PciIo+16", "PciIo+24"))
    psites = efi_sites(preach, plain_addr, pfunc)
    check(mem(sites) == mem(psites), f"engine: PciIo Mem.Read/Mem.Write sites equal the plain S9 image's {sorted(mem(sites))}")
    # The engine blob (m3/ dense or m5/ qwen35-moe linked for bare metal).
    blob = (root / blob_bin).read_bytes()
    check(img.count(blob) == 1, f"engine: the image embeds {blob_bin} once ({len(blob)} bytes)")
    with tempfile.TemporaryDirectory() as btmp:
        repacked_path = Path(btmp) / "repacked.bin"
        rp = subprocess.run([sys.executable, str(root / "m3/m3_blob.py"), str(root / blob_elf), str(repacked_path)],
                            capture_output=True, text=True)
        repacked = repacked_path.read_bytes() if rp.returncode == 0 and repacked_path.exists() else None
    check(repacked == blob, f"engine: {blob_elf} repacks via m3/m3_blob.py byte-identical to {blob_bin} ({len(blob)} bytes)")
    _bi = ["--x86-asm-syntax=intel"] if ("LLVM" in subprocess.run(["objdump", "--version"], capture_output=True, text=True).stdout or "Apple" in subprocess.run(["objdump", "--version"], capture_output=True, text=True).stdout) else ["-M", "intel"]
    bdis = subprocess.run(["objdump", "-d", "-j", ".text", *_bi, str(root / blob_elf)],
                          capture_output=True, text=True).stdout
    btxt, bfn, prev = [], None, ""
    for line in bdis.splitlines():
        m = re.match(r"^[0-9a-f]+ <([^>]+)>:", line)
        if m:
            bfn = m[1].split(".")[0]
            continue
        m = re.match(r"^\s*[0-9a-f]+:\s+(?:[0-9a-f]{2} )+\s*\t?(.*)$", line)
        if m:
            t = re.sub(r"\s+", " ", m[1].strip())
            btxt.append((bfn, prev, t))
            prev = t
    # shared/syscalls.asm sys_exit_group: hlt after the exit call, which bm_linux_syscall never returns from.
    dead_hlt = lambda f, pv, t: t == "hlt" and f == "sys_exit_group" and pv.startswith("call") and "bm_linux_syscall" in pv
    bbad = [(f, t) for f, pv, t in btxt if (re.match(r"^(syscall|sysenter|int\b|int3|into)", t) or pio.match(t)
                                            or priv.match(t)) and not dead_hlt(f, pv, t)]
    check(any(f == blob_entry for f, _, _ in btxt) and not bbad,
          f"engine: blob code ({blob_entry}, {len(btxt)} instructions) has no syscall, int, port I/O "
          f"or privileged instruction {bbad[:4]}")
    if os_session:
        audit_m5_bindings(btxt)
print(f"{'PASS' if not fails else 'FAIL'}: S{step} fw {fw}{' probe' if probe else ''}, {len(fails)} failures")
sys.exit(1 if fails else 0)
