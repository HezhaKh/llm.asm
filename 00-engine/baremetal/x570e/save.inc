; save_text(rdi = ASCII NAME.TXT, rsi = ASCII document), both NUL terminated.
; Returns eax = 1 on complete write, flush and close, else 0. The caller
; obtains explicit confirmation before calling. Only the boot USB is writable.
; EFI_FILE_PROTOCOL.Open has no exclusive create. In this single-writer EFI
; session, require an immediate NOT_FOUND lookup, then check the new handle
; before writing. Never truncate, rename or delete a file, even after errors.
%define SAVE_LIMIT 16384

save_text:
    push rbx
    push r12
    push r13
    push r14
    push r15
    mov r12,rsi
    lea rbx,[save_k_name]
    test rdi,rdi
    jz .result
    mov rsi,rdi
    lea rdi,[save_path]
    mov ax,'\'
    stosw
    lea r8,[save_stem]
    mov qword [r8],0
    xor ecx,ecx
.stem:
    lodsb
    cmp al,'.'
    je .extension
    cmp ecx,8
    jae .result
    cmp al,'_'
    je .put
    cmp al,'-'
    je .put
    cmp al,'0'
    jb .result
    cmp al,'9'
    jbe .put
    and al,0xdf
    cmp al,'A'
    jb .result
    cmp al,'Z'
    ja .result
.put:
    mov [r8+rcx],al
    movzx eax,al
    stosw
    inc ecx
    jmp .stem
.extension:
    test ecx,ecx
    jz .result
    ; Exclude DOS device names, including COM0..9 and LPT0..9.
    mov eax,[r8]
    cmp eax,'CON'
    je .result
    cmp eax,'PRN'
    je .result
    cmp eax,'NUL'
    je .result
    cmp eax,'AUX'
    je .result
    cmp ecx,4
    jne .txt
    cmp byte [r8+3],'0'
    jb .txt
    cmp byte [r8+3],'9'
    ja .txt
    and eax,0xffffff
    cmp eax,'COM'
    je .result
    cmp eax,'LPT'
    je .result
.txt:
    mov edx,'TXT'
    mov ecx,3
.suffix:
    lodsb
    and al,0xdf
    cmp al,dl
    jne .result
    shr edx,8
    dec ecx
    jnz .suffix
    cmp byte [rsi],0
    jne .result
    mov rax,0x005400580054002e          ; fixed UTF-16 .TXT
    stosq
    xor eax,eax
    stosw
    lea rax,[save_path+2]
    mov r15,rdi
    sub r15,rax                         ; FileName byte count including NUL

    ; Take a bounded snapshot before making any firmware calls.
    lea rbx,[save_k_body]
    test r12,r12
    jz .result
    lea rdx,[save_buf]
    xor r13d,r13d
.body:
    mov al,[r12+r13]
    test al,al
    jz .checked
    cmp r13d,SAVE_LIMIT
    jae .result
    cmp al,9
    je .copy
    cmp al,10
    je .copy
    cmp al,32
    jb .result
    cmp al,126
    ja .result
.copy:
    mov [rdx+r13],al
    inc r13d
    jmp .body
.checked:
    test r13d,r13d
    jz .result

    ; Ignore browser selection. Reacquire the loaded image's filesystem
    ; and insist on both the original SFS and a complete USB device path.
    lea rbx,[save_k_usb]
    mov rax,[loaded_image]
    test rax,rax
    jz .result
    mov rdi,[rax+LOADED_IMAGE_DEVICE]
    call files_get_usb
    mov rax,[files_sfs]
    test rax,rax
    jz .result
    cmp rax,[sfs]
    jne .result
    cmp byte [files_usb_node],1
    jne .result
    mov [save_fs],rax
    mov qword [save_root],0
    mov rdi,[save_fs]
    lea rsi,[save_root]
    mov rax,[rdi+SFS_OPEN_VOLUME]
    call efi_call
    test rax,rax
    jnz .result
    cmp qword [save_root],0
    je .result

    lea rbx,[save_k_check]
    mov qword [save_file],0
    mov rdi,[save_root]
    lea rsi,[save_file]
    lea rdx,[save_path]
    mov ecx,FILE_MODE_READ
    xor r8d,r8d
    mov rax,[rdi+FILE_OPEN]
    call efi_call
    test rax,rax
    jnz .lookup
    cmp qword [save_file],0
    je .close_root
    lea rbx,[save_k_exists]
    jmp .close_file
