; Offline M5 tools. The boot SFS cached by B1 is slot 0. Other slots are
; restricted to filesystem handles with a USB device path. files_volumes()
; refreshes these slots. Revalidate before every OpenVolume on another USB.
; files_list / files_read(rdi = NUL-terminated ASCII path) return eax = byte
; count, [files_text] = NUL-terminated text, [files_ok] = 1 on success, 0 on
; error. No console or trace output. The caller decides how to use the text.
%define FILES_CAP       2048
%define FILES_INFO_CAP  4096
%define FILES_ATTR      72              ; EFI_FILE_INFO.Attribute
%define FILES_NAME      80              ; EFI_FILE_INFO.FileName
%define FILES_DIR       0x10
%define FILES_MARK      12              ; LF + "[truncated]"
%define FILES_USB_MAX   9               ; single-digit volume selectors

files_volumes:
    push rbx
    call files_scan
    lea rbx,[files_text]
    lea rsi,[files_k_boot]
    call .line
    xor ecx,ecx
.usb:
    cmp ecx,[files_nusb]
    jae .done
    lea eax,[rcx+'1']
    mov [rbx],al
    inc rbx
    lea rsi,[files_k_usb]
    call .line
    inc ecx
    jmp .usb
.done:
    mov byte [rbx],0
    mov byte [files_ok],1
    lea rax,[files_text]
    sub rbx,rax
    mov eax,ebx
    pop rbx
    ret
.line:
    lodsb
    test al,al
    jz .ret
    mov [rbx],al
    inc rbx
    jmp .line
.ret:
    ret

; Enumerate only filesystem protocol handles. Do not open any volume here.
; Keep both handle and interface address so removing a stick does not
; silently renumber later slots until the user requests a fresh listing.
files_scan:
    push rbx
    push r12
    push r13
    mov dword [files_nusb],0
    mov qword [files_handles],0
    mov edi,BY_PROTOCOL
    lea rsi,[sfs_guid]
    xor edx,edx
    lea rcx,[files_count]
    lea r8,[files_handles]
    boot_call BS_LOCATE_HANDLE_BUFFER
    test rax,rax
    jnz .out
    mov r12,[files_handles]
    test r12,r12
    jz .out
    mov r13,[files_count]
    cmp r13,128
    ja .free
    xor ebx,ebx
.next:
    cmp rbx,r13
    jae .free
    mov rdi,[r12+rbx*8]
    inc rbx
    call files_get_usb
    mov rax,[files_sfs]
    test rax,rax
    jz .next
    cmp rax,[sfs]
    je .next
    lea rdx,[files_usb_ifaces]
    mov ecx,[files_nusb]
    xor esi,esi
.find:
    cmp esi,ecx
    je .save
    cmp rax,[rdx+rsi*8]
    je .next
    inc esi
    jmp .find
.save:
    mov [rdx+rcx*8],rax
    lea rdx,[files_usb_handles]
    mov rax,[r12+rbx*8-8]
    mov [rdx+rcx*8],rax
    inc dword [files_nusb]
    cmp dword [files_nusb],FILES_USB_MAX
    jb .next
.free:
    mov rdi,r12
    boot_call BS_FREE_POOL
.out:
    pop r13
    pop r12
    pop rbx
    ret

; Only a complete, single-instance device path with an explicit USB node
; qualifies. Reject malformed lengths and paths over 4 KiB or 64 nodes.
; HandleProtocol(DevicePath) queries firmware metadata without disk I/O.
files_get_usb:
    push rbx
    mov rbx,rdi
    mov qword [files_sfs],0
    test rdi,rdi
    jz .out
    lea rsi,[files_dp_guid]
    lea rdx,[files_dp]
    boot_call BS_HANDLE_PROTOCOL
    test rax,rax
    jnz .out
    mov rsi,[files_dp]
    test rsi,rsi
    jz .out
    mov ecx,64
    mov edx,4096
    xor r8d,r8d
