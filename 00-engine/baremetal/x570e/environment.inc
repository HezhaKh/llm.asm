; Local workspace snapshot. env_report uses CPUID and cached state only.
; Return RDI = NUL-terminated report in chat_temp, as for chat_card.
env_report:
    lea rdi,[chat_temp]
    chat_add env_heading
    call env_cpu
    chat_add chat_lf
    chat_add chat_engine
    chat_add env_model
    call chat_model
    chat_add env_effort
    call chat_effort_name

    ; The GSP-reported FB length includes memory outside the engine's pool.
    ; eh_carve excludes reserved regions and the loader's own allocations.
    chat_add env_total
    mov rax,[m_sum]
    call .mib
    chat_add env_usable
    mov rax,[eh_vram_limit]
    call .pool_size
    chat_add env_alloc
    mov rax,[eh_vram_va_cur]
    mov rcx,EH_VRAM_VA
    sub rax,rcx
    call .pool_size

    chat_add env_display
%ifdef X570E_OS
    cmp qword [desk_fb],0
%else
    cmp byte [desk_active],0
%endif
    je .console
    mov eax,[desk_w]
    call chat_uint
    chat_add env_by
    mov eax,[desk_h]
    call chat_uint
    jmp .role
.console:
    chat_add env_console
.role:
    chat_add chat_lf
    call chat_hardware
    cmp byte [desk_3080],0
    je .end
    chat_add env_pci
    mov eax,[desk_3080_id]
    call env_id
.end:
    chat_add chat_lf
    lea rdi,[chat_temp]
    ret
.pool_size:
    cmp rax,[eh_vram_limit]
    ja .unknown
    sub rax,[eh_vram_base]
    jb .unknown
.mib:
    shr rax,20
    call chat_uint
    chat_add env_mib
    ret
.unknown:
    chat_add env_unknown
    ret

; Explicit inventory request. Read only PCI configuration dwords 0..2.
; Never reuse the engine's pci_io handle or touch any device's BARs.
%define ENV_DEVICE_CAP 3072
%if CHAT_TEMP < ENV_DEVICE_CAP
%error "PCI inventory needs at least 3072 bytes of chat_temp"
%endif
env_devices:
    push rbx
    push r12
    push r13
    push r14
    push r15
    lea rdi,[chat_temp]
    chat_add env_pci_heading
    mov r15,rdi
    xor r12d,r12d
%ifdef X570E_OS
    mov dword [env_rows],0
    mov byte [env_scan_ok],0
%endif
    mov edi,BY_PROTOCOL
    lea rsi,[pci_io_guid]
    xor edx,edx
    lea rcx,[env_count]
    lea r8,[env_handles]
    boot_call BS_LOCATE_HANDLE_BUFFER
    test rax,rax
    jnz .unavailable
    mov r12,[env_handles]
    test r12,r12
    jz .unavailable
    mov r13,[env_count]
    lea rax,[r13-1]
    cmp rax,4095
    ja .unavailable
%ifdef X570E_OS
    mov byte [env_scan_ok],1
%endif
    xor ebx,ebx
    xor r14d,r14d                       ; count skipped handles
.handle:
    ; Reserve a complete row, the two possible trailers, and the NUL.
    lea rax,[chat_temp+ENV_DEVICE_CAP-96]
    cmp r15,rax
    ja .cut
    mov rdi,[r12+rbx*8]
    lea rsi,[pci_io_guid]
    lea rdx,[env_pci_io]
    boot_call BS_HANDLE_PROTOCOL
    test rax,rax
    jnz .skip
    mov rdi,[env_pci_io]
    test rdi,rdi
    jz .skip
    mov esi,WIDTH_UINT32
    xor edx,edx
    mov ecx,3
    lea r8,[env_cfg]
    mov rax,[rdi+PCI_IO_PCI_READ]
    call efi_call
    test rax,rax
    jnz .skip
    mov eax,[env_cfg]
    test ax,ax
    jz .skip
    cmp ax,0xffff
    je .skip
    mov rdi,r15
    call env_id
    chat_add env_space
    mov eax,[env_cfg+8]                ; class, subclass, interface, revision
    mov ecx,6                          ; omit revision
    call env_digits
    chat_add env_space
    movzx ecx,word [env_cfg+10]
    lea rsi,[env_classes]
.class:
    mov ax,[rsi]
    cmp ax,0xffff                      ; catch-all
    je .label
    cmp ax,cx
    je .label
    cmp al,0xff                        ; base class wildcard
    jne .advance
    cmp ah,ch
    je .label
.advance:
    movzx eax,byte [rsi+2]
    lea rsi,[rsi+rax+2]
    jmp .class
.label:
    add rsi,3
    call chat_append
    chat_add chat_lf
%ifdef X570E_OS
    inc dword [env_rows]                ; exclude invalid or unreadable functions
%endif
    mov r15,rdi
    jmp .next
.skip:
    inc r14d
.next:
    inc rbx
    cmp rbx,r13
    jb .handle
    jmp .trailer
.cut:
    mov rdi,r15
    chat_add env_cut
    mov r15,rdi
.trailer:
    test r14d,r14d
    jz .free
    mov rdi,r15
    chat_add env_skipped
    chat_num r14
    chat_add chat_lf
    jmp .free
.unavailable:
    mov rdi,r15
    chat_add env_no_pci
    test r12,r12
    jz .done
.free:
    mov rdi,r12
    boot_call BS_FREE_POOL
.done:
    lea rdi,[chat_temp]
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbx
    ret

; Configuration DWORD 0 is device:vendor. Print canonical vendor:device.
env_id:
    rol eax,16
    mov ecx,8
env_digits:
    sub rsp,16
    mov rsi,rsp
    lea r8,[env_hex]
    mov r9d,ecx
.hex:
    rol eax,4
    mov edx,eax
    and edx,15
    mov dl,[r8+rdx]
    mov [rsi],dl
    inc rsi
    cmp r9d,8
    jne .next
    cmp ecx,5
    jne .next
    mov byte [rsi],':'
    inc rsi
.next:
    dec ecx
    jnz .hex
    mov byte [rsi],0
    mov rsi,rsp
    call chat_append
    add rsp,16
    ret

; Three CPUID leaves supply up to 48 bytes. Collapse whitespace, reject
; control characters, and wrap at most once for the narrowest side panel.
env_cpu:
    push rbx
    sub rsp,56
    mov eax,0x80000000
    cpuid
    cmp eax,0x80000004
    jb .missing
    mov r8d,0x80000002
    mov r9,rsp
.leaf:
    mov eax,r8d
    xor ecx,ecx
    cpuid
    mov [r9],eax
    mov [r9+4],ebx
    mov [r9+8],ecx
    mov [r9+12],edx
    add r9,16
    inc r8d
    cmp r8d,0x80000004
    jbe .leaf
    mov byte [rsp+48],0
    mov rsi,rsp
    mov r8,rsp
.scan:
    lodsb
    test al,al
    jz .trim
    cmp al,32
    jbe .space
    cmp al,126
    jbe .store
.space:
    cmp r8,rsp
    je .scan
    cmp byte [r8-1],32
    je .scan
    mov al,32
.store:
    mov [r8],al
    inc r8
    jmp .scan
.trim:
    cmp r8,rsp
    je .missing
    cmp byte [r8-1],32
    jne .wrap
    dec r8
.wrap:
    mov byte [r8],0
    lea rcx,[rsp+33]
    cmp r8,rcx
    jbe .copy
    lea rdx,[r8-34]                    ; leave at most 33 bytes on line two
.word:
    cmp byte [rcx],32
    je .cut
    dec rcx
    cmp rcx,rdx
    jae .word
    ; A long unbroken identifier: make room for LF without dropping a byte.
    lea rcx,[rsp+33]
.shift:
    mov al,[r8]
    mov [r8+1],al
    dec r8
    cmp r8,rcx
    jae .shift
.cut:
    mov byte [rcx],10
.copy:
    mov rsi,rsp
    call chat_append
    jmp .out
.missing:
    chat_add env_generic_cpu
.out:
    add rsp,56
    pop rbx
    ret

%macro env_class 2
    dw %1
    db %%end-$,%2,0
%%end:
%endmacro

%macro ENV_DATA 0
env_heading:     db 'llm.asm / bare-metal UEFI',10,'No installed OS in use',10,10,'CPU',10,0
env_generic_cpu: db 'x86-64 (brand unavailable)',0
env_model:       db 'Model     ',0
env_effort:      db 10,'Effort    ',0
env_total:       db 10,10,'PRO VRAM       ',0
env_usable:      db 10,'Engine usable  ',0
env_alloc:       db 10,'Allocated      ',0
env_mib:         db ' MiB',0
env_unknown:     db 'unknown',0
env_display:     db 10,10,'Display   ',0
env_by:          db ' x ',0
env_console:     db 'UEFI text console',0
env_pci:         db 10,'3080 PCI  ',0
env_hex:         db '0123456789abcdef'
env_space:       db ' ',0
env_pci_heading: db 'PCI devices seen by UEFI',10,'Vendor:ID Class  Function',10,0
env_cut:         db '[PCI list truncated]',10,0
env_skipped:     db 'Unreadable handles  ',0
env_no_pci:      db 'PCI inventory unavailable',10,0
env_classes:
    env_class 0x0106,'SATA'
    env_class 0x0108,'NVM storage'
    env_class 0x0200,'Ethernet'
    env_class 0x0403,'HD audio'
    env_class 0x0600,'Host bridge'
    env_class 0x0604,'PCI bridge'
    env_class 0x0c03,'USB'
    env_class 0x0c05,'SMBus'
    env_class 0x00ff,'Unclassified'
    env_class 0x01ff,'Storage'
    env_class 0x02ff,'Network'
    env_class 0x03ff,'Display'
    env_class 0x04ff,'Multimedia'
    env_class 0x05ff,'Memory'
    env_class 0x06ff,'Bridge'
    env_class 0x07ff,'Communication'
    env_class 0x08ff,'System'
    env_class 0x09ff,'Input'
    env_class 0x0aff,'Dock'
    env_class 0x0bff,'Processor'
    env_class 0x0cff,'Serial bus'
    env_class 0x0dff,'Wireless'
    env_class 0x0eff,'Intelligent I/O'
    env_class 0x0fff,'Satellite'
    env_class 0x10ff,'Encryption'
    env_class 0x11ff,'Signal processor'
    env_class 0x12ff,'Accelerator'
    env_class 0x13ff,'Instrumentation'
    env_class 0x40ff,'Coprocessor'
    env_class 0xffff,'Other'
%endmacro

%macro ENV_BSS 0
    alignb 8
env_count:  resq 1
env_handles: resq 1
env_pci_io: resq 1
env_cfg:    resd 3
%ifdef X570E_OS
env_rows:    resd 1
env_scan_ok: resb 1
%endif
%endmacro
