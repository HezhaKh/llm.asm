; Linux host stub for the M5 UEFI chat. Each stdin byte is one keystroke.
; NUL / EOF mean no key. Console text goes to stdout.
; argv[1] selects the configuration, argv[2..] are scripted model replies.
bits 64
default rel
global _start
%define CHAT_TEST
%define FILES_CAP 2048
%define X570E_SMALL_NAME 'Qwen3.5-0.8B'
%define X570E_LARGE_NAME 'Qwen3.5-35B'
%define EH_VRAM_VA 0x2000000000
%define HTTP_MSG_TEXT_CAP 16384
%define HTTP_GEN_BUF_CAP 32768
%define HREQ_MSGS_PTR 0
%define HREQ_MSG_COUNT 8
%define HREQ_MAX_TOKENS 16
%define HREQ_STREAM_CB 24
%define HREQ_CB_CTX 32
%define HSTAT_PROMPT_TOKS 0
%define HSTAT_COMP_TOKS 8
%define HSTAT_TPS10 16
%define HSTAT_FINISH 24
%define CON_IN_READ_KEY 8
%define SCAN_ESC 0x17
%define M3_SERVE_S 2
%define M3_WD_SERVE 0x4d330002

section .text
%include "x570e/chat.inc"
_start:
    mov byte [lg_live],1
    cmp qword [rsp],1
    je .go
    lea rax,[rsp+24]
    mov [replies],rax
    mov rax,[rsp+16]
    cmp byte [rax],'d'
    setne [lg_live]
    cmp byte [rax],'l'
    sete [x570e_large]
    cmp byte [rax],'g'
    sete [desk_active]
    sete [desk_3080]
    sete [desk_on_3080]
.go:
    call x570e_chat
    movzx edi,byte [m3_why]
    test eax,eax
    jz exit
    xor edi,edi
    jmp exit
bad:
    mov edi,90
exit:
    mov eax,60
    syscall

; Host doubles only. The real file and GOP implementations have separate tests.
env_report:
    lea rdi,[chat_temp]
    call chat_model
    chat_add test_platform
    call chat_hardware
    lea rdi,[chat_temp]
    ret
env_devices:
    lea rdi,[chat_temp]
    chat_add test_devices
    lea rdi,[chat_temp]
    ret
peripheral_report:
    lea rdi,[chat_temp]
    chat_add test_peripherals
    lea rdi,[chat_temp]
    ret
; No network calls or sockets in the host mock.
ethernet_status:
    lea rdi,[chat_temp]
    chat_add test_ethernet
    lea rdi,[chat_temp]
    mov byte [m3b_net_up],1
    mov eax,1
    ret
ethernet_stop:
    mov byte [m3b_net_up],0
    ret
web_fetch:
    lea rsi,[fetch_event]
    call event_line
    mov eax,1
    ret
desk_start:
desk_clear:
desk_scroll:
desk_panel:
desk_stop:
app_pump:
app_key:
app_redraw:
    ret
desk_write:
    jmp puts.con
app_stop:
    mov byte [app_running],0
    mov byte [app_focus],0
    ret
app_load:
    test rdi,rdi
    jnz .load
    lea rdi,[demo]
.load:
    lea rsi,[app_event]
    call event_line
    mov byte [app_running],1
    mov eax,1
    ret
; Test saves only emit diagnostic text, never a filesystem write.
save_text:
    push rsi
    lea rsi,[save_event]
    call event_line
    pop rdi
    lea rsi,[body_event]
    call event_line
    mov eax,1
    ret
event_line:
    push rdi
    mov rdi,rsi
    call puts.con
    pop rdi
    call puts.con
    lea rdi,[lf]
    jmp puts.con
; A minimal stand-in for the real validator in files.inc. As in firmware,
; the input path pointer advances and only list can accept an empty path.
files_make_path:
    cmp r12d,1
    ja bad
    mov ecx,256
.next:
    mov al,[rdi]
    inc rdi
    test al,al
    jz .end
    cmp al,32
    jb .reject
    cmp al,'?'
    je .reject
    cmp word [rdi-1],'..'
    je .reject
    loop .next
.reject:
    xor eax,eax
    ret
.end:
    test r12d,r12d
    jz .valid
    cmp ecx,256
    je .reject
    cmp byte [rdi-2],'/'
    je .reject
.valid:
    mov eax,1
    ret
files_volumes:
    lea rdi,[volumes_event]
    call puts.con
    lea rsi,[volumes]
    jmp copy_result
files_list:
    push rdi
    lea rdi,[list_event]
    call puts.con
    pop rdi
    lea rsi,[listing]
    cmp dword [rdi],'1:/'
    jne copy_result
    lea rsi,[second_listing]
    jmp copy_result
files_read:
    push rdi
    lea rdi,[read_event]
    call puts.con
    pop rdi
    cmp dword [rdi],'miss'
    je .missing
    lea rsi,[private_note]
    cmp dword [rdi],'note'
    je copy_result
    mov rsi,rdi                         ; return the requested path as file data
    jmp copy_result
.missing:
    lea rsi,[missing_note]
    call copy_result
    mov byte [files_ok],0
    ret
copy_result:
    lea rdi,[files_text]
    mov ecx,FILES_CAP+1
.next:
    lodsb
    stosb
    test al,al
    jz .done
    loop .next
    jmp bad
.done:
    mov byte [files_ok],1
    mov eax,FILES_CAP+1
    sub eax,ecx
    ret

puts:
    jmp bad                             ; chat should never fill the replay log
.con:
    mov rsi,rdi
    xor edx,edx
.len:
    cmp byte [rsi+rdx],0
    je .write
    inc edx
    jmp .len
