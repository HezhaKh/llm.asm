; ============================================================================
; bm_qwen35_main.asm: the M5 engine blob's own code ([bm-engine]).
;
; Relocatable static ELF64 (linked with ld -q + m3/m3_blob.py, loaded below
; 2 GiB by gb20x_m3.inc) wrapping the unmodified qwen35-moe engine
; (kernels/sm86/qwen35-moe with -DSASS_SM120) and our VRAM-resident SM120
; device layer (m5/m5_device.asm) on the GB20x engine HAL (m3/m3_env.inc):
;   - fninit at entry for x87 RoPE frequency generation in host_graph.asm;
;   - raw Linux syscalls in shared/ + nvrm_weak.o + host_sampling.asm route
;     through bm_linux_syscall (fxsave64/fxrstor64 preserves x87 + SSE);
;   - nvrm.o's GPU entry points are weakened at link time and defined here on
;     m3_env.inc; nvrm's CPU-only gpu_fill_qmd_base and gpu_qmd_to_v5 run
;     verbatim.
;
; bm_qwen35_entry(rdi = m3_env):
;   1. Loads the GGUF model into VRAM (gg_open, graph_init, tokenizer_init,
;      device_init, graph_alloc) and prints VRAM placement addresses.
;   2. Runs Prompt A (--no-think "Name the capital of France.", -n 32, greedy)
;      printing Prompt token IDs, Output text, Gen token IDs and decode ms.
;   3. Runs short throughput self-bench (pp512 + tg128 via eh_tsc_ms),
;      printing "M5 BENCH: pp512 ... tok/s, tg128 ... tok/s".
;   4. Clears state and runs the desktop through the shared Qwen llm_ops,
;      or exposes bm_qwen35_generate to the standalone HTTP image.
; ============================================================================

bits 64
default rel

%define CHUNK 512
%include "constants.inc"
%include "nvrm_consts.inc"
%include "m3_env.inc"
%include "p20_flags.inc"

%define SELFTEST_N          32
%define HTTP_DEFAULT_TOKENS 512
%define HTTP_MAX_CAP        4096
%define M5_TEXT_CAP         262144
%define M5_CONTEXT          16384
%define M5_OS_CONTEXT       65536
%define M5_Q8_CONTEXT       262144
%define M5_Q8_FILE_BYTES    36903139968
%define M5_THINK_LOW        256
%define M5_THINK_HIGH       2048
%define SYS_getrandom       318

; net/http_openai.inc request / stats layouts
%define HREQ_MSGS_PTR       0
%define HREQ_MSG_COUNT      8
%define HREQ_MAX_TOKENS     16
%define HREQ_STREAM_CB      24
%define HREQ_CB_CTX         32
; M5 extensions in the last three qwords of net_state.inc's http_gen_req.
; HTTP leaves effort zero. These fields are separate from the stream context.
%define HREQ_EFFORT         40          ; 0 off, 1 low, 2 high
%define HREQ_THINK_USED     48          ; out: generated reasoning tokens
%define HREQ_THINK_CB       56          ; optional (used, budget) -> 0 to stop
%define HTTP_MSG_ENTRY_SZ   24
%define HSTAT_PROMPT_TOKS   0
%define HSTAT_COMP_TOKS     8
%define HSTAT_TPS10         16
%define HSTAT_FINISH        24

; Auto-generated from kernels.o so ghi/q35-speed kernel drops compile untouched.
%include "k_externs.inc"

extern g_gpu
extern gpu_fill_qmd_base, gpu_qmd_to_v5
extern sys_openat_ro, sys_close, sys_fstat, sys_mmap_file, sys_write_all
extern sys_clock_ns, sys_write_str, sys_print_u64, sys_print_hex64
extern str_len, str_eq, parse_u64, parse_f32, exp_f64
extern write_cstr, write_u64, write_f64_2dp

global bm_qwen35_entry
global bm_linux_syscall
global gpu_init, gpu_alloc, gpu_submit_compute, gpu_submit_copy, gpu_wait_u64, gpu_dma_copy

