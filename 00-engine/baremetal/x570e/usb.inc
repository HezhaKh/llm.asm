; M5 uses the GSP loader's read-only firmware file API on the boot volume.
; The compiled manifest pins the complete GGUF byte count and SHA-256.

; -> eax = 1 console, 2 LAN, 0 cancel. Never start the NIC implicitly.
x570e_mode:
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
    mov edi,180
    mov esi,WD_CODE_XFER
    call m3b_watchdog
    mov r14,r13
%ifdef X570E_PRO_PARTS
    mov eax,512 << 20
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
m3b_k_fetch: db 10,'RTX PRO 5000 Blackwell 48 GB / Qwen3.5 from USB',10
    db '  Enter or L  Local chat (offline)',10
    db '  N           Wired LAN API (trusted network only)',10
    db '  Esc         Cancel before GPU startup (timeout 60 s)',10,0
m3b_k_fetched: db 'Model verified. Starting GPU and engine self-test.',10,0
x570e_k_local: db 'Selected offline chat.',10,0
x570e_k_lan: db 'Selected wired LAN. Starting network.',10,0
x570e_k_timeout: db 'Mode selection timed out after 60 seconds.',10,0
x570e_k_input: db 'UEFI keyboard input unavailable.',10,0
x570e_k_cancel: db 'Mode selection cancelled with Esc.',10,0
x570e_k_read: db 'Reading model from boot volume, ',0
align 2, db 0
%ifdef X570E_PRO_PARTS
x570e_model_path: dw __utf16__('\BMB\M')
x570e_digits: dw __utf16__('00.GGU'),0
%else
x570e_model_path: dw __utf16__('\QWEN.GGU'),0
%endif
%endmacro
