; The upstream WM always draws a 1280x800 BGRx canvas in normal RAM.
; Preserve the active GOP mode. Letterbox at integer scale on larger
; monitors and fit smaller firmware modes without cropping either pane.
%define HUD_WM_W 1280
%define HUD_WM_H 800
%define gpu_pci_id cfg_id

hud_init:
    mov byte [draw_enabled],0
    call desk_find_display
    test eax,eax
    jz .ret
    mov eax,[desk_w]
    xor edx,edx
    mov ecx,HUD_WM_W
    div ecx
    mov r8d,eax
    mov eax,[desk_h]
    xor edx,edx
    mov ecx,HUD_WM_H
    div ecx
    cmp eax,r8d
    cmova eax,r8d
    test eax,eax
    jz .small
    imul r8d,eax,HUD_WM_W
    imul r9d,eax,HUD_WM_H
    jmp .center
.small:
    imul eax,[desk_h],8
    xor edx,edx
    mov ecx,5
    div ecx
    cmp eax,[desk_w]
    cmova eax,[desk_w]
    mov r8d,eax
    lea r9d,[rax+rax*4]
    shr r9d,3
.center:
    mov [hud_out_w],r8d
    mov [hud_out_h],r9d
    mov eax,[desk_h]
    sub eax,r9d
    shr eax,1
    imul eax,[desk_pitch]
    mov ecx,[desk_w]
    sub ecx,r8d
    shr ecx,1
    lea rax,[rax+rcx*4]
    add rax,[desk_fb]
    mov [hud_dst],rax
    ; Precompute source indices. desk_find_display validated
    ; both dimensions and a pitch of at most 16384 pixels.
    lea r10,[hud_xmap]
    mov r11d,HUD_WM_W
    call .map
    lea r10,[hud_ymap]
    mov r11d,HUD_WM_H
    mov r8d,r9d
    call .map
    mov r10,[desk_fb]
    mov edx,[desk_h]
    mov r11d,[desk_pitch]
    xor eax,eax
.clear:
    mov rdi,r10
    mov ecx,[desk_w]
    rep stosd
    add r10,r11
    dec edx
    jnz .clear
    lea rdi,[hud_canvas]
    mov [fb],rdi
    mov ecx,HUD_WM_W*HUD_WM_H        ; canvas and previous frame, qwords
    rep stosq
    mov dword [width],HUD_WM_W
    mov dword [height],HUD_WM_H
    mov dword [stride],HUD_WM_W
    mov qword [hud_deadline],0
    mov byte [draw_enabled],1
    mov eax,1
.ret:
    ret

.map:
    xor ecx,ecx
.index:
    mov eax,ecx
    cmp r8d,r11d
    jb .down
    imul eax,r11d
    xor edx,edx
    div r8d
    shl eax,8
    jmp .record
.down:
    ; 24.8 fixed point, pixel centers. Shrinking always leaves both
    ; interpolation taps inside the source even at the final pixel.
    lea eax,[rcx*2+1]
    imul eax,r11d
    shl eax,7
    xor edx,edx
    div r8d
    sub eax,128
.record:
    mov [r10+rcx*4],eax
    inc ecx
    cmp ecx,r8d
    jb .index
    ret

; Only write changed rows, never read GPU memory. Preserve all GPRs,
; including the key code when called during the WM keyboard poll.
hud_present:
    cmp byte [draw_enabled],0
    je .ret
    push rax
    call net_now_ms
    cmp rax,[hud_deadline]
    jb .early
    add rax,32
    mov [hud_deadline],rax
    push rbx
    push rcx
    push rdx
    push rdi
    push rsi
    push r8
    push r9
    push r10
    push r11
    push r12
    push r13
    push r14
    lea r8,[hud_canvas]
    lea r9,[hud_previous]
    lea r14,[hud_dirty]
    xor ebx,ebx
.compare:
    mov rsi,r8
    mov rdi,r9
    mov ecx,HUD_WM_W/2
    repe cmpsq
    setne byte [r14+rbx]
    je .unchanged
    mov rsi,r8
    mov rdi,r9
    mov ecx,HUD_WM_W/2
    rep movsq
.unchanged:
    add r8,HUD_WM_W*4
    add r9,HUD_WM_W*4
    inc ebx
    cmp ebx,HUD_WM_H
    jb .compare
    lea r9,[hud_ymap]
    lea r10,[hud_xmap]
    mov r11,[hud_dst]
    mov r12d,[desk_pitch]
    mov r13d,[hud_out_w]
    xor ebx,ebx
