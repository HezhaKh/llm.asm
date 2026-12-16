; Local hardware bindings to the stock agent's JSON dispatcher. The stock
; chat, KV state, tools, RAM app filesystem and WM remain the owners of UI.
%define CHAT_TEMP 8192
%macro chat_add 1
    lea rsi,[%1]
    call chat_append
%endmacro
%macro chat_num 1
    mov rax,%1
    call chat_uint
%endmacro
chat_append:
    lea rdx,[chat_temp+CHAT_TEMP-1]
.more:
    cmp rdi,rdx
    jae .end
    lodsb
    test al,al
    jz .end
    stosb
    jmp .more
.end:
    mov byte [rdi],0
    ret
chat_uint:
    lea rsi,[chat_decimal+21]
    mov byte [rsi],0
    mov ecx,10
.digit:
    xor edx,edx
    div rcx
    add dl,'0'
    dec rsi
    mov [rsi],dl
    test rax,rax
    jnz .digit
    jmp chat_append
chat_effort_name:
    movzx eax,byte [agent_effort]
    and eax,3
    lea rsi,[tool_effort]
    lea rsi,[rsi+rax*8]
    jmp chat_append
chat_model:
    lea rsi,[tool_model]
    jmp chat_append
chat_hardware:
    lea rsi,[tool_no3080]
    cmp byte [desk_3080],0
    je chat_append
    lea rsi,[tool_idle3080]
    cmp byte [desk_on_3080],0
    je chat_append
    lea rsi,[tool_gop3080]
    jmp chat_append

%include "x570e/files.inc"
%include "x570e/save.inc"
%include "x570e/environment.inc"
%include "x570e/peripherals.inc"
%include "x570e/ethernet.inc"
%include "x570e/network.inc"

; Confirmation is a local keystroke. Never pump inbound model requests inside
; an active tool. Require a single printable target and show it in full.
tool_confirm:
    push rbx
    mov rbx,rsi
    cmp byte [rbx],0
    je .no
.scan:
    lodsb
    test al,al
    jz .show
    cmp al,32
    jb .no
    cmp al,126
    jbe .scan
    jmp .no
.show:
    call wm_chat_puts
    mov rdi,rbx
    call wm_chat_puts
    lea rdi,[tool_ask]
    call wm_chat_puts
    ; Force a GOP present, then discard stale input queued during generation.
    mov qword [hud_deadline],0
    call hud_present
.drain:
    call try_read_key_dual
    test eax,eax
    jnz .drain
.wait:
    mov edi,M3_WD_SERVE
    call m3_wd
    mov edi,20
    call stall_ms
    call try_read_key_dual
    test eax,eax
    jz .wait
    or al,32
    cmp al,'y'
    sete al
    movzx eax,al
    pop rbx
    ret
.no:
    xor eax,eax
    pop rbx
    ret

%macro tool_case 2
    lea rdi,[ag_tool_name]
    mov esi,[ag_tool_name_len]
    lea rdx,[%1]
    call http_slice_eq
    test eax,eax
    jnz %2
%endmacro
; Local only (ag_out_cb checked in agent_exec_tool). CF=1 handled.
x570e_exec_tool:
    push rbx
    push r12
    push r13
    mov r12,rdi
    tool_case tool_dev,.devices
    tool_case tool_list,.list
    tool_case tool_read,.read
    tool_case tool_save,.save
    tool_case tool_http,.fetch
    clc
    jmp .out
.devices:
    lea rax,[tool_inventory]
    mov [tool_end],rax
    call files_volumes
    call env_report
    call .append
    call peripheral_report
    call .append
    call env_devices
    call .append
    call wm_ethernet_init
    call .append
    lea rdi,[files_text]
    call .append
%ifdef X570E_TRACE
    call x570e_log_inventory
%endif
    mov eax,1
    lea rsi,[tool_inventory]
    jmp .result
.append:
    mov rsi,rdi
    mov rdi,[tool_end]
    lea rdx,[tool_inventory+8190]
    cmp rdi,rdx
    jae .full
    call chat_append.more
    mov byte [rdi],10
    inc rdi
    mov byte [rdi],0
    mov [tool_end],rdi
.full:
    ret
.list:
    cmp dword [ag_arg_val_len],254
    jae .invalid
    lea rdi,[ag_arg_val]
    call files_list
%ifdef X570E_TRACE
    cmp byte [files_ok],1
    jne .file
    lea rdi,[os_log_list_bytes]         ; size of the bounded listing text
    call wm_trace_value
%endif
    jmp .file