.node:
    cmp edx,4
    jb .out
    movzx eax,word [rsi+2]
    cmp eax,4
    jb .out
    sub edx,eax
    jb .out
    cmp byte [rsi],0x7f
    je .end
    cmp word [rsi],0x0503              ; MSG_USB_DP, port and interface
    jne .advance
    cmp eax,6
    jne .out
    mov r8d,1
.advance:
    add rsi,rax
    jc .out
    dec ecx
    jnz .node
    jmp .out
.end:
    cmp dword [rsi],0x0004ff7f         ; End Entire
    jne .out
    test r8d,r8d
    jz .out
    mov rdi,rbx
    lea rsi,[sfs_guid]
    lea rdx,[files_sfs]
    boot_call BS_HANDLE_PROTOCOL
    test rax,rax
    jz .out
    mov qword [files_sfs],0
.out:
    pop rbx
    ret

files_select:
    mov eax,[files_slot]
    test eax,eax
    jnz .other
    mov rax,[sfs]
    mov [files_sfs],rax
    ret
.other:
    push rbx
    lea ebx,[rax-1]
    cmp dword [files_nusb],0
    jne .lookup
    call files_scan
.lookup:
    cmp ebx,[files_nusb]
    jae .bad
    lea rax,[files_usb_handles]
    mov rdi,[rax+rbx*8]
    call files_get_usb
    lea rax,[files_usb_ifaces]
    mov rax,[rax+rbx*8]
    cmp rax,[files_sfs]
    je .out
.bad:
    mov qword [files_sfs],0
.out:
    pop rbx
    ret

files_list:
    xor esi,esi
    jmp files_access
files_read:
    mov esi,1
files_access:
    push rbx
    push r12
    push r13
    push r14
    push r15
    mov r12d,esi                        ; 0 = list, 1 = read
    xor r15d,r15d                       ; 0 = none, 1 = root, 2 = root + child
    mov byte [files_ok],0
    call files_make_path
    test eax,eax
    jz .bad_path
    call files_select
    mov rdi,[files_sfs]
    test rdi,rdi
    jz .no_volume
    lea rsi,[root_dir]
    mov rax,[rdi+SFS_OPEN_VOLUME]
    call efi_call
    test rax,rax
    jnz .no_volume
    mov rdi,[root_dir]
    test rdi,rdi
    jz .no_volume
    inc r15d
    mov [file],rdi
    lea rbx,[files_text]
    lea r14,[files_text+FILES_CAP-FILES_MARK]
    cmp word [files_path+2],0           ; root is already open
    je .directory
    lea rsi,[file]
    lea rdx,[files_path]
    mov ecx,FILE_MODE_READ
    xor r8d,r8d
    mov rax,[rdi+FILE_OPEN]
    call efi_call
    test rax,rax
    jnz .no_file
    cmp qword [file],0
    je .no_file
    inc r15d
    mov qword [files_bytes],FILES_INFO_CAP
    mov rdi,[file]
    lea rsi,[file_info_guid]
    lea rdx,[files_bytes]
    lea rcx,[files_buf]
    mov rax,[rdi+FILE_GET_INFO]
    call efi_call
    test rax,rax
    jnz .bad_read
    call files_check_info
    jc .bad_read
    test byte [files_buf+FILES_ATTR],FILES_DIR
    jnz .directory
    test r12d,r12d
    jz .not_dir

    ; Read at most one preview. Continue after short reads, but never spin
    ; on zero progress or accept a byte count larger than the request.
    mov r13,[files_buf+FILE_INFO_SIZE]
    test r13,r13
    jz .empty_file
    mov eax,FILES_CAP
    cmp r13,rax
    cmova r13,rax
    xor r12d,r12d
.read:
    mov rax,r13
    sub rax,r12
    mov [files_bytes],rax
    mov rdi,[file]
    lea rsi,[files_bytes]
    lea rdx,[files_buf]
    add rdx,r12
    mov rax,[rdi+FILE_READ]
    call efi_call
    test rax,rax
    jnz .bad_read
    mov rax,[files_bytes]
    test rax,rax
    jz .bad_read
    add r12,rax
    jc .bad_read
    cmp r12,r13
    ja .bad_read
    jb .read
    lea rsi,[files_buf]
    mov ecx,r13d
    ; Reject embedded NULs, omit CR in CRLF pairs, and neutralize control
    ; sequences. Only line feeds and printable ASCII can reach the console.
