; X570-E M5 framebuffer desktop. display.inc provides a validated linear
; 32-bit GOP surface. Never read back from VRAM. Only changed character
; cells get painted when the terminal scrolls or telemetry is refreshed.
; All public entry points preserve GPRs, except desk_start returns EAX.
%define DS_BACK   0x060d16
%define DS_CHAT   0x0b1522
%define DS_PANEL  0x101f30
%define DS_BAR    0x162a3f
%define DS_CYAN   0x58e7ff
%define DS_GREEN  0x75f3bc
%define DS_AMBER  0xffca77
%define DS_DIM    0x8faac2
%define DS_WHITE  0xe7f1ff
%define DS_ROWS   80

%macro ds_save 0
    push rax
    push rbx
    push rcx
    push rdx
    push rdi
    push rsi
    push rbp
    push r8
    push r9
    push r10
    push r11
    push r12
    push r13
    push r14
    push r15
%endmacro
%macro ds_restore 0
    pop r15
    pop r14
    pop r13
    pop r12
    pop r11
    pop r10
    pop r9
    pop r8
    pop rbp
    pop rsi
    pop rdi
    pop rdx
    pop rcx
    pop rbx
    pop rax
%endmacro

; Native color in eax for XRGB or XBGR.
ds_native:
    cmp byte [desk_rgb],0
    je .out
    bswap eax
    shr eax,8
.out:
    ret

; edi=x, esi=y, edx=width, ecx=height, r8d=ink. All dimensions in pixels.
ds_rect:
    ds_save
    mov edi,edi                         ; callers pass 32-bit coordinates
    mov esi,esi
    test edx,edx
    jle .out
    test ecx,ecx
    jle .out
    mov eax,[desk_w]
    sub eax,edx
    jb .out
    cmp edi,eax
    ja .out
    mov eax,[desk_h]
    sub eax,ecx
    jb .out
    cmp esi,eax
    ja .out
    mov ebx,ecx
    mov r10d,[desk_pitch]
    imul rsi,r10
    lea rsi,[rsi+rdi*4]
    add rsi,[desk_fb]
    mov eax,r8d
    call ds_native
.row:
    mov rdi,rsi
    mov ecx,edx
    rep stosd
    add rsi,r10
    dec ebx
    jnz .row
.out:
    ds_restore
    ret

; Prepare a resolution-specific glyph atlas once. One qword per scanline,
; low bit first. Use the small master at 8x16 to retain narrow strokes.
ds_scale_font:
    mov ebx,[ds_u]
    lea rdi,[ds_atlas]
    xor r8d,r8d
.glyph:
    xor r9d,r9d
.row:
    mov eax,r9d
    shl eax,4
    xor edx,edx
    div ebx
    mov r10d,r8d
    shl r10d,5
    add r10d,eax
    lea rsi,[ds_large]
    movzx r10d,word [rsi+r10*2]
    rol r10w,8
    cmp ebx,8
    jne .bits
    lea rsi,[ds_small]
    mov eax,r8d
    shl eax,4
    add eax,r9d
    movzx r10d,byte [rsi+rax]
    shl r10d,8
.bits:
    xor r11d,r11d
    mov esi,ebx
.pixel:
    dec esi
    mov ecx,esi
    cmp ebx,8
    je .small
    mov eax,esi
    shl eax,4
    xor edx,edx
    div ebx
    mov ecx,eax
.small:
    xor ecx,15
    bt r10d,ecx
    rcl r11,1
    test esi,esi
    jnz .pixel
    mov [rdi],r11
    add rdi,8
    inc r9d
    cmp r9d,[ds_gh]
    jb .row
    inc r8d
    cmp r8d,95
    jb .glyph
    ret

; edi=x, esi=y, edx=printable byte, r8d=ink, r9d=background.
ds_glyph:
    ds_save
    mov edi,edi
    mov esi,esi
    mov ebx,[ds_u]
    mov ebp,[ds_gh]
    mov eax,[desk_w]
    sub eax,ebx
    cmp edi,eax
    ja .out
    mov eax,[desk_h]
    sub eax,ebp
    cmp esi,eax
    ja .out
    sub edx,32
    cmp edx,94
    ja .out
    imul edx,ebp
    lea r10,[ds_atlas]
    lea r10,[r10+rdx*8]
    mov r11d,[desk_pitch]
    imul rsi,r11
    lea rsi,[rsi+rdi*4]
    add rsi,[desk_fb]
    mov eax,r8d
    call ds_native
    mov r8d,eax
    mov eax,r9d
    call ds_native
    mov r9d,eax
