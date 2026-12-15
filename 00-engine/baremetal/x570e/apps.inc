; Single local Tiny C slot. Only an explicit /demo or /run calls app_load.
; A generated answer is source text, never native code. The VM has no file,
; network, firmware or GPU access. Its only output is the clipped app panel.
%define X570E_APPS
%include "os/tiny_c.inc"

%macro APPS_TABLE 0
    TC_TABLES
%endmacro

%define APP_SOURCE_MAX 16384
%define APP_FRAME_MS 100

; Search [rdi,rsi) for three backticks. Return rsi for no match.
app_fence:
    mov rax,rdi
    lea rdx,[rsi-2]
.next:
    cmp rax,rdx
    jae .none
    cmp word [rax],0x6060
    jne .skip
    cmp byte [rax+2],0x60
    je .done
.skip:
    inc rax
    jmp .next
.none:
    mov rax,rsi
.done:
    ret

; app_load(rdi = NUL-terminated last answer, or NULL for the stopwatch).
; Returns eax = 1 on success, 0 with app_error on failure. Compile into a
; staging slot so a typo cannot replace the active code or its live state.
app_load:
    mov byte [app_error],0
    cmp byte [desk_active],1
    jne .no_gop
    test rdi,rdi
    jnz .source
    lea rdi,[app_demo]
.source:
    mov rsi,rdi
    mov ecx,APP_SOURCE_MAX+1
    xor eax,eax
    repne scasb
    jne .too_long
    xchg rdi,rsi
    dec rsi
    call app_fence
    cmp rax,rsi
    je .raw
    ; Accept the first complete plain or C fence only.
    lea rdi,[rax+3]
    cmp rdi,rsi
    jae .bad_fence
    mov al,[rdi]
    or al,32
    cmp al,'c'
    jne .header
    inc rdi
.header:
    cmp rdi,rsi
    jae .bad_fence
    mov al,[rdi]
    inc rdi
    cmp al,10
    je .body
    cmp al,13
    je .header
    cmp al,' '
    je .header
    cmp al,9
    je .header
    jmp .bad_fence
.body:
    call app_fence
    cmp rax,rsi
    je .bad_fence
    mov rsi,rax
.raw:
    sub rsi,rdi
    jz .no_draw
    lea rdx,[app_stage]
    lea rcx,[app_stage+TC_MAX_CODE*8]
    lea r8,[app_stage+TC_MAX_CODE*8+TC_DATA_TOTAL]
    lea r9,[app_error]
    call tiny_c_compile
    test eax,eax
    jz .out
    cmp dword [app_stage+TC_MAX_CODE*8+TC_DATA_TOTAL+TC_META_PC_DRAW],0
    jl .no_draw
    lea rdi,[app_code]
    lea rsi,[app_stage]
    mov ecx,(TC_MAX_CODE*8+TC_DATA_TOTAL+64)/8
    rep movsq
    mov byte [app_running],1
    mov byte [app_paint],0
    mov dword [app_pixels],0
    mov dword [app_bg],0x101723
    call app_clock
    mov [app_epoch],rax
    call app_geometry
    mov ecx,[app_meta+TC_META_PC_INIT]
    xor r9d,r9d
    call app_dispatch
    test eax,eax
    jz .out
    call app_redraw
    movzx eax,byte [app_running]
.out:
    ret
.bad_fence:
    lea rsi,[app_bad_fence]
    jmp app_fail
.too_long:
    lea rsi,[app_too_long]
    jmp app_fail
.no_draw:
    lea rsi,[app_no_draw]
    jmp app_fail
.no_gop:
    lea rsi,[app_no_gop]
    jmp app_fail

app_stop:
    mov byte [app_running],0
    mov byte [app_focus],0
    mov byte [app_paint],0
    ret

; ECX = entry PC, R8D = key when R9D = 1. A missing callback is a no-op.
app_dispatch:
    mov eax,1
    test ecx,ecx
    js .out
    lea rdi,[app_code]
    lea rsi,[app_data]
    lea rdx,[app_meta]
    call tiny_c_exec
    test edx,edx
    jnz .fault
    mov eax,1
    cmp dword [app_pixels],0
    jl .limit
.out:
    ret
.limit:
    lea rsi,[app_overdraw]
    jmp .stop
.fault:
    lea rsi,[tc_vm_err]
.stop:
    call app_stop
app_fail:
    lea rdi,[app_error]
    mov ecx,127
.copy:
    lodsb
    stosb
    test al,al
    jz .end
    loop .copy
    mov byte [rdi],0
.end:
    xor eax,eax
    ret

; The engine HAL has already calibrated the TSC before launching the UI.
%ifndef APPS_TEST_CLOCK
app_clock:
    xor eax,eax
    cmp qword [eh_tsc_ms],0
    je .out
    rdtsc
    shl rdx,32
    or rax,rdx
    xor edx,edx
    div qword [eh_tsc_ms]