.row:
    mov eax,[r9+rbx*4]
    movzx edx,al
    shr eax,8
    lea r8,[hud_canvas]
    imul ecx,eax,HUD_WM_W*4
    add r8,rcx
    mov rdi,r11
    cmp r13d,HUD_WM_W
    jb .shrink
    cmp byte [r14+rax],0
    je .advance
    cmp byte [desk_rgb],0
    jne .scale
    cmp r13d,HUD_WM_W
    jne .scale
    mov rsi,r8
    mov ecx,HUD_WM_W/2
    rep movsq
    jmp .advance
.scale:
    xor ecx,ecx
.pixel:
    mov eax,[r10+rcx*4]
    shr eax,8
    mov eax,[r8+rax*4]
    jmp .native
.shrink:
    cmp word [r14+rax],0             ; both contributing rows unchanged
    je .advance
    pxor xmm5,xmm5
    movd xmm4,edx
    pshuflw xmm4,xmm4,0
    punpcklqdq xmm4,xmm4
    xor ecx,ecx
.filter:
    ; Blend the two rows, then adjacent pixels. Retain narrow strokes
    ; of the original 8x8 font on 800x600 and 1024x768 firmware modes.
    mov eax,[r10+rcx*4]
    movzx edx,al
    movd xmm3,edx
    pshuflw xmm3,xmm3,0
    shr eax,8
    movq xmm0,[r8+rax*4]
    movq xmm1,[r8+rax*4+HUD_WM_W*4]
    punpcklbw xmm0,xmm5
    punpcklbw xmm1,xmm5
    psubw xmm1,xmm0
    pmullw xmm1,xmm4
    psllw xmm0,8
    paddw xmm0,xmm1
    psrlw xmm0,8
    pshufd xmm1,xmm0,0xee
    psubw xmm1,xmm0
    pmullw xmm1,xmm3
    psllw xmm0,8
    paddw xmm0,xmm1
    psrlw xmm0,8
    packuswb xmm0,xmm0
    movd eax,xmm0
.native:
    cmp byte [desk_rgb],0
    je .store
    bswap eax
    shr eax,8
.store:
    stosd
    inc ecx
    cmp ecx,r13d
    jae .advance
    cmp r13d,HUD_WM_W
    jb .filter
    jmp .pixel
.advance:
    add r11,r12
    inc ebx
    cmp ebx,[hud_out_h]
    jb .row
    sfence
    pop r14
    pop r13
    pop r12
    pop r11
    pop r10
    pop r9
    pop r8
    pop rsi
    pop rdi
    pop rdx
    pop rcx
    pop rbx
.early:
    pop rax
.ret:
    ret

; The WM's restore hook is only needed for GA10x single-card scanout.
gpu_restore_bar1_fb:
    ret

; PM-compatible 3,579,545 Hz ticks from the loader's calibrated TSC.
; Preserve all other GPRs. The upstream agent uses 24-bit deltas.
hud_clock:
    push rcx
    push rdx
    rdtsc
    shl rdx,32
    or rax,rdx
    sub rax,[net_tsc_base]
    mov ecx,3579545
    mul rcx
    imul rcx,[net_tsc_per_ms],1000
    test rcx,rcx
    jz .unavailable
    div rcx
    jmp .done
.unavailable:
    xor eax,eax
.done:
    pop rdx
    pop rcx
    ret

tui_probe_hw_info:
    push rbx
    push r12
    lea rax,[hud_name]
    mov [gpu_name_ptr],rax
    lea rax,[hud_arch]
    mov [gpu_arch_ptr],rax
    mov dword [hud_temp_c],-1
    mov dword [hud_pcie_gen],0
    ; Read negotiated Link Status, not the adapter's maximum capability.
    cmp qword [pci_io],0
    je .done
    mov edx,0x34
    call cfg_read32
    mov r12d,48
.cap:
    and eax,0xfc
    cmp eax,0x40
    jb .done
    cmp eax,0xec
    ja .done
    mov ebx,eax
    mov edx,eax
    call cfg_read32
    cmp al,0x10
    je .link
    shr eax,8
    dec r12d
    jnz .cap
    jmp .done
.link:
    lea edx,[ebx+0x10]
    call cfg_read32
    cmp eax,-1
    je .done
    shr eax,16
    mov edx,eax
    shr edx,4
    and edx,63
    jz .done
    and eax,15
    mov [hud_pcie_gen],eax
    mov [hud_pcie_width],edx
.done:
    call net_now_ms
    mov [hud_sample_ms],rax
    mov rax,[eh_seq]
    mov [hud_submits],rax
    call hud_clock
    mov [hud_started],rax
    pop r12
    pop rbx
    jmp hud_memory

