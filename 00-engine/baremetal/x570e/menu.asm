; X570-E removable-media entry point. Boot a sibling on this ESP only.
; With -DX570E_DIRECT launch the PRO image once and return to firmware.
%include "efi_header.inc"

%define BS_WAIT_FOR_EVENT     96
%define BS_HANDLE_PROTOCOL   152
%define BS_LOAD_IMAGE        200
%define BS_START_IMAGE       208
%define BS_UNLOAD_IMAGE      224
%define BS_SET_WATCHDOG      256
%define LI_DEVICE_HANDLE      24
%define IN_READ_KEY            8
%define IN_WAIT_FOR_KEY       16
%define OUT_STRING             8
%define OUT_CLEAR             48
%define SCAN_ESC            0x17
%define PREFIX_MAX          4096
%define FILE_NODE_MAX         64
%define EFI_NOT_READY       0x8000000000000006
%define EFI_SECURITY        0x800000000000001a

%macro show 1
    mov rcx,r15
    lea rdx,[%1]
    call [r15+OUT_STRING]
%endmacro

%macro watchdog 1
    mov ecx,%1
    mov edx,0x58353730
    xor r8d,r8d
    xor r9d,r9d
    call [rbx+BS_SET_WATCHDOG]
%endmacro

; Microsoft x64 ABI throughout. RBX = BootServices, R12 = parent image,
; R13 = end of volume device path, R14/R15 = ConIn/ConOut.
entry:
    push rbx
    push rsi
    push rdi
    push r12
    push r13
    push r14
    push r15
    sub rsp,48                          ; shadow + LoadImage arguments 5 and 6
    cld
    mov r12,rcx
    mov rbx,[rdx+96]
    mov [image_handle],rcx
    mov r14,[rdx+48]
    mov r15,[rdx+64]
    lea rax,[entry]
    cmp [data_page],rax
    jne .bad_path

    ; Resolve the parent volume once. LoadImage needs the complete path to
    ; give each child a DeviceHandle for the firmware and model files.
    lea rdx,[loaded_image_guid]
    lea r8,[interface]
    call [rbx+BS_HANDLE_PROTOCOL]
    test rax,rax
    js .bad_path
    mov rax,[interface]
    mov rcx,[rax+LI_DEVICE_HANDLE]
    lea rdx,[device_path_guid]
    lea r8,[interface]
    call [rbx+BS_HANDLE_PROTOCOL]
    test rax,rax
    js .bad_path
    mov rsi,[interface]
    lea rdi,[path]
    lea r13,[path+PREFIX_MAX]
.copy:
    cmp byte [rsi],0x7f
    je .end
    movzx ecx,word [rsi+2]
    cmp ecx,4
    jb .bad_path
    lea rax,[rdi+rcx]
    cmp rax,r13
    ja .bad_path
    rep movsb
    jmp .copy
.end:
    cmp dword [rsi],0x0004ff7f          ; reject multi-instance paths
    jne .bad_path
    lea rax,[path]
    cmp rax,rdi
    je .bad_path
    mov r13,rdi

%ifdef X570E_DIRECT
    lea rsi,[pro_image]
%else
.menu:
    watchdog 0                          ; no timeout while choosing
    mov rcx,r15
    call [r15+OUT_CLEAR]
    show menu
.wait:
    call read_key
    js .out
    cmp word [key],SCAN_ESC
    je .done
    movzx eax,word [key+2]
    cmp ax,27
    je .done
    sub eax,'1'
    cmp eax,2
    ja .wait
    imul eax,FILE_NODE_MAX
    lea rsi,[choices]
    add rsi,rax
%endif
    mov rdi,r13
    mov ecx,FILE_NODE_MAX
    rep movsb
    show starting
    mov rcx,r15
    lea rdx,[r13+4]
    call [r15+OUT_STRING]
    show newline

    watchdog 300                        ; normal UEFI boot handoff
