; Run the original split-pane OS in the GB20x EFI host. The M5 engine
; supplies llm_ops_table and q35_hud_metrics before entering x570e_os_run.
; Boot Services stay live. Only the console, timing and hardware differ
; from the post-ExitBootServices GA10x loader.
%ifdef X570E_STREAM
%define WM_CTX_LABEL '256K'
%else
%define WM_CTX_LABEL '64K'
%endif
%include "x570e/display.inc"
%include "x570e/hud.inc"
%include "ui/tui_hud.inc"
%include "os/chat_families.inc"
%include "os/tiny_c.inc"
%include "os/app_fs.inc"

; BMB's unqualified emit writes to the diagnostic log. Keep all chat and
; application output on the GOP canvas, including the scrollback replay.
%define emit wm_emit
%include "console.inc"
%include "os/wm_split.inc"
%undef emit
%define net_print_status wm_net_status
%include "os/agent_harness.inc"
%undef net_print_status

emit_serial_only:
    ret

; The OS runs inside the engine's existing fault guard. Power actions
; return through BMB so that the GSP and network can be stopped first.
x570e_os_run:
    push rbp
    push rbx
    push r12
    push r13
    push r14
    push r15
    mov [wm_saved_rsp],rsp
    mov byte [wm_requested_exit],0
    cmp qword [con_in],0
    je wm_os_failed
    mov dword [eh_wd_code],M3_WD_SERVE
    mov edi,M3_WD_SERVE
    call m3_wd
    call hud_init
    test eax,eax
    jz wm_os_failed
    call wm_trace_resources
    call wm_ethernet_init
    call os_main_run
    ; /shell and /exit both return to the firmware host.
wm_exit:
    mov byte [wm_requested_exit],3
    jmp wm_os_done
reboot:
    mov byte [wm_requested_exit],1
    jmp wm_os_done
poweroff:
    mov byte [wm_requested_exit],2
wm_os_done:
    lea rdi,[wm_trace_exit]
    call trace_puts
    mov eax,1
    jmp wm_os_leave
wm_os_failed:
    lea rdi,[wm_trace_failed]
    call trace_puts
    xor eax,eax
wm_os_leave:
    mov rsp,[wm_saved_rsp]
    mov byte [tui_active],0
    mov byte [draw_enabled],0
    pop r15
    pop r14
    pop r13
    pop r12
    pop rbx
    pop rbp
    ret

; These fields are set by the live HAL, including its actual VRAM carveout.
; Avoid all user input and model output in the on-disk trace.
wm_trace_resources:
    lea rdi,[wm_trace_display]
    cmp byte [desk_on_3080],1
    jne .gop
    lea rdi,[wm_trace_3080]
.gop:
    call trace_puts
    lea rdi,[wm_trace_context]
    mov rax,[q35_hud_metrics+HM_CTX_MAX]
    call wm_trace_value
    lea rdi,[wm_trace_kv]
    mov rax,[q35_hud_metrics+HM_KV_MB]
    call wm_trace_value
    lea rdi,[wm_trace_weights]
    mov rax,[q35_hud_metrics+HM_WTS_MB]
    call wm_trace_value
    lea rdi,[wm_trace_pool]
    mov rax,[eh_vram_limit]
    sub rax,[eh_vram_base]
    shr rax,20
    call wm_trace_value
    lea rdi,[wm_trace_used]
    mov rax,[eh_vram_va_cur]
    mov rcx,EH_VRAM_VA
    sub rax,rcx
    sub rax,[eh_vram_base]
    shr rax,20
wm_trace_value:
    call trace_puts
    lea rdi,[chat_temp]
    call chat_uint
    lea rdi,[chat_temp]
    call trace_puts
    lea rdi,[chat_lf]
    jmp trace_puts

; Called while waiting for input. Never dispatch HTTP from wm_bg_pump
; (already inside inference) or recursively enter a second model turn.
read_key_dual:
.wait:
    call net_now_ms
    mov rcx,rax
    sub rax,[wm_last_wd]
    cmp rax,1000
    jb .poll
    mov [wm_last_wd],rcx
    mov edi,M3_WD_SERVE
    call m3_wd
.poll:
    ; Keep the SNP receive ring drained and answer ARP even during a long
    ; pause in chat. net_poll gates the TCP server and HTTP on wm_lan.
    call net_poll
    call wm_idle_tick
    call try_read_key_dual
    test eax,eax
    jnz .done
    mov edi,10
    call stall_ms
    jmp .wait
.done:
    ret

; Nonblocking UEFI Simple Text Input -> original WM virtual keycodes.
; Filter non-ASCII so Unicode characters cannot masquerade as hotkeys.
try_read_key_dual:
    call hud_present
    mov rdi,[con_in]
    lea rsi,[key]
    mov rax,[rdi+CON_IN_READ_KEY]
    call efi_call
    test rax,rax
    jz .key
    cmp eax,6                           ; EFI_NOT_READY
    jne wm_os_failed
.none:
    xor eax,eax
    ret
.key:
    movzx eax,word [key]
    test eax,eax
    jnz .scan
    movzx eax,word [key+2]
    cmp eax,127
    ja .none
    ret
.scan:
    cmp eax,SCAN_ESC
    je .esc
    cmp eax,4                           ; Up, Down, Right, Left
    jbe .arrow
    sub eax,11                          ; F1, F2, F3
    cmp eax,2
    ja .none
    add eax,KEY_F1
    ret