.read:
    cmp dword [ag_arg_val_len],254
    jae .invalid
    lea rdi,[tool_read_q]
    lea rsi,[ag_arg_val]
    call tool_confirm
    test eax,eax
    jz .cancel
    lea rdi,[ag_arg_val]
    call files_read
%ifdef X570E_TRACE
    cmp byte [files_ok],1
    jne .file
    mov rax,[files_size]                ; raw bytes before CRLF conversion
    mov ecx,FILES_CAP
    cmp rax,rcx
    cmova rax,rcx
    lea rdi,[os_log_read_bytes]
    call wm_trace_value
%endif
.file:
    lea rsi,[files_text]
    movzx eax,byte [files_ok]
    jmp .result
.save:
    cmp dword [ag_arg_name_len],62
    jae .invalid
    cmp dword [ag_arg_code_len],16383
    jae .invalid
    lea rdi,[tool_save_q]
    lea rsi,[ag_arg_name]
    call tool_confirm
    test eax,eax
    jz .cancel
    lea rdi,[ag_arg_name]
    lea rsi,[ag_arg_code]
    call save_text
%ifdef X570E_TRACE
    test eax,eax
    jz .save_done
    mov rax,[save_bytes]
    lea rdi,[os_log_save_bytes]
    call wm_trace_value
    mov eax,1
.save_done:
%endif
    lea rsi,[save_result]
    jmp .result
.fetch:
    cmp dword [ag_arg_val_len],254
    jae .invalid
    call wm_ethernet_init
    mov rsi,rdi
    test eax,eax
    jz .result
    lea rdi,[tool_http_q]
    lea rsi,[ag_arg_val]
    call tool_confirm
    test eax,eax
    jz .cancel
    lea rdi,[ag_arg_val]
    call web_fetch
    lea rsi,[web_result]
    jmp .result
.cancel:
    lea rsi,[tool_cancel]
    xor eax,eax
    jmp .result
.invalid:
    lea rsi,[tool_invalid]
    xor eax,eax
.result:
    mov ebx,eax
    mov r13,rsi
    mov edi,eax
    test eax,eax
    jz .log
    xor esi,esi
.log:
    call ag_log_tool_ui
    mov rdi,r12
    lea rsi,[tool_ok]
    test ebx,ebx
    jnz .prefix
    lea rsi,[k_ar_ok_false]
.prefix:
    call http_buf_puts
    mov rsi,r13
    xor edx,edx
.len:
    cmp byte [rsi+rdx],0
    je .escape
    inc edx
    jmp .len
.escape:
    ; Stay below the upstream agent response cap even on pathological input.
    call json_escape_append
    lea rsi,[k_ar_close_q]
    call http_buf_puts
    stc
.out:
    pop r13
    pop r12
    pop rbx
    ret

%macro X570E_TOOLS_DATA 0
    FILES_DATA
    SAVE_DATA
    ENV_DATA
    PERIPHERAL_DATA
    DNS_DATA
    WEB_DATA
    ETHERNET_DATA
    WM_NETWORK_DATA
chat_lf: db 10,0
chat_engine: db 'Inference on RTX PRO 5000 Blackwell 48 GB',10,0
tool_model: db X570E_MODEL_NAME,0
tool_effort: db 'off',0,0,0,0,0,'low',0,0,0,0,0,'high',0,0,0,0,'xhigh',0
tool_gop3080: db 'RTX 3080 drives display.',0
tool_idle3080: db 'RTX 3080 detected, active display unconfirmed.',0
tool_no3080: db 'RTX 3080 not detected.',0
tool_dev: db 'devices',0
tool_list: db 'usb_list',0
tool_read: db 'usb_read',0
tool_save: db 'usb_save',0
tool_http: db 'http_get',0
tool_ok: db '{"ok":true,"text":"',0
tool_cancel: db 'Action declined.',0
tool_invalid: db 'Argument too long.',0
tool_read_q: db 10,'Read text into model context from ',0
tool_save_q: db 10,'Create a new file on boot USB named ',0
tool_http_q: db 10,'Send unencrypted HTTP GET to ',0
tool_ask: db 10,'Y to allow, any other key to cancel.',10,0
%endmacro

%macro X570E_TOOLS_BSS 0
    FILES_BSS
    SAVE_BSS
    ENV_BSS
    PERIPHERAL_BSS
    DNS_BSS
    WEB_BSS
    ETHERNET_BSS
wm_lan: resb 1
chat_temp: resb CHAT_TEMP
chat_decimal: resb 22
tool_inventory: resb 8192
tool_end: resq 1
%endmacro
