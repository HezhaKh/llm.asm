; M5 uses the GSP loader's read-only firmware file API on the boot volume.
; The compiled manifest pins the complete GGUF byte count and SHA-256.
%define X570E_USB_WD_S 300
%ifdef X570E_STREAM
%define X570E_PREFIX (16 << 20)
%ifndef X570E_OS
%error "Streaming requires the M5 desktop bridge"
%endif
%endif
%ifdef X570E_PRO_PARTS
%define X570E_MODEL_NAME X570E_LARGE_NAME
%else
%define X570E_MODEL_NAME X570E_SMALL_NAME
%endif

; Record the firmware display before any GPU or file transfer work.
x570e_display_probe:
    say x570e_k_local
    ; find_gpu stops at the PRO. Inventory even later PCI handles before
    ; allocating the model, so a RAM failure still leaves display evidence.
    call desk_find_display
    say x570e_k_display
    mov eax,[desk_3080_id]
    mov ecx,8
    call print_hex
    say x570e_k_gop
    movzx eax,byte [desk_on_3080]
    call print_dec
    say k_nl
    ret

; (rdi = AllocatePages buffer, rsi = manifest length) -> eax = 1 on success.
; For a separate PRO model, read consecutive 512 MiB FAT files. Never use
; a directory entry to decide how many bytes can fit in the buffer.
x570e_transfer:
    push rbx
    push r12
    push r13
    push r14
    mov r12,rdi
    mov r13,rsi
    call open_volume
    test eax,eax
    jz .out
    xor ebx,ebx
.part:
    ; Re-arm for each part. The complete 35B transfer may take many
    ; minutes, even with a healthy USB drive.
    mov edi,X570E_USB_WD_S
    mov esi,WD_CODE_XFER
    call m3b_watchdog
    mov r14,r13
%ifdef X570E_PRO_PARTS
    say x570e_k_part
    lea eax,[rbx+1]
    call print_dec
    say x570e_k_of
    mov eax,X570E_PRO_PARTS
    call print_dec
    say k_nl
    mov eax,X570E_PART_BYTES
    cmp r14,rax
    cmova r14,rax
    call x570e_part_path
%endif
    mov rdi,r12
    mov rsi,r14
    lea rdx,[x570e_model_path]
    call load_file
    test eax,eax
    jz .close
    add r12,r14
    inc ebx
    sub r13,r14
    jnz .part
.close:
    push rax
    call close_volume
    pop rax
.out:
    pop r14
    pop r13
    pop r12
    pop rbx
    ret

%ifdef X570E_PRO_PARTS
x570e_part_path:
    mov eax,ebx
    mov ecx,10
    xor edx,edx
    div ecx
    add al,'0'
    add dl,'0'
    mov [x570e_digits],al
    mov [x570e_digits+2],dl
    ret
%endif

%macro X570E_USB_DATA 0
m3b_k_fetch: db 10,'RTX PRO 5000 Blackwell 48 GB / Qwen3.5 from USB',10
    db '  llm.asm Desktop / ',X570E_MODEL_NAME,10,0
%ifdef X570E_STREAM
m3b_k_fetched: db 'First GGUF part verified. Starting GPU for streamed upload.',10,0
stream_ok: db 'Streamed model SHA-256 MATCH. All weights transferred.',10,0
stream_bad: db 'Streamed model failed verification or upload. Inference stopped.',10,0
stream_begin: db 'Streaming GGUF to VRAM. Bytes: ',0
%else
m3b_k_fetched: db 'Model verified. Starting GPU and engine self-test.',10,0
%endif
x570e_k_local: db 'Direct boot to llm.asm.',10,0
x570e_k_display: db 'RTX 3080 PCI ID (0 if absent) ',0
x570e_k_gop: db '  matched display ',0
x570e_k_hash: db 'Verifying model SHA-256...',10,0
x570e_k_alloc: db 'Cannot reserve one contiguous RAM region for this model. GPU startup cancelled.',10,0
%ifdef X570E_PRO_PARTS
x570e_k_read: db 'Reading ',X570E_LARGE_NAME,' from USB, ',0
x570e_k_part: db '  USB part ',0
x570e_k_of: db '/',0
align 2, db 0
%ifdef X570E_STREAM
x570e_model_path: dw __utf16__('\BMB\Q')
%else
x570e_model_path: dw __utf16__('\BMB\M')
%endif
x570e_digits: dw __utf16__('00.GGU'),0
%else
x570e_k_read: db 'Reading ',X570E_SMALL_NAME,' from QWEN.GGU, ',0
align 2, db 0
x570e_model_path: dw __utf16__('\QWEN.GGU'),0
%endif
%endmacro