.out:
    ret
%endif

app_geometry:
    mov eax,[ds_u]
    imul eax,[ds_side_x]
    add eax,[ds_x0]
    mov [app_x],eax
    imul eax,[ds_u],10
    add eax,[ds_y0]
    mov [app_y],eax
    mov eax,[ds_side_cols]
    imul eax,[ds_u]
    mov [app_w],eax
    mov eax,[ds_rows]
    imul eax,[ds_line]
    mov [app_h],eax
    ret

app_key:
    cmp byte [app_focus],1
    jne .out
    cmp byte [app_running],1
    jne .out
    cmp byte [desk_tab],4
    jne .out
    mov r8d,edi
    mov r9d,1
    mov ecx,[app_meta+TC_META_PC_KEY]
    call app_dispatch
    jmp app_redraw
.out:
    ret

app_pump:
    cmp byte [app_running],1
    jne .out
    cmp byte [desk_tab],4
    jne .out
    call app_clock
    sub rax,[app_last]
    cmp rax,APP_FRAME_MS
    jb .out
    mov ecx,[app_meta+TC_META_PC_TICK]
    xor r9d,r9d
    call app_dispatch
    jmp app_redraw
.out:
    ret

app_redraw:
    cmp byte [app_running],1
    jne .out
    cmp byte [desk_active],1
    jne .out
    cmp byte [desk_tab],4
    jne .out
    call app_geometry
    ; Independently bound rendering work as well as VM instruction count.
    mov eax,[app_w]
    imul eax,[app_h]
    imul eax,3
    mov [app_pixels],eax
    mov byte [app_paint],1
    mov ecx,[app_meta+TC_META_PC_DRAW]
    xor r9d,r9d
    call app_dispatch
    mov byte [app_paint],0
    call app_clock
    mov [app_last],rax
.out:
    ret

; tc_os_call(edi = builtin, rsi = argument vector, edx = count, rcx = VM data).
; The compiler validates arity. Only on_draw may paint, and strings are
; read only within [TC_DATA_GUARD, TC_DATA_TOTAL) in the current VM.
tc_os_call:
    cmp edi,SYS_WIN_W
    je .width
    cmp edi,SYS_WIN_H
    je .height
    cmp edi,SYS_TIME_MS
    je .time
    cmp byte [app_paint],1
    jne .zero
    cmp dword [app_pixels],0
    jl .zero
    cmp edi,SYS_CLEAR
    je .clear
    cmp edi,SYS_RECT
    je .rect
    cmp edi,SYS_BOX
    je .box
    cmp edi,SYS_TEXT
    je .text
    cmp edi,SYS_TEXT2
    je .text
    cmp edi,SYS_NUM
    je .num
    cmp edi,SYS_NUM2
    je .num
.zero:
    xor eax,eax
    ret
.width:
    mov eax,[app_w]
    ret
.height:
    mov eax,[app_h]
    ret
.time:
    call app_clock
    sub rax,[app_epoch]
    ret
.clear:
    mov r8d,[rsi]
    and r8d,0xffffff
    mov [app_bg],r8d
    xor edi,edi
    xor esi,esi
    mov edx,[app_w]
    mov ecx,[app_h]
    jmp app_rect
.text:
    mov rax,[rsi+16]
    cmp rax,TC_DATA_GUARD
    jb .zero
    cmp rax,TC_DATA_TOTAL
    jae .zero
    add rax,rcx
    add rcx,TC_DATA_TOTAL
    jmp app_text
.num:
    sub rsp,32
    mov rax,[rsi+16]
    mov r8,rax
    test rax,rax
    jns .digits
    neg rax
.digits:
    lea rdi,[rsp+32]
    mov ecx,10
.digit:
    xor edx,edx
    div rcx
    add dl,'0'
    dec rdi
    mov [rdi],dl
    test rax,rax
    jnz .digit
    test r8,r8
    jns .show
    dec rdi
    mov byte [rdi],'-'
.show:
    mov rax,rdi
    lea rcx,[rsp+32]
    call app_text
    add rsp,32
    ret
.rect:
    mov edi,[rsi]
    mov edx,[rsi+16]
    mov ecx,[rsi+24]
    mov r8d,[rsi+32]
    mov esi,[rsi+8]
    jmp app_rect
.box:
    ; Draw the border first, then inset the fill if there is room.
    push rsi
    mov edi,[rsi]
    mov edx,[rsi+16]
    mov ecx,[rsi+24]
    mov r8d,[rsi+40]
    mov esi,[rsi+8]
    call app_rect
    pop rsi
    mov edx,[rsi+16]
    cmp edx,2
    jle .zero
    sub edx,2
    mov ecx,[rsi+24]
    cmp ecx,2
    jle .zero
    sub ecx,2
    mov edi,[rsi]
    inc edi
    mov r8d,[rsi+32]
    mov esi,[rsi+8]
    inc esi
    jmp app_rect