.row:
    mov rdi,rsi
    mov rdx,[r10]
    mov ecx,ebx
.px:
    shr rdx,1
    mov eax,r9d
    cmovc eax,r8d
    stosd
    dec ecx
    jnz .px
    add rsi,r11
    add r10,8
    dec ebp
    jnz .row
.out:
    ds_restore
    ret

; Static furniture uses a grid measured in units of one character width.
%macro ds_xy 2
    mov edi,%1
    imul edi,[ds_u]
    add edi,[ds_x0]
    mov esi,%2
    imul esi,[ds_u]
    add esi,[ds_y0]
%endmacro
%macro ds_box 5
    ds_xy %1,%2
    mov edx,%3
    imul edx,[ds_u]
    mov ecx,%4
    imul ecx,[ds_u]
    mov r8d,%5
    call ds_rect
%endmacro
%macro ds_label 5-6 0
    ds_xy %1,%2
%if %6
    mov eax,[ds_u]
    shr eax,1
    add esi,eax
%endif
    lea rax,[%3]
    mov r8d,%4
    mov r9d,%5
    call ds_text
%endmacro
ds_text:
    movzx edx,byte [rax]
    test edx,edx
    jz .out
    call ds_glyph
    add edi,[ds_u]
    inc rax
    jmp ds_text
.out:
    ret

desk_start:
    ds_save
    cld
    mov byte [desk_active],0
    call desk_find_display
    test eax,eax
    jz .out
    ; Scale the same layout from 800x600 up to high DPI displays.
    mov eax,[desk_w]
    xor edx,edx
    mov ecx,108
    div ecx
    mov ebx,eax
    mov eax,[desk_h]
    xor edx,edx
    mov ecx,62
    div ecx
    cmp ebx,eax
    cmova ebx,eax
    mov eax,8
    cmp ebx,eax
    cmovb ebx,eax
    mov eax,64
    cmp ebx,eax
    cmova ebx,eax
    mov [ds_u],ebx
    lea eax,[rbx+rbx]
    mov [ds_gh],eax
    mov ecx,ebx
    shr ecx,2
    add ecx,eax
    mov [ds_line],ecx
    mov eax,[desk_w]
    xor edx,edx
    div ebx
    mov ecx,192
    cmp eax,ecx
    cmova eax,ecx
    mov [ds_gx],eax
    imul eax,ebx
    mov ecx,[desk_w]
    sub ecx,eax
    shr ecx,1
    mov [ds_x0],ecx
    ; Right pane, 33..60 printable columns. Keep all line buffers bounded.
    mov ecx,[ds_gx]
    lea eax,[rcx+rcx*2]
    shr eax,3
    sub eax,4
    mov edx,60
    cmp eax,edx
    cmova eax,edx
    mov [ds_side_cols],eax
    sub ecx,eax
    sub ecx,3
    mov [ds_side_x],ecx
    sub ecx,7
    mov [ds_chat_cols],ecx
    mov eax,[desk_h]
    xor edx,edx
    div ebx
    mov ecx,192
    cmp eax,ecx
    cmova eax,ecx
    mov [ds_gy],eax
    imul eax,ebx
    mov ecx,[desk_h]
    sub ecx,eax
    shr ecx,1
    mov [ds_y0],ecx
    imul eax,ebx,15
    mov ecx,[ds_gy]
    imul ecx,ebx
    sub ecx,eax
    mov eax,ecx
    xor edx,edx
    div dword [ds_line]
    mov ecx,DS_ROWS
    cmp eax,ecx
    cmova eax,ecx
    mov [ds_rows],eax
    call ds_scale_font
    xor edi,edi
    xor esi,esi
    mov edx,[desk_w]
    mov ecx,[desk_h]
    mov r8d,DS_BACK
    call ds_rect
    ; Title strip and terminal mark.
    ds_box 0,0,[ds_gx],5,DS_PANEL
    ds_box 2,1,4,3,DS_CYAN
    ds_label 3,1,ds_mark,DS_BACK,DS_CYAN,1
    ds_label 8,1,ds_brand,DS_WHITE,DS_PANEL,1
    ds_label 17,1,ds_model,DS_CYAN,DS_PANEL,1
    mov ebx,[ds_gx]
    sub ebx,27
    ds_label ebx,1,ds_device,DS_WHITE,DS_PANEL,1
    add ebx,15
    ds_label ebx,1,ds_offline,DS_GREEN,DS_PANEL,1
    ; Two framed panes.
    mov ebx,[ds_side_x]
    sub ebx,4
    mov ebp,[ds_gy]
    sub ebp,10
    ds_box 1,6,ebx,ebp,DS_CHAT
    ds_box 1,6,ebx,3,DS_BAR
    ds_box 1,6,1,3,DS_CYAN
    ds_label 3,6,ds_heading,DS_WHITE,DS_BAR,1
    add ebx,2
    mov r12d,[ds_side_cols]
    add r12d,4
    ds_box ebx,6,r12d,ebp,DS_PANEL
    mov ebx,[ds_gy]
    sub ebx,3
    ds_label 2,ebx,ds_keys,DS_DIM,DS_BACK
    lea rax,[ds_gop]
    cmp byte [desk_on_3080],0
    je .display
    lea rax,[ds_ampere]
