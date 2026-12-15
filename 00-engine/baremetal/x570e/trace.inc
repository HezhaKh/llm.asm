; Option 2 only. Append to the existing file on LoadedImage.DeviceHandle.
; No filesystem search, Create, Delete or raw disk I/O. The menu closes its
; handle before StartImage. This code must never call a console routine.
%define TRACE_BUF 4096
%define TRACE_LIMIT (64 << 20)

trace_open:
    mov byte [trace_active],0
    mov qword [trace_file],0
    mov dword [trace_used],0
    mov rdi,[image_handle]
    lea rsi,[loaded_image_guid]
    lea rdx,[loaded_image]
    boot_call BS_HANDLE_PROTOCOL
    test rax,rax
    jnz .out
    mov rax,[loaded_image]
    mov rdi,[rax+24]                    ; LoadedImage.DeviceHandle
    lea rsi,[sfs_guid]
    lea rdx,[sfs]
    boot_call BS_HANDLE_PROTOCOL
    test rax,rax
    jnz .out
    mov rdi,[sfs]
    lea rsi,[trace_root]
    mov rax,[rdi+8]                     ; OpenVolume
    call efi_call
    test rax,rax
    jnz .out
    mov rdi,[trace_root]
    lea rsi,[trace_file]
    lea rdx,[trace_path]
    mov ecx,3                           ; EFI_FILE_MODE_READ | WRITE
    xor r8d,r8d
    mov rax,[rdi+8]
    call efi_call
    push rax
    mov rdi,[trace_root]
    mov rax,[rdi+16]                    ; Close root
    call efi_call
    pop rax
    test rax,rax
    jnz .failed_open
    mov rdi,[trace_file]
    mov rsi,-1
    mov rax,[rdi+56]                    ; SetPosition to end
    call efi_call
    test rax,rax
    jnz trace_close
    mov rdi,[trace_file]
    lea rsi,[trace_pos]
    mov rax,[rdi+48]                    ; GetPosition
    call efi_call
    test rax,rax
    jnz trace_close
    cmp qword [trace_pos],TRACE_LIMIT
    jae trace_close
    mov byte [trace_active],1
.out:
    ret
.failed_open:
    mov qword [trace_file],0
    ret

; Keep all integer registers. Collect fragmented text, including during
; the RAM log when firmware console output is unsafe.
trace_puts16:
    push rax
    mov eax,2
    jmp trace_copy
trace_puts:
    push rax
    mov eax,1
trace_copy:
    cmp byte [trace_active],0
    je .out
    push rbx
    push r12
    push r13
    push rdi
    push rsi
    push rcx
    push rdx
    push r8
    push r9
    push r10
    push r11
    mov ebx,eax
    mov r12,rdi
    lea r13,[trace_buf]
%ifdef X570E_TRACE
    ; Replay slices of probe_buf were already logged at first output.
    lea rax,[probe_buf]
    sub rdi,rax
    cmp rdi,PROBE_BUF
    jb .done
    lea rax,[http_token]
    cmp r12,rax
    jne .next
    lea r12,[trace_redacted]
%endif
.next:
    movzx eax,byte [r12]
    cmp ebx,1
    je .ascii
    movzx eax,word [r12]
    cmp eax,127
    jbe .ascii
    mov eax,'?'
.ascii:
    test eax,eax
    jz .done
    add r12,rbx
    mov ecx,[trace_used]
    mov [r13+rcx],al
    inc ecx
    mov [trace_used],ecx
    cmp ecx,TRACE_BUF
    je .write
    cmp al,10
    jne .next
.write:
    call trace_flush
    cmp byte [trace_active],0
    jne .next
.done:
    pop r11
    pop r10
    pop r9
    pop r8
    pop rdx
    pop rcx
    pop rsi
    pop rdi
    pop r13
    pop r12
    pop rbx
.out:
    pop rax
    ret

; A failed or partial write stops this sink for the current image.
trace_flush:
    cmp byte [trace_active],0
    je .out
    mov eax,[trace_used]
    test eax,eax
    jz .out
    mov [trace_bytes],rax
    add [trace_pos],rax
    cmp qword [trace_pos],TRACE_LIMIT
    ja .disable
    mov rdi,[trace_file]
    lea rsi,[trace_bytes]
    lea rdx,[trace_buf]
    mov rax,[rdi+40]                    ; Write
    call efi_call
    test rax,rax
    jnz .disable
    mov eax,[trace_used]
    cmp [trace_bytes],rax
    jne .disable
    mov dword [trace_used],0
    mov rdi,[trace_file]
    mov rax,[rdi+80]                    ; Flush before the next hardware step
    call efi_call
    test rax,rax
    jz .out
.disable:
    mov byte [trace_active],0
.out:
    ret

trace_close:
    call trace_flush
    mov byte [trace_active],0
    mov rdi,[trace_file]
    test rdi,rdi
    jz .out
    mov rax,[rdi+16]
    call efi_call
    mov qword [trace_file],0
.out:
    ret

%macro TRACE_DATA 0
trace_path: dw __utf16__('\PRO5000.LOG'),0
%ifdef X570E_TRACE
trace_redacted: db '[redacted]',0
%endif
%endmacro

%macro TRACE_BSS 0
alignb 8
trace_root: resq 1
trace_file: resq 1
trace_pos: resq 1
trace_bytes: resq 1
trace_used: resd 1
trace_active: resb 1
trace_buf: resb TRACE_BUF
%endmacro