.write:
    mov eax,1
    mov edi,1
    syscall
    ret

efi_call:
    xor eax,eax
    xor edi,edi
    mov dword [rsi],0
    add rsi,2
    mov edx,1
    syscall
    mov rax,0x8000000000000006
    cmp byte [key+2],0
    je .done
    movzx edx,byte [key+2]
    cmp edx,0xf1                        ; byte F1..F4 -> UEFI key 11..14
    jb .ascii
    sub edx,0xf1-11
    mov [key],edx
    jmp .ok
.ascii:
    cmp byte [key+2],27
    jne .ok
    mov dword [key],SCAN_ESC
.ok:
    xor eax,eax
.done:
    ret

m3_wd:
    cmp edi,M3_WD_SERVE
    jne bad
    mov dword [ticks],100
    ret
stall_ms:
    cmp edi,10
    jne bad
    dec dword [ticks]
    js bad
    ret

; Send the actual M5 input to the host test as binary records on stderr.
; Counts, effort, roles and lengths are little-endian qwords.
; Two status bytes record which tab and app state the model saw.
record:
    mov eax,1
    mov edi,2
    syscall
    cmp rax,rdx
    jne bad
    ret

m3_http_generate:
    cmp qword [rdi+16],2048
    jne bad
    mov qword [rsi+24],0
    mov r8,[rdi]
    mov r9,[rdi+8]
    cmp r9,2
    jb bad
    cmp r9,64
    ja bad
    lea rsi,[rdi+8]
    mov edx,8
    call record
    lea rsi,[http_gen_req+40]
    call record
    mov edx,1
    lea rsi,[desk_tab]
    call record
    lea rsi,[app_running]
    call record
.msg:
    mov rsi,r8
    mov edx,8
    call record
    lea rsi,[r8+16]
    call record
    mov rsi,[r8+8]
    mov rdx,[r8+16]
    cmp rdx,CHAT_CONTEXT
    ja bad
    call record
    add r8,24
    dec r9
    jnz .msg
    mov [latest],r8
    cmp qword [http_gen_req+40],0
    je .answer
    mov edi,128
    mov esi,256
    call [http_gen_req+56]
    test eax,eax
    jz .abort
.answer:
    mov rax,[replies]
    test rax,rax
    jz .echo
    mov rdi,[rax]
    test rdi,rdi
    jz .echo
    add qword [replies],8
    ; A leading # simulates an incomplete answer cut off at the token limit.
    cmp byte [rdi],'#'
    jne .script
    inc rdi
    mov qword [http_gen_stats+24],1
.script:
    cmp byte [rdi],0
    je .done
    ; Split inside the action keyword, just as a real tokenizer may do.
    push rdi
    mov esi,1
    call [http_gen_req+24]
    pop rdi
    test eax,eax
    jz .abort
    inc rdi
    xor esi,esi
.size:
    cmp byte [rdi+rsi],0
    je .last
    inc esi
    jmp .size
.echo:
    mov rax,[latest]
    mov rsi,[rax-8]
    mov rdi,[rax-16]
    cmp byte [rdi],'!'
    je .fault
    cmp byte [rdi],'+'
    jne .send
    lea rdi,[long_text]
    mov esi,CHAT_REPLY_CAP+1
.send:
    call [http_gen_req+24]
    test eax,eax
    jz .abort
    lea rdi,[tail]
    mov esi,3
.last:
    call [http_gen_req+24]
    test eax,eax
    jnz .done
.abort:
    mov qword [http_gen_stats+24],2
.done:
    xor eax,eax
    ret
.fault:
    mov byte [m3_dead],1
    ret

section .data
X570E_CHAT_DATA
eh_vram_va_cur: dq EH_VRAM_VA+0x40000000
eh_vram_base: dq 0
test_platform: db ' / RTX PRO 5000 / mock firmware',10,0
test_devices: db 'Mock PCI inventory',10,0
test_peripherals: db 'Mock peripheral report',10,0
test_ethernet: db 'Mock DHCP address 192.0.2.3',10,0
fetch_event: db '<mock fetch> ',0
web_result: db 'Text from simulated page',10,0
volumes_event: db '<mock volumes>',10,0
list_event: db '<mock list>',10,0
read_event: db '<mock read>',10,0
app_event: db '<mock app> ',0
demo: db 'stopwatch',0
save_event: db '<mock save> ',0
body_event: db '<mock body> ',0
save_result: db 'Simulated save complete',10,0
lf: db 10,0
volumes: db '0: boot USB',10,'1: USB volume',10,0
listing: db 'QWEN.GGU',10,'notes.txt',10,0
second_listing: db 'reports',10,'photos',10,0
private_note: db 'Test note contents',10,0
missing_note: db 'Test file unavailable',10,0
app_error: db 'test app error',0
con_in: dq input
input: dq 0,0
tail: db 27,'!',10
long_text: times CHAT_REPLY_CAP+1 db 'A'
section .bss
X570E_CHAT_BSS
files_text: resb FILES_CAP+1
files_ok: resb 1
desk_active: resb 1
desk_tab: resb 1
desk_3080: resb 1
desk_on_3080: resb 1
app_running: resb 1
app_focus: resb 1
x570e_large: resb 1
latest: resq 1
replies: resq 1
key: resd 1
ticks: resd 1
eh_wd_code: resd 1
lg_live: resb 1
m3_dead: resb 1
m3_why: resb 1
m3b_net_up: resb 1
http_gen_len: resd 1
http_gen_req: resq 8
http_gen_stats: resq 4
http_msgs: resb 64*24
http_msg_text_buf: resb HTTP_MSG_TEXT_CAP
http_gen_buf: resb HTTP_GEN_BUF_CAP