; Clip signed 32-bit rectangles without ever computing x+w or y+h.
app_rect:
    test edx,edx
    jle .end
    test ecx,ecx
    jle .end
    test edi,edi
    jns .y
    add edx,edi
    jle .end
    xor edi,edi
.y:
    test esi,esi
    jns .clip
    add ecx,esi
    jle .end
    xor esi,esi
.clip:
    mov eax,[app_w]
    sub eax,edi
    jle .end
    cmp edx,eax
    cmovg edx,eax
    mov eax,[app_h]
    sub eax,esi
    jle .end
    cmp ecx,eax
    cmovg ecx,eax
    mov eax,edx
    imul eax,ecx
    sub [app_pixels],eax
    js .end
    add edi,[app_x]
    add esi,[app_y]
    and r8d,0xffffff
    call ds_rect
.end:
    xor eax,eax
    ret

; RAX points to the first character, RCX to the first inaccessible byte.
; Both label sizes follow the desktop font. Draw only complete glyphs.
app_text:
    mov edi,[rsi]
    mov r8d,[rsi+24]
    and r8d,0xffffff
    mov esi,[rsi+8]
    mov r9d,[app_bg]
    mov edx,[app_h]
    sub edx,[ds_line]
    cmp esi,edx
    ja .done
    add esi,[app_y]
    mov r10d,[app_w]
    sub r10d,[ds_u]
    mov r11d,[ds_u]
    imul r11d,[ds_line]
.next:
    cmp edi,r10d
    ja .done
    cmp rax,rcx
    jae .done
    movzx edx,byte [rax]
    inc rax
    test edx,edx
    jz .done
    cmp edx,32
    jb .replace
    cmp edx,126
    jbe .paint
.replace:
    mov edx,'?'
.paint:
    sub [app_pixels],r11d
    js .done
    add edi,[app_x]
    call ds_glyph
    sub edi,[app_x]
    add edi,[ds_u]
    jmp .next
.done:
    xor eax,eax
    ret

%macro APPS_DATA 0
app_bad_fence: db 'Use a complete C code block or plain Tiny C.',0
app_too_long:  db 'App source exceeds 16 KiB.',0
app_no_draw:   db 'Define void on_draw() to paint the app.',0
app_no_gop:    db 'Apps require the framebuffer desktop.',0
app_overdraw:  db 'App stopped: drawing budget exceeded.',0
app_demo:
    db 'int start, saved, lap, paused;',10
    db 'int elapsed() { if (paused) return saved; return saved + time_ms() - start; }',10
    db 'void on_init() { start=time_ms(); saved=0; lap=0; paused=0; }',10
    db 'void on_key(int k) {',10
    db '  if (k==32) { saved=elapsed(); start=time_ms(); paused=!paused; }',10
    db '  if (k==76 || k==108) lap=elapsed();',10
    db '  if (k==82 || k==114) on_init();',10
    db '}',10
    db 'void on_draw() {',10
    db '  int w=win_w()-32; int h=win_h()/20; int ms=elapsed();',10
    db '  int c=paused ? 0xf6b85f : 0x43d7b0;',10
    db '  clear(0x101723);',10
    db '  text(16,h,"STOPWATCH",0xe6edf3);',10
    db '  if (paused) text(16,3*h,"PAUSED",c); else text(16,3*h,"RUNNING",c);',10
    db '  num(16,5*h,ms/1000,c); text(16+w/2,5*h,"SECONDS",0x91a4ba);',10
    db '  rect(16,7*h,w,8,0x24344b); rect(16,7*h,w*(ms%1000)/1000,8,c);',10
    db '  text(16,9*h,"LAST LAP (ms)",0x91a4ba); num(16,11*h,lap,0xe6edf3);',10
    db '  text(16,14*h,"SPACE   Pause / resume",0xe6edf3);',10
    db '  text(16,16*h,"L       Mark lap",0xe6edf3);',10
    db '  text(16,18*h,"R       Reset",0xe6edf3);',10
    db '}',10,0
%endmacro

%macro APPS_BSS 0
    reserve_align 8
    %include "os/tiny_c_state.inc"
    reserve_align 8
app_code:       resb TC_MAX_CODE*8
app_data:       resb TC_DATA_TOTAL
app_meta:       resb 64
app_stage:      resb TC_MAX_CODE*8+TC_DATA_TOTAL+64
app_epoch:      resq 1
app_last:       resq 1
app_x:          resd 1
app_y:          resd 1
app_w:          resd 1
app_h:          resd 1
app_bg:         resd 1
app_pixels:     resd 1
app_error:      resb 128
app_running:    resb 1
app_focus:      resb 1
app_paint:      resb 1
%endmacro