%ifndef X570E_DIRECT
    cmp word [key+2],'2'
    jne .load
%endif
    call trace_open
    lea rdi,[trace_start]
    call trace_puts
    cmp byte [trace_active],0
    jne .load
    show no_trace
.load:
    xor ecx,ecx                         ; BootPolicy = FALSE
    mov rdx,r12
    lea r8,[path]
    xor r9d,r9d                         ; no source buffer
    mov qword [rsp+32],0
    lea rax,[child]
    mov qword [rax],0
    mov [rsp+40],rax
    call [rbx+BS_LOAD_IMAGE]
    test rax,rax
    js .load_error
%ifndef X570E_DIRECT
    cmp word [key+2],'2'
    jne .start
%endif
    lea rdi,[trace_loaded]
    call trace_puts
    call trace_close                    ; no stale file cursor across StartImage
.start:
    mov rcx,[child]
    xor edx,edx
    xor r8d,r8d
    call [rbx+BS_START_IMAGE]
    test rax,rax
%ifdef X570E_DIRECT
    jns .out                            ; no second launch after the child returns
%else
    jns .menu
%endif
    mov rsi,rax
    show start_failed
    lea rdi,[start_failed]
    jmp .report
.load_error:
    mov rsi,rax
    mov rdx,EFI_SECURITY
    cmp rax,rdx
    jne .missing
    ; A security violation can still produce an image handle. Never start it.
    mov rcx,[child]
    test rcx,rcx
    jz .denied
    call [rbx+BS_UNLOAD_IMAGE]
.denied:
    show denied
    lea rdi,[denied]
    jmp .report
.missing:
    show load_failed
    lea rdi,[load_failed]
.report:
    mov [error_label],rdi
%ifdef X570E_DIRECT
    mov r12,rsi                         ; preserve EFI_STATUS through printing and input
    watchdog 0
%endif
    lea rdi,[digits+32]
    lea rdx,[hex]
    mov ecx,16
.digit:
    mov eax,esi
    and eax,15
    movzx eax,byte [rdx+rax]
    sub rdi,2
    mov [rdi],ax
    shr rsi,4
    loop .digit
    show digits
%ifndef X570E_DIRECT
    cmp word [key+2],'2'
    jne .again
%endif
    cmp qword [trace_file],0
    jne .record
    call trace_open
.record:
    mov rdi,[error_label]
    call trace_puts16
    lea rdi,[digits]
    call trace_puts16
    lea rdi,[newline]
    call trace_puts16
    call trace_close
.again:
    show again
    call read_key
%ifdef X570E_DIRECT
    mov rax,r12
    jmp .out
.bad_path:
    mov rsi,0x8000000000000001          ; EFI_LOAD_ERROR
    show bad_path
    lea rdi,[bad_path]
    jmp .report
%else
    jns .menu
    jmp .out
.bad_path:
    show bad_path
    call read_key
    mov rax,0x8000000000000001          ; EFI_LOAD_ERROR
    jmp .out
.done:
    xor eax,eax
%endif
.out:
    add rsp,48
    pop r15
    pop r14
    pop r13
    pop r12
    pop rdi
    pop rsi
    pop rbx
    ret

; Returns EFI_STATUS with SF set on errors. Ignore spurious wakeups.
read_key:
    sub rsp,40
.retry:
    mov ecx,1
    lea rdx,[r14+IN_WAIT_FOR_KEY]
    lea r8,[index]
    call [rbx+BS_WAIT_FOR_EVENT]
    test rax,rax
    js .out
    mov rcx,r14
    lea rdx,[key]
    call [r14+IN_READ_KEY]
    mov rdx,EFI_NOT_READY
    cmp rax,rdx
    je .retry
.out:
    add rsp,40
    test rax,rax
    ret

; Adapt the shared diagnostic routines' argument order to Microsoft x64.
%macro boot_call 1
    mov rax,[rbx+%1]
    call efi_call
