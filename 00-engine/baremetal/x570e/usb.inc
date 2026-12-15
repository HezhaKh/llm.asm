; M5 uses the GSP loader's read-only firmware file API on the boot volume.
; The compiled manifest pins the complete GGUF byte count and SHA-256.
%define X570E_USB_WD_S 300
%ifdef X570E_PRO_PARTS
%define X570E_MODEL_NAME X570E_LARGE_NAME
%else
%define X570E_MODEL_NAME X570E_SMALL_NAME
%endif

; -> eax = 1 console, 2 LAN, 0 cancel. Never start the NIC implicitly.
x570e_mode:
%ifdef X570E_DIRECT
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
    mov eax,1
    ret
%else
    push rbx
    mov ebx,6000
    cmp qword [con_in],0
    je .input_error
.wait:
    dec ebx
    jz .timeout
    mov edi,10000
    boot_call BS_STALL
    mov rdi,[con_in]
    lea rsi,[key]
    mov rax,[rdi+CON_IN_READ_KEY]
    call efi_call
    test rax,rax
    jz .read
    cmp eax,6                           ; EFI_NOT_READY
    je .wait
    jmp .input_error
.read:
    cmp word [key],SCAN_ESC
    je .cancel
    movzx edx,word [key+2]
    cmp edx,27
    je .cancel
    cmp edx,13
    je .local
    or edx,32
    cmp edx,'l'
    je .local
    cmp edx,'n'
    jne .wait
    say x570e_k_lan
    mov eax,2
    jmp .out
.local:
    say x570e_k_local
    mov eax,1
.out:
    pop rbx
    ret
.timeout:
    say x570e_k_timeout
    jmp .stop
.input_error:
    say x570e_k_input
    jmp .stop
.cancel:
    say x570e_k_cancel
.stop:
    xor eax,eax
    jmp .out
%endif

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
    mov eax,ebx
    mov ecx,10
    xor edx,edx
    div ecx
    add al,'0'
    add dl,'0'
    mov [x570e_digits],al
    mov [x570e_digits+2],dl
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

%macro X570E_USB_DATA 0
%ifdef X570E_PRO_PARTS
x570e_large: db 1
%else
x570e_large: db 0
%endif
m3b_k_fetch: db 10,'RTX PRO 5000 Blackwell 48 GB / Qwen3.5 from USB',10
%ifdef X570E_DIRECT
    db '  Starting offline chat - ',X570E_MODEL_NAME,10,0
%else
    db '  Enter or L  Local chat (offline) - ',X570E_MODEL_NAME,10
    db '  N           Wired LAN API (trusted network only)',10
    db '  Esc         Cancel before GPU startup (timeout 60 s)',10,0
%endif
m3b_k_fetched: db 'Model verified. Starting GPU and engine self-test.',10,0
x570e_k_local: db 'Selected offline chat.',10,0
%ifdef X570E_DIRECT
x570e_k_display: db 'RTX 3080 PCI ID (0 if absent) ',0
x570e_k_gop: db '  matched display ',0
%endif
x570e_k_lan: db 'Selected wired LAN. Starting network.',10,0
x570e_k_timeout: db 'Mode selection timed out after 60 seconds.',10,0
x570e_k_input: db 'UEFI keyboard input unavailable.',10,0
x570e_k_cancel: db 'Mode selection cancelled with Esc.',10,0
x570e_k_hash: db 'Verifying model SHA-256...',10,0
x570e_k_alloc: db 'Cannot reserve one contiguous RAM region for this model. GPU startup cancelled.',10,0
%ifdef X570E_PRO_PARTS
x570e_k_read: db 'Reading ',X570E_LARGE_NAME,' from USB, ',0
x570e_k_part: db '  USB part ',0
x570e_k_of: db '/',0
align 2, db 0
x570e_model_path: dw __utf16__('\BMB\M')
x570e_digits: dw __utf16__('00.GGU'),0
%else
x570e_k_read: db 'Reading ',X570E_SMALL_NAME,' from QWEN.GGU, ',0
align 2, db 0
x570e_model_path: dw __utf16__('\QWEN.GGU'),0
%endif
%endmacro