.text:
    lodsb
    test al,al
    jz .binary
    cmp al,13
    jne .lf
    cmp ecx,1
    je .newline
    cmp byte [rsi],10
    je .next
.newline:
    mov al,10
.lf:
    cmp al,10
    je .emit
    cmp al,9
    jne .printable
    mov al,' '
.printable:
    cmp al,32
    jb .replace
    cmp al,126
    jbe .emit
.replace:
    mov al,'?'
.emit:
    mov [rbx],al
    inc rbx
.next:
    dec ecx
    jnz .text
    ; A full buffer alone does not imply truncation.
    cmp qword [files_size],FILES_CAP
    jbe .success
    cmp rbx,r14
    cmova rbx,r14
    jmp .truncated

.directory:
    test r12d,r12d
    jnz .not_file
    mov r13d,256                        ; bound even repeated "." entries
.item:
    test r13d,r13d
    jz .truncated
    dec r13d
    mov qword [files_bytes],FILES_INFO_CAP
    mov rdi,[file]
    lea rsi,[files_bytes]
    lea rdx,[files_buf]
    mov rax,[rdi+FILE_READ]
    call efi_call
    test rax,rax
    jnz .bad_read
    cmp qword [files_bytes],0
    je .end_dir
    call files_check_info
    jc .bad_read
    lea rsi,[files_buf+FILES_NAME]
    cmp word [rsi],0
    je .bad_read
    mov ecx,[files_buf]
    sub ecx,FILES_NAME
    shr ecx,1
    ; Skip "." and ".." only when the terminator fits inside this record.
    cmp ecx,2
    jb .name
    cmp dword [rsi],'.'
    je .item
    cmp ecx,3
    jb .name
    cmp dword [rsi],0x002e002e
    jne .name
    cmp word [rsi+4],0
    je .item
.name:
    test ecx,ecx
    jz .bad_read
    dec ecx
    lodsw
    test ax,ax
    jz .end_name
    cmp rbx,r14
    jae .truncated
    cmp ax,32
    jb .unknown
    cmp ax,126
    jbe .char
.unknown:
    mov al,'?'
.char:
    mov [rbx],al
    inc rbx
    jmp .name
.end_name:
    cmp rbx,r14
    jae .truncated
    test byte [files_buf+FILES_ATTR],FILES_DIR
    jz .line
    mov byte [rbx],'/'
    inc rbx
    cmp rbx,r14
    jae .truncated
.line:
    mov byte [rbx],10
    inc rbx
    jmp .item
.end_dir:
    lea rax,[files_text]
    cmp rbx,rax
    jne .success
    lea rsi,[files_k_empty_dir]
    jmp .note
.empty_file:
    lea rsi,[files_k_empty_file]
    jmp .note
.truncated:
    lea rsi,[files_k_more]
.note:
    mov byte [files_ok],1
    jmp .copy
.success:
    mov byte [files_ok],1
    jmp .finish
.bad_path:
    lea rsi,[files_k_path]
    jmp .error
.no_volume:
    lea rsi,[files_k_volume]
    jmp .error
.no_file:
    lea rsi,[files_k_open]
    jmp .error
.not_dir:
    lea rsi,[files_k_dir]
    jmp .error
.not_file:
    lea rsi,[files_k_file]
    jmp .error
.binary:
    lea rsi,[files_k_binary]
    jmp .error
.bad_read:
    lea rsi,[files_k_read]
.error:
    lea rbx,[files_text]
.copy:
    lodsb
    test al,al
    jz .finish
    mov [rbx],al
    inc rbx
    jmp .copy
.finish:
    mov byte [rbx],0
    test r15d,r15d
    jz .out
    cmp r15d,2
    jne .root
    call close_file
.root:
    call close_volume
    mov qword [root_dir],0
    mov qword [file],0
.out:
    lea rax,[files_text]
    sub rbx,rax
    mov eax,ebx
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbx
    ret

