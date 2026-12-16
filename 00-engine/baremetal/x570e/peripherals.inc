; UEFI 2.10 sections 17.2.5 and 17.2.12. One USB I/O handle
; represents an interface. Only request its 18-byte device descriptor.
%define PERIPHERAL_LIMIT 64
%define USB_GET_DEVICE_DESCRIPTOR (6*8)

; Return RDI = chat_temp. At most 64 rows of 33 bytes plus the heading.
peripheral_report:
    push rbx
    push r12
    lea rdi,[chat_temp]
    chat_add peripheral_heading
    mov r12,rdi
    mov qword [peripheral_count],0
    mov qword [peripheral_handles],0
%ifdef X570E_OS
    mov dword [peripheral_rows],0
    mov byte [peripheral_scan_ok],1     ; EFI_NOT_FOUND is an empty inventory
%endif
    mov edi,BY_PROTOCOL
    lea rsi,[peripheral_guid]
    xor edx,edx
    lea rcx,[peripheral_count]
    lea r8,[peripheral_handles]
    boot_call BS_LOCATE_HANDLE_BUFFER
    mov rdi,r12
    test rax,rax
    jnz .failed
    cmp qword [peripheral_handles],0
    je .empty
    mov rax,[peripheral_count]
    test rax,rax
    jz .free_empty
    call chat_uint
    chat_add peripheral_columns
    xor ebx,ebx
.next:
    cmp rbx,[peripheral_count]
    jae .free
    cmp ebx,PERIPHERAL_LIMIT
    jae .limit
    mov r12,rdi
    mov qword [peripheral_io],0
    mov rax,[peripheral_handles]
    mov rdi,[rax+rbx*8]
    lea rsi,[peripheral_guid]
    lea rdx,[peripheral_io]
    boot_call BS_HANDLE_PROTOCOL
    test rax,rax
    jnz .missing
    cmp qword [peripheral_io],0
    je .missing
    ; A failed or incomplete call must not reuse the previous identity.
    mov qword [peripheral_desc],0
    mov qword [peripheral_desc+8],0
    mov word [peripheral_desc+16],0
    mov rdi,[peripheral_io]
    lea rsi,[peripheral_desc]
    mov rax,[rdi+USB_GET_DEVICE_DESCRIPTOR]
    test rax,rax
    jz .missing
    call efi_call
    test rax,rax
    jnz .missing
    mov rdi,r12
    cmp word [peripheral_desc],0x0112   ; bLength 18, DEVICE type 1
    jne .invalid
    movzx eax,word [peripheral_desc+8]
    test eax,eax
    jz .invalid
    cmp ax,0xffff
    je .invalid
    mov ecx,4
    call .hex
    chat_add peripheral_colon
    movzx eax,word [peripheral_desc+10]
    mov ecx,4
    call .hex
    chat_add peripheral_space
    movzx eax,byte [peripheral_desc+4]
    mov ecx,2
    call .hex
    mov al,[peripheral_desc+4]
    lea rsi,[peripheral_classes]
.class:
    cmp al,[rsi]
    je .label
    add rsi,20
    lea rdx,[peripheral_other]
    cmp rsi,rdx
    jb .class
.label:
    inc rsi
    call chat_append
%ifdef X570E_OS
    inc dword [peripheral_rows]         ; one valid descriptor per interface
%endif
    jmp .advance
.missing:
    mov rdi,r12
    chat_add peripheral_missing
    jmp .advance
.invalid:
    chat_add peripheral_invalid
.advance:
    inc ebx
    jmp .next
.limit:
    chat_add peripheral_more
    jmp .free
.free_empty:
    chat_add peripheral_none
.free:
    mov rdi,[peripheral_handles]
    boot_call BS_FREE_POOL
    jmp .end
.failed:
    mov rcx,0x800000000000000e          ; EFI_NOT_FOUND
    cmp rax,rcx
    jne .unknown
.empty:
    cmp qword [peripheral_count],0
    jne .unknown
    chat_add peripheral_none
    jmp .end
.unknown:
%ifdef X570E_OS
    mov byte [peripheral_scan_ok],0
%endif
    chat_add peripheral_unavailable
.end:
    lea rdi,[chat_temp]
    pop r12
    pop rbx
    ret
.hex:
    lea rsi,[peripheral_number+4]
    mov byte [rsi],0
    lea r8,[peripheral_digits]
.digit:
    mov edx,eax
    and edx,15
    mov dl,[r8+rdx]
    dec rsi
    mov [rsi],dl
    shr eax,4
    loop .digit
    jmp chat_append

; USB-IF defined class codes. Class 00 requires interface information
; that cannot be inferred from the device descriptor or the product ID.
%macro peripheral_class 2
%%row: db %1,' ',%2,10,0
    times 20-($-%%row) db 0
%endmacro
%macro PERIPHERAL_DATA 0
align 4, db 0
peripheral_guid: dd 0x2b2f68d6
    dw 0x0cd2,0x44cf
    db 0x8e,0x8b,0xbb,0xa2,0x0b,0x1b,0x5b,0x75
peripheral_heading: db 'UEFI USB',10,'Interfaces  ',0
peripheral_columns: db 10,'One device may use several rows.',10,'VID:PID    Device class',10,0
peripheral_none: db 'none reported',10,0
peripheral_unavailable: db 'unavailable',10,0
peripheral_missing: db 'Descriptor unavailable',10,0
peripheral_invalid: db 'Invalid device descriptor',10,0
peripheral_more: db 'Only the first 64 are shown.',10,0
peripheral_colon: db ':',0
peripheral_space: db '  ',0
peripheral_digits: db '0123456789abcdef'
peripheral_classes:
    peripheral_class 0x00,'per interface'
    peripheral_class 0x01,'audio'
    peripheral_class 0x02,'communications'
    peripheral_class 0x03,'human interface'
    peripheral_class 0x05,'physical'
    peripheral_class 0x06,'imaging'
    peripheral_class 0x07,'printer'
    peripheral_class 0x08,'mass storage'
    peripheral_class 0x09,'hub'
    peripheral_class 0x0a,'CDC data'
    peripheral_class 0x0b,'smart card'
    peripheral_class 0x0d,'content security'
    peripheral_class 0x0e,'video'
    peripheral_class 0x0f,'healthcare'
    peripheral_class 0x10,'audio/video'
    peripheral_class 0x11,'billboard'
    peripheral_class 0x12,'Type-C bridge'
    peripheral_class 0x13,'bulk display'
    peripheral_class 0x14,'MCTP endpoint'
    peripheral_class 0x3c,'I3C'
    peripheral_class 0xdc,'diagnostic'
    peripheral_class 0xe0,'wireless'
    peripheral_class 0xef,'miscellaneous'
    peripheral_class 0xfe,'app specific'
    peripheral_class 0xff,'vendor specific'
peripheral_other:
    peripheral_class 0,'unknown'
%endmacro

%macro PERIPHERAL_BSS 0
reserve_align 8
peripheral_count: resq 1
peripheral_handles: resq 1
peripheral_io: resq 1
peripheral_desc: resb 18
peripheral_number: resb 5
%ifdef X570E_OS
peripheral_rows: resd 1
peripheral_scan_ok: resb 1
%endif
%endmacro