section .rodata
k_model:      db "model.gguf",0
k_banner:     db "M5 blob: qwen35-moe engine (SASS_SM120, VRAM-resident) on the GB20x engine HAL",10,0
k_load_ok:    db "M5 model loaded, ms ",0
k_vram_hdr:   db "M5 VRAM: prog=",0
k_vram_qmd:   db " qmd=",0
k_vram_qmd5:  db " qmd5=",0
k_vram_dec:   db " dec=",0
k_vram_dec5:  db " dec5=",0
k_vram_rope:  db " rope=",0
k_vram_state: db " state=",0
k_vram_tids:  db " tids=",0
k_vram_ctrl:  db " ctrl=",0
k_sel_a:      db "=== A chat (--no-think)",10,0
k_prompt_a:   db "Name the capital of France.",0
k_in_ids:     db "Prompt token IDs: ",0
k_out:        db "--- Output ---",10,0
k_gen_ids:    db 10,"Gen token IDs: ",0
k_dec:        db "decode tokens ",0
k_ms:         db " ms ",0
k_bench_p128: db "M5 BENCH: pp128 ",0
k_bench_p512: db " tok/s, pp512 ",0
k_bench_t64:  db " tok/s, tg64 ",0
k_bench_t128: db " tok/s, tg128 ",0
k_bench_end:  db " tok/s",10,0
k_sp:         db " ",0
k_nl:         db 10,0
newline:      db 10,0
k_sys_bad:    db "M5 unhandled syscall ",0
k_role_sys:   db "system",10
k_role_user:  db "user",10
k_role_asst:  db "assistant",10
k_lf:         db 10
k_double_lf:  db 10,10
align 8
d_sec_scale:  dq 1.0e9

section .data
align 8
env:          dq 0
exit_rsp:     dq 0
sink_cb:      dq 0
sink_ctx:     dq 0
sink_stop:    dq 0
prefill_limit: dq CHUNK

section .bss
alignb 8
device:       resd 1
first_id:     resd 1
kv_half:      resb 1
use_imma:     resb 1
no_think:     resb 1
raw_mode:     resb 1
alignb 8
gen_count:    resq 1
chunk_in:     resq 1
chunk_rem:    resq 1
chunk_sz:     resq 1
load_t0:      resq 1
bench_t0:     resq 1
bench_pp128:  resq 1
bench_pp512:  resq 1
bench_tg64:   resq 1
bench_tg128:  resq 1
selftest_gen: resd SELFTEST_N

section .text

; ---------------------------------------------------------------------------
; Shared frame shape (six pushes) so fatal / exit_group unwinds cleanly.
; ---------------------------------------------------------------------------
%macro enter_blob 0
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    mov [rel exit_rsp],rsp
%endmacro

bm_qwen35_entry:
    enter_blob
    fninit
    mov [rel env],rdi
    mov qword [rdi+M3E_GENERATE],0
    mov qword [rel sink_cb],0
    ; sys_clock_ns uses the HAL's calibrated invariant TSC. Don't divide by
    ; zero or dereference missing OS buffers if the caller is incomplete.
    cmp qword [rdi+M3E_TSC_MS],0
    je .bad_env
    mov qword [rel max_seq],M5_CONTEXT
    cmp qword [rdi+M3E_OS_RUN],0
    je .configured
    cmp qword [rdi+M3E_HUD_METRICS],0
    je .bad_env
    cmp qword [rdi+M3E_LLM_OPS],0
    je .bad_env
    mov qword [rel max_seq],M5_OS_CONTEXT    ; graph_init checks the streamed Q8 profile
.configured:

    mov edi,2
    lea rsi,[rel k_banner]
    call write_cstr

    ; Engine configuration (FP16 KV, IMMA Tensor Cores, greedy, no-think).
    mov byte [rel use_imma],1
    mov byte [rel kv_half],1
    mov dword [rel device],0
    mov qword [rel gen_count],SELFTEST_N
    mov byte [rel no_think],1
    mov byte [rel raw_mode],0
    mov dword [rel temperature],0
    mov byte [rel mtp_disabled],1

    call sys_clock_ns
    mov [rel load_t0],rax

    lea rdi,[rel k_model]
    call gg_open
    call graph_init
    call tokenizer_init
    xor edi,edi
    call device_init
    call graph_alloc

    call sys_clock_ns
    sub rax,[rel load_t0]
    xor edx,edx
    mov ecx,1000000
    div rcx
    mov rbx,rax
    mov edi,2
    lea rsi,[rel k_load_ok]
    call write_cstr
    mov edi,2
    mov rsi,rbx
    call write_u64
    mov edi,2
    lea rsi,[rel k_nl]
    call write_cstr

    call m5_print_vram_map
    call m5_selftest
    call m5_benchmark
    call m5_clear_state

    mov rax,[rel env]
    cmp qword [rax+M3E_OS_RUN],0
    je .standalone
    ; Keep the outer eh_guard and exit_rsp live for the entire desktop.
    ; Never expose a second enter_blob path that would replace exit_rsp.
    call bm_extract_gguf_meta
    call bm_lookup_tool_tokens
    call bm_register_llm_ops
    mov rax,[rel env]
    and rsp,-16
    call [rax+M3E_OS_RUN]
    mov rsp,[rel exit_rsp]
    test eax,eax
    jz .os_failed
    xor eax,eax
    jmp blob_out
.os_failed:
    mov rax,-5                         ; firmware keyboard or HUD unavailable
    jmp blob_out
.bad_env:
    mov rax,-22
    jmp blob_out