.display:
    mov edi,[ds_gx]
    sub edi,23
    ds_xy edi,ebx
    mov r8d,DS_CYAN
    mov r9d,DS_BACK
    call ds_text
    lea rdi,[ds_cache]
    mov eax,0x00200020
    mov ecx,DS_ROWS*512/4
    rep stosd
    mov byte [desk_active],1
    mov byte [desk_tab],1
    mov byte [ds_last_tab],0
    mov byte [ds_last_mode],255
    call desk_clear
    lea rdi,[ds_empty]
    call desk_panel
.out:
    ds_restore
    movzx eax,byte [desk_active]
    ret

desk_stop:
    cmp byte [desk_active],0
    je .done
    ds_save
    mov byte [desk_active],0
    call desk_clear
    xor edi,edi
    xor esi,esi
    mov edx,[desk_w]
    mov ecx,[desk_h]
    mov r8d,DS_BACK
    call ds_rect
    ds_restore
.done:
    ret

; A history row has 255 text bytes and a flag indicating a soft wrap.
desk_clear:
    ds_save
    cld
    lea rdi,[ds_history]
    xor eax,eax
    mov ecx,65536/8
    rep stosq
    mov [ds_col],eax
    mov [ds_head],eax
    mov [ds_shift],eax
    mov dword [ds_count],1
    cmp byte [desk_active],0
    je .out
    call ds_repaint
.out:
    ds_restore
    ret

; One page, retaining the last line for orientation. New output goes live.
desk_scroll:
    ds_save
    cmp byte [desk_active],0
    je .out
    mov eax,[ds_count]
    sub eax,[ds_rows]
    jbe .out
    mov ecx,[ds_rows]
    dec ecx
    imul ecx,edi
    add ecx,[ds_shift]
    xor edx,edx
    test ecx,ecx
    cmovs ecx,edx
    cmp ecx,eax
    cmova ecx,eax
    mov [ds_shift],ecx
    call ds_repaint
.out:
    ds_restore
    ret

desk_write:
    ds_save
    cmp byte [desk_active],0
    je .out
    cld
    mov dword [ds_shift],0
    mov rsi,rdi
    mov ebx,[ds_head]
    mov ecx,[ds_col]
.line:
    lea rdi,[ds_history]
    mov eax,ebx
    shl eax,8
    add rdi,rax
.next:
    lodsb
    test al,al
    jz .done
    cmp al,8
    je .back
    xor edx,edx
    cmp al,10
    je .advance
    cmp al,32
    jb .next
    cmp al,126
    ja .next
    cmp ecx,[ds_chat_cols]
    jb .store
    dec rsi                             ; retry the byte on the next line
    inc edx
.advance:
    inc bl
    cmp dword [ds_count],256
    jae .replace
    inc dword [ds_count]
.replace:
    lea rdi,[ds_history]
    mov eax,ebx
    shl eax,8
    add rdi,rax
    xor eax,eax
    mov ecx,32
    rep stosq
    mov [rdi-1],dl
    jmp .line
.store:
    mov [rdi+rcx],al
    inc ecx
    jmp .next
