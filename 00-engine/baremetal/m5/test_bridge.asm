; Linux x86-64 integration test for the M5 desktop entry and real HAL adapter.
; Link with the production M5 objects and synthetic two-layer GGUF. The CPU
; runs the real graph, BPE and QMD builders. No GPU work is submitted.
bits 64
default rel
%include "m3/m3_env.inc"
extern bm_qwen35_entry
global _start

section .rodata
gguf: incbin "build/m5sim/synth-qwen35-moe.gguf"
gguf_end:
text: db "abc"

section .data
align 8
env:
    dq gguf, gguf_end-gguf, alloc, noop, noop, noop, noop, gpu_init
    dq noop, pages, noop, 3500000, 0, hud, llm_ops_table, desktop, poll, 0
vram: dq 0x2000000000
arena: dq pool

section .bss
polls: resq 1
ran: resq 1
test_mode: resq 1
hud: resb 128
llm_info_cur: resb 128
llm_ops_table: resq 8
ids: resd 65536
alignb 4096
pool: resb 32<<20
pool_end:

section .text
%include "hal/llm_ops.inc"
_start:
    cmp qword [rsp],1
    je .run
    mov rax,[rsp+16]
    mov al,[rax]                       ; overflow or failure
    mov [test_mode],al
.run:
    lea rdi,[env]
    call bm_qwen35_entry
    xor edx,edx
    cmp byte [test_mode],'o'
    jne .startup
    mov rdx,-2
.startup:
    cmp byte [test_mode],'f'
    jne .check
    mov rdx,-5
.check:
    cmp rax,rdx
    jne fail
    cmp qword [ran],1
    jne fail
    xor edi,edi
    jmp exit
fail:
    mov edi,1
exit:
    mov eax,60
    syscall

gpu_init:
    mov eax,1
noop:
    ret

alloc:
    test esi,esi
    jnz pages
    mov rax,[vram]
    add rdi,4095
    and rdi,-4096
    add [vram],rdi
    ret
pages:
    mov rax,[arena]
    add rdi,4095
    and rdi,-4096
    add [arena],rdi
    cmp qword [arena],pool_end
    ja fail
    ret
poll:
    inc qword [polls]
    ret
desktop:
    inc qword [ran]
    xor eax,eax
    cmp byte [test_mode],'f'
    je .return
    mov rax,rsp
    and eax,15
    cmp eax,8
    jne fail
    cmp qword [env+M3E_GENERATE],0
    jne fail
    call llm_hal_refresh_info
    cmp qword [llm_info_cur+LLM_INFO_CTX_MAX],65536
    jne fail
    cmp qword [llm_info_cur+LLM_INFO_N_EXPERTS],4
    jne fail
    cmp qword [llm_info_cur+LLM_INFO_KV_MB],32
    jne fail
    mov rax,[llm_info_cur+LLM_INFO_NAME_PTR]
    mov rdx,'Qwen3.5-'
    cmp [rax],rdx
    jne fail
    lea rdi,[text]
    mov esi,3
    lea rdx,[ids]
    mov ecx,3
    call llm_hal_encode
    cmp rax,1
    jne fail
    mov edi,[ids]
    call llm_hal_decode_piece
    cmp rdx,3
    jne fail
    cmp word [rax],"ab"
    jne fail
    cmp byte [rax+2],"c"
    jne fail
    lea rdi,[ids]
    mov esi,257
    call llm_hal_prefill
    cmp qword [polls],3
    jne fail
    cmp qword [hud],257
    jne fail
    call llm_hal_greedy_head
    mov edi,eax
    call llm_hal_decode_step
    mov edi,eax
    call llm_hal_commit_last
    call llm_hal_refresh_info
    cmp qword [llm_info_cur+LLM_INFO_CTX_POS],259
    jne fail
    cmp qword [hud],259
    jne fail
    call llm_hal_reset
    cmp qword [hud],0
    jne fail
    mov qword [env+M3E_NET_POLL_RX],0
    lea rdi,[ids]
    mov esi,1
    call llm_hal_prefill
    cmp qword [hud],1
    jne fail
    cmp byte [test_mode],'o'
    jne .clean
    ; A context overflow in a HAL call must unwind to the original blob
    ; frame without returning into the now-failed desktop session.
    lea rdi,[ids]
    mov esi,65536
    call llm_hal_prefill
    jmp fail
.clean:
    mov eax,1
.return:
    ret
