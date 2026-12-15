; Shared Qwen3.5 desktop engine adapter for the GA10x and GB20x images.
; The caller provides bm_env_ptr, ENV_HUD_METRICS, ENV_LLM_OPS and
; ENV_NET_POLL_RX. Both images use qwen35-moe's tokenizer and host graph.

; Prefill runs in steps of at most BM_PREFILL_STEP tokens (buffers stay CHUNK
; sized). The SM86 prefill kernels give run-to-run different (wrong) results when
; one forward call holds more than 128 rows, which corrupted the KV cache for
; long inputs such as the ~1K-token system prompt after /clear.
%define BM_PREFILL_STEP 128

; Shared HUD metrics struct offsets (matches ui/tui_hud.inc)
%define HM_CTX_POS          0
%define HM_CTX_MAX          8
%define HM_CUR_TPS10        16
%define HM_PEAK_TPS10       24
%define HM_TOTAL_GEN        32
%define HM_TURNS            40
%define HM_LAYERS           48
%define HM_EXPERTS          56
%define HM_WTS_MB           64
%define HM_KV_MB            72
%define HM_INFERRING        80
%define HM_THINK_ON         84
%define HM_IS_35B           88

; hal/llm_ops.inc vtable & llm_info_t offsets
%define LLM_OPS_RESET           0
%define LLM_OPS_ENCODE          8
%define LLM_OPS_DECODE_PIECE    16
%define LLM_OPS_PREFILL         24
%define LLM_OPS_GREEDY_HEAD     32
%define LLM_OPS_DECODE_STEP     40
%define LLM_OPS_COMMIT_LAST     48
%define LLM_OPS_GET_INFO        56

%define LLM_INFO_NAME_PTR       0
%define LLM_INFO_ARCH_PTR       8
%define LLM_INFO_CTX_POS        16
%define LLM_INFO_CTX_MAX        24
%define LLM_INFO_N_LAYERS       32
%define LLM_INFO_N_EXPERTS      40
%define LLM_INFO_TOK_IM_START   48
%define LLM_INFO_TOK_IM_END     52
%define LLM_INFO_TOK_THINK_S    56
%define LLM_INFO_TOK_THINK_E    60
%define LLM_INFO_FAMILY_ID      64
%define LLM_INFO_FLAGS          68
%define LLM_INFO_SHORT_PTR      72
%define LLM_INFO_WTS_MB         80
%define LLM_INFO_KV_MB          88
%define LLM_INFO_TOK_TR_OPEN    96
%define LLM_INFO_TOK_TR_CLOSE   100

section .rodata
k_gg_name:      db 'general.name',0
k_gg_arch:      db 'general.architecture',0
k_def_name_35b: db 'Qwen3.5-35B-A3B',0
k_def_name_08b: db 'Qwen3.5-0.8B',0
k_def_short:    db 'Qwen',0
k_tok_tr_open:  db '<tool_response>'
k_tok_tr_close: db '</tool_response>'

section .bss
alignb 8
bm_chunk_in:    resq 1
bm_chunk_rem:   resq 1
bm_chunk_sz:    resq 1
bm_wts_mb:      resq 1
bm_kv_mb:       resq 1
bm_last_tok:    resd 1
bm_tok_tr_open: resd 1
bm_tok_tr_close: resd 1
bm_model_name:  resb 64
bm_model_arch:  resb 32
bm_model_short: resb 24

section .text
bm_lookup_tool_tokens:
    ; Optional non-fatal lookup of native <tool_response> / </tool_response> special IDs
    mov dword [bm_tok_tr_open],0
    mov dword [bm_tok_tr_close],0
    lea rsi,[k_tok_tr_open]
    mov edx,15
    call vslot
    test edx,edx
    jz .no_tro
    dec edx
    mov [bm_tok_tr_open],edx