.back:
    test ecx,ecx
    jnz .erase
    cmp byte [rdi+255],0
    je .next
    cmp dword [ds_count],1
    jbe .next
    dec dword [ds_count]
    dec bl
    mov ecx,[ds_chat_cols]
    dec rsi
    jmp .line
.erase:
    dec ecx
    mov byte [rdi+rcx],0
    jmp .next
.done:
    mov [ds_head],ebx
    mov [ds_col],ecx
    call ds_repaint
.out:
    ds_restore
    ret

; Render changed cells. r12 = text, r13 = cache, r14d/r15d = x/y,
; ebx = column, ah = color index (0..4) and al = raw byte.
ds_cell:
    test al,al
    jnz .check
    mov ax,32
.check:
    cmp [r13+rbx*2],ax
    je .skip
    mov [r13+rbx*2],ax
    movzx edx,al
    movzx ecx,ah
    lea r8,[ds_colors]
    mov r8d,[r8+rcx*4]
    mov edi,r14d
    mov esi,r15d
    call ds_glyph
.skip:
    add r14d,[ds_u]
    inc ebx
    ret

ds_repaint:
    cmp dword [ds_shift],0
    setne al
    cmp al,[ds_last_mode]
    je .rows
    mov [ds_last_mode],al
    mov ebx,[ds_side_x]
    sub ebx,14
    ds_xy ebx,6
    mov eax,[ds_u]
    shr eax,1
    add esi,eax
    lea rax,[ds_live]
    mov r8d,DS_GREEN
    mov r9d,DS_BAR
    cmp dword [ds_shift],0
    je .label
    lea rax,[ds_older]
    mov r8d,DS_AMBER
.label:
    call ds_text
.rows:
    mov ebp,[ds_head]
    mov eax,[ds_count]
    cmp eax,[ds_rows]
    cmova eax,[ds_rows]
    sub ebp,eax
    inc ebp
    sub ebp,[ds_shift]
    and ebp,255
    lea r13,[ds_cache]
    ds_xy 3,10
    mov r15d,esi
    mov r9d,DS_CHAT
    mov r10d,[ds_rows]
.row:
    lea r12,[ds_history]
    mov eax,ebp
    shl eax,8
    add r12,rax
    imul r14d,[ds_u],3
    add r14d,[ds_x0]
    xor ebx,ebx
    mov r11d,4
    mov dl,1
    cmp dword [r12],'You>'
    je .style
    mov dl,4
    cmp dword [r12],'USB>'
    je .style
    inc r11d
    mov dl,2
    cmp dword [r12],'Qwen'
    jne .normal
    cmp byte [r12+4],'>'
    je .style
.normal:
    xor r11d,r11d
.style:
    mov [ds_tone],dl
.char:
    movzx eax,byte [r12+rbx]
    cmp ebx,r11d
    jae .cursor
    mov ah,[ds_tone]
.cursor:
    cmp ebp,[ds_head]
    jne .draw
    cmp ebx,[ds_col]
    jne .draw
    mov ax,0x015f                       ; cyan underscore
.draw:
    call ds_cell
    cmp ebx,[ds_chat_cols]
    jb .char
    inc ebp
    and ebp,255
    add r13,512
    add r15d,[ds_line]
    dec r10d
    jnz .row
    ret

; Set [desk_tab] to 1..4 before passing the new NUL-terminated body.
; Tab 4 transfers ownership of the panel body to the app until switched away.
desk_panel:
    ds_save
    cmp byte [desk_active],0
    je .out
    mov r12,rdi
    mov al,[desk_tab]
    cmp al,[ds_last_tab]
    je .body
    cmp byte [ds_last_tab],4
    je .canvas
    cmp al,4
    jne .tab
.canvas:
    ds_xy [ds_side_x],10
    mov edx,[ds_side_cols]
    imul edx,[ds_u]
    mov ecx,[ds_rows]
    imul ecx,[ds_line]
    mov r8d,DS_PANEL
    call ds_rect
    lea rdi,[ds_cache+384]
    mov edx,[ds_rows]
    mov eax,0x00200020
.invalidate:
    mov ecx,32
    rep stosd
    add rdi,384
    dec edx
    jnz .invalidate
    mov al,[desk_tab]