; The engine maps [base,limit) at EH_VRAM_VA + physical offset.
; Report allocatable VRAM, excluding GSP, page tables and reserved memory.
hud_memory:
    mov rax,[eh_vram_limit]
    mov [m2_vram_limit],rax
    sub rax,[eh_vram_base]
    mov [m1_usable_fb],rax
    mov rax,[eh_vram_va_cur]
    mov rdx,EH_VRAM_VA
    sub rax,rdx
    mov [m2_vram_cur],rax
    ret

tui_tick_uptime:
    call hud_clock
    sub rax,[hud_started]
    mov [hud_uptime_ticks],rax
    jmp hud_memory

; Observable compute-channel submissions per second. The chart uses
; the maximum of the last 40 samples, never a guessed hardware limit.
tui_push_gpu_sample:
    call net_now_ms
    mov rcx,rax
    sub rcx,[hud_sample_ms]
    cmp rcx,250
    jb .ret
    mov [hud_sample_ms],rax
    mov rax,[eh_seq]
    mov rdx,[hud_submits]
    mov [hud_submits],rax
    sub rax,rdx
    imul rax,1000
    xor edx,edx
    div rcx
    lea rdi,[hud_rates]
    lea rsi,[rdi+4]
    mov ecx,39
    rep movsd
    stosd
    lea rsi,[hud_rates]
    xor ecx,ecx
    mov edi,40
.max:
    lodsd
    cmp eax,ecx
    cmova ecx,eax
    dec edi
    jnz .max
    mov [hud_peak],ecx
    test ecx,ecx
    jnz .scale
    inc ecx
.scale:
    lea rsi,[hud_rates]
    lea rdi,[hud_gpu_hist]
    mov r8d,40
.sample:
    lodsd
    imul rax,100
    xor edx,edx
    div rcx
    stosb
    dec r8d
    jnz .sample
.ret:
    ret

%macro hud_text 4
    mov edi,%1
    mov esi,%2
    lea rdx,[%3]
    mov ecx,[os_theme+%4]
    mov r8d,[os_theme+TH_BG_PANEL]
    call fb_text1x
%endmacro

%macro hud_rate 3
    hud_text %1,221,%2,TH_MUTED
    lea rdi,[hud_str_buf]
    mov esi,[%3]
    mov edx,10
    mov cl,' '
    call tui_fmt_u64
    hud_text %1+88,221,hud_str_buf,TH_TEXT
%endmacro

%macro HUD_FIELDS 0
    cmp byte [desk_on_3080],1
    jne %%generic
    hud_text HUD_IN_X,146,hud_ampere,TH_ACCENT
    jmp %%sensors
%%generic:
    hud_text HUD_IN_X,146,hud_generic,TH_ACCENT
%%sensors:
    hud_text HUD_IN_X,168,hud_no_sensors,TH_MUTED
    hud_rate HUD_IN_X,hud_current,hud_rates+39*4
    hud_rate 1050,hud_high,hud_peak
%endmacro

%macro HUD_DATA 0
hud_name: db ' NVIDIA RTX PRO 5000 Blackwell ',0
hud_arch: db 'ARCH : GB202 SM120  |  GSP R610',0
hud_top_label: db 'PRO 5000',0
hud_no_link: db 'PCIe : N/A',0
hud_no_sensors: db 'P-state and temperature unavailable',0
hud_ampere: db 'Display: RTX 3080 (UEFI GOP)',0
hud_generic: db 'Display: UEFI GOP',0
hud_current: db 'Current /s',0
hud_high: db 'Peak /s',0
hud_graph_scale: db 'Rate as % of peak over the last 40 samples',0
hud_net_bracket: db ' [',0
%endmacro

%macro HUD_BSS 0
reserve_align 8
gpu_name_ptr: resq 1
gpu_arch_ptr: resq 1
m1_usable_fb: resq 1
m2_vram_cur: resq 1
m2_vram_limit: resq 1
hud_started: resq 1
hud_sample_ms: resq 1
hud_submits: resq 1
hud_rates: resd 40
hud_peak: resd 1
hud_out_w: resd 1
hud_out_h: resd 1
reserve_align 8
hud_deadline: resq 1
hud_dst: resq 1
hud_xmap: resd 16384
hud_ymap: resd 16384
hud_dirty: resb HUD_WM_H
reserve_align 64
hud_canvas: resd HUD_WM_W*HUD_WM_H
hud_previous: resd HUD_WM_W*HUD_WM_H
%endmacro