.arrow:
    cmp eax,2
    jbe .ordered
    mov edx,7                           ; EFI 3/4 -> WM 4/3
    sub edx,eax
    mov eax,edx
.ordered:
    add eax,KEY_UP-1
    ret
.esc:
    mov eax,KEY_ESC
    ret

%macro X570E_OS_TABLES 0
    TC_TABLES
%endmacro

%macro X570E_OS_DATA 0
wm_trace_3080: db 'llm.asm OS: RTX 3080 drives display.',10,0
wm_trace_display: db 'llm.asm OS: GOP active, RTX 3080 ownership unconfirmed.',10,0
wm_trace_context: db 'M5 context tokens ',0
wm_trace_kv: db 'M5 KV MiB ',0
wm_trace_weights: db 'M5 weights MiB ',0
wm_trace_pool: db 'M5 allocatable VRAM MiB ',0
wm_trace_used: db 'M5 allocated VRAM MiB ',0
wm_trace_failed: db 'Desktop failed: GOP or keyboard unavailable.',10,0
wm_trace_exit: db 'llm.asm desktop exit requested.',10,0
wm_trace_ready: db 'llm.asm WM ready after startup turn.',10,0
wm_trace_tokens: db 'Local turn generated tokens ',0
    DISPLAY_DATA
    HUD_DATA
    OS_LOG_DATA
    %include "gpu_strings.inc"
font:
    %include "font8x8.inc"
chat_font_tab: db 1,1,8,10, 1,2,8,18, 2,2,16,18

; data.inc's HUD legend, adapted to this engine and UEFI host. The theme,
; launcher, starter C app, agent prompt and controls come from os_data.inc.
k_tui_brand:   db 'llm.asm',0
k_st_online:   db 'GPU ONLINE',0
k_st_prefill:  db 'PREFILLING',0
k_st_decode:   db 'INFERRING ',0
k_hud_c1:      db ' GPU 0 :: ', GPU_CARD, ' ', GPU_CHIP, ' ',0
k_hud_c2:      db ' COMPUTE SUBMISSIONS ',0
k_hud_c3:      db ' GDDR7 :: ENGINE VRAM ',0
k_hud_c4:      db ' INFERENCE & CONTEXT ',0
k_hud_c5:      db ' RING-0 RUNTIME ',0
k_hud_pcie:    db 'PCIe : Gen',0
k_hud_x:       db ' x',0
k_hud_arch:    db 'ARCH : ', GPU_ARCH, ' ', GPU_SM, ' | GSP R610',0
k_hud_pstat:   db 'PSTAT: P',0
k_hud_boost:   db '(BOOST 2X)',0
k_hud_temp:    db 'TEMP : ',0
k_hud_degc:    db 'C',0
k_hud_95c:     db '95C',0
k_hud_core:    db 'CORE ',0
k_hud_pct:     db '%',0
k_ax_100:      db '100',0
k_ax_50:       db ' 50',0
k_ax_0:        db '  0',0
k_ax_250:      db '250',0
k_ax_125:      db '125',0
k_hud_gr_idle: db 'GR: IDLE     |  ', GPU_COMPUTE, ' ', GPU_SM, ' SASS  ',0
k_hud_gr_busy: db 'GR: ACTIVE   |  QMD TENSOR GRAPH  ',0
k_hud_vram:    db 'VRAM ',0
k_hud_used:    db 'USED : ',0
k_hud_slash:   db '/ ',0
k_hud_mib:     db 'MiB',0
k_hud_free:    db 'FREE : ',0
k_hud_huge:    db 'MiB (2M HUGE PAGES)',0
k_leg_wts:     db 'WEIGHTS',0
k_leg_kv:      db 'KV ', WM_CTX_LABEL,0
k_leg_imma:    db 'IMMA+ACT',0
k_hud_tps:     db 'tok/s',0
k_hud_peak:    db 'PEAK ',0
k_hud_ctx:     db 'CTX  ',0
k_hud_toks:    db 'TOKS : ',0
k_hud_fp16:    db '(FP16 KV)',0
k_hud_gen:     db 'GEN  : ',0
k_hud_turns:   db 'tok  | TURNS:',0
k_hud_host:    db 'HOST : x86-64 Ring0 (ZERO OS)',0
k_hud_uptm:    db 'UPTM : ',0
k_hud_64k:     db '| ', WM_CTX_LABEL,' NATIVE',0
k_hud_kvarch:  db 'KV   : FP16 + DeltaNet',0
k_hud_io:      db 'I/O  : 1280x800 WM + UEFI keyboard',0
k_io_no_port:  db '","port":null,"apps":[',0
k_web_offline: db 'Use /lan on to enable LAN access.',0
    %include "os/os_data.inc"
%endmacro

%macro X570E_OS_BSS 0
    DISPLAY_BSS
    HUD_BSS
    reserve_align 8
wm_saved_rsp:      resq 1
wm_last_wd:        resq 1
fb:                resq 1
width:             resd 1
height:            resd 1
stride:            resd 1
cursor_x:          resd 1
cursor_y:          resd 1
background:        resd 1
scroll_top:        resd 1
font_scale:        resb 1
chat_font:         resb 1
draw_enabled:      resb 1
wm_requested_exit: resb 1
    reserve_align 8
    %include "state.inc"
%endmacro