.lookup:
    mov rdx,0x800000000000000e          ; EFI_NOT_FOUND only
    cmp rax,rdx
    jne .close_root
    cmp qword [save_file],0
    jne .close_root
    lea rbx,[save_k_error]
    mov rdi,[save_root]
    lea rsi,[save_file]
    lea rdx,[save_path]
    mov rcx,0x8000000000000003          ; CREATE | READ | WRITE
    xor r8d,r8d
    mov rax,[rdi+FILE_OPEN]
    call efi_call
    test rax,rax
    jnz .close_root
    cmp qword [save_file],0
    je .close_root

    ; A short/missing reply must not inherit a previous file's metadata.
    lea rdi,[save_info]
    mov rax,-1
    mov ecx,FILES_INFO_CAP/8
    rep stosq
    mov qword [save_bytes],FILES_INFO_CAP
    mov rdi,[save_file]
    lea rsi,[file_info_guid]
    lea rdx,[save_bytes]
    lea rcx,[save_info]
    mov rax,[rdi+FILE_GET_INFO]
    call efi_call
    test rax,rax
    jnz .close_file
    mov rax,[save_bytes]
    cmp rax,FILES_INFO_CAP
    ja .close_file
    lea rdx,[r15+FILES_NAME]
    cmp rax,rdx
    jb .close_file
    cmp [save_info],rax                 ; EFI_FILE_INFO.Size
    ja .close_file
    cmp [save_info],rdx
    jb .close_file
    cmp qword [save_info+FILE_INFO_SIZE],0
    jne .close_file
    test qword [save_info+FILES_ATTR],~0x20 ; only ARCHIVE permitted
    jnz .close_file
    lea rsi,[save_path+2]
    lea rdi,[save_info+FILES_NAME]
    mov rcx,r15
    repe cmpsb
    jne .close_file

    xor r14d,r14d
.write:
    mov rax,r13
    sub rax,r14
    mov [save_bytes],rax
    mov rdi,[save_file]
    lea rsi,[save_bytes]
    lea rdx,[save_buf]
    add rdx,r14
    mov rax,[rdi+40]                    ; Write
    call efi_call
    test rax,rax
    jnz .close_file
    mov rax,[save_bytes]
    test rax,rax
    jz .close_file
    add r14,rax
    jc .close_file
    cmp r14,r13
    jb .write                           ; short write with forward progress
    ja .close_file
    mov rdi,[save_file]
    mov rax,[rdi+80]                    ; Flush
    call efi_call
    test rax,rax
    jnz .close_file
    lea rbx,[save_k_ok]
.close_file:
    mov rdi,[save_file]
    mov rax,[rdi+FILE_CLOSE]
    call efi_call
    test rax,rax
    jz .close_root
    lea rbx,[save_k_error]
.close_root:
    mov rdi,[save_root]
    mov rax,[rdi+FILE_CLOSE]
    call efi_call
    test rax,rax
    jz .result
    lea rbx,[save_k_error]
.result:
    mov rsi,rbx
    lea rdi,[save_result]
    mov ecx,127
.msg:
    lodsb
    stosb
    test al,al
    jz .out
    dec ecx
    jnz .msg
    mov byte [rdi],0
.out:
    lea rax,[save_k_ok]
    cmp rbx,rax
    sete al
    movzx eax,al
%ifdef X570E_OS
    ; After successful flush and close report the sum of all short writes.
    test eax,eax
    jz .done
    mov [save_bytes],r13
.done:
%endif
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbx
    ret

%macro SAVE_DATA 0
save_k_name: db 'Use NAME.TXT with 1-8 letters, digits, _ or - and no reserved names.',10,0
save_k_body: db 'Use 1-16384 printable ASCII characters, tabs or line feeds.',10,0
save_k_usb: db 'Boot USB unavailable.',10,0
save_k_check: db 'Cannot verify a new filename. Nothing written.',10,0
save_k_exists: db 'File exists. Choose a new name.',10,0
save_k_error: db 'Save failed. A partial file may remain.',10,0
save_k_ok: db 'Saved a new text file on the boot USB.',10,0
%endmacro

%macro SAVE_BSS 0
alignb 8
save_fs: resq 1
save_root: resq 1
save_file: resq 1
save_bytes: resq 1
save_info: resb FILES_INFO_CAP
save_buf: resb SAVE_LIMIT
save_stem: resb 8
save_path: resw 14
save_result: resb 128
%endmacro
