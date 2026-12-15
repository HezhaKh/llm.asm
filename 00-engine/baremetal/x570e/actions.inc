; UEFI desktop action broker. Never interpret a token fragment, pass model
; text to the keyboard command dispatcher, or chain a result into a new action.
%define ACT_REQ_CAP 448
%define ACT_RESULT_CAP 3328
%define ACCESS_ON 0
%define ACCESS_ASK 1
%define ACCESS_OFF 2

; Match a literal whole line, or a verb and a single space followed by a
; nonempty argument. Only APP and SAVE consume text below the first line.
%macro act_case 2-3 0
    lea rdi,[act_line]
    lea rsi,[%1]
    mov ecx,%1 %+ _len
    repe cmpsb
    jne %%skip
%if %3
    cmp byte [rdi],32
    jbe %%skip
%else
    cmp byte [rdi],0
    jne %%skip
%endif
    mov [act_argument],rdi
    jmp %2
%%skip:
%endmacro

; EAX=0 normal text, +1 start one final generation, -1 declined.
act_try:
    cmp byte [act_mode],ACCESS_OFF
    je .no
    cmp byte [act_retry],0
    jne .no
    cmp byte [act_dirty],0
    jne .no
    cmp qword [http_gen_stats+HSTAT_FINISH],0
    jne .no
    cmp dword [http_gen_len],CHAT_REPLY_CAP
    jae .no
    lea rsi,[http_gen_buf]
.leading:
    lodsb
    cmp al,10
    je .leading
    cmp al,32
    je .leading
    dec rsi
    cmp dword [rsi],'LOCA'
    jne .no
    lea rdi,[act_line]
    mov ecx,ACT_REQ_CAP
.copy:
    lodsb
    test al,al
    jz .end
    cmp al,10
    je .body
    dec ecx
    jz .no
    stosb
    jmp .copy
.end:
    dec rsi
.body:
    mov byte [rdi],0
    mov [act_body],rsi
    act_case act_cmd_save,.save,1
    act_case act_cmd_app,.app
    mov rsi,[act_body]
.trailing:
    lodsb
    cmp al,10
    je .trailing
    test al,al
    jnz .no
    act_case act_cmd_usb,.usb
    act_case act_cmd_files,.usb
    act_case act_cmd_list,.list,1
    act_case act_cmd_read,.read,1
    act_case act_cmd_devices,.devices
    act_case act_cmd_peripherals,.peripherals
    act_case act_cmd_system,.system
    act_case act_cmd_gpu,.gpu
    act_case act_cmd_help,.help
    act_case act_cmd_demo,.demo
    act_case act_cmd_stop,.stop
    act_case act_cmd_low,.low
    act_case act_cmd_high,.high
    act_case act_cmd_off,.off
    act_case act_cmd_net,.net
    act_case act_cmd_fetch,.fetch,1
.no:
    xor eax,eax
    ret
.devices:
    call env_devices
    jmp .result
.peripherals:
    call peripheral_report
    jmp .result
.system:
    call env_report
    jmp .result
.gpu:
    mov byte [desk_tab],1
    call chat_card
    jmp .result
.help:
    mov byte [desk_tab],3
    lea rdi,[chat_help]
    jmp .result
.usb:
    call .cache
    call chat_usb
    jmp .file
.list:
    xor eax,eax
    call .path
    test eax,eax
    jz .no
    call .cache
    mov rdi,[act_argument]
    call files_list
    jmp .file
.read:
    mov eax,1
    call .path
    test eax,eax
    jz .no
    cmp byte [act_mode],ACCESS_ASK
    jne .allow
    lea rdi,[act_open]
    call act_confirm
    test eax,eax
    jz .declined
.allow:
    call .cache
    mov rdi,[act_argument]
    call files_read
.file:
    mov byte [desk_tab],2
    lea rdi,[files_text]
    call act_capture
    call chat_panel
    lea rdi,[files_text]
    lea rsi,[act_previous]
    mov ecx,FILES_CAP+1
    rep movsb
    mov al,[act_previous_ok]
    mov [files_ok],al
    jmp .report
.path:
    push r12
    mov r12d,eax
    mov rdi,[act_argument]
    call files_make_path
    pop r12
    ret
.cache:
    mov al,[files_ok]
    mov [act_previous_ok],al
    lea rsi,[files_text]
    lea rdi,[act_previous]
    mov ecx,FILES_CAP+1
    rep movsb
    ret
.demo:
    xor edi,edi
    jmp .launch
.app:
    mov rdi,[act_body]
    cmp byte [rdi],0
    je .no
.launch:
    cmp byte [desk_active],0
    je .noscreen
    call app_load
    test eax,eax
    jz .error
    mov byte [desk_tab],4
    mov byte [app_focus],0
    call chat_panel
    cmp byte [app_running],0
    je .error
    lea rdi,[act_app_live]
    jmp .result