%endmacro
efi_call:
    push rbp
    mov rbp,rsp
    and rsp,-16
    sub rsp,48
    mov [rsp+32],r8
    mov r9,rcx
    mov r8,rdx
    mov rdx,rsi
    mov rcx,rdi
    call rax
    leave
    ret
%include "x570e/trace.inc"

align 4096, db 0
reloc_page:
    dd data_page-image,12
    dw 0xa000,0
align 4096, db 0
data_page:
    dq PREFERRED_BASE+entry-image
TRACE_DATA
trace_start: db 10,'[2] Starting PRO5000.EFI',10,0
trace_loaded: db 'LoadImage OK. Calling StartImage.',10,0
no_trace: dw __utf16__('  USB logging unavailable. Continuing on screen.'),13,10,0
sfs_guid:
    dd 0x964e5b22
    dw 0x6459,0x11d2
    db 0x8e,0x39,0,0xa0,0xc9,0x69,0x72,0x3b
loaded_image_guid:
    dd 0x5b1b31a1
    dw 0x9562,0x11d2
    db 0x8e,0x3f,0,0xa0,0xc9,0x69,0x72,0x3b
device_path_guid:
    dd 0x09576e91
    dw 0x6d3f,0x11d2
    db 0x8e,0x39,0,0xa0,0xc9,0x69,0x72,0x3b

%macro choice 1
%%node:
    db 4,4                              ; MEDIA_FILEPATH_DP
    dw %%end-%%node
    dw __utf16__(%1),0
%%end:
    db 0x7f,0xff,4,0
    times FILE_NODE_MAX-($-%%node) db 0
%endmacro
%ifndef X570E_DIRECT
choices:
    choice '\EFI\BOOT\RTX3080.EFI'
%endif
pro_image:
    choice '\EFI\BOOT\PRO5000.EFI'
%ifndef X570E_DIRECT
    choice '\EFI\BOOT\PROBE.EFI'

menu:
    dw 13,10,__utf16__('  llm.asm    /    ROG Strix X570-E Gaming'),13,10
    dw __utf16__('  Ryzen 7 3700X    |    32 GB DDR4    |    UEFI'),13,10,13,10
    dw __utf16__('  Choose one GPU for this boot'),13,10,13,10
    dw __utf16__('  [1]  GeForce RTX 3080                 Local chat'),13,10
    dw __utf16__('  [2]  RTX PRO 5000 Blackwell 48 GB     Local or wired LAN chat'),13,10,13,10
    dw __utf16__('  [3]  Inspect PCI displays and NVIDIA GPUs (read only)'),13,10
    dw __utf16__('  [Esc]  Return to firmware'),13,10,13,10
    dw __utf16__('  Press 1, 2, 3 or Esc.'),13,10,0
again:        dw 13,10,__utf16__('  Press any key for the menu.'),13,10,0
bad_path:     dw __utf16__('Cannot resolve boot volume. Press a key to exit.'),0
%else
again:        dw 13,10,__utf16__('  Press any key to return to firmware.'),13,10,0
bad_path:     dw __utf16__('  Cannot resolve boot volume. EFI status 0x'),0
%endif
starting:     dw 13,10,__utf16__('  Starting '),0
newline:      dw 13,10,0
load_failed:  dw __utf16__('  Cannot load this file. Check the USB image. EFI status 0x'),0
denied:       dw __utf16__('  Firmware blocked this image. EFI status 0x'),0
start_failed: dw __utf16__('  Application failed. EFI status 0x'),0
hex:          db '0123456789ABCDEF'
digits:       times 17 dw 0
align 512, db 0
data_end:
absolute data_end
TRACE_BSS
alignb 8
image_handle: resq 1
loaded_image: resq 1
sfs: resq 1
error_label: resq 1
interface: resq 1
child: resq 1
index: resq 1
key: resd 1
path: resb PREFIX_MAX+FILE_NODE_MAX
resb (-($-image)) & 4095
virtual_end:
