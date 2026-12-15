; X570-E option 2. The PRO 5000 remains the compute device. Prefer a live
; UEFI framebuffer on the desktop RTX 3080, regardless of enumeration order.
; No connection, SetMode, BAR access or write to either PCI configuration.
%define DESK_LOCATE_DEVICE_PATH 184     ; EFI_BOOT_SERVICES.LocateDevicePath

; EAX = 1 for a usable direct framebuffer, 0 for the text console.
; The PCI inventory is independent of whether the firmware exposes a GOP.
desk_find_display:
    push rbx
    push r12
    push r13
    push r14
    push r15
    xor eax,eax
    mov [desk_fb],rax
    mov [desk_w],eax
    mov [desk_h],eax
    mov [desk_pitch],eax
    mov [desk_rgb],al
    mov [desk_3080],al
    mov [desk_on_3080],al
    mov [desk_3080_id],eax
    mov [desk_pci_handle],rax

    lea rsi,[pci_io_guid]
    call .list
    test eax,eax
    jz .gops
.pci:
    mov rdi,[r12+rbx*8]
    lea rsi,[pci_io_guid]
    lea rdx,[desk_pci_io]               ; never replace the engine's pci_io
    boot_call BS_HANDLE_PROTOCOL
    test rax,rax
    jnz .pci_next
    mov rdi,[desk_pci_io]
    test rdi,rdi
    jz .pci_next
    mov esi,WIDTH_UINT32
    xor edx,edx
    mov ecx,3                           ; ID, command/status, class/revision
    lea r8,[desk_cfg]
    mov rax,[rdi+PCI_IO_PCI_READ]
    call efi_call
    test rax,rax
    jnz .pci_next
    cmp byte [desk_cfg+11],3            ; display controller
    jne .pci_next
    mov eax,[desk_cfg]
    cmp eax,0x220610de
    je .ampere
    cmp eax,0x221610de
    je .ampere
    cmp eax,0x220a10de
    jne .pci_next
.ampere:
    mov [desk_3080_id],eax
    mov byte [desk_3080],1
    mov rax,[r12+rbx*8]
    mov [desk_pci_handle],rax
    jmp .pci_done
.pci_next:
    inc rbx
    cmp rbx,r13
    jb .pci
.pci_done:
    mov rdi,r12
    boot_call BS_FREE_POOL

.gops:
    lea rsi,[desk_gop_guid]
    call .list
    test eax,eax
    jz .done
.gop:
    mov rdi,[r12+rbx*8]
    lea rsi,[desk_gop_guid]
    lea rdx,[desk_gop]
    boot_call BS_HANDLE_PROTOCOL
    test rax,rax
    jnz .next
    mov rax,[desk_gop]
    test rax,rax
    jz .next
    mov r14,[rax+24]                    ; EFI_GRAPHICS_OUTPUT_PROTOCOL.Mode
    test r14,r14
    jz .next
    mov eax,[r14+4]
    cmp eax,[r14]                       ; active Mode < MaxMode
    jae .next
    cmp qword [r14+16],36               ; SizeOfInfo through PixelsPerScanLine
    jb .next
    mov r15,[r14+8]
    test r15,r15
    jz .next
    cmp dword [r15+12],1                ; RGBx or BGRx only, no BLT or bit masks
    ja .next
    mov eax,[r15+32]
    cmp eax,16384
    ja .next
    cmp eax,[r15+4]
    jb .next
    cmp dword [r15+4],800
    jb .next
    mov edx,[r15+8]
    cmp edx,600
    jb .next
    cmp edx,16384
    ja .next
    shl eax,2
    imul rax,rdx                       ; full pitch * height, including padding
    cmp rax,[r14+32]
    ja .next
    mov rax,[r14+24]
    test rax,rax
    jz .next
    test al,3
    jnz .next
%ifdef X570E_OS
    ; The PRO owns a live compute aperture. Never use that range for GOP
    ; output, even if firmware still advertises it as a usable fallback.
    mov rcx,[bar_base+8]
    test rcx,rcx                      ; no such aperture on QEMU edu
    jz .separate
    mov rdx,rcx
    add rdx,[bar_len+8]
    jc .next
    cmp rax,rdx
    jae .separate
    sub rcx,rax
    jb .next
    cmp rcx,[r14+32]
    jb .next
.separate:
%endif
    add rax,[r14+32]
    jc .next
    dec rax
    shr rax,47                         ; last framebuffer byte must be low canonical
    jnz .next

    cmp byte [desk_3080],0
    je .fallback
    mov rdi,[r12+rbx*8]
    cmp rdi,[desk_pci_handle]           ; GOP may be on the PCI handle itself
    je .match
    lea rsi,[desk_path_guid]
    lea rdx,[desk_path]
    boot_call BS_HANDLE_PROTOCOL
    test rax,rax
    jnz .fallback
    cmp qword [desk_path],0
    je .fallback
    ; Child GOP: ask firmware for the closest PCI device path prefix.
    ; LocateDevicePath advances our pointer, leaving the firmware path intact.
    lea rdi,[pci_io_guid]
    lea rsi,[desk_path]
    lea rdx,[desk_parent]
    boot_call DESK_LOCATE_DEVICE_PATH
    test rax,rax
    jnz .fallback
    mov rax,[desk_parent]
    cmp rax,[desk_pci_handle]
    jne .fallback
.match:
    mov byte [desk_on_3080],1
    jmp .save
.fallback:
    cmp qword [desk_fb],0               ; retain the first usable fallback
    jne .next
.save:
    mov rax,[r14+24]
    mov [desk_fb],rax
    mov eax,[r15+4]
    mov [desk_w],eax
    mov eax,[r15+8]
    mov [desk_h],eax
    mov eax,[r15+32]
    shl eax,2
    mov [desk_pitch],eax
    cmp dword [r15+12],0
    sete [desk_rgb]
    cmp byte [desk_on_3080],1
    je .free
    cmp byte [desk_3080],0
    je .free
.next:
    inc rbx
    cmp rbx,r13
    jb .gop
.free:
    mov rdi,r12
    boot_call BS_FREE_POOL
.done:
    xor eax,eax
    cmp qword [desk_fb],0
    setne al
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbx
    ret

; RSI = protocol GUID. On success R12 = allocated array, R13 = count,
; RBX = initial index. Release each array with FreePool after use.
.list:
    mov edi,BY_PROTOCOL
    xor edx,edx
    lea rcx,[desk_count]
    lea r8,[desk_handles]
    boot_call BS_LOCATE_HANDLE_BUFFER
    test rax,rax
    jnz .none
    mov r12,[desk_handles]
    test r12,r12
    jz .none
    mov r13,[desk_count]
    lea rax,[r13-1]
    cmp rax,4095
    ja .invalid
    xor ebx,ebx
    mov eax,1
    ret
.invalid:
    mov rdi,r12
    boot_call BS_FREE_POOL
.none:
    xor eax,eax
    ret

%macro DISPLAY_DATA 0
align 8, db 0
desk_gop_guid:  dd 0x9042a9de
    dw 0x23dc,0x4a38
    db 0x96,0xfb,0x7a,0xde,0xd0,0x80,0x51,0x6a
desk_path_guid: dd 0x09576e91
    dw 0x6d3f,0x11d2
    db 0x8e,0x39,0,0xa0,0xc9,0x69,0x72,0x3b
%endmacro

%macro DISPLAY_BSS 0
reserve_align 8
desk_count:      resq 1
desk_handles:    resq 1
desk_pci_io:     resq 1
desk_pci_handle: resq 1
desk_gop:        resq 1
desk_path:       resq 1
desk_parent:     resq 1
desk_fb:         resq 1
desk_cfg:        resd 3
desk_w:          resd 1
desk_h:          resd 1
desk_pitch:      resd 1
desk_3080_id:    resd 1
desk_rgb:        resb 1
desk_3080:       resb 1
desk_on_3080:    resb 1
%endmacro