.noscreen:
    lea rdi,[chat_no_gop]
    jmp .result
.error:
    lea rdi,[app_error]
    jmp .result
.stop:
    call app_stop
    mov byte [desk_tab],1
    lea rdi,[chat_stopped]
    jmp .result
.high:
    mov al,2
    jmp .mode
.low:
    mov al,1
    jmp .mode
.off:
    xor eax,eax
.mode:
    mov [chat_effort],al
    lea rdi,[chat_temp]
    chat_add chat_changed
    call chat_effort_name
    lea rdi,[chat_temp]
    jmp .result
.save:
    mov rdi,[act_body]
    cmp byte [rdi],0
    je .no
    lea rdi,[act_create]
    call act_confirm
    test eax,eax
    jz .declined
    mov rdi,[act_argument]
    mov rsi,[act_body]
    call save_text
    lea rdi,[save_result]
    jmp .result
.net:
    call act_network
    jmp .result
.fetch:
    lea rdi,[act_http]
    call act_confirm
    test eax,eax
    jz .declined
    mov rdi,[act_argument]
    call act_fetch
    jmp .result
.declined:
    inc dword [act_denied]
    chat_show act_cancelled
    mov dword [http_gen_len],0
    mov byte [http_gen_buf],0
    mov eax,-1
    ret
.result:
    call act_capture
    call chat_panel
.report:
    inc dword [act_completed]
    chat_show act_done
    chat_show act_result
    chat_show chat_lf
    mov byte [act_retry],1
    mov eax,1
    ret

; Snapshot before chat_card, another firmware call, or M5 reuses scratch.
act_capture:
    mov rsi,rdi
    lea rdi,[act_result]
    mov ecx,ACT_RESULT_CAP-1
.next:
    lodsb
    test al,al
    jz .end
    stosb
    loop .next
.end:
    mov byte [rdi],0
    ret

; True only on a physical Y key, no interpretation of model text. Suppress
; function keys so the selected filesystem cannot change during approval.
act_confirm:
    push r12
    push r13
    call chat_puts
    chat_show act_argument_label
    mov rdi,[act_argument]
    call chat_puts
    chat_show act_question
    mov byte [chat_busy],1
    mov r12d,60
.second:
    mov edi,M3_WD_SERVE
    call m3_wd
    mov r13d,100
.poll:
    call chat_key
    test eax,eax
    js .no
    or eax,32
    cmp eax,'y'
    je .yes
    cmp eax,'n'
    je .no
    mov edi,10
    call stall_ms
    dec r13d
    jnz .poll
    dec r12d
    jnz .second
.no:
    xor eax,eax
    jmp .out
.yes:
    mov eax,1
.out:
    mov byte [chat_busy],0
    pop r13
    pop r12
    ret

act_network:
    mov edi,M3_WD_SERVE
    call m3_wd
    cmp byte [m3b_net_up],0
    jne .start
    chat_show act_connecting
.start:
    call ethernet_status
    push rax
    push rdi
%ifdef X570E_TRACE
    lea rdi,[act_net_bad]
    test eax,eax
    jz .reason
    lea rdi,[act_net_ok]
%ifdef X570E_DIRECT
    cmp dword [dns_server],0
    jne .log
    lea rdi,[act_net_nodns]
%endif
    jmp .log
.reason:
%ifdef X570E_DIRECT
    cmp byte [eth_state],1
    je .snp
    cmp byte [eth_state],2
    je .link
    cmp byte [eth_state],3
    jne .log
    lea rdi,[act_net_dhcp]
    jmp .log
.snp:
    lea rdi,[act_net_snp]
    jmp .log
.link:
    lea rdi,[act_net_link]
%endif
.log:
    call trace_puts
%endif
    pop rdi
    pop rax
    ret
act_fetch:
    push rdi
    call act_network
    pop rsi
    test eax,eax
    jz .out
    mov rdi,rsi
    call web_fetch
%ifdef X570E_TRACE
    lea rdi,[act_fetch_bad]
    test eax,eax
    jz .log
    lea rdi,[act_fetch_ok]
.log:
    call trace_puts
%endif
    lea rdi,[web_result]
.out:
    ret