.no_tro:
    lea rsi,[k_tok_tr_close]
    mov edx,16
    call vslot
    test edx,edx
    jz .no_trc
    dec edx
    mov [bm_tok_tr_close],edx
.no_trc:
    ret

bm_register_llm_ops:
    push rbx
    ; Populate shared HUD metrics struct (exact geometry + VRAM breakdown + 64K ctx)
    mov rbx,[bm_env_ptr]
    mov rbx,[rbx+ENV_HUD_METRICS]
    mov qword [rbx+HM_CTX_POS],0
    mov rax,[max_seq]
    mov [rbx+HM_CTX_MAX],rax
    mov rax,[nlayer]
    mov [rbx+HM_LAYERS],rax
    mov rcx,[experts]
    mov [rbx+HM_EXPERTS],rcx
    xor edx,edx
    test rcx,rcx
    setnz dl
    mov [rbx+HM_IS_35B],edx
    mov rax,[data_bytes]
    shr rax,20
    mov [rbx+HM_WTS_MB],rax
    mov [bm_wts_mb],rax
    ; Exact FP16 KV MiB = (nlayer - nlinear + mtp_ready) * 2 * kv_bytes / 1 MiB
    mov rax,[nlayer]
    sub rax,[nlinear]
    movzx edx,byte [mtp_ready]
    add rax,rdx
    shl rax,1
    imul rax,[kv_bytes]
    shr rax,20
    mov [rbx+HM_KV_MB],rax
    mov [bm_kv_mb],rax
    mov dword [rbx+HM_INFERRING],0
    mov dword [rbx+HM_THINK_ON],0

    ; Register model-agnostic hal/llm_ops.inc vtable in BOOTX64.EFI!
    mov rax,[bm_env_ptr]
    mov rbx,[rax+ENV_LLM_OPS]
    test rbx,rbx
    jz .skip_ops
    lea rcx,[bm_llm_reset]
    mov [rbx+LLM_OPS_RESET],rcx
    lea rcx,[bm_llm_encode]
    mov [rbx+LLM_OPS_ENCODE],rcx
    lea rcx,[bm_llm_decode_piece]
    mov [rbx+LLM_OPS_DECODE_PIECE],rcx
    lea rcx,[bm_llm_prefill]
    mov [rbx+LLM_OPS_PREFILL],rcx
    lea rcx,[bm_llm_greedy_head]
    mov [rbx+LLM_OPS_GREEDY_HEAD],rcx
    lea rcx,[bm_llm_decode_step]
    mov [rbx+LLM_OPS_DECODE_STEP],rcx
    lea rcx,[bm_llm_commit_last]
    mov [rbx+LLM_OPS_COMMIT_LAST],rcx
    lea rcx,[bm_llm_get_info]
    mov [rbx+LLM_OPS_GET_INFO],rcx
.skip_ops:
    pop rbx
    ret

; ============================================================================
; Dynamic GGUF Metadata Extraction (general.name & general.architecture)
; Supports Qwen3.5-35B-A3B, Qwen3.6-35B-A3B, Qwen3.5-0.8B, etc. automatically!
; ============================================================================
section .text
bm_copy_gguf_str:
    ; rdi=dst, esi=max_chars, rdx=gg_meta_val_ptr -> eax=1 copied / 0 absent
    test rdx,rdx
    jz .no
    cmp dword [rdx],8                   ; GGUF_TYPE_STRING
    jne .no
    mov rcx,[rdx+4]                     ; string byte length
    test rcx,rcx
    jz .no
    cmp rcx,rsi
    jbe .len_ok
    mov rcx,rsi
.len_ok:
    lea r8,[rdx+12]
    xor r9d,r9d
.cp:
    cmp r9,rcx
    jae .fin
    mov al,[r8+r9]
    cmp al,32
    jb .fin
    cmp al,126
    ja .fin
    mov [rdi+r9],al
    inc r9
    jmp .cp
.fin:
    mov byte [rdi+r9],0
    test r9,r9
    jz .no
    mov eax,1
    ret