.standalone:
    lea rcx,[rel bm_qwen35_generate]
    mov [rax+M3E_GENERATE],rcx
    xor eax,eax
blob_out:
    mov qword [rel sink_cb],0
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; ---------------------------------------------------------------------------
; Print VRAM placement map so hardware & QEMU logs prove every hot GPU buffer
; resolves in GDDR7 VRAM (0x20_0000_0000+) while ctrl stays in sysmem.
; ---------------------------------------------------------------------------
m5_print_vram_map:
    push rbx
    lea rdi,[rel k_vram_hdr]
    call sys_write_str
    mov rdi,[rel program]
    call sys_print_hex64
    lea rdi,[rel k_vram_qmd]
    call sys_write_str
    mov rdi,[rel qmd_pool]
    call sys_print_hex64
    lea rdi,[rel k_vram_qmd5]
    call sys_write_str
    mov rdi,[rel qmd_pool]
    call qmd5_delta
    add rax,[rel qmd_pool]
    mov rdi,rax
    call sys_print_hex64
    lea rdi,[rel k_vram_dec]
    call sys_write_str
    mov rdi,[rel dec_pool]
    call sys_print_hex64
    lea rdi,[rel k_vram_dec5]
    call sys_write_str
    mov rdi,[rel dec_pool]
    call qmd5_delta
    add rax,[rel dec_pool]
    mov rdi,rax
    call sys_print_hex64
    lea rdi,[rel k_vram_rope]
    call sys_write_str
    mov rdi,[rel rope_va]
    call sys_print_hex64
    lea rdi,[rel k_vram_state]
    call sys_write_str
    mov rdi,[rel vram_state_va]
    call sys_print_hex64
    lea rdi,[rel k_vram_tids]
    call sys_write_str
    mov rdi,[rel vram_token_ids_va]
    call sys_print_hex64
    lea rdi,[rel k_vram_ctrl]
    call sys_write_str
    mov rdi,[rel ctrl]
    call sys_print_hex64
    lea rdi,[rel k_nl]
    call sys_write_str
    pop rbx
    ret

; ---------------------------------------------------------------------------
; ABI-safe wrappers around internal qwen35-moe routines (which clobber
; callee-saved regs rbx/r12-r15).
; ---------------------------------------------------------------------------
m5_clear_state:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    call clear_state
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

m5_write_token:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    call write_token
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

m5_greedy_head:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    call greedy_head
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

m5_decode_step:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    call decode_step_and_head
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; ---------------------------------------------------------------------------
; m5_prefill_ids(rsi = token_ids, rdx = count): chunked forward in CHUNK steps.
; ---------------------------------------------------------------------------
m5_prefill_ids:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    mov [rel chunk_in],rsi
    mov [rel chunk_rem],rdx
.lp:
    mov rdx,[rel chunk_rem]
    test rdx,rdx
    jz .done
    mov rax,[rel prefill_limit]
    cmp rdx,rax
    cmova rdx,rax
    mov [rel chunk_sz],rdx
    mov rsi,[rel chunk_in]
    call forward
    mov rax,[rel chunk_sz]
    sub [rel chunk_rem],rax
    shl rax,2
    add [rel chunk_in],rax
    jmp .lp
.done:
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; ---------------------------------------------------------------------------
; ChatML encoding helper: append role + content + <|im_end|>\n to rdi (out_ids).
; m5_push_msg(rdi = out_cur, esi = role 0=sys/1=user/2=asst, rdx = text, rcx = len)
; -> rdi = updated out_cur.
; ---------------------------------------------------------------------------
m5_push_msg:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    mov r15,rdx                         ; text ptr
    mov rbp,rcx                         ; text len
    mov ebx,esi                         ; role
    mov eax,[rel tok_start]
    stosd
    cmp ebx,0
    je .sys
    cmp ebx,2
    je .asst
    lea rsi,[rel k_role_user]
    mov edx,5
    jmp .role
.sys:
    lea rsi,[rel k_role_sys]
    mov edx,7
    jmp .role
.asst:
    lea rsi,[rel k_role_asst]
    mov edx,10
.role:
    call encode_text
    test rbp,rbp
    jz .end_msg
    mov rsi,r15
    mov rdx,rbp
    call encode_text
.end_msg:
    mov eax,[rel tok_end]
    stosd
    lea rsi,[rel k_lf]
    mov edx,1
    call encode_text
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; Qwen3.5 assistant prefix, matching host_chat.asm build_turn.
; EAX = reasoning budget. Zero emits the complete empty block, while a
; positive budget opens <think> followed by one newline.
m5_push_asst_nothink:
    xor eax,eax
m5_push_asst:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    mov ebp,eax
    mov eax,[rel tok_start]
    stosd
    lea rsi,[rel k_role_asst]
    mov edx,10
    call encode_text
    mov eax,[rel tok_think]
    stosd
    test ebp,ebp
    jnz .open
    lea rsi,[rel k_double_lf]
    mov edx,2
    call encode_text
    call m5_push_think_end
    jmp .done