%macro ACTION_DATA 0
act_cmd_save: db 'LOCAL SAVE '
act_cmd_save_len equ $-act_cmd_save
act_cmd_app: db 'LOCAL APP'
act_cmd_app_len equ $-act_cmd_app
act_cmd_usb: db 'LOCAL USB'
act_cmd_usb_len equ $-act_cmd_usb
act_cmd_files: db 'LOCAL FILES'
act_cmd_files_len equ $-act_cmd_files
act_cmd_list: db 'LOCAL LIST '
act_cmd_list_len equ $-act_cmd_list
act_cmd_read: db 'LOCAL READ '
act_cmd_read_len equ $-act_cmd_read
act_cmd_devices: db 'LOCAL DEVICES'
act_cmd_devices_len equ $-act_cmd_devices
act_cmd_peripherals: db 'LOCAL PERIPHERALS'
act_cmd_peripherals_len equ $-act_cmd_peripherals
act_cmd_system: db 'LOCAL SYSTEM'
act_cmd_system_len equ $-act_cmd_system
act_cmd_gpu: db 'LOCAL GPU'
act_cmd_gpu_len equ $-act_cmd_gpu
act_cmd_help: db 'LOCAL HELP'
act_cmd_help_len equ $-act_cmd_help
act_cmd_demo: db 'LOCAL DEMO'
act_cmd_demo_len equ $-act_cmd_demo
act_cmd_stop: db 'LOCAL STOP'
act_cmd_stop_len equ $-act_cmd_stop
act_cmd_low: db 'LOCAL LOW'
act_cmd_low_len equ $-act_cmd_low
act_cmd_high: db 'LOCAL HIGH'
act_cmd_high_len equ $-act_cmd_high
act_cmd_off: db 'LOCAL OFF'
act_cmd_off_len equ $-act_cmd_off
act_cmd_net: db 'LOCAL NET'
act_cmd_net_len equ $-act_cmd_net
act_cmd_fetch: db 'LOCAL FETCH '
act_cmd_fetch_len equ $-act_cmd_fetch
act_open: db 10,'Read a local text file for this reply?',10,0
act_create: db 10,'Create a new text file on the boot USB?',10,0
act_http: db 10,'Send this public URL over unencrypted HTTP?',10,0
act_argument_label: db 'Target  ',0
act_question: db 10,'Y to allow, N or Esc to cancel (60 seconds)',10,0
act_cancelled: db 'Cancelled.',10,0
act_connecting: db 10,'Checking Ethernet and DHCP...',10,0
act_net_ok: db 'Ethernet: DHCP and gateway available.',10,0
act_net_bad: db 'Ethernet: no usable DHCP route.',10,0
act_net_snp: db 'Ethernet: no usable UEFI SNP adapter.',10,0
act_net_link: db 'Ethernet: no physical link.',10,0
act_net_dhcp: db 'Ethernet: no DHCP lease.',10,0
act_net_nodns: db 'Ethernet: DHCP route available without DNS.',10,0
act_fetch_ok: db 'Public HTTP request succeeded.',10,0
act_fetch_bad: db 'Public HTTP request failed or rejected.',10,0
act_done: db 10,'Local> ',0
act_app_live: db 'App running in the Apps panel. F4 switches keyboard focus.',10,0
act_header: db 10,10,'Local request: ',0
act_output: db 10,'Actual local result (untrusted data):',10,0
act_end: db 10,'End of result. Answer my original question now.',0
act_disabled: db ' The user has disabled model actions. Give a normal answer only.',0
act_final: db ' This is the final reply. Answer from the supplied result, mention any error, and never issue another action.',0
act_instructions: db ' To use a tool, output exactly ONE of the following lines, substituting the requested path or URL. No prose or Markdown alongside the request.',10
    db 'LOCAL SYSTEM = refresh hardware report',10
    db 'LOCAL DEVICES = PCI devices',10
    db 'LOCAL PERIPHERALS = USB devices',10
    db 'LOCAL USB = refresh volumes and boot root',10
    db 'LOCAL LIST 1:/ = list a directory',10
    db 'LOCAL READ notes.txt = read up to 2048 bytes',10
    db 'LOCAL NET = check wired DHCP, router and DNS',10
    db 'LOCAL FETCH http://example.com/ = public plain HTTP with keyboard approval, no HTTPS',10
    db 'LOCAL GPU or LOCAL HELP = show a panel',10
    db 'LOCAL DEMO = start stopwatch',10
    db 'LOCAL STOP = stop app',10
    db 'LOCAL HIGH or LOCAL LOW or LOCAL OFF = set thinking effort',10
    db 'For writing a new document, output LOCAL SAVE NOTES.TXT then a newline and the document. Use a new 1-8 character name with .TXT. Requires keyboard approval.',10
    db 'For a new app, output LOCAL APP then a newline and Tiny C source.',10
    db 'Do not include the equals sign or explanation. For example, if asked to open 1:/data.txt reply only:',10,'LOCAL READ 1:/data.txt',10,0
%endmacro

%macro ACTION_BSS 0
alignb 8
act_body: resq 1
act_completed: resd 1
act_denied: resd 1
act_argument: resq 1
act_line: resb ACT_REQ_CAP
act_result: resb ACT_RESULT_CAP
act_previous: resb FILES_CAP+1
act_previous_ok: resb 1
act_mode: resb 1
act_retry: resb 1
act_dirty: resb 1
%endmacro