; Check both firmware byte counts before interpreting an EFI_FILE_INFO.
files_check_info:
    mov rax,[files_bytes]
    cmp rax,FILES_INFO_CAP
    ja .bad
    cmp rax,FILES_NAME+2
    jb .bad
    cmp rax,[files_buf]
    jb .bad
    cmp qword [files_buf],FILES_NAME+2
    jb .bad
    mov rax,[files_buf+FILE_INFO_SIZE]
    mov [files_size],rax
    clc
    ret
.bad:
    stc
    ret

; Convert at most 255 printable ASCII bytes to a root-relative UTF-16 path.
; Accept a single optional 0:/ through 9:/ prefix. Reject wildcard syntax,
; empty components, traversal and trailing dots/spaces. One leading separator
; and a final list slash are OK.
files_make_path:
    test rdi,rdi
    jz .bad
    mov dword [files_slot],0
    movzx eax,byte [rdi]
    sub eax,'0'
    cmp eax,9
    ja .path
    cmp byte [rdi+1],':'
    jne .path
    mov [files_slot],eax
    add rdi,2
    cmp byte [rdi],'/'
    je .path
    cmp byte [rdi],'\'
    jne .bad
.path:
    lea r8,[files_path]
    mov word [r8],'\'
    add r8,2
    mov r9,r8
    mov ecx,256
    cmp byte [rdi],'/'
    je .leading
    cmp byte [rdi],'\'
    jne .byte
.leading:
    inc rdi
    dec ecx
.byte:
    movzx eax,byte [rdi]
    inc rdi
    test al,al
    jz .end
    dec ecx
    jz .bad
    cmp al,32
    jb .bad
    cmp al,126
    ja .bad
    cmp al,'/'
    je .slash
    cmp al,'\'
    je .slash
    cmp al,':'
    je .bad
    cmp al,'?'
    je .bad
    cmp al,'*'
    je .bad
    cmp al,'"'
    je .bad
    cmp al,'<'
    je .bad
    cmp al,'>'
    je .bad
    cmp al,'|'
    je .bad
    mov [r8],ax
    add r8,2
    jmp .byte
.slash:
    cmp r8,r9
    je .bad
    cmp word [r8-2],'.'
    je .bad
    cmp word [r8-2],' '
    je .bad
    mov word [r8],'\'
    add r8,2
    mov r9,r8
    jmp .byte
.end:
    cmp r8,r9
    jne .tail
    test r12d,r12d
    jnz .bad
    lea rax,[files_path+2]
    cmp r8,rax
    je .ok
    sub r8,2
.tail:
    cmp word [r8-2],'.'
    je .bad
    cmp word [r8-2],' '
    je .bad
.ok:
    mov word [r8],0
    mov eax,1
    ret
.bad:
    xor eax,eax
    ret

%macro FILES_DATA 0
align 8, db 0
files_dp_guid: dd 0x09576e91
    dw 0x6d3f,0x11d2
    db 0x8e,0x39,0x00,0xa0,0xc9,0x69,0x72,0x3b
files_k_boot: db '0: boot USB',10,0
files_k_usb: db ': USB volume',10,0
files_k_path: db 'Invalid USB path.',0
files_k_volume: db 'USB volume unavailable.',0
files_k_open: db 'Cannot open this USB path.',0
files_k_dir: db 'Expected a directory.',0
files_k_file: db 'Expected a text file.',0
files_k_read: db 'USB read failed.',0
files_k_binary: db 'Binary data. Select a text file.',0
files_k_empty_dir: db '[empty directory]',0
files_k_empty_file: db '[empty file]',0
files_k_more: db 10,'[truncated]',0
%endmacro

%macro FILES_BSS 0
alignb 8
files_slot: resd 1
files_nusb: resd 1
files_count: resq 1
files_handles: resq 1
files_dp: resq 1
files_sfs: resq 1
files_usb_ifaces: resq FILES_USB_MAX
files_usb_handles: resq FILES_USB_MAX
files_bytes: resq 1
files_size: resq 1
files_buf: resb FILES_INFO_CAP
files_path: resw 257
files_ok: resb 1
files_text: resb FILES_CAP+1
%endmacro
