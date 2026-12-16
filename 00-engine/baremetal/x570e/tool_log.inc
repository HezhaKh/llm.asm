; X570-E original OS only. Never forward model or application strings to
; PRO5000.LOG. The argument and error details stay in the on-screen UI.
; Same inputs as ag_log_tool_ui. Preserve EDI, RSI and nonvolatile registers.
x570e_log_tool:
%ifdef X570E_TRACE
    push rdi
    push rsi
    push rbx
    push r12
    push r14

    ; Parse failure and step limit can leave the previous tool name in RAM.
    ; Identify these by constant address, never by reading the error text.
    lea r12,[k_os_tc_parse]
    lea rbx,[os_log_parse]
    lea rax,[k_os_tc_bad_err]
    cmp rsi,rax
    je .write
    lea rbx,[os_log_short]
    lea rax,[k_os_tc_trunc_err]
    cmp rsi,rax
    je .write
    lea rbx,[os_log_limit]
    lea rax,[k_ar_step_limit]
    cmp rsi,rax
    je .write

    lea rbx,[os_log_fail]
    lea rax,[os_log_ok]
    cmp edi,1
    cmove rbx,rax
    lea rax,[os_log_reload]
    cmp edi,2
    cmove rbx,rax
    lea rdi,[ag_tool_name]
    mov esi,[ag_tool_name_len]
    lea rdx,[os_log_names]
.match:
    call http_slice_eq
    mov r12,rdx                         ; always a static string
    test eax,eax
    jnz .write
.skip:
    inc rdx
    cmp byte [rdx-1],0
    jne .skip
    cmp byte [rdx],0
    jne .match
    lea r12,[os_log_unknown]
.write:
    sub rsp,96
    mov rdi,rsp
    lea r14,[rsp+94]
    call net_now_ms
    call http_buf_u64
    lea rsi,[os_log_http]
    lea rax,[agent_tui_out_cb]
    cmp [ag_out_cb],rax
    lea rax,[os_log_local]
    cmove rsi,rax
    call http_buf_puts
    mov rsi,r12
    call http_buf_puts
    mov rsi,rbx
    call http_buf_puts
    mov word [rdi],10                   ; LF, then NUL
    mov rdi,rsp
    call trace_puts
    add rsp,96
    pop r14
    pop r12
    pop rbx
    pop rsi
    pop rdi
%endif
    ret

%ifdef X570E_TRACE
; Probe outcomes are independent of the overall tool dispatch status.
; Use the rows actually retrieved, never the untrusted firmware count,
; as the displayed number. No identifiers, paths or device strings.
x570e_log_inventory:
    push r14
    sub rsp,192
    mov rdi,rsp
    lea r14,[rsp+190]
    lea rsi,[os_log_pci_count]
    call http_buf_puts
    mov eax,[env_rows]
    mov rcx,[env_count]
    mov dl,[env_scan_ok]
    call .field
    lea rsi,[os_log_usb_count]
    call http_buf_puts
    mov eax,[peripheral_rows]
    mov rcx,[peripheral_count]
    mov dl,[peripheral_scan_ok]
    call .field
    lea rsi,[os_log_sfs_count]
    call http_buf_puts
    movzx eax,byte [files_boot_seen]
    add eax,[files_nusb]
    add eax,[files_ndisk]
    mov rcx,[files_count]
    mov dl,[files_scan_ok]
    call .field
    mov word [rdi],10                   ; LF, then NUL
    mov rdi,rsp
    call trace_puts
    add rsp,192
    pop r14
    ret
.field:
    ; Failed enumeration or no usable rows among reported handles.
    lea r8,[os_log_unavailable]
    test dl,dl
    jz .append
    test rcx,rcx
    jz .empty
    test eax,eax
    jz .append
    ; Skipped, duplicate, unreadable or capped handles.
    lea r8,[os_log_partial]
    cmp rax,rcx
    jne .append
    lea r8,[os_log_ok]
    jmp .append
.empty:
    lea r8,[os_log_none]
.append:
    call http_buf_u64
    mov rsi,r8
    jmp http_buf_puts
%endif

%macro OS_LOG_DATA 0
x570e_os_exit: db '/exit',0
x570e_os_null: db 'null',0
%ifdef X570E_TRACE
os_log_names:
    db 'inspect_os',0,'set_theme',0,'app_list',0,'app_read',0
    db 'app_write',0,'app_run',0,'read_web_ui',0,'patch_web_ui',0
    db 'devices',0,'usb_list',0,'usb_read',0,'usb_save',0,'http_get',0,0
os_log_unknown: db 'unknown',0
os_log_http:    db ' ms HTTP tool ',0
os_log_local:   db ' ms local tool ',0
os_log_ok:      db ' ok',0
os_log_reload:  db ' ok reload',0
os_log_fail:    db ' failed',0
os_log_parse:   db ' failed parse',0
os_log_short:   db ' failed truncated',0
os_log_limit:   db ' failed step-limit',0
os_log_pci_count: db 'Inventory PCI rows=',0
os_log_usb_count: db ' USB interfaces=',0
os_log_sfs_count: db ' SFS volumes=',0
os_log_none: db ' none',0
os_log_partial: db ' partial',0
os_log_unavailable: db ' unavailable',0
os_log_list_bytes: db 'usb_list result bytes ',0
os_log_read_bytes: db 'usb_read bytes read ',0
os_log_save_bytes: db 'usb_save bytes written ',0
%endif
%endmacro