.open:
    lea rsi,[rel k_lf]
    mov edx,1
    call encode_text
.done:
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; Append </think> and two newlines using this GGUF's own vocabulary.
m5_push_think_end:
    mov eax,[rel tok_think_end]
    stosd
    lea rsi,[rel k_double_lf]
    mov edx,2
    jmp encode_text

; The prompt has already been consumed, so reuse its scratch IDs. Stop
; naturally on </think>, or supply a newline before forcing the close at
; the budget or an early end of turn. At most four IDs are needed.
; EAX = first answer token on return.
m5_finish_thinking:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    lea rdi,[rel text_ids]
    cmp r15d,[rel tok_think_end]
    je .close
    lea rsi,[rel k_lf]
    mov edx,1
    call encode_text
.close:
    call m5_push_think_end
    lea rsi,[rel text_ids]
    mov rdx,rdi
    sub rdx,rsi
    shr rdx,2
    call m5_prefill_ids
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    jmp m5_greedy_head

; ---------------------------------------------------------------------------
; m5_selftest: Prompt A (--no-think "Name the capital of France.", -n 32).
; Prints Prompt token IDs, decoded Output text, Gen token IDs and decode ms.
; ---------------------------------------------------------------------------
m5_selftest:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15

    call m5_clear_state
    mov edi,2
    lea rsi,[rel k_sel_a]
    call write_cstr

    lea rdi,[rel k_prompt_a]
    call str_len
    mov rcx,rax
    lea rdi,[rel text_ids]
    mov esi,1                           ; user role
    lea rdx,[rel k_prompt_a]
    call m5_push_msg
    call m5_push_asst_nothink
    lea rax,[rel text_ids]
    sub rdi,rax
    shr rdi,2
    mov r12,rdi                         ; r12 = prompt token count

    mov edi,2
    lea rsi,[rel k_in_ids]
    call write_cstr
    xor ebp,ebp
.in_ids:
    cmp rbp,r12
    jae .in_done
    lea rax,[rel text_ids]
    mov esi,[rax+rbp*4]
    mov edi,2
    call write_u64
    mov edi,2
    lea rsi,[rel k_sp]
    call write_cstr
    inc rbp
    jmp .in_ids
.in_done:
    mov edi,2
    lea rsi,[rel k_nl]
    call write_cstr
    mov edi,2
    lea rsi,[rel k_out]
    call write_cstr

    lea rsi,[rel text_ids]
    mov rdx,r12
    call m5_prefill_ids
    call m5_greedy_head
    mov r15d,eax

    call sys_clock_ns
    mov r14,rax
    xor ebp,ebp
.dec:
    cmp rbp,SELFTEST_N
    jae .done
    cmp r15d,[rel tok_end]
    je .done
    lea rax,[rel selftest_gen]
    mov [rax+rbp*4],r15d
    inc rbp
    mov edi,r15d
    call m5_write_token
    cmp rbp,SELFTEST_N
    jae .done
    mov rax,[rel position]
    inc rax
    cmp rax,[rel max_seq]
    jae .done
    mov edi,r15d
    call m5_decode_step
    mov r15d,eax
    jmp .dec
.done:
    call sys_clock_ns
    sub rax,r14
    mov r14,rax                         ; decode elapsed ns

    mov edi,2
    lea rsi,[rel k_gen_ids]
    call write_cstr
    xor r12d,r12d
.gen_ids:
    cmp r12,rbp
    jae .gen_done
    lea rax,[rel selftest_gen]
    mov esi,[rax+r12*4]
    mov edi,2
    call write_u64
    mov edi,2
    lea rsi,[rel k_sp]
    call write_cstr
    inc r12
    jmp .gen_ids
.gen_done:
    mov edi,2
    lea rsi,[rel k_nl]
    call write_cstr
    mov edi,2
    lea rsi,[rel k_dec]
    call write_cstr
    mov edi,2
    mov rsi,rbp
    call write_u64
    mov edi,2
    lea rsi,[rel k_ms]
    call write_cstr
    mov rax,r14
    xor edx,edx
    mov ecx,1000000
    div rcx
    mov rsi,rax
    mov edi,2
    call write_u64
    mov edi,2
    lea rsi,[rel k_nl]
    call write_cstr

    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; ---------------------------------------------------------------------------
