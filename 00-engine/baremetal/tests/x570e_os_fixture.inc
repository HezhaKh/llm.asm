; QEMU-only BMB entry. UEFI, the framebuffer, keyboard, apps, conversation
; loop, tool parser, dispatch and file operations are production code. The
; token HAL instead returns one scripted piece per step and an end token.
; ISA debug ports appear only in the temporary test image.
probe_desktop:
    ; Supply the firmware bindings normally set by bm_engine_fetch.
    mov rax,[image_handle]
    mov [net_snp_image],rax
    mov rax,[bs]
    mov [net_snp_bs],rax
    call net_calibrate_tsc
    mov rax,[net_tsc_per_ms]
    mov [eh_tsc_ms],rax
    mov dword [cfg_id],0x2bb310de
    mov rax,48 << 30
    mov [m_sum],rax
    mov qword [eh_vram_base],0x10000000
    mov rax,47 << 30
    mov [eh_vram_limit],rax
%ifdef X570E_STREAM
    mov rax,EH_VRAM_VA + 0x10000000 + 44197478400
    mov qword [q35_hud_metrics+HM_CTX_MAX],262144
    mov qword [q35_hud_metrics+HM_KV_MB],5120
    mov qword [q35_hud_metrics+HM_WTS_MB],36892150272 >> 20
%else
    mov rax,EH_VRAM_VA + (22 << 30)
    mov qword [q35_hud_metrics+HM_CTX_MAX],65536
%endif
    mov [eh_vram_va_cur],rax
    lea rax,[probe_replies]
    mov [probe_next],rax
    lea rax,[probe_info]
    mov [llm_ops_table+LLM_OPS_GET_INFO],rax
    lea rax,[probe_encode]
    mov [llm_ops_table+LLM_OPS_ENCODE],rax
    lea rax,[probe_head]
    mov [llm_ops_table+LLM_OPS_GREEDY_HEAD],rax
    lea rax,[probe_piece]
    mov [llm_ops_table+LLM_OPS_DECODE_PIECE],rax
    lea rax,[probe_step]
    mov [llm_ops_table+LLM_OPS_DECODE_STEP],rax
    call x570e_os_run
    cmp eax,1
    jne probe_failed
    cmp byte [wm_requested_exit],3
    jne probe_failed
    cmp byte [agent_effort],AGENT_INITIAL_EFFORT
    jne probe_failed
    mov rax,[probe_next]
    cmp byte [rax],255
    jne probe_failed
    cmp dword [os_theme+TH_ACCENT],0x55ddff
    jne probe_failed
    cmp dword [wm_active_app],0
    jl probe_failed
    call trace_close
    mov eax,16
    out 0xf4,eax
    jmp $
probe_failed:
    mov eax,17
    out 0xf4,eax
    jmp $

probe_info:
    lea rax,[probe_model]
    mov [rdi+LLM_INFO_NAME_PTR],rax
    mov [rdi+LLM_INFO_SHORT_PTR],rax
    lea rax,[probe_arch]
    mov [rdi+LLM_INFO_ARCH_PTR],rax
    mov rax,[q35_hud_metrics+HM_CTX_MAX]
    mov [rdi+LLM_INFO_CTX_MAX],rax
    mov dword [rdi+LLM_INFO_TOK_IM_START],98
    mov dword [rdi+LLM_INFO_TOK_IM_END],99
    mov dword [rdi+LLM_INFO_FAMILY_ID],FAM_QWEN_CHATML
    ret

probe_encode:
    test rcx,rcx
    jz probe_failed
    mov dword [rdx],1
    ; Observe the actual response passed back to the model. The test
    ; asserts its contents independently of the tool trace on FAT.
    lea rax,[agent_tool_resp]
    cmp rdi,rax
    jne .done
    cmp byte [rdi],'{'
    jne .done
    mov al,'#'
    out 0xe9,al
    mov rcx,rsi
    mov rsi,rdi
.byte:
    lodsb
    out 0xe9,al
    loop .byte
    mov al,10
    out 0xe9,al
.done:
    mov eax,1
    ret

probe_head:
    mov rdi,[probe_next]
    mov al,[rdi]
    cmp al,[wm_right_mode]
    jne probe_failed
    cmp byte [wm_focus],WM_FOCUS_CHAT
    jne probe_failed
    mov eax,1
    ret

probe_piece:
    mov rdi,[probe_next]
    cmp byte [rdi+1],0
    je .reply
    mov al,'@'
    out 0xe9,al
    mov al,[rdi+1]
    out 0xe9,al
    mov al,10
    out 0xe9,al
.reply:
    add rdi,2
    call ag_zlen
    mov edx,eax
    lea rcx,[rdi+rax+1]
    mov [probe_next],rcx
    mov rax,rdi
    ret

probe_step:
    ; Pace the simulated stream at 10 Hz. Instantaneous token callbacks
    ; would fill the whole chart with meaningless timing spikes.
    mov edi,100
    call stall_ms
    mov eax,99
    ret

probe_model: db 'Scripted test',0
probe_arch: db 'qwen35moe',0
; Expected pane, optional debug marker, synthetic piece. USB approval
; must arrive from the VM keyboard after the second tool starts.
probe_replies:
    db WM_MODE_HUD,'S','A GPU runs calculations in parallel. Token speeds here are simulated.',0
    db WM_MODE_APPS,0,'<tool_call>{"name":"usb_list","arguments":{"value":"/"}}</tool_call>',0
    ; Also exercise the native Qwen3.5 XML template including line breaks.
    db WM_MODE_APPS,'Y','<tool_call>',10,'<function=usb_read>',10
    db '<parameter=value>',10,'/NOTES.TXT',10,'</parameter>',10,'</function>',10,'</tool_call>',0
    db WM_MODE_APPS,'N','<tool_call>{"name":"usb_save","arguments":{"name":"DENIED.TXT","code":"Never write this."}}</tool_call>',0
    db WM_MODE_APPS,'W','<tool_call>{"name":"usb_save","arguments":{"name":"SAVED.TXT","code":"New document\nLine two.\n"}}</tool_call>',0
    db WM_MODE_APPS,0,'<tool_call>{"name":"devices","arguments":{}}</tool_call>',0
    db WM_MODE_APPS,'U','USB test complete.',0
    db WM_MODE_HUD,0,'<tool_call>{"name":"set_theme","arguments":{"accent":"#55ddff"}}</tool_call>',0
    db WM_MODE_HUD,0,'<tool_call>{"name":"inspect_os","arguments":{}}</tool_call>',0
    db WM_MODE_HUD,'H','Theme test complete.',0
    db WM_MODE_APP,0,'<tool_call>{"name":"app_list","arguments":{}}</tool_call>',0
    db WM_MODE_APP,'A','App test complete.',0
    db 255