.no:
    xor eax,eax
    ret

bm_copy_zstr:
    ; rdi=dst, rsi=src_zstr
.lp:
    mov al,[rsi]
    mov [rdi],al
    inc rsi
    inc rdi
    test al,al
    jnz .lp
    ret

bm_extract_gguf_meta:
    push rbx
    ; 1. general.name -> bm_model_name
    lea rdi,[k_gg_name]
    call gg_meta
    lea rdi,[bm_model_name]
    mov esi,48
    mov rdx,rax
    call bm_copy_gguf_str
    test eax,eax
    jnz .have_name
    lea rdi,[bm_model_name]
    lea rsi,[k_def_name_08b]
    cmp qword [experts],0
    je .def_nm
    lea rsi,[k_def_name_35b]
.def_nm:
    call bm_copy_zstr

.have_name:
    ; 2. general.architecture -> bm_model_arch
    lea rdi,[k_gg_arch]
    call gg_meta
    lea rdi,[bm_model_arch]
    mov esi,24
    mov rdx,rax
    call bm_copy_gguf_str
    test eax,eax
    jnz .have_arch
    lea rdi,[bm_model_arch]
    lea rsi,[arch_dense]
    cmp qword [experts],0
    je .def_ar
    lea rsi,[arch_moe]
.def_ar:
    call bm_copy_zstr

.have_arch:
    ; 3. Derive short prompt/badge prefix bm_model_short (up to first '-'/' ' or 12 chars)
    lea rsi,[bm_model_name]
    lea rdi,[bm_model_short]
    xor ecx,ecx
.sh_lp:
    cmp ecx,12
    jae .sh_end
    mov al,[rsi+rcx]
    test al,al
    jz .sh_end
    cmp al,'-'
    je .sh_end
    cmp al,' '
    je .sh_end
    mov [rdi+rcx],al
    inc ecx
    jmp .sh_lp
.sh_end:
    mov byte [rdi+rcx],0
    test ecx,ecx
    jnz .done
    lea rdi,[bm_model_short]
    lea rsi,[k_def_short]
    call bm_copy_zstr
.done:
    pop rbx
    ret

; ============================================================================
; hal/llm_ops.inc SysV-ABI Implementations (all preserve rbx,rbp,r12-r15!)
; ============================================================================
bm_llm_reset:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    call clear_state
    mov rax,[bm_env_ptr]
    mov rcx,[rax+ENV_HUD_METRICS]
    mov qword [rcx+HM_CTX_POS],0
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; u64 bm_llm_encode(rdi=text, rsi=len, rdx=out_ids, rcx=max_ids) -> rax=count
bm_llm_encode:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    test rsi,rsi
    jz .zero
    test rcx,rcx
    jz .zero
    ; Clamp input byte length to min(len, max_ids, 65536) because BPE emits <= 1 tok/byte!
    cmp rsi,rcx
    jbe .c1
    mov rsi,rcx
.c1:
    mov rax,65536
    cmp rsi,rax
    jbe .c2
    mov rsi,rax
.c2:
    mov rbp,rdx                         ; save out_ids start
    ; encode_text(rsi=text, rdx=len, rdi=out_ids) -> rdi=out_end
    mov rax,rdi                         ; text
    mov rdi,rdx                         ; out_ids
    mov rdx,rsi                         ; len
    mov rsi,rax                         ; text
    call encode_text
    mov rax,rdi
    sub rax,rbp
    shr rax,2
    jmp .out
.zero:
    xor eax,eax
.out:
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; (rax=bytes_ptr, rdx=len) bm_llm_decode_piece(edi=tok_id)
bm_llm_decode_piece:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    call decode_token_piece             ; returns rsi=merge_buf, rdx=len
    mov rax,rsi
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; void bm_llm_prefill(rdi=ids_ptr, rsi=count)
bm_llm_prefill:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    test rsi,rsi
    jz .done
    mov rdx,rsi
    mov rsi,rdi
    call bm_prefill_ids
    mov rax,[bm_env_ptr]
    mov rcx,[rax+ENV_HUD_METRICS]
    mov rax,[position]
    mov [rcx+HM_CTX_POS],rax