; m5_benchmark: exact Linux qwen35 --bench (host_chat.asm) warmup and timing
; sequence: 1-tok warmup, then pp128 -> pp512 -> tg64 -> tg128 using LCG
; seed 1 (a=1664525, c=1013904223).
; Prints: "M5 BENCH: pp128 X.XX tok/s, pp512 X.XX tok/s, tg64 X.XX tok/s, tg128 X.XX tok/s\n"
; ---------------------------------------------------------------------------
m5_bench_pp:                            ; edi = count -> rax = elapsed ns (>= 1)
    push rbx
    mov ebx,edi
    call m5_clear_state
    call sys_clock_ns
    mov [rel bench_t0],rax
    lea rsi,[rel text_ids]
    mov edx,ebx
    call m5_prefill_ids
    call m5_greedy_head
    call sys_clock_ns
    sub rax,[rel bench_t0]
    test rax,rax
    jnz .nz
    mov eax,1
.nz:
    pop rbx
    ret

m5_bench_tg:                            ; edi = count -> rax = elapsed ns (>= 1)
    push rbx
    push r12
    mov r12d,edi
    call m5_clear_state
    call sys_clock_ns
    mov [rel bench_t0],rax
    xor ebx,ebx
.lp:
    lea rax,[rel text_ids]
    mov edi,[rax+rbx*4]
    call m5_decode_step
    inc ebx
    cmp ebx,r12d
    jb .lp
    call sys_clock_ns
    sub rax,[rel bench_t0]
    test rax,rax
    jnz .nz
    mov eax,1
.nz:
    pop r12
    pop rbx
    ret

m5_bench_rate:                          ; rdi = label, esi = tokens, rdx = elapsed_ns
    push rbx
    push r12
    mov ebx,esi
    mov r12,rdx
    mov rsi,rdi
    mov edi,2
    call write_cstr
    mov eax,ebx
    cvtsi2sd xmm0,rax
    mulsd xmm0,[rel d_sec_scale]
    cvtsi2sd xmm1,r12
    divsd xmm0,xmm1
    mov edi,2
    call write_f64_2dp
    pop r12
    pop rbx
    ret

m5_benchmark:
    push rbx
    push r12
    push r13

    lea rdi,[rel text_ids]
    mov r8d,1
    mov ecx,512
.rnd:
    imul r8d,r8d,1664525
    add r8d,1013904223
    mov eax,r8d
    mul dword [rel vocab]
    mov eax,edx
    stosd
    loop .rnd

    ; Warmup (1 token forward + greedy_head, matching host_chat.asm:benchmark)
    call m5_clear_state
    lea rsi,[rel text_ids]
    mov edx,1
    call m5_prefill_ids
    call m5_greedy_head

    ; pp128 -> pp512 -> tg64 -> tg128
    mov edi,128
    call m5_bench_pp
    mov [rel bench_pp128],rax
    mov edi,512
    call m5_bench_pp
    mov [rel bench_pp512],rax
    mov edi,64
    call m5_bench_tg
    mov [rel bench_tg64],rax
    mov edi,128
    call m5_bench_tg
    mov [rel bench_tg128],rax

    lea rdi,[rel k_bench_p128]
    mov esi,128
    mov rdx,[rel bench_pp128]
    call m5_bench_rate
    lea rdi,[rel k_bench_p512]
    mov esi,512
    mov rdx,[rel bench_pp512]
    call m5_bench_rate
    lea rdi,[rel k_bench_t64]
    mov esi,64
    mov rdx,[rel bench_tg64]
    call m5_bench_rate
    lea rdi,[rel k_bench_t128]
    mov esi,128
    mov rdx,[rel bench_tg128]
    call m5_bench_rate
    mov edi,2
    lea rsi,[rel k_bench_end]
    call write_cstr

    pop r13
    pop r12
    pop rbx
    ret

; ---------------------------------------------------------------------------
; bm_qwen35_generate(rdi = request, rsi = stats): net/http_openai.inc hook.
; Replay the supplied system, user and visible assistant messages into fresh
; KV/DeltaNet state. Only the answer is passed to the stream callback.
; ---------------------------------------------------------------------------
bm_qwen35_generate:
    enter_blob
    fninit
    mov r12,rdi                         ; request
    mov r14,rsi                         ; stats
    xor eax,eax
    mov [r14+HSTAT_PROMPT_TOKS],rax
    mov [r14+HSTAT_COMP_TOKS],rax
    mov [r14+HSTAT_TPS10],rax
    mov [r14+HSTAT_FINISH],rax
    mov [r12+HREQ_THINK_USED],rax

    call m5_clear_state

    ; Encode all messages in full into text_ids (guard only text_ids buffer capacity;
    ; enforce max_seq on the resulting token count after BPE tokenization).
    lea rdi,[rel text_ids]
    mov r13,[r12+HREQ_MSGS_PTR]
    mov rbx,[r12+HREQ_MSG_COUNT]