.tab:
    mov [ds_last_tab],al
    mov ebx,[ds_side_x]
    sub ebx,2
    mov ebp,[ds_side_cols]
    add ebp,4
    ds_box ebx,6,ebp,3,DS_BAR
    add ebx,2
    mov eax,[ds_side_cols]
    sub eax,28
    xor edx,edx
    mov ecx,3
    div ecx
    mov ebp,eax
%macro ds_tab_label 3
    ds_xy ebx,6
    mov eax,[ds_u]
    shr eax,1
    add esi,eax
    mov r8d,DS_DIM
    cmp byte [desk_tab],%1
    jne %%ink
    mov r8d,DS_CYAN
    push rsi
    imul edx,[ds_u],%3
    mov ecx,[ds_u]
    shr ecx,2
    imul eax,[ds_u],9
    add eax,[ds_y0]
    sub eax,ecx
    mov esi,eax
    call ds_rect
    pop rsi
%%ink:
    lea rax,[%2]
    mov r9d,DS_BAR
    call ds_text
    lea ebx,[rbx+rbp+%3]
%endmacro
    ds_tab_label 1,ds_t1,6
    ds_tab_label 2,ds_t2,8
    ds_tab_label 3,ds_t3,7
    ds_tab_label 4,ds_t4,7
.body:
    cmp byte [desk_tab],4
    je .out
    lea r13,[ds_cache+384]
    ds_xy [ds_side_x],10
    mov r15d,esi
    mov ebp,[ds_rows]
    mov r9d,DS_PANEL
.row:
    mov r14d,[ds_side_x]
    imul r14d,[ds_u]
    add r14d,[ds_x0]
    xor ebx,ebx
    mov r11d,0x0300                     ; first word
    cmp ebp,[ds_rows]
    jne .char
    mov r11d,0x0100
.char:
    movzx eax,byte [r12]
    test al,al
    jz .blank
    cmp al,10
    je .blank
    inc r12
    cmp al,32
    jb .char
    cmp al,126
    jbe .ascii
    mov al,'?'
.ascii:
    or eax,r11d
    cmp ebp,[ds_rows]
    je .draw
    cmp al,':'
    je .value
    cmp al,' '
    jne .draw
    test ebx,ebx
    jz .draw
.value:
    xor r11d,r11d
    jmp .draw
.blank:
    xor eax,eax
.draw:
    call ds_cell
    cmp ebx,[ds_side_cols]
    jb .char
    cmp byte [r12],10
    jne .next
    inc r12
.next:
    add r13,512
    add r15d,[ds_line]
    dec ebp
    jnz .row
.out:
    ds_restore
    ret

%macro DESKTOP_DATA 0
ds_colors: dd DS_WHITE,DS_CYAN,DS_GREEN,DS_DIM,DS_AMBER
ds_mark: db '>_',0
ds_brand: db 'llm.asm',0
ds_model: db '/  Qwen3.5',0
ds_device: db 'RTX PRO 5000',0
ds_offline: db '[OFFLINE]',0
ds_heading: db 'Conversation',0
ds_live: db '     LIVE',0
ds_older: db '  HISTORY',0
ds_t1: db 'F1 GPU',0
ds_t2: db 'F2 Files',0
ds_t3: db 'F3 Help',0
ds_t4: db 'F4 Apps',0
ds_keys: db 'ENTER Send     PGUP / PGDN History     ESC Exit',0
ds_gop: db 'Display   Firmware GOP',0
ds_ampere: db 'Display   RTX 3080',0
ds_empty: db 0
ds_small: incbin "boot-legacy/boot-studio/fonts/8x16.fnt"
ds_large: incbin "boot-legacy/boot-studio/fonts/16x32.fnt"
incbin "boot-legacy/boot-studio/fonts/LICENSE"
%endmacro

%macro DESKTOP_BSS 0
desk_active: resb 1
desk_tab: resb 1
ds_last_mode: resb 1
ds_last_tab: resb 1
ds_tone: resb 1
alignb 8
ds_u: resd 1
ds_gh: resd 1
ds_line: resd 1
ds_gx: resd 1
ds_gy: resd 1
ds_x0: resd 1
ds_y0: resd 1
ds_chat_cols: resd 1
ds_side_cols: resd 1
ds_side_x: resd 1
ds_rows: resd 1
ds_col: resd 1
ds_head: resd 1
ds_count: resd 1
ds_shift: resd 1
ds_history: resb 256*256
ds_cache: resb DS_ROWS*512
ds_atlas: resq 95*128
%endmacro