.done:
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; eax=tok_id bm_llm_greedy_head(void)
bm_llm_greedy_head:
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

; eax=tok_id bm_llm_decode_step(edi=tok_id)
bm_llm_decode_step:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    call decode_step_and_head
    push rax
    mov rcx,[bm_env_ptr]
    mov rcx,[rcx+ENV_HUD_METRICS]
    mov rdx,[position]
    mov [rcx+HM_CTX_POS],rdx
    pop rax
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; void bm_llm_commit_last(edi=tok_id)
bm_llm_commit_last:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    mov [bm_last_tok],edi
    lea rsi,[bm_last_tok]
    mov edx,1
    call forward
    mov rax,[bm_env_ptr]
    mov rcx,[rax+ENV_HUD_METRICS]
    mov rax,[position]
    mov [rcx+HM_CTX_POS],rax
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret

; void bm_llm_get_info(rdi=out_llm_info_128b)
bm_llm_get_info:
    lea rax,[bm_model_name]
    mov [rdi+LLM_INFO_NAME_PTR],rax
    lea rax,[bm_model_arch]
    mov [rdi+LLM_INFO_ARCH_PTR],rax
    mov rax,[position]
    mov [rdi+LLM_INFO_CTX_POS],rax
    mov rax,[max_seq]
    mov [rdi+LLM_INFO_CTX_MAX],rax
    mov rax,[nlayer]
    mov [rdi+LLM_INFO_N_LAYERS],rax
    mov rax,[experts]
    mov [rdi+LLM_INFO_N_EXPERTS],rax
    mov eax,[tok_start]
    mov [rdi+LLM_INFO_TOK_IM_START],eax
    mov eax,[tok_end]
    mov [rdi+LLM_INFO_TOK_IM_END],eax
    mov eax,[tok_think]
    mov [rdi+LLM_INFO_TOK_THINK_S],eax
    mov eax,[tok_think_end]
    mov [rdi+LLM_INFO_TOK_THINK_E],eax
    mov dword [rdi+LLM_INFO_FAMILY_ID],0 ; FAM_QWEN_CHATML
    mov dword [rdi+LLM_INFO_FLAGS],1     ; has_think_tokens
    lea rax,[bm_model_short]
    mov [rdi+LLM_INFO_SHORT_PTR],rax
    mov rax,[bm_wts_mb]
    mov [rdi+LLM_INFO_WTS_MB],rax
    mov rax,[bm_kv_mb]
    mov [rdi+LLM_INFO_KV_MB],rax
    mov eax,[bm_tok_tr_open]
    mov [rdi+LLM_INFO_TOK_TR_OPEN],eax
    mov eax,[bm_tok_tr_close]
    mov [rdi+LLM_INFO_TOK_TR_CLOSE],eax
    ret

bm_prefill_ids:
    mov [bm_chunk_in],rsi
    mov [bm_chunk_rem],rdx
.lp:
    mov rdx,[bm_chunk_rem]
    test rdx,rdx
    jz .done
    mov eax,BM_PREFILL_STEP
    cmp rdx,rax
    cmova rdx,rax
    mov [bm_chunk_sz],rdx
    mov rsi,[bm_chunk_in]
    call forward
    mov rax,[bm_env_ptr]
    cmp qword [rax+ENV_NET_POLL_RX],0
    je .advance
    call [rax+ENV_NET_POLL_RX]
.advance:
    mov rax,[bm_chunk_sz]
    sub [bm_chunk_rem],rax
    shl rax,2
    add [bm_chunk_in],rax
    jmp .lp
.done:
    ret