.msg_lp:
    test rbx,rbx
    jz .msg_done
    mov esi,[r13+0]                     ; role: 0=sys, 1=user, 2=asst
    mov rdx,[r13+8]                     ; text_ptr
    mov rcx,[r13+16]                    ; text_len
    lea rax,[rel text_ids]
    mov r8,rdi
    sub r8,rax
    shr r8,2                            ; tokens written so far
    mov eax,M5_TEXT_CAP - 64
    cmp r8,rax
    jae .overlength
    sub rax,r8
    cmp rcx,rax
    ja .overlength
    call m5_push_msg
    add r13,HTTP_MSG_ENTRY_SZ
    dec rbx
    jmp .msg_lp
.msg_done:
    ; Unknown effort settings use the original no-think template.
    xor ebx,ebx
    mov eax,M5_THINK_LOW
    cmp qword [r12+HREQ_EFFORT],1
    cmove ebx,eax
    mov eax,M5_THINK_HIGH
    cmp qword [r12+HREQ_EFFORT],2
    cmove ebx,eax
    mov eax,ebx
    call m5_push_asst
    lea rax,[rel text_ids]
    sub rdi,rax
    shr rdi,2
    test rdi,rdi
    jz .zero_out
    mov [r14+HSTAT_PROMPT_TOKS],rdi
    mov rax,[rel max_seq]
    sub rax,rdi
    jbe .overlength
    test ebx,ebx
    jz .toks_ok
    ; Reserve up to four IDs for closing the reasoning block. At most half
    ; the remaining window goes to reasoning, leaving room for an answer.
    sub rax,4
    jbe .overlength
    shr rax,1
    jz .overlength
    cmp rbx,rax
    cmova rbx,rax
    jmp .toks_ok
.overlength:
    mov qword [r14+HSTAT_FINISH],1      ; overlength prompt: reject cleanly without chopping ChatML
    jmp .zero_out
.toks_ok:
    lea rsi,[rel text_ids]
    mov rdx,rdi
    call m5_prefill_ids
    call m5_greedy_head
    mov r15d,eax
    test ebx,ebx
    jz .answer
.think:
    cmp r15d,[rel tok_think_end]
    je .close
    cmp r15d,[rel tok_end]
    je .close
    cmp [r12+HREQ_THINK_USED],rbx
    jae .close
    mov edi,r15d
    call m5_decode_step
    mov r15d,eax
    inc qword [r12+HREQ_THINK_USED]
    test byte [r12+HREQ_THINK_USED],15
    jnz .think
    mov rax,[r12+HREQ_THINK_CB]
    test rax,rax
    jz .think
    mov rdi,[r12+HREQ_THINK_USED]
    mov rsi,rbx
    push rbp
    mov rbp,rsp
    and rsp,-16
    call rax
    leave
    test eax,eax
    jnz .think
    mov qword [r14+HSTAT_FINISH],2
    jmp .zero_out
.close:
    call m5_finish_thinking
    mov r15d,eax

.answer:
    ; The requested limit applies to visible output. Recompute free space
    ; after all hidden tokens and closing delimiters have been consumed.
    mov rbp,[r12+HREQ_MAX_TOKENS]
    test rbp,rbp
    jnz .have_max
    mov ebp,HTTP_DEFAULT_TOKENS
.have_max:
    mov eax,HTTP_MAX_CAP
    cmp rbp,rax
    cmova rbp,rax
    mov rax,[rel max_seq]
    sub rax,[rel position]
    jbe .overlength
    cmp rbp,rax
    cmova rbp,rax
    mov rax,[r12+HREQ_STREAM_CB]
    mov [rel sink_cb],rax
    mov rax,[r12+HREQ_CB_CTX]
    mov [rel sink_ctx],rax
    mov qword [rel sink_stop],0
    call sys_clock_ns
    push rax
    push rax
.tok:
    cmp r15d,[rel tok_end]
    je .stop
    mov rax,[rel position]
    cmp rax,[rel max_seq]
    jae .length
    mov edi,r15d
    call m5_write_token
    cmp qword [rel sink_stop],0
    jne .abort
    inc qword [r14+HSTAT_COMP_TOKS]
    cmp [r14+HSTAT_COMP_TOKS],rbp
    jae .length
    mov rax,[rel position]
    inc rax
    cmp rax,[rel max_seq]
    jae .length
    mov edi,r15d
    call m5_decode_step
    mov r15d,eax
    jmp .tok
.abort:
    mov qword [r14+HSTAT_FINISH],2
    jmp .rate
.length:
    mov qword [r14+HSTAT_FINISH],1
    jmp .rate
.stop:
    mov qword [r14+HSTAT_FINISH],0
.rate:
    xor eax,eax
    mov [rel sink_cb],rax
    call sys_clock_ns
    pop rcx
    pop rcx
    sub rax,rcx
    jz .zero_out
    mov rcx,rax
    mov rax,[r14+HSTAT_COMP_TOKS]
    mov rdx,10000000000                 ; tokens * 10 * 1e9 / ns
    mul rdx
    div rcx
    mov [r14+HSTAT_TPS10],rax
