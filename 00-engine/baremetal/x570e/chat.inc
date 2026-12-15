; X570-E, M5 offline. Reuse the idle HTTP request buffers and the guarded
; generator. The model clears its state for each user message.
%define CHAT_INPUT_CAP 512
%define CHAT_REPLY_CAP 4096
%define CHAT_TOKENS 256
%if CHAT_INPUT_CAP >= HTTP_MSG_TEXT_CAP || CHAT_REPLY_CAP >= HTTP_GEN_BUF_CAP
%error "Reserve space for a NUL after each console string"
%endif

; Stop before touching ConOut if BAR1 could not be restored. Chat text
; uses the same console writer without filling the diagnostic replay log.
chat_puts:
    cmp byte [lg_live],1
    je puts.con
    ret

; Return a character, zero for no key, or -1 for Escape / input failure.
chat_key:
    mov rdi,[con_in]
    lea rsi,[key]
    mov rax,[rdi+CON_IN_READ_KEY]
    call efi_call
    test rax,rax
    jz .read
    cmp eax,6                           ; EFI_NOT_READY
    jne .leave
    xor eax,eax
    ret
.read:
    cmp word [key],SCAN_ESC
    je .leave
    movzx eax,word [key+2]
    cmp eax,27
    jne .done
.leave:
    mov eax,-1
.done:
    ret

; x570e_chat -> eax = 1 on normal exit, 0 on failure with m3_why set.
x570e_chat:
    push rbx
    push r12
    push r13
    mov byte [m3_why],8
    cmp byte [lg_live],1
    jne .fail
    cmp qword [con_in],0
    je .fail
    lea rdi,[chat_banner]
%ifdef X570E_TRACE
    call trace_puts                     ; mark readiness, leave user text private
%endif
    call chat_puts
    mov dword [eh_wd_code],M3_WD_SERVE
.prompt:
    lea rdi,[chat_you]
    call chat_puts
    xor ebx,ebx                         ; input length
    xor r13d,r13d
.active:
    mov r12d,M3_SERVE_S * 100           ; 10 ms ticks since last activity
.poll:
    test r13d,r13d
    jnz .read
    mov edi,M3_WD_SERVE
    call m3_wd
    mov r13d,100
.read:
    dec r13d
    call chat_key
    test eax,eax
    js .exit
    jnz .key
    mov edi,10
    call stall_ms
    dec r12d
    jnz .poll
    lea rdi,[chat_timeout]
    call chat_puts
    jmp .exit
.key:
    cmp eax,13
    je .enter
    cmp eax,8
    je .erase
    cmp eax,32
    jb .active
    cmp eax,126
    ja .active
    cmp ebx,CHAT_INPUT_CAP
    jae .active
    lea rdi,[http_msg_text_buf]
    add rdi,rbx
    mov [rdi],ax                        ; printable ASCII, then NUL
    inc ebx
    call chat_puts
    jmp .active
.erase:
    test ebx,ebx
    jz .active
    dec ebx
    lea rdi,[chat_erase]
    call chat_puts
    jmp .active
.enter:
    test ebx,ebx
    jz .active
    lea rdi,[chat_bot]
    call chat_puts
    lea rdi,[http_gen_req]
    lea rax,[http_msgs]
    mov [rdi+HREQ_MSGS_PTR],rax
    mov qword [rax],1                   ; user
    lea rdx,[http_msg_text_buf]
    mov [rax+8],rdx
    mov [rax+16],rbx
    mov qword [rdi+HREQ_MSG_COUNT],1
    mov qword [rdi+HREQ_MAX_TOKENS],CHAT_TOKENS
    lea rax,[chat_token]
    mov [rdi+HREQ_STREAM_CB],rax
    mov qword [rdi+HREQ_CB_CTX],0
    mov dword [http_gen_len],0
    mov byte [chat_leave],0
    lea rsi,[http_gen_stats]
    call m3_http_generate
    mov byte [m3_why],7
    cmp byte [m3_dead],0
    jne .fail
    mov byte [m3_why],5
    test rax,rax
    jnz .fail
    cmp byte [chat_leave],0
    jne .exit
    cmp qword [http_gen_stats+HSTAT_FINISH],0
    je .prompt
    lea rdi,[chat_limit]
    call chat_puts
    jmp .prompt
.exit:
    mov eax,1
    jmp .out
.fail:
    xor eax,eax
.out:
    pop r13
    pop r12
    pop rbx
    ret

; M5 sink (rdi = token bytes, esi = count). Never pass terminal control
; bytes from a model through to the firmware. Return zero to stop decoding.
chat_token:
    mov ecx,CHAT_REPLY_CAP
    sub ecx,[http_gen_len]
    jbe .stop
    cmp ecx,esi
    cmova ecx,esi
    add [http_gen_len],ecx
    mov rsi,rdi
    lea rdi,[http_gen_buf]
    jrcxz .done
.copy:
    lodsb
    cmp al,10
    je .emit
    cmp al,32
    jb .replace
    cmp al,126
    jbe .emit
.replace:
    mov al,'?'
.emit:
    stosb
    dec ecx
    jnz .copy
.done:
    mov byte [rdi],0
    lea rdi,[http_gen_buf]
    call chat_puts
    call chat_key
    test eax,eax
    js .leave
    cmp dword [http_gen_len],CHAT_REPLY_CAP
    jae .stop
    mov eax,1
    ret
.leave:
    mov byte [chat_leave],1
.stop:
    xor eax,eax
    ret

%macro X570E_CHAT_DATA 0
chat_banner: db 10,'RTX PRO 5000  |  Qwen3.5 offline chat  |  One prompt at a time',10
             db 'Enter sends up to 512 ASCII characters. Esc ends the session.',10,0
chat_you: db 10,'You> ',0
chat_bot: db 10,'Qwen> ',0
chat_erase: db 8,' ',8,0
chat_limit: db ' [reply limit]',0
chat_timeout: db 10,'Idle timeout.',10,0
chat_leave: db 0
%endmacro
