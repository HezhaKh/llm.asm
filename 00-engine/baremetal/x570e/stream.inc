; M5 invokes this after parsing the verified first FAT part, before launching
; any graph with these weights. Keep the first 16 MiB (all GGUF metadata and
; vocabulary). Hash every byte exactly once in order, including alignment
; padding. The first upload starts at data_base, the other parts at offset 0.
; rdi VRAM VA, rsi absolute data_base offset, rdx bytes, rcx stream_to_gpu.
; SysV. Nonzero = reject the entire model. The HAL guard owns DMA failures.
x570e_upload:
    push rbx
    push rbp
    push r12
    push r13
    push r14
    push r15
    sub rsp,24
    mov r15,rcx
    mov r12,rdi
    mov [rsp],rsi
    test rsi,rsi
    jz .fail
    cmp rsi,X570E_PREFIX
    ja .fail
    add rdx,rsi
    jc .fail
    cmp rdx,[stream_size]
    jne .fail
    mov r13,rdx
    cmp qword [bm_models+BM_SIZE],X570E_PART_BYTES
    jne .fail
    mov rbp,[bm_models+BM_BASE]
    say stream_begin
    mov rax,r13
    call print_dec
    call nl
    lea rdi,[sha256_ctx]
    call sha256_init
    xor ebx,ebx
    mov r14d,X570E_PART_BYTES
    jmp .hash
.next:
    inc ebx
    cmp ebx,X570E_PRO_PARTS
    jae .fail
    mov edi,X570E_USB_WD_S
    mov esi,WD_CODE_XFER
    call watchdog
    call x570e_part_path
    say x570e_k_part
    lea eax,[rbx+1]
    call print_dec
    say x570e_k_of
    mov eax,X570E_PRO_PARTS
    call print_dec
    call nl
    mov r14d,X570E_PART_BYTES
    cmp r13,r14
    cmovb r14,r13
    call open_volume
    test eax,eax
    jz .fail
    mov rdi,rbp
    mov rsi,r14
    lea rdx,[x570e_model_path]
    call load_file
    mov [rsp+8],eax
    call close_volume                    ; no file handles live across HAL calls
    cmp dword [rsp+8],0
    je .fail
.hash:
    cmp r13,r14
    jb .fail
    lea rdi,[sha256_ctx]
    mov rsi,rbp
    mov rdx,r14
    shr rdx,6
    jz .tail
    call sha256_blocks
.tail:
    sub r13,r14
    jnz .send
    cmp ebx,X570E_PRO_PARTS-1
    jne .fail
    mov rdx,r14
    and rdx,-64
    lea rsi,[rbp+rdx]
    mov edx,r14d
    and edx,63
    lea rdi,[sha256_ctx]
    mov rcx,[stream_size]
    lea r8,[bm_models+BM_SHA256]
    call sha256_final
    lea rdi,[bm_models+BM_SHA256]
    lea rsi,[stream_sha256]
    mov ecx,32
    repe cmpsb
    jne .fail
.send:
    mov rdx,r14
    mov rsi,rbp
    test ebx,ebx
    jnz .copy
    add rsi,[rsp]
    sub rdx,[rsp]
    add rbp,X570E_PREFIX
.copy:
    mov rdi,r12
    add r12,rdx
    jc .fail
    call r15                             ; M5 splits DMA into <=16 MiB pieces
    test r13,r13
    jnz .next
    say stream_ok
    xor eax,eax
    jmp .done
.fail:
    say stream_bad
    mov eax,1
.done:
    add rsp,24
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbp
    pop rbx
    ret