.zero_out:
    xor eax,eax
    jmp blob_out

; ---------------------------------------------------------------------------
; Engine fatal / CLI stubs needed by unmodified qwen35-moe/*.asm includes.
; ---------------------------------------------------------------------------
usage_error:
fatal:
    mov qword [rel sink_cb],0
    mov rsi,rdi
    mov edi,2
    call write_cstr
    mov edi,2
    lea rsi,[rel k_nl]
    call write_cstr
    mov rax,-2
    mov rsp,[rel exit_rsp]
    jmp blob_out

success:
    xor eax,eax
    mov rsp,[rel exit_rsp]
    jmp blob_out

next_option:
    xor eax,eax
    ret

; ---------------------------------------------------------------------------
; GPU entry points on the GB20x engine HAL (nvrm.o's are weakened at link).
; ---------------------------------------------------------------------------
gpu_init:
    lea rax,[rel g_gpu]
    mov dword [rax+GPU_COMPUTE_CLASS],0xcec0   ; clcec0.h BLACKWELL_COMPUTE_B
    mov dword [rax+GPU_SASS_VERSION],QMD_SASS_SM120
    mov dword [rax+GPU_COPY_CLASS],0xcab5      ; clcab5.h BLACKWELL_DMA_COPY_B
    mov rax,[rel env]
    call [rax+M3E_GPU_INIT]
    test eax,eax
    jz .fail
    xor eax,eax
    ret
.fail:
    mov rax,-13
    ret

%macro via_env 2
%1:
    mov rax,[rel env]
    jmp [rax+%2]
%endmacro
via_env gpu_alloc, M3E_ALLOC
via_env gpu_submit_compute, M3E_SUBMIT_COMP
via_env gpu_submit_copy, M3E_SUBMIT_COPY
via_env gpu_wait_u64, M3E_WAIT_U64
via_env gpu_dma_copy, M3E_DMA_COPY

; ---------------------------------------------------------------------------
; bm_linux_syscall: minimal Linux x86-64 syscall emulator (identical to M3,
; plus SYS_getrandom for host_sampling.asm). fxsave64/fxrstor64 preserves
; both x87 FPU and SSE state across UEFI firmware calls.
; ---------------------------------------------------------------------------
bm_linux_syscall:
    push rbx
    push rcx
    push rdx
    push rsi
    push rdi
    push r8
    push r9
    push r10
    push r11
    push r12
    push rbp
    mov rbp,rsp
    and rsp,-16
    sub rsp,512
    fxsave64 [rsp]
    mov rbx,[rel env]
    cmp eax,SYS_write
    je .write
    cmp eax,SYS_openat
    je .open
    cmp eax,SYS_close
    je .zero
    cmp eax,SYS_fstat
    je .fstat
    cmp eax,SYS_mmap
    je .mmap
    cmp eax,SYS_munmap
    je .munmap
    cmp eax,SYS_madvise
    je .zero
    cmp eax,SYS_clock_gettime
    je .clock
    cmp eax,SYS_getrandom
    je .getrandom
    cmp eax,SYS_exit_group
    je .exit
    cmp eax,SYS_exit
    je .exit
    mov r12d,eax
    lea rdi,[rel k_sys_bad]
    call log_cstr
    mov eax,r12d
    call log_dec
    mov rax,-38
    jmp .ret
.write:
    mov r12,rdx
    cmp edi,1
    jne .log
    cmp qword [rel sink_cb],0
    je .log
    mov rdi,rsi
    mov esi,edx
    mov rdx,[rel sink_ctx]
    call [rel sink_cb]
    test eax,eax
    jnz .written
    mov qword [rel sink_stop],1
    jmp .written
.log:
    mov rdi,rsi
    mov rsi,rdx
    call [rbx+M3E_WRITE]
.written:
    mov rax,r12
    jmp .ret
.open:
    mov eax,3
    jmp .ret
.fstat:
    cmp edi,3
    jne .ebadf
    mov rdi,rsi
    xor eax,eax
    mov ecx,144/8
    rep stosq
    mov rax,[rbx+M3E_GGUF_SIZE]
    mov [rsi+48],rax
    xor eax,eax
    jmp .ret
.mmap:
    test r10d,0x20                      ; MAP_ANONYMOUS
    jnz .anon
    cmp r8d,3
    jne .ebadf
    mov rax,[rbx+M3E_GGUF_BASE]
    add rax,r9
    jmp .ret
.anon:
    mov rdi,rsi
    call [rbx+M3E_PAGES]
    test rax,rax
    jnz .ret
    mov rax,-12
    jmp .ret
.munmap:
    mov rax,rdi
    sub rax,[rbx+M3E_GGUF_BASE]
    cmp rax,[rbx+M3E_GGUF_SIZE]
    jb .zero
    call [rbx+M3E_FREE]
    jmp .zero
.clock:
    mov r12,rsi
    rdtsc
    shl rdx,32
    or rax,rdx
    mov ecx,1000000
    mul rcx
    div qword [rbx+M3E_TSC_MS]
    xor edx,edx
    mov ecx,1000000000
    div rcx
    mov [r12],rax
    mov [r12+8],rdx
    xor eax,eax
    jmp .ret
.getrandom:
    ; Fill rsi bytes at rdi using TSC-seeded xorshift64 (nonzero).
    mov r12,rsi
    rdtsc
    shl rdx,32
    or rax,rdx
    or rax,1
    xor ecx,ecx
.gr_lp:
    cmp rcx,r12
    jae .gr_done
    mov rdx,rax
    shr rdx,12
    xor rax,rdx
    mov rdx,rax
    shl rdx,25
    xor rax,rdx
    mov rdx,rax
    shr rdx,27
    xor rax,rdx
    mov [rdi+rcx],al
    inc rcx
    jmp .gr_lp
.gr_done:
    mov rax,r12
    jmp .ret
.exit:
    movsxd rax,edi
    neg rax
    sub rax,1000
    mov rsp,[rel exit_rsp]
    jmp blob_out
.ebadf:
    mov rax,-9
    jmp .ret
.zero:
    xor eax,eax
.ret:
    fxrstor64 [rsp]
    mov rsp,rbp
    pop rbp
    pop r12
    pop r11
    pop r10
    pop r9
    pop r8
    pop rdi
    pop rsi
    pop rdx
    pop rcx
    pop rbx
    ret

log_cstr:
    mov rsi,rdi
.len:
    cmp byte [rsi],0
    je .go
    inc rsi
    jmp .len
.go:
    sub rsi,rdi
    mov rax,[rel env]
    jmp [rax+M3E_WRITE]

log_dec:
    sub rsp,40
    lea rdi,[rsp+31]
    mov byte [rdi],10
    mov ecx,10
.d:
    xor edx,edx
    div ecx
    add dl,'0'
    dec rdi
    mov [rdi],dl
    test eax,eax
    jnz .d
    lea rsi,[rsp+32]
    sub rsi,rdi
    mov rax,[rel env]
    call [rax+M3E_WRITE]
    add rsp,40
    ret

; ============================================================================
; Unmodified qwen35-moe engine modules + our VRAM-resident m5_device.asm.
; Route any raw `syscall` (e.g. host_sampling.asm:47) into bm_linux_syscall.
; ============================================================================
%define BAREMETAL_BRIDGE 1
%idefine syscall call bm_linux_syscall
%include "gguf_qwen35.asm"
%include "m5_device.asm"
%include "host_graph.asm"

; Called only by graph_init, before computing the FP16 K and V extents.
; Firmware installs the uploader for the pinned Qwen3.5-35B-A3B-Q8_0
; image. Preserve the desktop and HTTP defaults for all other inputs.
; The validated profile uses 10 full attention layers, each with 256 MiB
; per cache. The largest element index is 262144*2*256-1 (fits u32).
m5_stream_context:
    mov rcx,[rel env]
    cmp qword [rcx+M3E_OS_RUN],0
    je .done
    cmp qword [rcx+M3E_UPLOAD],0
    je .done
    mov rax,M5_Q8_FILE_BYTES
    cmp [rcx+M3E_GGUF_SIZE],rax
    jne .done
    cmp byte [kv_half],1
    jne bad_shape
    cmp qword [recurrent_flags],0
    jne bad_shape
    PARAM temp,'context_length'
    RANGE temp,M5_Q8_CONTEXT,M5_Q8_CONTEXT
    RANGE nlayer,40,40
    RANGE interval,4,4
    RANGE dim,2048,2048
    RANGE nhead,16,16
    RANGE nkv,2,2
    RANGE hdim,256,256
    RANGE rope_dim,64,64
    RANGE hkey,16,16
    RANGE hvalue,32,32
    RANGE experts,256,256
    RANGE topk,8,8
    RANGE ffwidth,512,512
    RANGE sharedwidth,512,512
    mov qword [max_seq],M5_Q8_CONTEXT
.done:
    ret

%include "host_tokenizer.asm"
%if M5_TEXT_CAP != TEXT_CAP
%error "M5_TEXT_CAP must match host_tokenizer.asm TEXT_CAP"
%endif
%include "host_sampling.asm"
%undef syscall

; The desktop and its ABI are shared with the GA10x image. Only the
; environment offsets differ. Keep M5's SM120 device and graph bindings.
%define bm_env_ptr       env
%define ENV_HUD_METRICS  M3E_HUD_METRICS
%define ENV_LLM_OPS      M3E_LLM_OPS
%define ENV_NET_POLL_RX  M3E_NET_POLL_RX
%include "qwen35/bm_llm_ops.inc"
